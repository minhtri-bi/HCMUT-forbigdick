"""Build one campus notice snapshot at a time; readers never wait for upstream I/O."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from time import monotonic, time
from typing import Any

from .campus_source import HcmutNotices, Notice

_REFRESH_SECONDS = 15 * 60
_COLD_RETRY_SECONDS = 60
_PAGE_TTL_MS = 24 * 60 * 60 * 1000
_LEAD_TTL_MS = 6 * 60 * 60 * 1000
_MAX_NOTICES = 10
_WINDOW_DAYS = 7
_VN_TZ = timezone(timedelta(hours=7))


def _window_start(now: int) -> int:
    """Start of the oldest included Vietnam date, counting today as one day."""
    today = datetime.fromtimestamp(now // 1000, _VN_TZ).replace(hour=0, minute=0, second=0)
    return int((today - timedelta(days=_WINDOW_DAYS - 1)).timestamp()) * 1000


def _visible(notice: Notice, start: int, now: int) -> bool:
    return start <= notice.published_at <= now and (
        notice.expires_at is None or notice.expires_at > now
    )


@dataclass(frozen=True, slots=True)
class _Page:
    fetched_at: int
    notices: tuple[Notice, ...]


@dataclass(frozen=True, slots=True)
class _Lead:
    fetched_at: int
    text: str


@dataclass(frozen=True, slots=True)
class NewsSnapshot:
    """A completed sweep. All dates are Unix milliseconds, as in the public JSON contract."""

    checked_at: int = 0
    partial: bool = False
    pages: Mapping[int, _Page] = field(default_factory=dict)
    leads: Mapping[int, _Lead] = field(default_factory=dict)
    items: tuple[Notice, ...] = ()

    def refresh(self, source: HcmutNotices, now: int, stopping: threading.Event) -> NewsSnapshot:
        pages: dict[int, _Page] = {}
        fresh: dict[int, Notice] = {}
        stale: dict[int, Notice] = {}
        failed = 0
        for key in source.categories:
            if stopping.is_set():
                return self
            rows = source.category(key, now, limit=_MAX_NOTICES)
            if rows is not None:  # A successful empty page must replace the previous page.
                pages[key] = _Page(now, rows)
                fresh.update((n.id, n) for n in rows)
                continue
            failed += 1
            previous = self.pages.get(key)
            if previous and now - previous.fetched_at < _PAGE_TTL_MS:
                pages[key] = previous
                stale.update((n.id, n) for n in previous.notices)

        # A current copy always wins, regardless of the department traversal order.
        if stale:
            stale.update(fresh)
        notices = (stale or fresh).values()
        start = _window_start(now)
        ranked = sorted(
            (n for n in notices if _visible(n, start, now)),
            key=lambda n: (n.published_at, n.id),
            reverse=True,
        )
        items = tuple(ranked[:_MAX_NOTICES])
        # Keep fallback copies only for the displayed IDs, not a history per department.
        retained = {n.id for n in items}
        for key, page in pages.items():
            pages[key] = _Page(page.fetched_at, tuple(n for n in page.notices if n.id in retained))

        leads: dict[int, _Lead] = {}
        for item in items:
            if stopping.is_set():
                return self
            cached = self.leads.get(item.id)
            if cached and now - cached.fetched_at < _LEAD_TTL_MS:
                leads[item.id] = cached
            elif not item.summary and item.id in fresh:
                text = source.lead(item.id, now)
                if text is not None:
                    leads[item.id] = _Lead(now, text)

        if stopping.is_set():
            return self
        return NewsSnapshot(
            checked_at=now if failed < len(source.categories) else self.checked_at,
            partial=failed > 0,
            pages=pages,
            leads=leads,
            items=items,
        )

    def payload(self, now: int) -> dict[str, Any]:
        """Honor midnight rollover and withdrawals even between scheduled refreshes."""
        start = _window_start(now)
        return {
            "checked_at": self.checked_at,
            "partial": self.partial,
            "items": [
                {
                    "id": n.id,
                    "published_at": n.published_at,
                    "unit": n.unit,
                    "title": n.title,
                    "summary": n.summary or (self.leads[n.id].text if n.id in self.leads else ""),
                    "url": n.url,
                }
                for n in self.items
                if _visible(n, start, now)
            ],
        }


class CampusNews:
    """Own the worker for the lifetime of one server, including lazy embedded startup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._current = NewsSnapshot()

    def start(self, stopping: threading.Event) -> None:
        with self._lock:
            if self._worker is not None:
                return
            self._worker = threading.Thread(
                target=self._run, args=(stopping,), daemon=True, name="bk-campus-news"
            )
            self._worker.start()

    def _run(self, stopping: threading.Event) -> None:
        while not stopping.is_set():
            started = monotonic()
            with closing(HcmutNotices()) as source:
                current = self._current.refresh(source, int(time() * 1000), stopping)
            with self._lock:
                self._current = current
            interval = _REFRESH_SECONDS if current.pages else _COLD_RETRY_SECONDS
            stopping.wait(max(1, interval - (monotonic() - started)))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            current = self._current
        return current.payload(int(time() * 1000))

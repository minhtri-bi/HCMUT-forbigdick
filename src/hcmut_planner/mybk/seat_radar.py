"""Hybrid Crowd Non-PII Seat Bus & Hardened Ephemeral RAM-Only Observer (Layer 4).

Security & Account Protection Controls (Non-Negotiable):
1. Zero-Password Design: Never stores HCMUT SSO passwords anywhere. Accepts only a short-lived
   RAM cookie bundle with hard auto-wipe TTL (default 2h, hard max 4h).
2. Strict 3-Action Allowlist (`OBSERVER_ALLOWED_DKMH_POST`): Observer HTTP client raises
   `PermissionError` before any network I/O on ANY personal/PII or mutation URL.
3. Zero Auto-Re-Login + Instant Circuit Breaker: On TTL expiry, HTTP 401/403/429, 3xx SSO
   redirect, login HTML, or CHALLENGE/OVERLOAD signature -> immediately wipes RAM cookies and
   transitions to `PAUSED`.
4. Global Request Budget: Single background thread, >= 3.0s spacing (<= 20 req/min globally),
   Hot Pool capped at 25 courses ranked by `(subscriber_count, staleness)`, Crowd-fresh skip
   (<= 35s), exponential backoff (15s -> 60s -> 240s) on >4s slow or 5xx, synchronized with
   `MybkHealthMonitor` (auto-pauses when `DOWN` or `CHALLENGE`).
5. Zero PII: `PublicSeatCache` stores only deep-copied `PublicSectionSeat` DTOs (never raw HTML,
   cookies, usernames, or student records).
"""

from __future__ import annotations

import http.client
import logging
import os
import re
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from ..domain.models import (
    PublicSectionSeat,
    SeatAlertEvent,
    SeatSnapshotEvent,
    SeatSource,
    WorkspaceSection,
    WorkspaceSlot,
)
from .dot_selection import (
    _extract_real_hocky_ids,
    order_hocky_ids_for_probe,
    parse_dkmh_dot_list_html,
    parse_dkmh_semester_map,
    parse_dot_dk_key,
    select_latest_dkmh_dot,
)
from .http_client import _decompress_http_body, _dkmh_attempt, _observe_dkmh_attempt
from .monitor import (
    DKMH_PROBE_URL,
    MybkHealthMonitor,
    _post_discord_webhook_status,
    classify_body,
    enqueue_shared_discord_webhook,
    parse_discord_webhook,
)
from .parsers import (
    _parse_dkmh_search_all_ids,
    parse_dkmh_sections_html,
)
from .security import (
    MYBK_HOST,
    SSO_HOST,
    URL_DKMH_HOME,
    _sanitize_path_for_log,
    has_valid_mybk_cookies,
    is_allowed_observer_request,
    sanitize_playwright_storage_state,
)

logger = logging.getLogger(__name__)

VN_TZ = timezone(timedelta(hours=7))

OBSERVER_DEFAULT_TTL_SECONDS = 2 * 3600
OBSERVER_MIN_TTL_SECONDS = 60
OBSERVER_MAX_TTL_SECONDS = 4 * 3600
OBSERVER_MIN_SPACING_SECONDS = 3.0
OBSERVER_HOT_POOL_MAX_COURSES = 25
OBSERVER_CROWD_FRESH_SECONDS = 35.0
OBSERVER_SLOW_THRESHOLD_SECONDS = 4.0
OBSERVER_BACKOFF_SCHEDULE: tuple[float, ...] = (15.0, 60.0, 240.0)
PUBLIC_SEAT_CACHE_TTL_SECONDS = 600.0
OBSERVER_USER_AGENT = "BKPlan-SeatObserver/1.0 (+read-only)"

ObserverState = Literal["OFF", "ACTIVE", "PAUSED", "BACKOFF"]
ObserverFetchResult = tuple[int, str, str, float] | tuple[int, str, str, float, Sequence[str]]
ObserverFetchFn = Callable[[str, dict[str, str], str], ObserverFetchResult]


class ObserverSessionRevokedError(RuntimeError):
    """Raised when MyBK revokes/redirects/challenges the ephemeral observer session."""


class ObserverTransientError(RuntimeError):
    """Raised on transient 5xx/timeout/network failure triggering exponential backoff."""


class _ObserverAbortedError(RuntimeError):
    """Internal signal when an in-flight poll is superseded by stop/pause/re-injection."""


def _enqueue_discord_webhook(
    url: str,
    payload: dict[str, Any],
    *,
    health_monitor: MybkHealthMonitor | None = None,
) -> bool:
    """Delegate Discord webhook delivery to ``MybkHealthMonitor`` / shared monitor worker."""
    if health_monitor is not None and hasattr(health_monitor, "enqueue_discord_webhook"):
        return bool(health_monitor.enqueue_discord_webhook(url, payload))
    return enqueue_shared_discord_webhook(url, payload)


def _now_vn_iso() -> str:
    return datetime.now(VN_TZ).isoformat(timespec="seconds")


def _section_to_public_seat(
    sec: WorkspaceSection | PublicSectionSeat,
    *,
    dot_id: str,
    term: str,
    source: SeatSource,
    observed_at: str,
) -> PublicSectionSeat:
    if isinstance(sec, PublicSectionSeat):
        return sec.model_copy(
            update={
                "dot_id": sec.dot_id or dot_id,
                "term": sec.term or term,
                "source": source,
                "observed_at": sec.observed_at or observed_at,
            }
        )
    reg = max(0, int(sec.registered)) if sec.registered is not None else 0
    cap = max(0, int(sec.capacity)) if sec.capacity is not None else 0
    clean_slots = tuple(
        WorkspaceSlot(
            day=sl.day,
            start=sl.start,
            end=sl.end,
            room=sl.room,
            campus=sl.campus,
            weeks=tuple(sl.weeks),
            weeks_raw=sl.weeks_raw,
        )
        for sl in sec.slots
    )
    return PublicSectionSeat(
        dot_id=str(dot_id or "").strip(),
        term=str(term or "").strip(),
        course_code=sec.code.strip().upper(),
        group=sec.group.strip(),
        subgroup=sec.subgroup.strip(),
        registered=reg,
        capacity=cap,
        restriction_note=sec.restriction_note[:240],
        slots=clean_slots,
        source=source,
        observed_at=observed_at,
    )


@dataclass
class _CacheEntry:
    event: SeatSnapshotEvent
    stored_mono: float
    remaining_by_group: dict[str, int]
    prev_remaining_by_group: dict[str, int] = field(default_factory=dict)


def _extract_seat_term_key(dot_or_term: str) -> str:
    """Extract canonical term key (e.g. ``HK262``) from ``HK262_D1`` / ``HK262`` / ``20262``, else ``''``."""
    raw = str(dot_or_term or "").strip().upper()
    if not raw:
        return ""
    m = re.search(r"\b(?:HK)?(20\d{2}[123]|\d{2}[123])(?:$|[_-])", raw)
    if not m:
        return ""
    tok = m.group(1)
    if len(tok) == 5 and tok.startswith("20"):
        tok = tok[2:]
    return f"HK{tok}"


_NAMED_DOT_ROUND_RE = re.compile(r"^(?:HK|DT)?(?:\d{4}|\d{2})[123]_[A-Z0-9]+$")


def _dot_scope_matches(sub_dot_id: str, event_dot_id: str, event_term: str) -> bool:
    """Return True iff an event belongs to a subscriber's term/dot scope (never cross-term/cross-round)."""
    sub_raw = str(sub_dot_id or "").strip().upper()
    if not sub_raw:
        return True
    ev_dot = str(event_dot_id or "").strip().upper()
    if ev_dot and sub_raw == ev_dot:
        return True
    sub_term = _extract_seat_term_key(sub_raw)
    ev_term = _extract_seat_term_key(event_term or ev_dot)
    # If both carry explicit named registration rounds (e.g. HK262_D1 vs HK262_D2), require exact match.
    if _NAMED_DOT_ROUND_RE.fullmatch(sub_raw) and _NAMED_DOT_ROUND_RE.fullmatch(ev_dot):
        return sub_raw == ev_dot
    if sub_term and ev_term:
        return sub_term == ev_term
    # Never leak unscoped / unknown-term events into a term-scoped subscriber.
    if sub_term and not ev_term:
        return False
    if ev_dot and not sub_term and not ev_term:
        return sub_raw == ev_dot
    return False


class PublicSeatCache:
    """Thread-safe RAM-only non-PII seat snapshot store with TTL & term/dot-scoped freshness queries."""

    def __init__(
        self,
        *,
        ttl_seconds: float = PUBLIC_SEAT_CACHE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = max(30.0, float(ttl_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], _CacheEntry] = {}
        self._by_term: dict[tuple[str, str], _CacheEntry] = {}
        self._latest_by_course: dict[str, _CacheEntry] = {}
        self._ingest_count = 0
        self._crowd_count = 0
        self._observer_count = 0

    def _lookup_locked(self, code: str, *, dot_id: str = "", term: str = "") -> _CacheEntry | None:
        dot_key = str(dot_id or "").strip().upper()
        term_key = _extract_seat_term_key(term or dot_key)
        if dot_key:
            entry = self._entries.get((dot_key, code))
            if entry is not None:
                return entry
        if term_key:
            return self._by_term.get((term_key, code))
        if dot_key:
            return None
        return self._latest_by_course.get(code)

    def ingest(
        self,
        event: SeatSnapshotEvent,
    ) -> tuple[SeatSnapshotEvent, list[tuple[PublicSectionSeat, int | None, int]]]:
        """Store sanitized event and return per-group transitions ``(seat, prev_rem, new_rem)``."""
        now = self._clock()
        code = event.course_code.upper()
        dot_key = str(event.dot_id or "").strip().upper()
        term_key = _extract_seat_term_key(event.term or dot_key)
        key = (dot_key, code)
        new_rem_map = {s.label: s.remaining for s in event.sections}
        with self._lock:
            prev = self._lookup_locked(code, dot_id=dot_key, term=term_key)
            prev_rem_map = prev.remaining_by_group if prev is not None else {}
            transitions: list[tuple[PublicSectionSeat, int | None, int]] = [
                (sec, prev_rem_map.get(sec.label), sec.remaining) for sec in event.sections
            ]
            entry = _CacheEntry(
                event=event,
                stored_mono=now,
                remaining_by_group=new_rem_map,
                prev_remaining_by_group=dict(prev_rem_map),
            )
            self._entries[key] = entry
            if term_key:
                self._by_term[(term_key, code)] = entry
            self._latest_by_course[code] = entry
            self._ingest_count += 1
            if event.source == "crowd":
                self._crowd_count += 1
            elif event.source == "observer":
                self._observer_count += 1
            self._prune_expired_locked(now)
        return event, transitions

    def _prune_expired_locked(self, now: float) -> None:
        expired_keys = [
            k for k, v in self._entries.items() if (now - v.stored_mono) > self._ttl_seconds
        ]
        for k in expired_keys:
            del self._entries[k]
        expired_terms = [
            k for k, v in self._by_term.items() if (now - v.stored_mono) > self._ttl_seconds
        ]
        for k in expired_terms:
            del self._by_term[k]
        expired_courses = [
            c
            for c, v in self._latest_by_course.items()
            if (now - v.stored_mono) > self._ttl_seconds
        ]
        for c in expired_courses:
            del self._latest_by_course[c]

    def get(
        self, course_code: str, *, dot_id: str = "", term: str = ""
    ) -> SeatSnapshotEvent | None:
        now = self._clock()
        code = course_code.strip().upper()
        with self._lock:
            self._prune_expired_locked(now)
            entry = self._lookup_locked(code, dot_id=dot_id, term=term)
            return entry.event if entry is not None else None

    def get_with_meta(
        self, course_code: str, *, dot_id: str = "", term: str = ""
    ) -> tuple[SeatSnapshotEvent, float, dict[str, int]] | None:
        """Atomically return ``(event, age_seconds, prev_remaining_by_group)`` for live UI display."""
        now = self._clock()
        code = course_code.strip().upper()
        with self._lock:
            self._prune_expired_locked(now)
            entry = self._lookup_locked(code, dot_id=dot_id, term=term)
            if entry is None:
                return None
            return (
                entry.event,
                max(0.0, now - entry.stored_mono),
                dict(entry.prev_remaining_by_group),
            )

    def age_seconds(self, course_code: str, *, dot_id: str = "", term: str = "") -> float | None:
        now = self._clock()
        code = course_code.strip().upper()
        with self._lock:
            self._prune_expired_locked(now)
            entry = self._lookup_locked(code, dot_id=dot_id, term=term)
            if entry is None:
                return None
            return max(0.0, now - entry.stored_mono)

    def is_fresh(
        self,
        course_code: str,
        *,
        dot_id: str = "",
        term: str = "",
        max_age_seconds: float = OBSERVER_CROWD_FRESH_SECONDS,
    ) -> bool:
        age = self.age_seconds(course_code, dot_id=dot_id, term=term)
        return age is not None and age <= max_age_seconds

    def stats(self) -> dict[str, int]:
        now = self._clock()
        with self._lock:
            self._prune_expired_locked(now)
            return {
                "cached_courses": len(self._latest_by_course),
                "total_ingests": self._ingest_count,
                "crowd_ingests": self._crowd_count,
                "observer_ingests": self._observer_count,
            }


@dataclass
class _SessionSubscription:
    session_id: str
    watched_codes: frozenset[str]
    callback: Callable[[SeatSnapshotEvent], Any] | None
    dot_id: str = ""
    updated_mono: float = field(default_factory=time.monotonic)


class SeatFeedHub:
    """Process-wide Non-PII Seat Event Bus, Hot-Pool Coalescer & Anti-Flap Guard."""

    def __init__(
        self,
        *,
        cache: PublicSeatCache | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        self.cache = cache if cache is not None else PublicSeatCache(clock=clock)
        self._lock = threading.Lock()
        self._subscribers: dict[str, _SessionSubscription] = {}
        # Anti-flap memory per (session_id, course_code, group): (last_alert_mono, last_was_open)
        self._alert_gate: dict[tuple[str, str, str], tuple[float, bool]] = {}
        self._session_hourly_alerts: dict[str, deque[float]] = {}
        self._latest_numeric_dot: tuple[str, str] = ("", "")

    def latest_numeric_dot(self) -> tuple[str, str]:
        """Return ``(dot_id, term)`` learned from recent live Crowd/personal scans, if any."""
        with self._lock:
            return self._latest_numeric_dot

    def register_session(
        self,
        session_id: str,
        watched_codes: Iterable[str],
        *,
        callback: Callable[[SeatSnapshotEvent], Any] | None = None,
        dot_id: str = "",
    ) -> None:
        clean_codes = frozenset(
            c.strip().upper() for c in watched_codes if isinstance(c, str) and c.strip()
        )
        with self._lock:
            if not clean_codes and callback is None:
                self._subscribers.pop(session_id, None)
                return
            self._subscribers[session_id] = _SessionSubscription(
                session_id=session_id,
                watched_codes=clean_codes,
                callback=callback,
                dot_id=str(dot_id or "").strip(),
                updated_mono=self._clock(),
            )

    def unregister_session(self, session_id: str) -> None:
        with self._lock:
            self._subscribers.pop(session_id, None)
            self._session_hourly_alerts.pop(session_id, None)
            stale_keys = [k for k in self._alert_gate if k[0] == session_id]
            for k in stale_keys:
                del self._alert_gate[k]

    def should_emit_alert(
        self,
        session_id: str,
        course_code: str,
        group: str,
        *,
        cooldown_seconds: float = 180.0,
        max_alerts_per_hour: int = 12,
    ) -> bool:
        """Apply per-(session, course, group) cooldown, anti-flap hysteresis, and hourly cap."""
        now = self._clock()
        key = (session_id, course_code.strip().upper(), group.strip())
        with self._lock:
            hourly = self._session_hourly_alerts.setdefault(session_id, deque())
            while hourly and (now - hourly[0]) >= 3600.0:
                hourly.popleft()
            if len(hourly) >= max(1, int(max_alerts_per_hour)):
                return False
            prev = self._alert_gate.get(key)
            if prev is not None:
                last_mono, last_open = prev
                if last_open or (now - last_mono) < max(5.0, float(cooldown_seconds)):
                    return False
            self._alert_gate[key] = (now, True)
            hourly.append(now)
            return True

    def record_group_closed(self, session_id: str, course_code: str, group: str) -> None:
        """Record that a group went back to full (0 seats) while keeping cooldown timer intact."""
        key = (session_id, course_code.strip().upper(), group.strip())
        with self._lock:
            prev = self._alert_gate.get(key)
            if prev is not None:
                self._alert_gate[key] = (prev[0], False)

    def get_hot_pool(
        self,
        *,
        max_courses: int = OBSERVER_HOT_POOL_MAX_COURSES,
        crowd_fresh_seconds: float = OBSERVER_CROWD_FRESH_SECONDS,
        dot_id: str = "",
        term: str = "",
    ) -> list[tuple[str, int, float]]:
        """Return coalesced stale courses ranked by ``(-subscriber_count, -staleness)``.

        Courses freshly updated by Crowd/personal scans within ``crowd_fresh_seconds`` for the
        active dot/term scope are skipped completely so Observer never wastes requests on
        already-fresh data, while NEVER letting an old-term cache entry hide a new-term watcher.
        """
        counts: dict[str, int] = {}
        scopes_by_code: dict[str, set[str]] = {}
        has_caller_scope = bool(str(dot_id or "").strip() or str(term or "").strip())
        with self._lock:
            for sub in self._subscribers.values():
                if has_caller_scope and not _dot_scope_matches(sub.dot_id, dot_id, term):
                    continue
                for code in sub.watched_codes:
                    counts[code] = counts.get(code, 0) + 1
                    scopes_by_code.setdefault(code, set()).add(str(sub.dot_id or "").strip())
        candidates: list[tuple[str, int, float]] = []
        for code, sub_cnt in counts.items():
            if has_caller_scope:
                age = self.cache.age_seconds(code, dot_id=dot_id, term=term)
            else:
                sub_scopes = scopes_by_code.get(code) or {""}
                # Check each subscriber scope explicitly so a stale HK262_D1 watcher is never
                # masked by an unrelated fresh HK252 entry in _latest_by_course.
                worst_age: float | None = None
                has_missing = False
                for sc in sub_scopes:
                    sc_age = self.cache.age_seconds(
                        code, dot_id=sc, term=_extract_seat_term_key(sc)
                    )
                    if sc_age is None:
                        has_missing = True
                        break
                    if worst_age is None or sc_age > worst_age:
                        worst_age = sc_age
                age = None if has_missing else worst_age
            if age is not None and age <= crowd_fresh_seconds:
                continue
            staleness = age if age is not None else 1_000_000.0
            candidates.append((code, sub_cnt, staleness))
        candidates.sort(key=lambda item: (-item[1], -item[2], item[0]))
        return candidates[: max(1, int(max_courses))]

    def subscriber_stats(self) -> dict[str, int]:
        with self._lock:
            unique_codes = {c for s in self._subscribers.values() for c in s.watched_codes}
            return {
                "active_sessions": len(self._subscribers),
                "unique_watched_courses": len(unique_codes),
            }

    def publish_public_sections(
        self,
        dot_id: str,
        term: str,
        course_code: str,
        sections: Sequence[WorkspaceSection | PublicSectionSeat],
        *,
        source: SeatSource = "crowd",
        observed_at: str = "",
    ) -> SeatSnapshotEvent:
        """Ingest strictly public, zero-PII sections and notify matching subscribers."""
        code_up = course_code.strip().upper()
        ts = observed_at or _now_vn_iso()
        public_secs = tuple(
            _section_to_public_seat(s, dot_id=dot_id, term=term, source=source, observed_at=ts)
            for s in sections
        )
        event = SeatSnapshotEvent(
            dot_id=str(dot_id or "").strip(),
            term=str(term or "").strip(),
            course_code=code_up,
            sections=public_secs,
            source=source,
            observed_at=ts,
        )
        self.cache.ingest(event)

        callbacks: list[Callable[[SeatSnapshotEvent], Any]] = []
        with self._lock:
            if event.dot_id.isdigit():
                prev_dot, prev_term = self._latest_numeric_dot
                prev_key = (
                    parse_dot_dk_key(prev_term)[:2],
                    int(prev_dot) if prev_dot.isdigit() else -1,
                )
                new_key = (parse_dot_dk_key(event.term)[:2], int(event.dot_id))
                if not prev_dot or new_key >= prev_key:
                    self._latest_numeric_dot = (event.dot_id, event.term)
            for sub in self._subscribers.values():
                if (
                    sub.callback is not None
                    and code_up in sub.watched_codes
                    and _dot_scope_matches(sub.dot_id, event.dot_id, event.term)
                ):
                    callbacks.append(sub.callback)
        for cb in callbacks:
            try:
                cb(event)
            except Exception:
                logger.debug("SeatFeedHub subscriber callback error for %s", code_up, exc_info=True)
        return event


class _ObserverNoRedirectHandler(HTTPRedirectHandler):
    """Stop urllib from following 3xx redirects so SSO session kicks are caught immediately."""

    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        return None


def _is_safe_header_token(text: str, *, forbid_semicolon: bool = True) -> bool:
    """Reject ASCII control characters (incl. CR/LF) and optional semicolons for HTTP Cookie safety."""
    if not text:
        return False
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code == 0x7F:
            return False
        if forbid_semicolon and ch == ";":
            return False
    return True


def _build_cookie_header_with_specs(
    cookies: Sequence[dict[str, Any]],
    *,
    request_host: str = MYBK_HOST,
    request_path: str = "/dkmh/",
) -> tuple[str, dict[str, int]]:
    """Build a deduplicated ``Cookie`` header and per-cookie path-specificity map for ``/dkmh/``."""
    chosen: dict[str, tuple[str, int]] = {}
    for c in cookies:
        name = str(c.get("name") or "").strip()
        val = str(c.get("value") or "").strip()
        if (
            not _is_safe_header_token(name, forbid_semicolon=True)
            or "=" in name
            or any(ch.isspace() for ch in name)
            or not _is_safe_header_token(val, forbid_semicolon=True)
        ):
            continue
        if not _is_observer_cookie_domain_allowed(
            str(c.get("domain") or ""), request_host=request_host
        ):
            continue
        raw_path = str(c.get("path") or "").strip() or "/"
        spec = _cookie_path_specificity(raw_path, request_path=request_path)
        if spec is None:
            continue
        prev = chosen.get(name)
        if prev is None or spec >= prev[1]:
            chosen[name] = (val, spec)
    header = "; ".join(f"{k}={v}" for k, (v, _sp) in chosen.items())
    specs = {k: sp for k, (_v, sp) in chosen.items()}
    return header, specs


def _build_cookie_header(cookies: Sequence[dict[str, Any]]) -> str:
    header, _specs = _build_cookie_header_with_specs(cookies)
    return header


def _parse_raw_cookie_input(raw_cookies: Any) -> list[dict[str, Any]]:
    """Normalize either a list of cookie dicts or a raw HTTP Cookie header string (rejecting CR/LF)."""
    if isinstance(raw_cookies, str):
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_cookies):
            return []
        out: list[dict[str, Any]] = []
        for part in raw_cookies.split(";"):
            if "=" not in part:
                continue
            name, val = part.split("=", 1)
            name = name.strip()
            val = val.strip()
            if (
                _is_safe_header_token(name, forbid_semicolon=True)
                and "=" not in name
                and not any(ch.isspace() for ch in name)
                and _is_safe_header_token(val, forbid_semicolon=True)
            ):
                out.append({"name": name, "value": val, "domain": MYBK_HOST, "path": "/"})
        return out
    if isinstance(raw_cookies, dict) and isinstance(raw_cookies.get("cookies"), list):
        raw_cookies = raw_cookies["cookies"]
    if not isinstance(raw_cookies, list):
        return []
    sanitized = sanitize_playwright_storage_state({"cookies": raw_cookies, "origins": []})
    filtered: list[dict[str, Any]] = []
    for c in sanitized.get("cookies") or []:
        name = str(c.get("name") or "").strip()
        val = str(c.get("value") or "").strip()
        if (
            not _is_safe_header_token(name, forbid_semicolon=True)
            or "=" in name
            or any(ch.isspace() for ch in name)
            or not _is_safe_header_token(val, forbid_semicolon=True)
        ):
            continue
        if not _is_observer_cookie_domain_allowed(
            str(c.get("domain") or ""), request_host=MYBK_HOST
        ):
            continue
        if _cookie_path_specificity(str(c.get("path") or "/"), request_path="/dkmh/") is None:
            continue
        filtered.append(c)
    return filtered


def _is_observer_cookie_domain_allowed(raw_domain: str, *, request_host: str = MYBK_HOST) -> bool:
    """Accept only host-only, exact ``mybk.hcmut.edu.vn``, or ``.hcmut.edu.vn`` cookies."""
    cleaned = str(raw_domain or "").strip().lower()
    if not cleaned:
        return True
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return False
    dom = cleaned.lstrip(".")
    host = request_host.strip().lower()
    if not dom or not host:
        return False
    if dom == host:
        return True
    return dom == "hcmut.edu.vn" and host.endswith(".hcmut.edu.vn")


def _cookie_path_specificity(raw_path: str, *, request_path: str = "/dkmh/") -> int | None:
    """Return path specificity length if ``raw_path`` matches ``request_path``, else ``None``."""
    cleaned = str(raw_path or "").strip()
    if not cleaned:
        # RFC 6265 default-path for /dkmh/* requests is /dkmh
        cleaned = "/dkmh"
    if not cleaned.startswith("/") or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        return None
    req_p = request_path if request_path.startswith("/") else f"/{request_path}"
    norm = cleaned.rstrip("/")
    if not norm:
        return 0
    if req_p == norm or req_p.startswith(f"{norm}/"):
        return len(norm)
    return None


def _parse_set_cookie_header(raw_header: str) -> tuple[str, str, dict[str, str]] | None:
    """Parse one RFC 6265 ``Set-Cookie`` header strictly without stdlib ``SimpleCookie`` quirks.

    Avoids ``SimpleCookie`` pitfalls where modern RFC 6265 extension attributes (``Partitioned``,
    ``Priority=High``, etc.) either drop the cookie or get parsed as extra fake cookies.
    """
    if not isinstance(raw_header, str) or not raw_header.strip():
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_header):
        return None
    segments = raw_header.split(";")
    first = segments[0]
    if "=" not in first:
        return None
    raw_name, raw_val = first.split("=", 1)
    clean_name = raw_name.strip()
    clean_val = raw_val.strip()
    if len(clean_val) >= 2 and clean_val[0] == '"' and clean_val[-1] == '"':
        clean_val = clean_val[1:-1]
    if (
        not _is_safe_header_token(clean_name, forbid_semicolon=True)
        or "=" in clean_name
        or any(ch.isspace() for ch in clean_name)
    ):
        return None
    if clean_val and not _is_safe_header_token(clean_val, forbid_semicolon=True):
        return None

    attrs: dict[str, str] = {}
    for seg in segments[1:]:
        part = seg.strip()
        if not part:
            continue
        if "=" in part:
            ak, av = part.split("=", 1)
            ak_low = ak.strip().lower()
            if ak_low:
                attrs[ak_low] = av.strip()
        else:
            attrs[part.lower()] = ""
    return clean_name, clean_val, attrs


def _is_cookie_attrs_expired(attrs: dict[str, str], *, now_ts: float) -> bool:
    """Evaluate RFC 6265 expiry with ``Max-Age`` taking precedence over ``Expires``."""
    raw_max_age = attrs.get("max-age", "").strip()
    if raw_max_age and re.fullmatch(r"-?\d+", raw_max_age):
        return int(raw_max_age) <= 0
    raw_expires = attrs.get("expires", "").strip()
    if raw_expires:
        with suppress(TypeError, ValueError, OverflowError):
            exp_dt = parsedate_to_datetime(raw_expires)
            if exp_dt is not None:
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=UTC)
                if exp_dt.timestamp() <= now_ts:
                    return True
    return False


def _merge_observer_set_cookies(
    current_cookie_header: str,
    set_cookie_headers: Sequence[str],
    *,
    cookie_specs: dict[str, int] | None = None,
    request_host: str = MYBK_HOST,
    request_path: str = "/dkmh/",
    now_ts: float | None = None,
) -> str:
    """Safely merge MyBK ``Set-Cookie`` headers into the observer ``Cookie`` header.

    - Parses each header per RFC 6265 (safe with ``Partitioned``, ``Priority=High``, etc.).
    - Rejects CR/LF / control chars and cookies for domains outside ``mybk.hcmut.edu.vn`` /
      ``.hcmut.edu.vn``.
    - Ignores cookies whose ``Path`` does not match ``request_path``.
    - Honors RFC 6265 ``Max-Age`` precedence over ``Expires`` and removes expired/empty cookies.
    - Gives more specific paths (e.g. ``Path=/dkmh``) precedence over broader paths (``Path=/``)
      both within the same response and across sequential responses when ``cookie_specs`` is given.
    """
    if not set_cookie_headers:
        return current_cookie_header

    eff_now = time.time() if now_ts is None else float(now_ts)
    current_pairs: dict[str, str] = {}
    for part in str(current_cookie_header or "").split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        v = v.strip()
        if (
            _is_safe_header_token(k, forbid_semicolon=True)
            and "=" not in k
            and not any(ch.isspace() for ch in k)
            and _is_safe_header_token(v, forbid_semicolon=True)
        ):
            current_pairs[k] = v

    # Track best update per cookie name across this batch: name -> (specificity, is_delete, value)
    updates: dict[str, tuple[int, bool, str]] = {}
    for raw_header in set_cookie_headers:
        parsed = _parse_set_cookie_header(raw_header)
        if parsed is None:
            continue
        clean_name, clean_val, attrs = parsed
        if not _is_observer_cookie_domain_allowed(
            attrs.get("domain", ""), request_host=request_host
        ):
            continue
        spec = _cookie_path_specificity(attrs.get("path", ""), request_path=request_path)
        if spec is None:
            continue
        is_delete = _is_cookie_attrs_expired(attrs, now_ts=eff_now) or not clean_val
        prev = updates.get(clean_name)
        if prev is None or spec >= prev[0]:
            updates[clean_name] = (spec, is_delete, clean_val)

    for name, (spec, is_delete, val) in updates.items():
        if cookie_specs is not None and name in current_pairs and spec < cookie_specs.get(name, 0):
            # Never allow a broader Path=/ cookie in a later response to overwrite or delete
            # an active more-specific Path=/dkmh cookie.
            continue
        if is_delete:
            current_pairs.pop(name, None)
            if cookie_specs is not None:
                cookie_specs.pop(name, None)
        else:
            current_pairs[name] = val
            if cookie_specs is not None:
                cookie_specs[name] = spec

    return "; ".join(f"{k}={v}" for k, v in current_pairs.items())


def _extract_set_cookie_headers(headers: Any) -> tuple[str, ...]:
    if headers is None:
        return ()
    get_all = getattr(headers, "get_all", None)
    if callable(get_all):
        raw_vals = get_all("Set-Cookie") or []
        if isinstance(raw_vals, list):
            return tuple(str(h) for h in raw_vals if h)
    single = headers.get("Set-Cookie") if hasattr(headers, "get") else None
    return (str(single),) if single else ()


def _unpack_observer_fetch_result(
    res: ObserverFetchResult,
) -> tuple[int, str, str, float, tuple[str, ...]]:
    if len(res) == 5:
        status, loc, body, elapsed, raw_sc = res
        return int(status), str(loc), str(body), float(elapsed), tuple(str(x) for x in raw_sc if x)
    status, loc, body, elapsed = res
    return int(status), str(loc), str(body), float(elapsed), ()


class _ObserverHttpClient:
    """Strictly allowlisted non-PII HTTP client for the Ephemeral Observer (home GET + 3 POSTs)."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        opener_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._timeout = max(2.0, float(timeout_seconds))
        self._opener_factory = opener_factory

    def _build_opener(self) -> Any:
        if self._opener_factory is not None:
            return self._opener_factory()
        return build_opener(
            _ObserverNoRedirectHandler(),
            HTTPSHandler(context=ssl.create_default_context()),
        )

    @staticmethod
    def _decode_body(raw: bytes, headers: Any) -> str:
        ce = str(headers.get("Content-Encoding", "") if headers is not None else "")
        return _decompress_http_body(raw, ce).decode("utf-8", errors="replace")

    def get_dkmh(
        self,
        url: str,
        cookie_header: str,
    ) -> tuple[int, str, str, float, tuple[str, ...]]:
        """Execute a strictly allowlisted GET to MyBK DKMH (``/dkmh/home.action`` only).

        Raises ``PermissionError`` before any socket activity if ``url`` is outside
        ``OBSERVER_ALLOWED_DKMH_GET``.
        """
        if not is_allowed_observer_request("GET", url):
            safe_p = _sanitize_path_for_log(url)
            raise PermissionError(
                f"Observer blocked non-allowlisted request: GET {safe_p} "
                "(only /dkmh/home.action priming GET is allowed)"
            )
        if not _is_safe_header_token(cookie_header, forbid_semicolon=False):
            raise ValueError("Invalid observer Cookie header.")
        req = Request(
            url,
            method="GET",
            headers={
                "Cookie": cookie_header,
                "User-Agent": OBSERVER_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Encoding": "gzip, deflate",
                "Cache-Control": "no-cache",
            },
        )
        opener = self._build_opener()
        started = time.perf_counter()
        try:
            with opener.open(req, timeout=self._timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                location = str(resp.headers.get("Location", "") or "") if resp.headers else ""
                raw_bytes = resp.read(512_000)
                body = self._decode_body(raw_bytes, resp.headers)
                set_cookies = _extract_set_cookie_headers(resp.headers)
                elapsed = max(0.001, time.perf_counter() - started)
                return status, location, body, elapsed, set_cookies
        except HTTPError as exc:
            status = int(exc.code)
            location = str(exc.headers.get("Location", "") or "") if exc.headers else ""
            set_cookies = _extract_set_cookie_headers(exc.headers)
            body = ""
            with suppress(OSError, http.client.HTTPException):
                body = self._decode_body(exc.read(65_536), exc.headers)
            with suppress(OSError):
                exc.close()
            elapsed = max(0.001, time.perf_counter() - started)
            return status, location, body, elapsed, set_cookies
        except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            raise ObserverTransientError(f"Observer network error ({type(exc).__name__})") from exc

    def post_dkmh(
        self,
        url: str,
        form_data: dict[str, str],
        cookie_header: str,
    ) -> tuple[int, str, str, float, tuple[str, ...]]:
        """Execute a strictly allowlisted POST to MyBK DKMH.

        Raises ``PermissionError`` before any socket activity if ``url`` is outside
        ``OBSERVER_ALLOWED_DKMH_POST``.
        """
        if not is_allowed_observer_request("POST", url):
            safe_p = _sanitize_path_for_log(url)
            raise PermissionError(
                f"Observer blocked non-allowlisted request: POST {safe_p} "
                "(only 3 non-PII public DKMH actions allowed)"
            )
        if not _is_safe_header_token(cookie_header, forbid_semicolon=False):
            raise ValueError("Invalid observer Cookie header.")
        encoded = urlencode(form_data).encode("utf-8")
        req = Request(
            url,
            data=encoded,
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Cookie": cookie_header,
                "User-Agent": OBSERVER_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Encoding": "gzip, deflate",
                "Origin": f"https://{MYBK_HOST}",
                "Referer": URL_DKMH_HOME,
                "X-Requested-With": "XMLHttpRequest",
                "Cache-Control": "no-cache",
            },
        )
        opener = self._build_opener()
        started = time.perf_counter()
        try:
            with opener.open(req, timeout=self._timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                location = str(resp.headers.get("Location", "") or "") if resp.headers else ""
                raw_bytes = resp.read(512_000)
                body = self._decode_body(raw_bytes, resp.headers)
                set_cookies = _extract_set_cookie_headers(resp.headers)
                elapsed = max(0.001, time.perf_counter() - started)
                return status, location, body, elapsed, set_cookies
        except HTTPError as exc:
            status = int(exc.code)
            location = str(exc.headers.get("Location", "") or "") if exc.headers else ""
            set_cookies = _extract_set_cookie_headers(exc.headers)
            body = ""
            with suppress(OSError, http.client.HTTPException):
                body = self._decode_body(exc.read(65_536), exc.headers)
            with suppress(OSError):
                exc.close()
            elapsed = max(0.001, time.perf_counter() - started)
            return status, location, body, elapsed, set_cookies
        except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            raise ObserverTransientError(f"Observer network error ({type(exc).__name__})") from exc


def _response_indicates_session_kick(status: int, location: str, body: str) -> str | None:
    """Return sanitized revocation reason if MyBK kicked/challenged/overloaded the observer."""
    if status in {401, 403, 429}:
        return f"HTTP {status} from MyBK"
    if status in {301, 302, 303, 307, 308}:
        low_loc = location.lower()
        if SSO_HOST in low_loc or "login" in low_loc or "cas" in low_loc:
            return "Redirected to SSO login (session expired or operator logged in)"
        return f"Unexpected HTTP {status} redirect"
    body_cls = classify_body(body[:16_384])
    if body_cls in {"CHALLENGE", "OVERLOAD"}:
        return f"MyBK {body_cls} detected"
    low_head = body[:4096].lower()
    if "sso.hcmut.edu.vn/cas/login" in low_head or 'name="execution"' in low_head:
        return "SSO login HTML returned (session expired)"
    return None


class EphemeralObserverPoller:
    """Optional RAM-only Ephemeral Observer polling the Global Coalesced Hot Pool.

    - Zero passwords stored anywhere; cookies live only in RAM with hard TTL (default 2h, max 4h).
    - Single daemon thread, >= 3.0s spacing, exponential backoff on slow/5xx, synced with
      `MybkHealthMonitor`.
    - Instant cookie wipe + `PAUSED` circuit breaker on 401/403/429/SSO-kick/CHALLENGE/OVERLOAD/TTL.
    """

    def __init__(
        self,
        hub: SeatFeedHub,
        *,
        health_monitor: MybkHealthMonitor | None = None,
        operator_webhook_url: str = "",
        min_spacing_seconds: float = OBSERVER_MIN_SPACING_SECONDS,
        crowd_fresh_seconds: float = OBSERVER_CROWD_FRESH_SECONDS,
        max_hot_courses: int = OBSERVER_HOT_POOL_MAX_COURSES,
        fetch_fn: ObserverFetchFn | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._hub = hub
        self._health_monitor = health_monitor
        parsed_wh = parse_discord_webhook(operator_webhook_url) if operator_webhook_url else None
        self._operator_webhook = parsed_wh[0] if parsed_wh is not None else ""
        self._min_spacing = max(0.05, float(min_spacing_seconds))
        self._crowd_fresh_seconds = max(1.0, float(crowd_fresh_seconds))
        self._max_hot_courses = max(1, min(50, int(max_hot_courses)))
        self._clock = clock
        self._sleep_fn = sleep_fn
        self._http = _ObserverHttpClient()
        self._custom_fetch = fetch_fn

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread_stop = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._session_gen: int = 0

        self._state: ObserverState = "OFF"
        self._cookies: list[dict[str, Any]] = []
        self._cookie_header: str = ""
        self._cookie_specs: dict[str, int] = {}
        self._expires_mono: float = 0.0
        self._expires_at_iso: str = ""
        self._dot_id: str = ""
        self._dot_code: str = ""
        self._term: str = ""
        self._hoc_ky_id: str = ""
        self._struts_primed: bool = False
        self._discovered_hk_ids: list[str] = []
        self._discovered_semester_map: dict[str, str] = {}
        self._monhoc_ids: dict[str, str] = {}
        self._pause_reason: str = ""
        self._last_request_mono: float = -1e9
        self._backoff_step: int = 0
        self._backoff_until_mono: float = 0.0
        self._requests_sent: int = 0
        self._crowd_skips: int = 0
        self._updates_published: int = 0

    def _read_cookie_header_for_request(
        self,
        cookie_header: str | None,
        *,
        expected_gen: int | None,
        thread_stop: threading.Event | None,
    ) -> str:
        if expected_gen is not None:
            with self._lock:
                if not self._is_gen_active_locked(expected_gen, thread_stop):
                    raise _ObserverAbortedError
                if self._clock() >= self._expires_mono:
                    raise ObserverSessionRevokedError("Session cookie TTL expired")
                return self._cookie_header
        if cookie_header is not None:
            return cookie_header
        with self._lock:
            return self._cookie_header

    def _apply_response_set_cookies(
        self,
        set_cookies: tuple[str, ...],
        *,
        status: int,
        location: str,
        body: str,
        expected_gen: int | None,
        thread_stop: threading.Event | None,
    ) -> None:
        if not set_cookies or expected_gen is None:
            return
        if _response_indicates_session_kick(status, location, body) is not None:
            return
        with self._lock:
            if not self._is_gen_active_locked(expected_gen, thread_stop):
                return
            merged = _merge_observer_set_cookies(
                self._cookie_header,
                set_cookies,
                cookie_specs=self._cookie_specs,
            )
            self._cookie_header = merged
            cleared = not bool(merged)
        if cleared:
            raise ObserverSessionRevokedError("Observer session cookies cleared by server")

    def _do_get(
        self,
        url: str,
        cookie_header: str | None = None,
        *,
        expected_gen: int | None = None,
        thread_stop: threading.Event | None = None,
    ) -> tuple[int, str, str, float]:
        # ALWAYS enforce strict non-PII GET allowlist even when a mock fetch_fn is injected!
        if not is_allowed_observer_request("GET", url):
            safe_p = _sanitize_path_for_log(url)
            raise PermissionError(
                f"Observer blocked non-allowlisted request: GET {safe_p} "
                "(only /dkmh/home.action priming GET is allowed)"
            )
        eff_cookie = self._read_cookie_header_for_request(
            cookie_header, expected_gen=expected_gen, thread_stop=thread_stop
        )
        if self._custom_fetch is not None:
            try:
                raw_res = self._custom_fetch(url, {}, eff_cookie)
            except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
                raise ObserverTransientError(
                    f"Observer network error ({type(exc).__name__})"
                ) from exc
        else:
            raw_res = self._http.get_dkmh(url, eff_cookie)
        status, loc, body, elapsed, set_cookies = _unpack_observer_fetch_result(raw_res)
        self._apply_response_set_cookies(
            set_cookies,
            status=status,
            location=loc,
            body=body,
            expected_gen=expected_gen,
            thread_stop=thread_stop,
        )
        return status, loc, body, elapsed

    def _do_post(
        self,
        url: str,
        form_data: dict[str, str],
        cookie_header: str | None = None,
        *,
        expected_gen: int | None = None,
        thread_stop: threading.Event | None = None,
    ) -> tuple[int, str, str, float]:
        # ALWAYS enforce strict 3-endpoint positive allowlist even when a mock fetch_fn is injected!
        if not is_allowed_observer_request("POST", url):
            safe_p = _sanitize_path_for_log(url)
            raise PermissionError(
                f"Observer blocked non-allowlisted request: POST {safe_p} "
                "(only 3 non-PII public DKMH actions allowed)"
            )
        action = url.rsplit("/", 1)[-1]
        with _dkmh_attempt(action) as public:
            # Recheck the generation and cookie TTL after waiting for admission.
            eff_cookie = self._read_cookie_header_for_request(
                cookie_header, expected_gen=expected_gen, thread_stop=thread_stop
            )
            if self._custom_fetch is not None:
                try:
                    raw_res = self._custom_fetch(url, form_data, eff_cookie)
                except (URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
                    raise ObserverTransientError(
                        f"Observer network error ({type(exc).__name__})"
                    ) from exc
            else:
                raw_res = self._http.post_dkmh(url, form_data, eff_cookie)
            status, loc, body, elapsed, set_cookies = _unpack_observer_fetch_result(raw_res)
            if public:
                _observe_dkmh_attempt(action, status, loc, body)
        self._apply_response_set_cookies(
            set_cookies,
            status=status,
            location=loc,
            body=body,
            expected_gen=expected_gen,
            thread_stop=thread_stop,
        )
        return status, loc, body, elapsed

    def _wipe_cookies_locked(self) -> None:
        self._cookies.clear()
        self._cookie_header = ""
        self._cookie_specs.clear()
        self._expires_mono = 0.0
        self._expires_at_iso = ""
        self._struts_primed = False
        self._discovered_hk_ids.clear()
        self._discovered_semester_map.clear()
        self._monhoc_ids.clear()

    def _notify_operator_paused(self, reason: str) -> None:
        if not self._operator_webhook:
            return
        payload = {
            "username": "BK Plan · Seat Observer",
            "embeds": [
                {
                    "title": "⏸️ Ephemeral Seat Observer đã tạm dừng & xóa cookie RAM",
                    "description": f"Lý do: {reason}\nToàn bộ cookie trong RAM đã được xóa sạch (0 tự đăng nhập lại).",
                    "color": 15844367,
                    "timestamp": _now_vn_iso(),
                }
            ],
        }
        _enqueue_discord_webhook(
            self._operator_webhook,
            payload,
            health_monitor=self._health_monitor,
        )

    def inject_session(
        self,
        raw_cookies: Any,
        *,
        ttl_seconds: int = OBSERVER_DEFAULT_TTL_SECONDS,
        dot_id: str = "",
        hoc_ky_id: str = "",
        term: str = "",
        start_thread: bool = True,
    ) -> dict[str, Any]:
        """Inject RAM-only observer cookies with bounded TTL (60s..4h). Never touches disk."""
        clean_cookies = _parse_raw_cookie_input(raw_cookies)
        cookie_header, cookie_specs = _build_cookie_header_with_specs(clean_cookies)
        if not cookie_header or not has_valid_mybk_cookies({"cookies": clean_cookies}):
            raise ValueError("Cookie phiên MyBK không hợp lệ hoặc đã hết hạn.")
        clamped_ttl = max(OBSERVER_MIN_TTL_SECONDS, min(OBSERVER_MAX_TTL_SECONDS, int(ttl_seconds)))
        now = self._clock()
        exp_dt = datetime.now(VN_TZ) + timedelta(seconds=clamped_ttl)
        with self._lock:
            self._session_gen += 1
            self._cookies = clean_cookies
            self._cookie_header = cookie_header
            self._cookie_specs = cookie_specs
            self._expires_mono = now + clamped_ttl
            self._expires_at_iso = exp_dt.isoformat(timespec="seconds")
            self._dot_id = str(dot_id or "").strip()
            self._hoc_ky_id = str(hoc_ky_id or "").strip()
            self._term = str(term or "").strip()
            self._struts_primed = False
            self._discovered_hk_ids.clear()
            self._discovered_semester_map.clear()
            self._monhoc_ids.clear()
            self._pause_reason = ""
            self._backoff_step = 0
            self._backoff_until_mono = 0.0
            self._state = "ACTIVE"
            self._stop_event.clear()
            self._wake_event.set()
            if start_thread and (self._thread is None or not self._thread.is_alive()):
                thread_stop = threading.Event()
                self._thread_stop = thread_stop
                self._thread = threading.Thread(
                    target=self._run_loop,
                    args=(thread_stop,),
                    name="bkplan-seat-observer",
                    daemon=True,
                )
                self._thread.start()
        return self.status_snapshot()

    def pause_and_wipe(
        self,
        reason: str,
        *,
        notify_operator: bool = True,
        expected_gen: int | None = None,
    ) -> None:
        """Circuit breaker: immediately wipe RAM cookies and pause observer."""
        with self._lock:
            if expected_gen is not None and self._session_gen != expected_gen:
                return
            self._session_gen += 1
            had_cookies = bool(self._cookies or self._cookie_header)
            self._wipe_cookies_locked()
            self._state = "PAUSED"
            self._pause_reason = reason
            self._backoff_step = 0
            self._backoff_until_mono = 0.0
        if notify_operator and had_cookies:
            self._notify_operator_paused(reason)

    def stop(self) -> None:
        """Stop background thread and wipe RAM cookies immediately."""
        with self._lock:
            self._session_gen += 1
            self._stop_event.set()
            self._thread_stop.set()
            self._wake_event.set()
            self._wipe_cookies_locked()
            self._state = "OFF"
            self._pause_reason = "Stopped by operator"
            th = self._thread
            self._thread = None
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)

    def has_active_cookies(self) -> bool:
        now = self._clock()
        with self._lock:
            return bool(self._cookie_header) and now < self._expires_mono

    def _is_health_monitor_blocking(self) -> bool:
        if self._health_monitor is None:
            return False
        try:
            snap = self._health_monitor.get_snapshot()
            return str(snap.get("status") or "") in {"DOWN", "CHALLENGE"}
        except (RuntimeError, ValueError, TypeError, AttributeError, KeyError):
            return False

    def _is_gen_active_locked(self, expected_gen: int, thread_stop: threading.Event | None) -> bool:
        if self._session_gen != expected_gen:
            return False
        if self._stop_event.is_set() or (thread_stop is not None and thread_stop.is_set()):
            return False
        return self._state in {"ACTIVE", "BACKOFF"} and bool(self._cookie_header)

    def _enforce_spacing(
        self, expected_gen: int, thread_stop: threading.Event | None = None
    ) -> bool:
        now = self._clock()
        with self._lock:
            if not self._is_gen_active_locked(expected_gen, thread_stop):
                return False
            wait = self._min_spacing - (now - self._last_request_mono)
        if wait > 0:
            if self._sleep_fn is not None:
                self._sleep_fn(wait)
            else:
                (thread_stop or self._stop_event).wait(wait)
        with self._lock:
            return self._is_gen_active_locked(expected_gen, thread_stop)

    def _ensure_dot_id(
        self,
        expected_gen: int,
        thread_stop: threading.Event | None = None,
    ) -> tuple[str, str]:
        with self._lock:
            if not self._is_gen_active_locked(expected_gen, thread_stop):
                raise _ObserverAbortedError
            explicit_hk = self._hoc_ky_id or os.environ.get("HCMUT_OBSERVER_HOCKY_ID", "").strip()
            term_hint = self._term.strip().upper()
            already_primed = self._struts_primed
            dynamic_hk_ids = list(self._discovered_hk_ids)
            semester_map = dict(self._discovered_semester_map)

        if not already_primed:
            if not self._enforce_spacing(expected_gen, thread_stop):
                raise _ObserverAbortedError
            st_h, loc_h, body_h, el_h = self._do_get(
                URL_DKMH_HOME,
                expected_gen=expected_gen,
                thread_stop=thread_stop,
            )
            with self._lock:
                self._last_request_mono = self._clock()
                self._requests_sent += 1
                if not self._is_gen_active_locked(expected_gen, thread_stop):
                    raise _ObserverAbortedError
            kick_h = _response_indicates_session_kick(st_h, loc_h, body_h)
            if kick_h is not None:
                raise ObserverSessionRevokedError(kick_h)
            if st_h != 200 or el_h > OBSERVER_SLOW_THRESHOLD_SECONDS:
                raise ObserverTransientError(
                    f"Unexpected/slow DKMH home prime (HTTP {st_h}, {el_h:.1f}s)"
                )
            dynamic_hk_ids = _extract_real_hocky_ids(body_h)
            semester_map = parse_dkmh_semester_map(body_h)
            with self._lock:
                if not self._is_gen_active_locked(expected_gen, thread_stop):
                    raise _ObserverAbortedError
                self._struts_primed = True
                self._discovered_hk_ids = list(dynamic_hk_ids)
                self._discovered_semester_map = dict(semester_map)

        with self._lock:
            if not self._is_gen_active_locked(expected_gen, thread_stop):
                raise _ObserverAbortedError
            if self._dot_id:
                return self._dot_id, self._term
            crowd_dot, crowd_term = self._hub.latest_numeric_dot()
            if crowd_dot:
                self._dot_id = crowd_dot
                if crowd_term and re.fullmatch(r"HK\d{3}", crowd_term.strip().upper()):
                    self._term = crowd_term.strip().upper()
                return self._dot_id, self._term

        hk_to_term = {hk_id: term for term, hk_id in semester_map.items()}
        hk_candidates = order_hocky_ids_for_probe(
            [*(semester_map.get(term_hint, ""),), explicit_hk, *dynamic_hk_ids],
            semester_map,
            explicit_dot_hint=term_hint,
            term_hint=term_hint,
            preferred_hk_id=explicit_hk,
        )
        if not hk_candidates:
            logger.warning(
                "Observer DKMH home returned no numeric hocKyId; falling back to default hocKyId=710."
            )
            hk_candidates = ["710"]

        url = f"https://{MYBK_HOST}/dkmh/getDanhSachDotDK.action"
        all_dots: list[dict[str, Any]] = []
        for hk_id in hk_candidates[:4]:
            if not self._enforce_spacing(expected_gen, thread_stop):
                raise _ObserverAbortedError
            status, loc, body, elapsed = self._do_post(
                url,
                {"hocKyId": hk_id},
                expected_gen=expected_gen,
                thread_stop=thread_stop,
            )
            with self._lock:
                self._last_request_mono = self._clock()
                self._requests_sent += 1
                if not self._is_gen_active_locked(expected_gen, thread_stop):
                    raise _ObserverAbortedError
            kick = _response_indicates_session_kick(status, loc, body)
            if kick is not None:
                raise ObserverSessionRevokedError(kick)
            if status != 200 or elapsed > OBSERVER_SLOW_THRESHOLD_SECONDS:
                raise ObserverTransientError(
                    f"Unexpected/slow dot lookup (HTTP {status}, {elapsed:.1f}s)"
                )
            dots = parse_dkmh_dot_list_html(hk_id, body, term_hint=hk_to_term.get(hk_id, ""))
            all_dots.extend(dots)
            if any(d.get("is_open") for d in dots):
                break

        chosen = select_latest_dkmh_dot(all_dots, prefer_open=True)
        if chosen is None:
            raise ObserverTransientError("No active dotDKId visible to observer")
        dot_id = str(chosen.get("dot_id") or "")
        dot_code = str(chosen.get("dot_code") or "")
        chosen_hk = str(chosen.get("hoc_ky_id") or "")
        raw_chosen_term = str(chosen.get("term_code") or "").strip().upper()
        resolved_term = (
            raw_chosen_term
            if re.fullmatch(r"HK\d{3}", raw_chosen_term)
            else next(
                (
                    t.strip().upper()
                    for t, hk in semester_map.items()
                    if hk == chosen_hk and re.fullmatch(r"HK\d{3}", t.strip().upper())
                ),
                "",
            )
        )
        with self._lock:
            if not self._is_gen_active_locked(expected_gen, thread_stop):
                raise _ObserverAbortedError
            self._dot_id = dot_id
            self._dot_code = dot_code
            if chosen_hk:
                self._hoc_ky_id = chosen_hk
            if resolved_term:
                self._term = resolved_term
            return self._dot_id, self._term

    def _poll_one_course(
        self, course_code: str, thread_stop: threading.Event | None = None
    ) -> bool:
        """Poll one course from the Hot Pool. Returns True if published, False if skipped/paused."""
        now = self._clock()
        with self._lock:
            if self._state not in {"ACTIVE", "BACKOFF"} or not self._cookie_header:
                return False
            expected_gen = self._session_gen
            if now >= self._expires_mono:
                expired = True
            else:
                expired = False
                dot_id = self._dot_id
                term_snap = self._term
                monhoc_id = self._monhoc_ids.get(course_code, "")
        if expired:
            self.pause_and_wipe(
                "Session cookie TTL expired", notify_operator=True, expected_gen=expected_gen
            )
            return False

        if self._is_health_monitor_blocking():
            return False

        had_scope_before = bool(dot_id or term_snap)
        # Re-check Crowd freshness right before hitting upstream (term/dot-scoped once known).
        if had_scope_before and self._hub.cache.is_fresh(
            course_code,
            dot_id=dot_id,
            term=term_snap,
            max_age_seconds=self._crowd_fresh_seconds,
        ):
            with self._lock:
                self._crowd_skips += 1
            return False

        try:
            dot_id, term = self._ensure_dot_id(expected_gen, thread_stop)
            if not had_scope_before and self._hub.cache.is_fresh(
                course_code,
                dot_id=dot_id,
                term=term,
                max_age_seconds=self._crowd_fresh_seconds,
            ):
                with self._lock:
                    self._crowd_skips += 1
                return False
            if not monhoc_id:
                if not self._enforce_spacing(expected_gen, thread_stop):
                    return False
                search_url = f"https://{MYBK_HOST}/dkmh/searchMonHocDangKy.action"
                st_s, loc_s, body_s, el_s = self._do_post(
                    search_url,
                    {"msmh": course_code, "dotDKId": dot_id},
                    expected_gen=expected_gen,
                    thread_stop=thread_stop,
                )
                with self._lock:
                    self._last_request_mono = self._clock()
                    self._requests_sent += 1
                    if not self._is_gen_active_locked(expected_gen, thread_stop):
                        return False
                kick_s = _response_indicates_session_kick(st_s, loc_s, body_s)
                if kick_s is not None:
                    raise ObserverSessionRevokedError(kick_s)
                if st_s != 200 or el_s > OBSERVER_SLOW_THRESHOLD_SECONDS:
                    raise ObserverTransientError(
                        f"Unexpected/slow search (HTTP {st_s}, {el_s:.1f}s)"
                    )
                found_ids = _parse_dkmh_search_all_ids(body_s)
                triple = found_ids.get(course_code.upper())
                if not triple or not triple[0]:
                    return False
                monhoc_id = str(triple[0])
                with self._lock:
                    if not self._is_gen_active_locked(expected_gen, thread_stop):
                        return False
                    self._monhoc_ids[course_code] = monhoc_id

            if not self._enforce_spacing(expected_gen, thread_stop):
                return False
            sec_url = f"https://{MYBK_HOST}/dkmh/getThongTinNhomLopMonHoc.action"
            st_g, loc_g, body_g, el_g = self._do_post(
                sec_url,
                {"monHocId": monhoc_id},
                expected_gen=expected_gen,
                thread_stop=thread_stop,
            )
            with self._lock:
                self._last_request_mono = self._clock()
                self._requests_sent += 1
                if not self._is_gen_active_locked(expected_gen, thread_stop):
                    return False
            kick_g = _response_indicates_session_kick(st_g, loc_g, body_g)
            if kick_g is not None:
                raise ObserverSessionRevokedError(kick_g)
            if st_g != 200 or el_g > OBSERVER_SLOW_THRESHOLD_SECONDS:
                raise ObserverTransientError(f"Unexpected/slow sections (HTTP {st_g}, {el_g:.1f}s)")

            parsed_secs = parse_dkmh_sections_html(course_code, body_g)
            with self._lock:
                if not self._is_gen_active_locked(expected_gen, thread_stop):
                    return False
                self._backoff_step = 0
                self._backoff_until_mono = 0.0
                if self._state == "BACKOFF":
                    self._state = "ACTIVE"
                if parsed_secs:
                    self._updates_published += 1
            if parsed_secs:
                self._hub.publish_public_sections(
                    dot_id=dot_id,
                    term=term,
                    course_code=course_code,
                    sections=parsed_secs,
                    source="observer",
                )
                return True
            return False
        except _ObserverAbortedError:
            return False
        except ObserverSessionRevokedError as exc:
            self.pause_and_wipe(str(exc), notify_operator=True, expected_gen=expected_gen)
            return False
        except ObserverTransientError as exc:
            with self._lock:
                if self._session_gen != expected_gen or self._state not in {"ACTIVE", "BACKOFF"}:
                    return False
                idx = min(self._backoff_step, len(OBSERVER_BACKOFF_SCHEDULE) - 1)
                wait_s = OBSERVER_BACKOFF_SCHEDULE[idx]
                self._backoff_step = min(self._backoff_step + 1, len(OBSERVER_BACKOFF_SCHEDULE) - 1)
                self._backoff_until_mono = self._clock() + wait_s
                self._state = "BACKOFF"
                self._pause_reason = str(exc)
            return False

    def poll_once(self, *, thread_stop: threading.Event | None = None) -> int:
        """Run one bounded poll cycle over stale Hot Pool courses. Returns published count."""
        now = self._clock()
        with self._lock:
            if self._state == "OFF" or self._state == "PAUSED" or not self._cookie_header:
                return 0
            expected_gen = self._session_gen
            if now >= self._expires_mono:
                expired = True
            else:
                expired = False
                in_backoff = now < self._backoff_until_mono
                dot_id = self._dot_id
                term_snap = self._term
        if expired:
            self.pause_and_wipe(
                "Session cookie TTL expired", notify_operator=True, expected_gen=expected_gen
            )
            return 0
        if in_backoff or self._is_health_monitor_blocking():
            return 0

        hot_pool = self._hub.get_hot_pool(
            max_courses=self._max_hot_courses,
            crowd_fresh_seconds=self._crowd_fresh_seconds,
            dot_id=dot_id,
            term=term_snap,
        )
        if not hot_pool:
            return 0

        published = 0
        for code, _subs, _stale in hot_pool:
            if self._stop_event.is_set() or (thread_stop is not None and thread_stop.is_set()):
                break
            if self._poll_one_course(code, thread_stop=thread_stop):
                published += 1
            with self._lock:
                if self._session_gen != expected_gen or self._state in {"OFF", "PAUSED", "BACKOFF"}:
                    break
        return published

    def _run_loop(self, thread_stop: threading.Event) -> None:
        while not thread_stop.is_set() and not self._stop_event.is_set():
            self._wake_event.clear()
            try:
                self.poll_once(thread_stop=thread_stop)
            except (
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                OSError,
                http.client.HTTPException,
            ) as exc:
                logger.warning("Observer loop caught unexpected error (%s)", type(exc).__name__)
                with self._lock:
                    if self._state in {"ACTIVE", "BACKOFF"}:
                        idx = min(self._backoff_step, len(OBSERVER_BACKOFF_SCHEDULE) - 1)
                        wait_s = OBSERVER_BACKOFF_SCHEDULE[idx]
                        self._backoff_step = min(
                            self._backoff_step + 1, len(OBSERVER_BACKOFF_SCHEDULE) - 1
                        )
                        self._backoff_until_mono = self._clock() + wait_s
                        self._state = "BACKOFF"
                        self._pause_reason = f"Observer unexpected error ({type(exc).__name__})"
            if thread_stop.is_set() or self._stop_event.is_set():
                break
            self._wake_event.wait(timeout=max(1.0, self._min_spacing))

    def status_snapshot(self) -> dict[str, Any]:
        """Admin-safe telemetry (NEVER exposes cookies, tokens, or secrets)."""
        now = self._clock()
        with self._lock:
            ttl_rem = max(0, int(self._expires_mono - now)) if self._cookie_header else 0
            if self._cookie_header and ttl_rem <= 0:
                self._wipe_cookies_locked()
                self._state = "PAUSED"
                self._pause_reason = "Session cookie TTL expired"
            dot_id = self._dot_id
            term_snap = self._term
            snap = {
                "state": self._state,
                "has_session": bool(self._cookie_header) and ttl_rem > 0,
                "ttl_remaining_seconds": ttl_rem,
                "expires_at": self._expires_at_iso or None,
                "dot_id": dot_id,
                "dot_code": self._dot_code,
                "pause_reason": self._pause_reason,
                "requests_sent": self._requests_sent,
                "crowd_skips": self._crowd_skips,
                "updates_published": self._updates_published,
            }
        snap["health_monitor_blocking"] = self._is_health_monitor_blocking()
        snap["hot_pool_size"] = len(
            self._hub.get_hot_pool(
                max_courses=self._max_hot_courses,
                crowd_fresh_seconds=self._crowd_fresh_seconds,
                dot_id=dot_id,
                term=term_snap,
            )
        )
        snap["cache"] = self._hub.cache.stats()
        snap["subscribers"] = self._hub.subscriber_stats()
        return snap

    def public_status(self) -> dict[str, Any]:
        """Minimal, non-sensitive feed status exposed to students."""
        now = self._clock()
        with self._lock:
            active_obs = (
                self._state == "ACTIVE" and bool(self._cookie_header) and now < self._expires_mono
            )
            mode = (
                "hybrid_active"
                if active_obs
                else ("observer_paused" if self._state in {"PAUSED", "BACKOFF"} else "crowd_only")
            )
            dot_scope = self._dot_code or self._dot_id
        cache_stats = self._hub.cache.stats()
        return {
            "mode": mode,
            "observer_active": active_obs,
            "dot_scope": dot_scope,
            "cached_courses": cache_stats["cached_courses"],
        }


def build_radar_discord_embed(alert: SeatAlertEvent) -> dict[str, Any]:
    """Build a sanitized, zero-PII Discord embed for a Seat Open or Rubric Upgrade alert."""
    is_upgrade = alert.kind == "rubric_upgrade"
    color = 3066993 if is_upgrade else 3447003
    title = f"🎯 {alert.title_vi}" if is_upgrade else f"🟢 {alert.title_vi}"
    fields: list[dict[str, Any]] = [
        {
            "name": "Sĩ số hiện tại",
            "value": f"{alert.registered}/{alert.capacity} (trống **{alert.remaining}** suất)",
            "inline": True,
        },
        {
            "name": "Nhóm lớp",
            "value": f"`{alert.course_code} {alert.group}`",
            "inline": True,
        },
    ]
    if is_upgrade and alert.base_score is not None and alert.new_score is not None:
        delta = (
            alert.score_delta
            if alert.score_delta is not None
            else round(alert.new_score - alert.base_score, 1)
        )
        fields.append(
            {
                "name": "Điểm Rubric v2",
                "value": f"{alert.base_score:.1f}đ → **{alert.new_score:.1f}đ** (`+{delta:.1f}đ`)",
                "inline": True,
            }
        )
    if alert.top_pillar_label:
        fields.append(
            {"name": "Trụ cột tăng mạnh nhất", "value": alert.top_pillar_label, "inline": True}
        )
    if alert.safe_steps:
        actionable_steps = [
            st for st in alert.safe_steps if str(st.get("action") or "") != "GIỮ NGUYÊN Đ1"
        ]
        display_steps = actionable_steps or list(alert.safe_steps)
        step_lines: list[str] = []
        for st in display_steps[:4]:
            to_g = str(st.get("to_group") or "").strip()
            from_g = str(st.get("from_group") or "").strip()
            act = str(st.get("action") or st.get("step") or "Bước")
            if to_g:
                step_lines.append(f"• {act}: `{st.get('code', '')}` → `{to_g}`")
            elif from_g:
                step_lines.append(f"• {act}: `{st.get('code', '')}` ({from_g})")
            else:
                step_lines.append(f"• {act}: `{st.get('code', '')}`")
        fields.append(
            {
                "name": "Các bước thao tác thủ công trên MyBK",
                "value": "\n".join(step_lines),
                "inline": False,
            }
        )

    embed: dict[str, Any] = {
        "title": title[:240],
        "description": alert.detail_vi[:1000],
        "url": DKMH_PROBE_URL,
        "color": color,
        "fields": fields,
        "footer": {"text": "BK Plan · Seat Radar (100% chỉ đọc — bạn tự thao tác trên MyBK ĐKMH)"},
        "timestamp": alert.triggered_at,
    }
    return {
        "username": "BK Plan · Seat Radar",
        "embeds": [embed],
    }


def send_radar_discord_alert(webhook_url: str, alert: SeatAlertEvent) -> bool:
    """Deliver a Seat Radar alert to a strictly validated Discord HTTPS webhook."""
    parsed = parse_discord_webhook(webhook_url)
    if parsed is None:
        return False
    payload = build_radar_discord_embed(alert)
    ok, _status = _post_discord_webhook_status(parsed[0], payload)
    return ok


def dispatch_radar_discord_alert(
    webhook_url: str,
    alert: SeatAlertEvent,
    *,
    health_monitor: MybkHealthMonitor | None = None,
) -> bool:
    """Enqueue a Seat Radar Discord alert onto the unified bounded webhook worker."""
    parsed = parse_discord_webhook(webhook_url)
    if parsed is None:
        return False
    payload = build_radar_discord_embed(alert)
    return _enqueue_discord_webhook(parsed[0], payload, health_monitor=health_monitor)

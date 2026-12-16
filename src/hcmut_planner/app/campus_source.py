"""Translate HCMUT's public notice board into plain-text notices, without MyBK credentials."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
from typing import Any, TypeGuard

from bs4 import BeautifulSoup

_MAX_BYTES = 512 * 1024
_SOURCE_ERRORS = (OSError, HTTPException, ValueError, RecursionError)
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Notice:
    id: int
    published_at: int
    expires_at: int | None
    unit: str
    title: str
    summary: str
    url: str


def _vietnamese(value: Any) -> str:
    # Each localized field is itself a JSON string, sometimes containing HTML.
    if not isinstance(value, str):
        return ""
    try:
        fields = json.loads(value)
    except json.JSONDecodeError:
        return ""
    text = fields.get("vi") if isinstance(fields, dict) else None
    if not isinstance(text, str):
        return ""
    if "<" in text or "&" in text:
        text = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
    return " ".join(text.split())


def _excerpt(text: str) -> str:
    if len(text) <= 300:
        return text
    return (text[:300].rpartition(" ")[0] or text[:300]) + "…"


def _public(row: object, now: int) -> TypeGuard[dict[str, Any]]:
    if not isinstance(row, dict) or row.get("noiBo") != 0 or row.get("kichHoat") != 1:
        return False
    published, expires = row.get("ngayDangBai"), row.get("ngayGoBai")
    return (
        type(row.get("ma")) is int
        and 0 < row["ma"] < 2**53
        and type(published) is int
        and 0 < published <= now
        and (expires is None or (type(expires) is int and expires > now))
    )


def _parse_page(data: dict[str, Any], now: int, limit: int) -> tuple[Notice, ...]:
    unit = _vietnamese(data.get("categoryName")).removeprefix("Thông báo - ")
    page = data.get("page")
    rows = page.get("list") if isinstance(page, dict) else None
    if not unit or not isinstance(rows, list):
        raise ValueError("Missing department or notices")
    notices = []
    for row in rows[:limit]:
        if not _public(row, now):
            continue
        title = _vietnamese(row.get("tieuDe"))
        if not title:
            continue
        slug = row.get("duongDan")
        path = f"news/item/{row['ma']}"
        if isinstance(slug, str) and re.fullmatch(r"[\w-]{1,300}", slug):
            path = f"tintuc/{slug}"
        summary = _vietnamese(row.get("tomTat"))
        notices.append(
            Notice(
                id=row["ma"],
                published_at=row["ngayDangBai"],
                expires_at=row.get("ngayGoBai"),
                unit=unit[:150],
                title=title[:500],
                summary=_excerpt(summary) if summary != title else "",
                url=f"https://hcmut.edu.vn/{path}",
            )
        )
    return tuple(notices)


class HcmutNotices:
    """One connection per sweep. None denotes a failed read, not an empty page or lead."""

    # Categories linked by https://hcmut.edu.vn/danh-sach-thong-bao.
    categories: tuple[int, ...] = (465, 181, 441, 462, 464, 481, 482, 761, 781, 841)

    def __init__(self) -> None:
        self._conn = HTTPSConnection("hcmut.edu.vn", timeout=5)

    def close(self) -> None:
        self._conn.close()

    def _read(self, path: str) -> dict[str, Any]:
        # Fixed origin, no redirects, cookies or paths supplied by the reader.
        self._conn.request(
            "GET", f"/api/home/tt-tin-tuc/{path}&lang=vi", headers={"Accept": "application/json"}
        )
        with self._conn.getresponse() as response:
            if response.status != 200:
                raise ValueError("HCMUT did not return a public feed")
            raw = response.read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                raise ValueError("Oversized HCMUT response")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("error"):
            raise ValueError("Invalid HCMUT response")
        return data

    def category(self, key: int, now: int, limit: int) -> tuple[Notice, ...] | None:
        try:
            data = self._read(f"category-page/1/{limit}?maDmTinTuc={key}")
            return _parse_page(data, now, limit)
        except _SOURCE_ERRORS as exc:
            self.close()
            logger.warning("HCMUT category %d unavailable: %s", key, type(exc).__name__)
            return None

    def lead(self, key: int, now: int) -> str | None:
        try:
            row = self._read(f"item?ma={key}").get("item")
            if _public(row, now) and row["ma"] == key:
                return _excerpt(_vietnamese(row.get("noiDung")))
        except _SOURCE_ERRORS:
            self.close()
        return None

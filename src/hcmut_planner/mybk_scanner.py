"""Strictly read-only MyBK auto-login and full academic/DKMH scanner.

Supports three attended/local or RAM-session login modes:
- ``credentials``: user enters MyBK SSO username/password in the UI; credentials stay
  transiently in RAM only during the pure-HTTP CAS login submit, are cleared immediately,
  and are never logged or written to disk (0 Playwright / 0 Chromium).
- ``session``: reuses authenticated RAM-only MyBK/CAS cookies via pure-HTTP stdlib
  requests (0 Playwright / 0 Chromium).
- ``interactive``: opens a visible Edge window on MyBK SSO (lazy Playwright import) so the
  user signs in directly (also works if 2FA is enabled), immediately closes Edge after
  capturing RAM cookies, and runs the full read-only scan over pure HTTP.

All MyBK DKMH and SPA API traffic is gated by exact positive read-only allowlists. Every
mutation or unlisted request is blocked and recorded in ``ScanAudit``.
"""

from __future__ import annotations

import copy
import gzip
import html as html_mod
import io
import json
import logging
import math
import os
import queue
import random
import re
import ssl
import sys
import threading
import time
import unicodedata
import zlib
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Generator, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.client import (
    BadStatusLine,
    CannotSendRequest,
    HTTPException,
    HTTPMessage,
    HTTPSConnection,
    RemoteDisconnected,
)
from http.cookiejar import Cookie, CookieJar
from pathlib import Path
from typing import IO, Any, Literal, Self
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    HTTPSHandler,
    Request,
    build_opener,
)
from urllib.response import addinfourl

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


def sync_playwright() -> Any:
    """Lazily import Playwright only when interactive Edge browser login is requested."""
    from playwright.sync_api import sync_playwright as _sync_playwright

    return _sync_playwright()


def _is_playwright_error(exc: BaseException) -> bool:
    """Return True if ``exc`` originated from Playwright without importing playwright."""
    return any(cls.__module__.startswith("playwright") for cls in type(exc).__mro__)


from .calendar_export import (
    extract_tkb_rows_from_json,
    parse_tkb_rows_from_tables,
)
from .curriculum_catalog import (
    build_program_enrichment,
    load_shared_courses,
    match_program_for_workspace,
)
from .hcmut_rules import (
    compute_canonical_block_quotas,
    detect_class_prefix_from_progress,
    evaluate_standing,
    infer_student_semesters,
    is_japanese_language_course,
    is_management_b23,
    is_non_gpa_category_or_code,
    is_non_gpa_course,
    load_local_khmt_enrichment,
    reconcile_earned_credits,
)
from .models import Campus, Grade, Rule
from .planner_advanced import (
    ScanAudit,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from .requirements_engine import (
    SK_SUPPLEMENTARY_CODES,
    classify_zero_credit_course,
    is_shcd_schedulable_code,
    resolve_student_track_profile,
)
from .tables import campus as detect_campus
from .tables import canonicalize_mybk_grade_letter, normalize_mybk_grade, parse_week_mask
from .tctd_engine import (
    TctdStudentContext,
    audit_tctd_progress,
    select_auto_scan_tctd_codes,
)

SSO_HOST = "sso.hcmut.edu.vn"
MYBK_HOST = "mybk.hcmut.edu.vn"

URL_APP_CAS_LOGIN = "https://mybk.hcmut.edu.vn/app/login?type=cas"
URL_APP_CAS_DIRECT = (
    "https://sso.hcmut.edu.vn/cas/login"
    "?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fapp%2Flogin%2Fcas&renew=true"
)
URL_APP_HOME = f"https://{MYBK_HOST}/app/"
URL_CTDT = "https://mybk.hcmut.edu.vn/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao"
URL_TKB = "https://mybk.hcmut.edu.vn/app/he-thong-quan-ly/sinh-vien/tkb"
URL_DKMH = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"
URL_DKMH_HOME = "https://mybk.hcmut.edu.vn/dkmh/home.action"

URL_API_STUDENT_INFO = f"https://{MYBK_HOST}/api/v1/student/get-student-info"
URL_API_SEMESTERS = f"https://{MYBK_HOST}/api/v1/semester-year/short"
URL_API_SCHEDULE = f"https://{MYBK_HOST}/api/v1/student/schedule"
URL_API_CTDT_INFO = (
    f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2?tuychon=VIEWONLINE"
)
URL_API_CTDT_COURSES = f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2"
URL_API_CTDT_GRADES = (
    f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2"
    "?tuychon=BANGDIEM_MONHOC"
)
URL_API_CTDT_GRADES_TERMS = (
    f"https://{MYBK_HOST}/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2"
    "?tuychon=BANGDIEM_HOCKY"
)

_SPA_MUTATION_KEYWORDS = (
    "dangky",
    "dang-ky",
    "register",
    "huy",
    "xoa",
    "delete",
    "remove",
    "save",
    "submit",
    "update",
    "create",
    "edit",
    "drop",
    "swap",
    "doi-nhom",
    "doinhom",
    "chon",
    "hieuchinh",
)
_SAFE_FONT_HOSTS = frozenset({"fonts.googleapis.com", "fonts.gstatic.com"})

ALLOWED_DKMH_GET: frozenset[str] = frozenset(
    {
        "/dkmh/dangKyMonHocForm.action",
        "/dkmh/home.action",
    }
)
ALLOWED_DKMH_POST: frozenset[str] = frozenset(
    {
        "/dkmh/ketQuaDangKyView.action",
        "/dkmh/getDanhSachDotDK.action",
        "/dkmh/getLichDangKy.action",
        "/dkmh/getDanhSachMonHocDangKy.action",
        "/dkmh/getKetQuaDangKy.action",
        "/dkmh/searchMonHocDangKy.action",
        "/dkmh/getThongTinNhomLopMonHoc.action",
        "/dkmh/getAAOUrl.action",
    }
)
ALLOWED_MYBK_APP_GET: frozenset[str] = frozenset(
    {
        "/app",
        "/app/",
        "/app/login",
        "/app/login/cas",
        "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao",
        "/app/he-thong-quan-ly/sinh-vien/tkb",
    }
)
ALLOWED_MYBK_API_GET: frozenset[str] = frozenset(
    {
        "/api/v1/student/get-student-info",
        "/api/v1/semester-year/short",
        "/api/v1/student/schedule",
    }
)
ALLOWED_MYBK_API_POST: frozenset[str] = frozenset(
    {
        "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2",
        "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2",
        "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2",
    }
)
_STATIC_EXT = (
    ".js",
    ".css",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".svg",
    ".woff",
    ".woff2",
    ".ttf",
    ".map",
)
_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2}\d{3}[0-9A-Z])\b")
_CTDT_OR_GRADE_CODE_RE = re.compile(
    r"\b([A-Z]{2}\d{3}[0-9A-Z]|ENG_G[CTE](?:_\d+)?|ENG_B[12]|JPN_(?:GC|N[23])|FRA_(?:GC|B1)|CNTT[A-Z0-9_]*|MOS(?:_[A-Z0-9]+)?)\b"
)
_CTDT_ENGLISH_CODES: frozenset[str] = frozenset({"LA1003", "LA1005", "LA1007", "LA1009"})
_PASSED_GRADE_LETTERS: frozenset[str] = frozenset(
    {"A+", "A", "B+", "B", "C+", "C", "D+", "D", "MT", "DT"}
)


_TRAILING_JSESSIONID_RE = re.compile(r";jsessionid=[A-Za-z0-9._-]+$", re.IGNORECASE)
_FORBIDDEN_ENCODED_PATH_RE = re.compile(
    r"%(?:2e|2f|5c|3b|0[0-9a-f]|1[0-9a-f]|7f)",
    re.IGNORECASE,
)


def _normalize_and_validate_path(raw_path: str) -> str | None:
    """Validate and normalize a URL path for strict read-only policy enforcement.

    Rejects path traversal (``..``), backslashes, duplicate slashes, ASCII control characters,
    encoded traversal/separator escapes (``%2e``, ``%2f``, ``%5c``, ``%3b``, control bytes),
    and any matrix parameter other than a single trailing ``;jsessionid=...`` at path end.
    """
    if not isinstance(raw_path, str):
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_path):
        return None
    if "\\" in raw_path or "//" in raw_path or ".." in raw_path:
        return None
    if _FORBIDDEN_ENCODED_PATH_RE.search(raw_path):
        return None
    clean_path = _TRAILING_JSESSIONID_RE.sub("", raw_path)
    if ";" in clean_path:
        return None
    if any(seg in {".", ".."} for seg in clean_path.split("/")):
        return None
    return clean_path


def _sanitize_path_for_log(url: str) -> str:
    """Format a URL's path with matrix parameters (e.g. ``;jsessionid=``) and control chars stripped."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    safe_path = (parts.path or "/").split(";", 1)[0]
    safe_path = "".join(ch for ch in safe_path if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    return safe_path or "/"


def _sanitize_url_for_log(url: str) -> str:
    """Format a URL as ``host + path`` with query string, fragment, and matrix params stripped."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<invalid-url>"
    host = (parts.hostname or "").lower()
    safe_path = (parts.path or "/").split(";", 1)[0]
    safe_path = "".join(ch for ch in safe_path if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    if host:
        return f"{host}{safe_path}"
    return safe_path or "<unknown>"


def is_request_allowed_readonly(method: str, url: str) -> bool:
    """Exact positive read-only policy for MyBK SSO, SPA (CTĐT/TKB), and DKMH."""
    if not isinstance(url, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    m = method.upper()
    clean_path = _normalize_and_validate_path(parts.path)
    if clean_path is None:
        return False
    low_path = clean_path.lower()

    # 1. HCMUT CAS SSO login
    if host == SSO_HOST:
        if clean_path == "/cas/login" and m in {"GET", "POST"}:
            return True
        return m == "GET" and clean_path.startswith("/cas/")

    # 2. MyBK Portal (SPA + DKMH)
    if host != MYBK_HOST:
        # Allow safe static CDN fonts/CSS GETs only; block unknown third-party writes.
        return m == "GET" and (host in _SAFE_FONT_HOSTS or low_path.endswith(_STATIC_EXT))

    # 2a. Strict positive allowlist for /dkmh/ (NEVER relaxed, case-insensitive match)
    if "/dkmh/" in low_path or low_path.startswith("/dkmh"):
        if m == "GET":
            return clean_path in ALLOWED_DKMH_GET or low_path.endswith(_STATIC_EXT)
        if m == "POST":
            return clean_path in ALLOWED_DKMH_POST
        return False

    # 2b. MyBK Student Portal SPA (/app/, /api/): GET/HEAD/OPTIONS always allowed;
    # POST allowed ONLY on read-only /app/ or /api/ endpoints with zero mutation verbs.
    if m in {"GET", "HEAD", "OPTIONS"}:
        return True
    if m == "POST" and clean_path.startswith(("/app/", "/api/")):
        return not any(kw in low_path for kw in _SPA_MUTATION_KEYWORDS)
    return False


def _scrub_sections_for_shared_cache(secs: list[WorkspaceSection]) -> list[WorkspaceSection]:
    """Strip student-specific ``action`` text before caching sections across shared users."""
    return [s.model_copy(update={"action": ""}) if s.action else s for s in secs]


_RESTRICTION_HEADER_CUES = (
    "ghi chú",
    "ghi chu",
    "đối tượng",
    "doi tuong",
    "hạn chế",
    "han che",
    "lưu ý",
    "luu y",
    "khoa/ngành",
    "khoa / nganh",
)
_RESTRICTION_CELL_RE = re.compile(
    r"(?:chỉ\s+dành|dành\s+cho|hạn\s+chế|không\s+đăng\s+ký|khoa\s+|ngành\s+|"
    r"\b(?:cttt|ctta|ctqt|dhnb|đhnb|pfiev|cntn|kstn|oisp|clc|k2[0-9])\b)",
    re.IGNORECASE,
)


def parse_dkmh_sections_html(code: str, html: str) -> list[WorkspaceSection]:
    """Parse live HTML returned by ``getThongTinNhomLopMonHoc.action`` into sections."""
    soup = BeautifulSoup(html, "html.parser")
    sections: list[WorkspaceSection] = []
    upper_code = code.upper()

    for grid_tbl in soup.find_all("table", class_="gridTable"):
        outer_rows = [tr for tr in grid_tbl.find_all("tr") if tr.find_parent("table") is grid_tbl]
        note_col_idx: int | None = None
        for hdr_tr in outer_rows[:2]:
            ths = hdr_tr.find_all("th", recursive=False)
            if ths:
                for col_idx, th in enumerate(ths):
                    th_txt = th.get_text(" ", strip=True).lower()
                    if any(cue in th_txt for cue in _RESTRICTION_HEADER_CUES):
                        note_col_idx = col_idx
                        break
                break
        i = 0
        while i < len(outer_rows):
            tr = outer_rows[i]
            tds = [td for td in tr.find_all("td", recursive=False)]
            if len(tds) < 8:
                i += 1
                continue
            group = tds[0].get_text(" ", strip=True)
            if not group or not re.match(r"^[A-Za-z0-9_/-]+$", group):
                i += 1
                continue
            dk_raw = tds[1].get_text(" ", strip=True)
            reg: int | None = None
            cap: int | None = None
            m_cap = re.search(r"(\d+)\s*/\s*(\d+)", dk_raw)
            if m_cap:
                reg, cap = int(m_cap.group(1)), int(m_cap.group(2))
            action_txt = tds[-1].get_text(" ", strip=True)
            restriction_note = ""
            if note_col_idx is not None and 2 <= note_col_idx < len(tds) - 1:
                raw_note = tds[note_col_idx].get_text(" ", strip=True)
                if raw_note and raw_note not in {"-", "--", "N/A"}:
                    restriction_note = raw_note[:160]
            elif len(tds) >= 9:
                for mid_td in tds[2:-1]:
                    cand_txt = mid_td.get_text(" ", strip=True)
                    if cand_txt and len(cand_txt) >= 4 and _RESTRICTION_CELL_RE.search(cand_txt):
                        restriction_note = cand_txt[:160]
                        break

            slots: list[WorkspaceSlot] = []
            if i + 1 < len(outer_rows):
                inner_tbl = outer_rows[i + 1].find("table")
                if inner_tbl is not None:
                    for itr in inner_tbl.find_all("tr"):
                        itds = [td.get_text(" ", strip=True) for td in itr.find_all("td")]
                        if len(itds) < 4:
                            continue
                        day_txt = itds[0].lower()
                        day_num: int | None = None
                        if "chủ nhật" in day_txt or "chu nhat" in day_txt or day_txt == "cn":
                            day_num = 8
                        else:
                            m_day = re.search(r"(\d)", day_txt)
                            if m_day:
                                day_num = int(m_day.group(1))
                        if day_num is None or not (2 <= day_num <= 8):
                            continue
                        periods = [int(x) for x in re.findall(r"\d+", itds[1])]
                        if not periods:
                            continue
                        st_p, en_p = min(periods), max(periods)
                        if not (1 <= st_p <= en_p <= 16):
                            continue
                        room = itds[2].strip()
                        cs_txt = itds[3].strip() if len(itds) > 3 else ""
                        wk_raw = (
                            itds[5].strip()
                            if len(itds) > 5
                            else (itds[4].strip() if len(itds) > 4 else "")
                        )
                        camp: Campus = detect_campus(cs_txt, room)
                        try:
                            wk_tuple = parse_week_mask(wk_raw) if wk_raw else ()
                        except ValueError:
                            wk_tuple = ()
                        slots.append(
                            WorkspaceSlot(
                                day=day_num,
                                start=st_p,
                                end=en_p,
                                room=room,
                                campus=camp,
                                weeks=wk_tuple,
                                weeks_raw=wk_raw,
                            )
                        )
                    i += 1  # consume meeting row

            if slots:
                sections.append(
                    WorkspaceSection(
                        code=upper_code,
                        group=group,
                        registered=reg,
                        capacity=cap,
                        action=action_txt,
                        restriction_note=restriction_note,
                        slots=tuple(slots),
                    )
                )
            i += 1
    return sections


def parse_dkmh_ketqua_html(html: str) -> dict[str, str]:
    """Parse already-registered courses and groups from ``getKetQuaDangKy.action`` HTML."""
    soup = BeautifulSoup(html, "html.parser")
    registered: dict[str, str] = {}
    for panel in soup.find_all("div", class_="panel"):
        title = panel.find(class_="panel-title")
        if title is None:
            continue
        m_code = _COURSE_CODE_RE.search(title.get_text(" ", strip=True).upper())
        if not m_code:
            continue
        code = m_code.group(1)
        tbl = panel.find("table")
        if tbl is None:
            continue
        for tr in tbl.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td", recursive=False)]
            if len(tds) >= 2 and re.match(r"^[A-Za-z][A-Za-z0-9_/-]{1,15}$", tds[0]):
                registered[code] = tds[0]
                break
            if (
                len(tds) >= 3
                and tds[0].isdigit()
                and re.match(r"^[A-Za-z][A-Za-z0-9_/-]{1,15}$", tds[1])
            ):
                registered[code] = tds[1]
                break
    return registered


_DOT_CODE_WITH_ROUND_RE = re.compile(
    r"\b((?:HK)?(?:\d{4}|\d{2})[123])\s*[_-]\s*([A-Za-zÀ-Ỹà-ỹ]{0,6}\d*|[A-Za-zÀ-Ỹà-ỹ]{1,6})\b",
    re.IGNORECASE,
)
_DOT_TERM_ONLY_RE = re.compile(r"\b((?:HK)?(?:\d{4}|\d{2})[123])\b", re.IGNORECASE)
_DOT_ONCLICK_RE = re.compile(
    r"getLichDangKyByDotDKId\s*\(\s*this\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([^,]+)\s*,\s*'([^']*)'"
)


def _normalize_term_code(raw_term: str) -> str:
    """Normalize '262', 'HK262', '20262', 'HK20262' into canonical 'HK262'."""
    cleaned = raw_term.strip().upper().removeprefix("HK")
    if len(cleaned) == 5 and cleaned.startswith("20"):
        cleaned = cleaned[2:]
    return f"HK{cleaned}"


def extract_dot_dk_code(text: str, fallback_hk_id: str = "") -> tuple[str, str]:
    """Extract normalized (dot_code, term_code) such as ('HK262_D2', 'HK262') from row text."""
    m_full = _DOT_CODE_WITH_ROUND_RE.search(text)
    if m_full:
        term_code = _normalize_term_code(m_full.group(1))
        suffix = m_full.group(2).strip().upper()
        if suffix:
            return f"{term_code}_{suffix}", term_code
        return term_code, term_code
    m_term = _DOT_TERM_ONLY_RE.search(text)
    if m_term:
        term_code = _normalize_term_code(m_term.group(1))
        return term_code, term_code
    fb = f"HK_{fallback_hk_id}" if fallback_hk_id else "HK_UNKNOWN"
    return fb, fb


def parse_dot_dk_key(label: str) -> tuple[int, int, int, int]:
    """Return chronological sort key (year, semester, round_phase, round_num) for <term>_<round>."""
    upper = label.strip().upper()
    m = _DOT_CODE_WITH_ROUND_RE.search(upper)
    suffix = ""
    if m:
        raw_term = m.group(1).removeprefix("HK")
        suffix = m.group(2).strip().upper()
    else:
        m_t = _DOT_TERM_ONLY_RE.search(upper)
        if not m_t:
            return (0, 0, 0, 0)
        raw_term = m_t.group(1).removeprefix("HK")

    sem = int(raw_term[-1])
    year_raw = int(raw_term[:-1])
    year = year_raw if year_raw >= 2000 else 2000 + year_raw

    if not suffix:
        return (year, sem, 0, 0)
    m_num = re.search(r"(\d+)", suffix)
    r_num = int(m_num.group(1)) if m_num else 1
    if "BS" in suffix:
        phase = 3
    elif "HC" in suffix:
        phase = 2
    elif suffix.startswith(("D", "DOT", "DK")) or suffix.isdigit():
        phase = 1
    else:
        phase = 1
    return (year, sem, phase, r_num)


def parse_dkmh_dot_list_html(hoc_ky_id: str, html: str) -> list[dict[str, Any]]:
    """Parse every registration round row from MyBK getDanhSachDotDK.action HTML."""
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)
    dots: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for elem in soup.find_all(onclick=True):
        onclick = str(elem.get("onclick") or "")
        m = _DOT_ONCLICK_RE.search(onclick)
        if not m:
            continue
        hv_id, dot_id, khong_dk_raw, ly_do = m.groups()
        key_pair = (dot_id, hv_id)
        if key_pair in seen:
            continue
        seen.add(key_pair)
        row_node = elem if elem.name == "tr" else (elem.find_parent("tr") or elem)
        row_text = row_node.get_text(" ", strip=True)
        dot_code, term_code = extract_dot_dk_code(row_text, hoc_ky_id)
        if dot_code.startswith("HK_"):
            dot_code, term_code = extract_dot_dk_code(page_text, hoc_ky_id)
        is_open = khong_dk_raw.strip().lower() in {"false", "0", ""}
        dots.append(
            {
                "hoc_ky_id": hoc_ky_id,
                "hv_id": hv_id,
                "dot_id": dot_id,
                "dot_code": dot_code,
                "term_code": term_code,
                "is_open": is_open,
                "reason": ly_do.strip(),
                "label": row_text or dot_code,
                "sort_key": (*parse_dot_dk_key(dot_code), int(is_open), int(dot_id)),
            }
        )

    # Regex fallback if onclick handlers appeared outside standard parsed HTML elements.
    if not dots:
        for m in _DOT_ONCLICK_RE.finditer(html):
            hv_id, dot_id, khong_dk_raw, ly_do = m.groups()
            key_pair = (dot_id, hv_id)
            if key_pair in seen:
                continue
            seen.add(key_pair)
            snippet = html[max(0, m.start() - 120) : min(len(html), m.end() + 220)]
            snippet_text = BeautifulSoup(snippet, "html.parser").get_text(" ", strip=True)
            dot_code, term_code = extract_dot_dk_code(snippet_text, hoc_ky_id)
            if dot_code.startswith("HK_"):
                dot_code, term_code = extract_dot_dk_code(page_text, hoc_ky_id)
            is_open = khong_dk_raw.strip().lower() in {"false", "0", ""}
            dots.append(
                {
                    "hoc_ky_id": hoc_ky_id,
                    "hv_id": hv_id,
                    "dot_id": dot_id,
                    "dot_code": dot_code,
                    "term_code": term_code,
                    "is_open": is_open,
                    "reason": ly_do.strip(),
                    "label": snippet_text or dot_code,
                    "sort_key": (*parse_dot_dk_key(dot_code), int(is_open), int(dot_id)),
                }
            )
    return dots


_DKMH_DT_RE = re.compile(
    r"(?P<dmy1>\d{1,2}/\d{1,2}/\d{4})\s+(?P<hm1>\d{1,2}:\d{2})(?::\d{2})?"
    r"|(?P<hm2>\d{1,2}:\d{2})(?::\d{2})?\s+(?P<dmy2>\d{1,2}/\d{1,2}/\d{4})"
    r"|(?P<y3>\d{4})-(?P<m3>\d{2})-(?P<d3>\d{2})[ T](?P<hm3>\d{1,2}:\d{2})(?::\d{2})?"
)


def parse_dkmh_schedule_window(html_or_text: str) -> tuple[str, str]:
    """Extract (start, end) Vietnamese MyBK registration timestamps from getLichDangKy or dot row."""
    if not html_or_text:
        return "", ""
    text = (
        BeautifulSoup(html_or_text, "html.parser").get_text(" ", strip=True)
        if "<" in html_or_text
        else html_or_text
    )
    ordered: list[str] = []
    for m in _DKMH_DT_RE.finditer(text):
        if m.group("dmy1"):
            val = f"{m.group('dmy1')} {m.group('hm1')}"
        elif m.group("dmy2"):
            val = f"{m.group('dmy2')} {m.group('hm2')}"
        else:
            val = f"{m.group('d3')}/{m.group('m3')}/{m.group('y3')} {m.group('hm3')}"
        if val not in ordered:
            ordered.append(val)

    if not ordered:
        for m in re.finditer(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", text):
            val = m.group(1)
            if val not in ordered:
                ordered.append(val)

    if len(ordered) >= 2:
        return ordered[0], ordered[1]
    if len(ordered) == 1:
        return ordered[0], ""
    return "", ""


def select_latest_dkmh_dot(
    dots: list[dict[str, Any]], target_hint: str = ""
) -> dict[str, Any] | None:
    """Select the newest <semester>_<round> registration dot (or match target_hint if given)."""
    if not dots:
        return None
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for d in dots:
        pair = (str(d["dot_id"]), str(d["hv_id"]))
        if pair not in seen:
            seen.add(pair)
            deduped.append(d)

    hint = target_hint.strip().upper()
    pool = deduped
    if hint:
        hint_norm = hint.replace("-", "_").replace(" ", "_")
        pool = [
            d
            for d in deduped
            if hint in str(d["dot_code"]).upper()
            or hint_norm in str(d["dot_code"]).upper()
            or hint in str(d["term_code"]).upper()
            or hint in str(d.get("label", "")).upper()
            or hint == str(d["dot_id"])
        ]
        if not pool:
            return None
    return max(pool, key=lambda d: d["sort_key"])


_STUDENT_CLASS_LABEL_RE = re.compile(
    r"(?:Lớp\s*(?:sinh\s*viên|SV|hành\s*chính)?|Mã\s*lớp)\s*[:\-]\s*([A-Z]{2,4}\d{2}[A-Z0-9_-]{0,10})",
    re.IGNORECASE,
)


_PASS_LETTER_GPA4_ORDER: dict[str, tuple[float, int]] = {
    "A+": (4.0, 9),
    "A": (4.0, 8),
    "B+": (3.5, 7),
    "B": (3.0, 6),
    "C+": (2.5, 5),
    "C": (2.0, 4),
    "D+": (1.5, 3),
    "D": (1.0, 2),
}
_NON_GPA_FAIL_SET: frozenset[str] = frozenset({"KD", "KĐ", "RT", "CT", "V", "VT"})


def _score10_to_letter_gpa4_order(score: float) -> tuple[float, int] | None:
    """Convert a 10-point numeric score (half-up 1 decimal) to (gpa4, letter_order) if >= 4.0."""
    rounded = math.floor(max(0.0, min(10.0, float(score))) * 10.0 + 0.5 + 1e-9) / 10.0
    if rounded >= 9.5 - 1e-9:
        return (4.0, 9)
    if rounded >= 8.5 - 1e-9:
        return (4.0, 8)
    if rounded >= 8.0 - 1e-9:
        return (3.5, 7)
    if rounded >= 7.0 - 1e-9:
        return (3.0, 6)
    if rounded >= 6.5 - 1e-9:
        return (2.5, 5)
    if rounded >= 5.5 - 1e-9:
        return (2.0, 4)
    if rounded >= 5.0 - 1e-9:
        return (1.5, 3)
    if rounded >= 4.0 - 1e-9:
        return (1.0, 2)
    return None


def _grade_rank_key(
    letter: str | None,
    score: float | None,
    *,
    synthesized_dt: bool = False,
) -> tuple[int, float, int, float, int]:
    """Compare grades under HCMUT keep-highest-grade policy: passing > exempt > F > non-GPA fail > empty."""
    canon = canonicalize_mybk_grade_letter(letter) or ""
    sc_val = float(score) if score is not None else -1.0
    if canon in _PASS_LETTER_GPA4_ORDER:
        g4, order = _PASS_LETTER_GPA4_ORDER[canon]
        return (4, g4, order, sc_val, 1)
    if not canon and score is not None:
        inferred = _score10_to_letter_gpa4_order(score)
        if inferred is not None:
            return (4, inferred[0], inferred[1], sc_val, 0)
        return (2, 0.0, 1, sc_val, 0)
    if canon == "MT":
        return (3, 3.0, 0, -1.0, 1)
    if canon == "DT":
        return (3, 1.0 if synthesized_dt else 2.0, 0, -1.0, 0 if synthesized_dt else 1)
    if canon == "F":
        return (2, 0.0, 1, sc_val, 1)
    if canon in _NON_GPA_FAIL_SET:
        return (1, 0.0, 0, sc_val, 1)
    if canon:
        return (0, 0.0, 0, sc_val, 1)
    return (0, -1.0, 0, -1.0, 0)


def _merge_best_grade(
    prev: Grade | None,
    code: str,
    letter: str | None,
    score: float | None,
    *,
    synthesized_dt: bool = False,
    attempts: int | None = None,
) -> Grade:
    """Return the higher-ranked Grade under HCMUT rules while carrying forward attempt count."""
    cand_attempts = max(
        1, int(attempts if attempts is not None else (prev.attempts if prev else 1))
    )
    if prev is None:
        return Grade(code=code, letter=letter, score=score, attempted=True, attempts=cand_attempts)
    prev_key = _grade_rank_key(prev.letter, prev.score)
    cand_key = _grade_rank_key(letter, score, synthesized_dt=synthesized_dt)
    if cand_key > prev_key:
        return Grade(code=code, letter=letter, score=score, attempted=True, attempts=cand_attempts)
    if cand_attempts != prev.attempts:
        return prev.model_copy(update={"attempts": cand_attempts})
    return prev


def _parse_credit_pair(val: Any) -> tuple[int | None, int | None]:
    """Parse MyBK 'earned/required' credit strings (e.g. '50/132') -> (50, 132) or (50, None)."""
    if val is None or isinstance(val, bool):
        return None, None
    if isinstance(val, (int, float)):
        return int(val), None
    s = str(val).strip()
    if not s:
        return None, None
    m = re.match(r"(\d+)(?:\.\d+)?(?:\s*/\s*(\d+)(?:\.\d+)?)?", s)
    if not m:
        return None, None
    num = int(m.group(1))
    den = int(m.group(2)) if m.group(2) else None
    return num, den


def _parse_cohort_year_opt(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        yr = int(val)
        return yr if 2000 <= yr <= 2099 else None
    s = str(val).strip()
    if not s:
        return None
    m = re.search(r"\b(20\d{2})\b", s)
    if m:
        return int(m.group(1))
    mk = re.search(r"\bK(1\d|2\d|3\d)\b", s, re.IGNORECASE)
    if mk:
        return 2000 + int(mk.group(1))
    return None


def _extract_program_code_from_text(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"\b(DH_[A-Z0-9_]+_20\d{2})\b", text.upper())
    return m.group(1) if m else ""


def _extract_student_class(page_text: str) -> str:
    """Extract HCMUT student class code (e.g. MT25KH01, DD24TD1, CK23CD1) from MyBK page text."""
    if not page_text:
        return ""
    m = _STUDENT_CLASS_LABEL_RE.search(page_text)
    return m.group(1).strip().upper() if m else ""


def parse_mybk_ctdt_tables(page_text: str, tables: list[list[list[str]]]) -> dict[str, Any]:
    """Extract courses, grades, earned/required credits, GPA, and program metadata from MyBK CTĐT DOM."""
    program_name = ""
    m_prog = re.search(r"(?:Ngành|Chương trình đào tạo)\s*:\s*([^\n]+)", page_text)
    if m_prog:
        program_name = m_prog.group(1).strip()
    program_code = ""
    m_pcode = re.search(r"(?:Mã\s*CTĐT|Mã\s*chương trình)\s*:\s*([^\n]+)", page_text, re.IGNORECASE)
    if m_pcode:
        program_code = m_pcode.group(1).strip()
    if not program_code:
        program_code = _extract_program_code_from_text(program_name or page_text)
    faculty_name = ""
    m_fac = re.search(r"(?:Khoa|Đơn vị quản lý)\s*:\s*([^\n]+)", page_text)
    if m_fac:
        faculty_name = m_fac.group(1).strip()
    cohort_year: int | None = None
    m_coh = re.search(r"(?:Năm áp dụng|Khóa)\s*:\s*([^\n]+)", page_text, re.IGNORECASE)
    if m_coh:
        cohort_year = _parse_cohort_year_opt(m_coh.group(1))
    student_class = _extract_student_class(page_text)

    earned_credits: int | None = None
    total_credits_required = 0
    m_tc = re.search(
        r"(?:Số tín chỉ tích lũy|Tín chỉ tích lũy)\s*[:\-]?\s*(\d+)(?:\s*/\s*(\d+))?",
        page_text,
        re.IGNORECASE,
    )
    if m_tc:
        earned_credits = int(m_tc.group(1))
        if m_tc.group(2):
            total_credits_required = int(m_tc.group(2))
    if total_credits_required <= 0:
        m_tot = re.search(
            r"(?:Tổng số tín chỉ|Số tín chỉ yêu cầu|Tổng TC)\s*[:\-]?\s*(\d{2,3})",
            page_text,
            re.IGNORECASE,
        )
        if m_tot:
            total_credits_required = int(m_tot.group(1))

    gpa_4: float | None = None
    gpa_10: float | None = None
    m_gpa4 = re.search(
        r"(?:Điểm TBTL hệ 4|Điểm TB tích lũy \(hệ 4\)|GPA)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)",
        page_text,
        re.IGNORECASE,
    )
    if m_gpa4:
        gpa_4 = float(m_gpa4.group(1).replace(",", "."))
    m_gpa10 = re.search(
        r"(?:Điểm TBTL hệ 10|Điểm TB tích lũy \(hệ 10\)|ĐTB tích lũy)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)",
        page_text,
        re.IGNORECASE,
    )
    if m_gpa10:
        gpa_10 = float(m_gpa10.group(1).replace(",", "."))

    courses: dict[str, WorkspaceCourse] = {}
    grades: dict[str, Grade] = {}

    header_noise = {"stt", "mã môn học", "mã mh", "tên môn học", "điểm số", "điểm chữ", "tín chỉ"}
    for table in tables:
        current_catalog = ""
        for row in table:
            non_empty = [c.strip() for c in row if c.strip()]
            if not non_empty:
                continue
            code_idx = -1
            code = ""
            if len(row) >= 3:
                for idx, cell in enumerate(row[:4]):
                    m = _CTDT_OR_GRADE_CODE_RE.fullmatch(cell.strip().upper())
                    if m:
                        code_idx = idx
                        code = m.group(1)
                        break
                if code_idx < 0:
                    for idx, cell in enumerate(row[:4]):
                        m = _CTDT_OR_GRADE_CODE_RE.search(cell.strip().upper())
                        if m:
                            code_idx = idx
                            code = m.group(1)
                            break
            if code_idx < 0:
                first_cell = non_empty[0]
                first_low = first_cell.lower()
                row_low = " ".join(non_empty).lower()
                is_col_header = first_low in header_noise or (
                    "mã môn học" in row_low and "tên môn học" in row_low
                )
                if (
                    not is_col_header
                    and len(first_cell) >= 2
                    and not re.fullmatch(r"[\d\s./\-–]+", first_cell)
                    and (
                        "khối kiến thức" in row_low
                        or any(re.fullmatch(r"\d+\s*/\s*\d+", c) for c in non_empty[1:])
                        or len(non_empty) <= 4
                    )
                ):
                    current_catalog = first_cell
                continue
            name = row[code_idx + 1].strip() if code_idx + 1 < len(row) else code
            # Inspect remaining cells for score, letter grade, credits
            tail = [c.strip() for c in row[code_idx + 2 :]]
            score_raw: str | None = None
            letter_raw: str | None = None
            credits_val = 0

            # Standard MyBK CTĐT row order after (Mã MH, Tên MH): [Điểm số, Điểm chữ, Số TC, ...]
            # Handle both 3-col and 4+ col tables gracefully.
            for cell in tail:
                up = unicodedata.normalize("NFC", cell).upper()
                if up in {
                    "A+",
                    "A",
                    "B+",
                    "B",
                    "C+",
                    "C",
                    "D+",
                    "D",
                    "F",
                    "MT",
                    "DT",
                    "M",
                    "MIỄN",
                    "MIEN",
                    "Đ",
                    "ĐẠT",
                    "DAT",
                    "KD",
                    "KĐ",
                    "RT",
                    "CH",
                    "CT",
                    "V",
                    "VT",
                }:
                    if letter_raw is None:
                        letter_raw = up
                elif re.fullmatch(r"\d+(?:[.,]\d+)?", cell):
                    num = float(cell.replace(",", "."))
                    # Credits are small integers (0..12), usually the last numeric column;
                    # special codes 12/21 or decimal scores are grades.
                    if score_raw is None and (
                        "." in cell or "," in cell or num in {12.0, 21.0, 13.0, 15.0, 17.0}
                    ):
                        score_raw = cell
                    elif cell.isdigit() and 0 <= int(cell) <= 12:
                        credits_val = int(cell)
                    elif score_raw is None:
                        score_raw = cell

            # If exact MyBK format: [score, letter, credits] where score is integer e.g. '6' and credits '4'
            if len(tail) >= 3 and tail[2].isdigit() and 0 <= int(tail[2]) <= 12:
                credits_val = int(tail[2])
                if tail[0] not in {"", "--", "-"}:
                    score_raw = tail[0]
                if tail[1] not in {"", "--", "-"}:
                    letter_raw = tail[1].upper()

            prev = courses.get(code)
            if prev is not None:
                merged_name = prev.name if len(prev.name) >= len(name or "") else (name or code)
                merged_credits = credits_val if credits_val > 0 else prev.credits
                merged_catalog = prev.catalog or current_catalog
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=merged_name or code,
                    credits=merged_credits,
                    catalog=merged_catalog,
                )
            else:
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=name or code,
                    credits=credits_val,
                    catalog=current_catalog,
                )
            if score_raw is not None or letter_raw is not None:
                try:
                    lt_n, sc_n = normalize_mybk_grade(letter_raw, score_raw)
                    if lt_n is not None or sc_n is not None:
                        prev_g = grades.get(code)
                        if prev_g is None:
                            grades[code] = Grade(
                                code=code, letter=lt_n, score=sc_n, attempted=True, attempts=1
                            )
                        else:
                            is_distinct_attempt = (prev_g.letter or "") != (
                                lt_n or ""
                            ) or prev_g.score != sc_n
                            next_attempts = prev_g.attempts + (1 if is_distinct_attempt else 0)
                            grades[code] = _merge_best_grade(
                                prev_g, code, lt_n, sc_n, attempts=next_attempts
                            )
                except ValueError:
                    pass

    return {
        "program_name": program_name,
        "program_code": program_code,
        "faculty_name": faculty_name,
        "cohort_year": cohort_year,
        "student_class": student_class,
        "earned_credits": earned_credits,
        "total_credits_required": total_credits_required,
        "gpa_4": gpa_4,
        "gpa_10": gpa_10,
        "courses": courses,
        "grades": grades,
    }


def parse_mybk_tkb_tables(page_text: str, tables: list[list[list[str]]]) -> dict[str, Any]:
    """Extract active-term courses, credits, active term code, and primary prefix from MyBK TKB."""
    student_class = _extract_student_class(page_text)
    active_term = ""
    m_cur = re.search(r"(20\d{2}[123])\s*-[^\n]*\(Hiện hành\)", page_text, re.IGNORECASE)
    if m_cur:
        active_term = m_cur.group(1)
    else:
        m_term = re.search(r"\b(20\d{2}[123]|HK\d{3})\b", page_text)
        if m_term:
            active_term = m_term.group(1)

    active_codes: list[str] = []
    active_courses: dict[str, tuple[str, int]] = {}
    prefixes: list[str] = []
    seen: set[str] = set()
    for table in tables:
        tc_col: int | None = None
        if table:
            for col_i, hdr in enumerate(table[0]):
                h_low = hdr.strip().lower()
                if h_low in {
                    "tc",
                    "số tc",
                    "so tc",
                    "tín chỉ",
                    "tin chi",
                    "số tín chỉ",
                    "so tin chi",
                } or ("tín chỉ" in h_low or "tin chi" in h_low or "số tc" in h_low):
                    tc_col = col_i
                    break
        for row in table:
            code_idx = -1
            code = ""
            for idx, cell in enumerate(row):
                m_code = _COURSE_CODE_RE.search(cell.upper())
                if m_code:
                    code_idx = idx
                    code = m_code.group(1)
                    break
            if not code:
                continue
            if code not in seen:
                seen.add(code)
                active_codes.append(code)
            name = (
                row[code_idx + 1].strip()
                if code_idx + 1 < len(row) and not row[code_idx + 1].strip().isdigit()
                else code
            )
            tc_val = 0
            if tc_col is not None and tc_col < len(row):
                raw_tc = row[tc_col].strip()
                if re.fullmatch(r"\d+(?:\.0+)?", raw_tc):
                    parsed_tc = int(float(raw_tc))
                    if 0 <= parsed_tc <= 12:
                        tc_val = parsed_tc
            elif code_idx + 2 < len(row):
                cand = row[code_idx + 2].strip()
                if cand.isdigit() and 0 <= int(cand) <= 10:
                    tc_val = int(cand)
            prev_pair = active_courses.get(code)
            if prev_pair is None or (prev_pair[1] == 0 and tc_val > 0):
                active_courses[code] = (name or code, tc_val)

            for cell in row:
                m_grp = re.fullmatch(
                    r"([A-Z]{1,2})\d{2}(?:_[A-Z]{1,2}\d{2})?", cell.strip().upper()
                )
                if m_grp:
                    prefixes.append(m_grp.group(1))

    detected_prefix = Counter(prefixes).most_common(1)[0][0] if prefixes else ""
    tkb_rows = parse_tkb_rows_from_tables(page_text, tables, semester_hint=active_term)
    return {
        "active_term": active_term,
        "student_class": student_class,
        "active": active_codes,
        "active_courses": active_courses,
        "detected_prefix": detected_prefix,
        "tkb_rows": tkb_rows,
    }


@dataclass
class ScanProgress:
    stage: str = "idle"
    percent: int = 0
    message: str = ""
    allowed_requests: int = 0
    blocked_requests: int = 0
    blocked_urls: list[str] = field(default_factory=list)
    student_name: str = field(default="", repr=False)
    queue_position: int = 0
    queue_total: int = 0
    queue_eta_seconds: int = 0
    partial_failed_codes: list[str] = field(default_factory=list)


@dataclass
class _InFlightSlot:
    event: threading.Event = field(default_factory=threading.Event)
    ok: bool = False
    value: Any = None


class _SingleFlightTTLCache:
    """Thread-safe bounded RAM TTL cache with single-flight coalescing, SWR, and negative caching.

    Strictly stores ONLY public non-PII DKMH payloads and always returns deep copies so no
    caller/session can mutate shared cached objects.
    """

    def __init__(self, *, max_entries: int = 1200) -> None:
        self._lock = threading.Lock()
        self._max_entries = max(1, int(max_entries))
        # key -> (fresh_exp, stale_exp, value, is_negative)
        self._store: OrderedDict[tuple[Any, ...], tuple[float, float, Any, bool]] = OrderedDict()
        self._inflight: dict[tuple[Any, ...], _InFlightSlot] = {}
        self._revalidating: set[tuple[Any, ...]] = set()
        self._swr_executor: ThreadPoolExecutor | None = None
        self._hits = 0
        self._misses = 0
        self._coalesced = 0
        self._stale_hits = 0

    def _evict_overflow_locked(self) -> None:
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    def _write_locked(
        self,
        key: tuple[Any, ...],
        val: Any,
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float = 0.0,
        negative_ttl_seconds: float = 0.0,
        preserve_non_empty: bool = False,
    ) -> bool:
        now = time.monotonic()
        is_non_empty = bool(val)
        if is_non_empty and ttl_seconds > 0.0:
            fresh_exp = now + ttl_seconds
            stale_exp = now + max(ttl_seconds, stale_ttl_seconds)
            self._store[key] = (fresh_exp, stale_exp, copy.deepcopy(val), False)
            self._store.move_to_end(key)
            self._evict_overflow_locked()
            return True
        if (not is_non_empty) and negative_ttl_seconds > 0.0:
            if preserve_non_empty:
                existing = self._store.get(key)
                if existing is not None and bool(existing[2]):
                    return False
            neg_exp = now + negative_ttl_seconds
            self._store[key] = (neg_exp, neg_exp, copy.deepcopy(val), True)
            self._store.move_to_end(key)
            self._evict_overflow_locked()
            return True
        return False

    def get(self, key: tuple[Any, ...]) -> tuple[bool, Any]:
        """Return ``(True, deepcopy(value))`` on a fresh hit, else ``(False, None)``."""
        with self._lock:
            now = time.monotonic()
            entry = self._store.get(key)
            if entry is None:
                return False, None
            fresh_exp, stale_exp, val, _is_neg = entry
            if now < fresh_exp:
                self._store.move_to_end(key)
                self._hits += 1
                return True, copy.deepcopy(val)
            if now >= stale_exp:
                self._store.pop(key, None)
            return False, None

    def put(
        self,
        key: tuple[Any, ...],
        val: Any,
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float = 0.0,
        negative_ttl_seconds: float = 0.0,
    ) -> bool:
        """Store ``val`` directly in the cache under ``key`` (respecting negative TTL)."""
        with self._lock:
            return self._write_locked(
                key,
                val,
                ttl_seconds=ttl_seconds,
                stale_ttl_seconds=stale_ttl_seconds,
                negative_ttl_seconds=negative_ttl_seconds,
            )

    def _get_swr_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._swr_executor is None:
                self._swr_executor = ThreadPoolExecutor(
                    max_workers=2,
                    thread_name_prefix="hcmut-dkmh-swr",
                )
            return self._swr_executor

    def _run_revalidate(
        self,
        key: tuple[Any, ...],
        fetch_fn: Callable[[], Any],
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float,
    ) -> tuple[bool, Any]:
        try:
            fresh_val = fetch_fn()
            with self._lock:
                stored_ok = self._write_locked(
                    key,
                    fresh_val,
                    ttl_seconds=ttl_seconds,
                    stale_ttl_seconds=stale_ttl_seconds,
                    negative_ttl_seconds=0.0,
                    preserve_non_empty=True,
                )
            return stored_ok, fresh_val
        finally:
            with self._lock:
                self._revalidating.discard(key)

    def _schedule_revalidate(
        self,
        key: tuple[Any, ...],
        fetch_fn: Callable[[], Any],
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float,
        revalidation_executor: ThreadPoolExecutor | None = None,
    ) -> Future[Any] | None:
        executor = (
            revalidation_executor if revalidation_executor is not None else self._get_swr_executor()
        )

        def _bg() -> None:
            try:
                self._run_revalidate(
                    key,
                    fetch_fn,
                    ttl_seconds=ttl_seconds,
                    stale_ttl_seconds=stale_ttl_seconds,
                )
            except Exception:
                logger.debug("Bounded SWR revalidation failed for key %r", key, exc_info=True)

        try:
            return executor.submit(_bg)
        except RuntimeError:
            with self._lock:
                self._revalidating.discard(key)
            return None

    def get_or_fetch(
        self,
        key: tuple[Any, ...],
        fetch_fn: Callable[[], Any],
        *,
        ttl_seconds: float,
        stale_ttl_seconds: float = 0.0,
        negative_ttl_seconds: float = 0.0,
        bypass_cache: bool = False,
        sync_revalidate: bool = False,
        revalidation_executor: ThreadPoolExecutor | None = None,
    ) -> tuple[Any, bool]:
        if ttl_seconds <= 0.0 and negative_ttl_seconds <= 0.0:
            return fetch_fn(), False

        my_slot: _InFlightSlot | None = None
        if not bypass_cache:
            while True:
                wait_slot: _InFlightSlot | None = None
                stale_hit_val: Any = None
                has_hit = False
                spawn_swr = False
                with self._lock:
                    now = time.monotonic()
                    entry = self._store.get(key)
                    if entry is not None:
                        fresh_exp, stale_exp, val, _is_neg = entry
                        if now < fresh_exp:
                            self._store.move_to_end(key)
                            self._hits += 1
                            hit_val = val
                            has_hit = True
                            break
                        if now < stale_exp:
                            self._store.move_to_end(key)
                            stale_hit_val = copy.deepcopy(val)
                            if key not in self._revalidating and key not in self._inflight:
                                self._revalidating.add(key)
                                spawn_swr = True
                            if not (sync_revalidate and spawn_swr):
                                self._hits += 1
                                self._stale_hits += 1
                            break
                        self._store.pop(key, None)
                    wait_slot = self._inflight.get(key)
                    if wait_slot is None:
                        my_slot = _InFlightSlot()
                        self._inflight[key] = my_slot
                        self._misses += 1
                        hit_val = None
                        break
                # Wait outside lock for leader to finish.
                finished = wait_slot.event.wait(timeout=20.0)
                if finished and wait_slot.ok:
                    with self._lock:
                        self._hits += 1
                        self._coalesced += 1
                    return copy.deepcopy(wait_slot.value), True
                # Leader failed, timed out, or returned uncacheable empty: run independently.
                with self._lock:
                    self._misses += 1
                hit_val = None
                my_slot = None
                break
            else:  # pragma: no cover - defensive
                hit_val = None
                has_hit = False
                stale_hit_val = None
                spawn_swr = False

            if stale_hit_val is not None:
                if spawn_swr:
                    if sync_revalidate:
                        try:
                            stored_ok, fresh_val = self._run_revalidate(
                                key,
                                fetch_fn,
                                ttl_seconds=ttl_seconds,
                                stale_ttl_seconds=stale_ttl_seconds,
                            )
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            logger.debug(
                                "Synchronous SWR revalidation failed for key %r",
                                key,
                                exc_info=True,
                            )
                            with self._lock:
                                self._hits += 1
                                self._stale_hits += 1
                            return stale_hit_val, True
                        except Exception:
                            logger.debug(
                                "Synchronous SWR revalidation failed for key %r",
                                key,
                                exc_info=True,
                            )
                            with self._lock:
                                self._hits += 1
                                self._stale_hits += 1
                            return stale_hit_val, True
                        if stored_ok:
                            with self._lock:
                                self._misses += 1
                            return fresh_val, False
                        with self._lock:
                            self._hits += 1
                            self._stale_hits += 1
                        return stale_hit_val, True
                    self._schedule_revalidate(
                        key,
                        fetch_fn,
                        ttl_seconds=ttl_seconds,
                        stale_ttl_seconds=stale_ttl_seconds,
                        revalidation_executor=revalidation_executor,
                    )
                return stale_hit_val, True
            if has_hit:
                return copy.deepcopy(hit_val), True
        else:
            with self._lock:
                self._misses += 1

        try:
            val = fetch_fn()
        except Exception:
            if my_slot is not None:
                with self._lock:
                    if self._inflight.get(key) is my_slot:
                        self._inflight.pop(key, None)
                my_slot.event.set()
            raise

        with self._lock:
            stored_ok = self._write_locked(
                key,
                val,
                ttl_seconds=ttl_seconds,
                stale_ttl_seconds=stale_ttl_seconds,
                negative_ttl_seconds=negative_ttl_seconds,
            )
            if my_slot is not None:
                my_slot.ok = stored_ok
                my_slot.value = copy.deepcopy(val) if stored_ok else None
                if self._inflight.get(key) is my_slot:
                    self._inflight.pop(key, None)
        if my_slot is not None:
            my_slot.event.set()
        return val, False

    def stats(self) -> dict[str, int]:
        with self._lock:
            now = time.monotonic()
            expired_keys = [k for k, (_fe, se, _v, _n) in self._store.items() if now >= se]
            for k in expired_keys:
                self._store.pop(k, None)
            neg_count = sum(1 for _fe, _se, _v, is_neg in self._store.values() if is_neg)
            return {
                "entries": len(self._store),
                "hits": self._hits,
                "misses": self._misses,
                "coalesced": self._coalesced,
                "stale_hits": self._stale_hits,
                "negative_entries": neg_count,
                "inflight": len(self._inflight),
            }

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._revalidating.clear()
            self._hits = 0
            self._misses = 0
            self._coalesced = 0
            self._stale_hits = 0


_SHARED_DKMH_CACHE = _SingleFlightTTLCache(max_entries=1200)
_SHARED_DKMH_META_CACHE = _SingleFlightTTLCache(max_entries=600)
_SHARED_MONHOC_ID_CACHE = _SingleFlightTTLCache(max_entries=3000)


class _AimdConcurrencyController:
    """Thread-safe AIMD concurrency limiter with jittered cooldown on transient MyBK congestion."""

    def __init__(
        self,
        *,
        initial_limit: int = 3,
        min_limit: int = 1,
        max_limit: int | None = None,
        recover_after: int = 6,
        base_cooldown: float = 0.25,
        max_cooldown: float = 2.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._cond = threading.Condition()
        self._min_limit = max(1, int(min_limit))
        self._limit = max(self._min_limit, int(initial_limit))
        self._max_limit = max(self._limit, int(max_limit) if max_limit is not None else self._limit)
        self._recover_after = max(1, int(recover_after))
        self._base_cooldown = max(0.0, float(base_cooldown))
        self._max_cooldown = max(self._base_cooldown, float(max_cooldown))
        self._sleep_fn = sleep_fn
        self._in_flight = 0
        self._success_streak = 0
        self._congestion_count = 0
        self._cooldown_until = 0.0

    @property
    def current_limit(self) -> int:
        with self._cond:
            return self._limit

    @property
    def congestion_count(self) -> int:
        with self._cond:
            return self._congestion_count

    def on_congestion(self, *, cooldown_seconds: float | None = None) -> int:
        with self._cond:
            self._congestion_count += 1
            self._success_streak = 0
            self._limit = max(self._min_limit, self._limit // 2)
            if cooldown_seconds is not None:
                eff_cd = max(0.0, float(cooldown_seconds))
            elif self._base_cooldown > 0.0:
                cap = min(
                    self._max_cooldown,
                    self._base_cooldown * (2 ** min(3, self._congestion_count - 1)),
                )
                eff_cd = random.uniform(cap * 0.5, cap)
            else:
                eff_cd = 0.0
            if eff_cd > 0.0:
                self._cooldown_until = max(self._cooldown_until, time.monotonic() + eff_cd)
            self._cond.notify_all()
            return self._limit

    def on_success(self) -> int:
        with self._cond:
            self._success_streak += 1
            if self._success_streak >= self._recover_after:
                self._success_streak = 0
                if self._limit < self._max_limit:
                    self._limit += 1
                    self._cond.notify_all()
            return self._limit

    @contextmanager
    def slot(self) -> Generator[None]:
        while True:
            wait_cd = 0.0
            with self._cond:
                now = time.monotonic()
                if now < self._cooldown_until:
                    wait_cd = self._cooldown_until - now
                elif self._in_flight < self._limit:
                    self._in_flight += 1
                    break
                else:
                    self._cond.wait(timeout=0.2)
            if wait_cd > 0.0:
                self._sleep_fn(wait_cd)
        try:
            yield
        finally:
            with self._cond:
                self._in_flight = max(0, self._in_flight - 1)
                self._cond.notify_all()


def clear_shared_dkmh_cache() -> None:
    """Clear all process-wide RAM caches of public DKMH payloads, dots, and monHocId mappings."""
    _SHARED_DKMH_CACHE.clear()
    _SHARED_DKMH_META_CACHE.clear()
    _SHARED_MONHOC_ID_CACHE.clear()


def get_shared_dkmh_cache_stats() -> dict[str, int]:
    """Return zero-PII statistics for the shared public DKMH caches."""
    base = _SHARED_DKMH_CACHE.stats()
    base["meta_entries"] = _SHARED_DKMH_META_CACHE.stats()["entries"]
    base["monhoc_id_entries"] = _SHARED_MONHOC_ID_CACHE.stats()["entries"]
    return base


def _dkmh_cache_ttl_seconds(*, quick: bool = False) -> float:
    env_name = "HCMUT_DKMH_QUICK_CACHE_TTL_SECONDS" if quick else "HCMUT_DKMH_CACHE_TTL_SECONDS"
    default_val = 15.0 if quick else 90.0
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default_val
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default_val


_SESSION_EXPIRED_MSG = "SESSION_EXPIRED: Phiên MyBK đã hết hạn, vui lòng đăng nhập lại."


def _is_hcmut_cookie_domain(domain: str) -> bool:
    clean = domain.strip().lstrip(".").lower()
    return clean == "hcmut.edu.vn" or clean.endswith(".hcmut.edu.vn")


def has_valid_mybk_cookies(storage_state: Any, now: float | None = None) -> bool:
    """Return True if RAM storage_state contains at least one unexpired MyBK/HCMUT cookie."""
    if not isinstance(storage_state, dict):
        return False
    cookies = storage_state.get("cookies")
    if not isinstance(cookies, list) or not cookies:
        return False
    now_ts = time.time() if now is None else float(now)
    for item in cookies:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        expires = item.get("expires")
        if (
            isinstance(expires, (int, float))
            and not isinstance(expires, bool)
            and expires > 0
            and expires <= now_ts
        ):
            continue
        domain = item.get("domain")
        if isinstance(domain, str) and domain.strip() and not _is_hcmut_cookie_domain(domain):
            continue
        return True
    return False


def _cookiejar_from_storage_state(
    storage_state: dict[str, Any] | None,
    now: float | None = None,
) -> CookieJar:
    """Hydrate a RAM-only ``CookieJar`` from a Playwright ``storage_state`` dict."""
    jar = CookieJar()
    if not isinstance(storage_state, dict):
        return jar
    cookies = storage_state.get("cookies")
    if not isinstance(cookies, list):
        return jar
    now_ts = time.time() if now is None else float(now)
    for item in cookies:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        raw_exp = item.get("expires")
        expires_int: int | None = None
        discard = True
        if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) and raw_exp > 0:
            if raw_exp <= now_ts:
                continue
            expires_int = int(raw_exp)
            discard = False
        raw_domain = str(item.get("domain") or "").strip()
        if raw_domain and not _is_hcmut_cookie_domain(raw_domain):
            continue
        eff_domain = raw_domain or MYBK_HOST
        is_dot = eff_domain.startswith(".")
        path = str(item.get("path") or "/").strip() or "/"
        rest: dict[str, str] = {"HttpOnly": ""} if item.get("httpOnly") else {}
        ck = Cookie(
            version=0,
            name=name,
            value=value,
            port=None,
            port_specified=False,
            domain=eff_domain,
            domain_specified=is_dot,
            domain_initial_dot=is_dot,
            path=path,
            path_specified=True,
            secure=bool(item.get("secure", False)),
            expires=expires_int,
            discard=discard,
            comment=None,
            comment_url=None,
            rest=rest,
            rfc2109=False,
        )
        jar.set_cookie(ck)
    return jar


def _merge_cookiejar_into_storage_state(
    base_state: dict[str, Any] | None,
    jar: CookieJar,
    now: float | None = None,
) -> dict[str, Any]:
    """Merge refreshed cookies from a RAM ``CookieJar`` back into a Playwright storage_state dict."""
    now_ts = time.time() if now is None else float(now)
    origins: list[Any] = []
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}

    if isinstance(base_state, dict):
        raw_origins = base_state.get("origins")
        if isinstance(raw_origins, list):
            origins = list(raw_origins)
        raw_cookies = base_state.get("cookies")
        if isinstance(raw_cookies, list):
            for item in raw_cookies:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                value = item.get("value")
                if not isinstance(name, str) or not name.strip():
                    continue
                if not isinstance(value, str) or not value.strip():
                    continue
                exp = item.get("expires")
                if (
                    isinstance(exp, (int, float))
                    and not isinstance(exp, bool)
                    and exp > 0
                    and exp <= now_ts
                ):
                    continue
                raw_dom = str(item.get("domain") or "").strip()
                if raw_dom and not _is_hcmut_cookie_domain(raw_dom):
                    continue
                key = (raw_dom or MYBK_HOST, str(item.get("path") or "/") or "/", name)
                merged[key] = dict(item)

    for ck in jar:
        dom = ck.domain or MYBK_HOST
        if not _is_hcmut_cookie_domain(dom):
            continue
        path = ck.path or "/"
        key = (dom, path, ck.name)
        if ck.expires is not None and ck.expires > 0 and ck.expires <= now_ts:
            merged.pop(key, None)
            continue
        if ck.value is None or not str(ck.value).strip():
            merged.pop(key, None)
            continue
        prev = merged.get(key, {})
        http_only = bool(ck.has_nonstandard_attr("HttpOnly") or prev.get("httpOnly", False))
        merged[key] = {
            "name": ck.name,
            "value": str(ck.value),
            "domain": dom,
            "path": path,
            "expires": float(ck.expires) if (ck.expires is not None and ck.expires > 0) else -1,
            "httpOnly": http_only,
            "secure": bool(ck.secure),
            "sameSite": prev.get("sameSite", "Lax"),
        }

    return {"cookies": list(merged.values()), "origins": origins}


def sanitize_playwright_storage_state(
    storage_state: dict[str, Any] | None,
    now: float | None = None,
) -> dict[str, Any]:
    """Normalize a RAM storage_state dict so Playwright ``new_context`` accepts every cookie safely."""
    if not isinstance(storage_state, dict):
        return {"cookies": [], "origins": []}
    now_ts = time.time() if now is None else float(now)
    raw_origins = storage_state.get("origins")
    origins: list[Any] = list(raw_origins) if isinstance(raw_origins, list) else []
    raw_cookies = storage_state.get("cookies")
    if not isinstance(raw_cookies, list):
        return {"cookies": [], "origins": origins}

    clean_cookies: list[dict[str, Any]] = []
    valid_same_site = {"Strict", "Lax", "None"}
    for item in raw_cookies:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        raw_dom = str(item.get("domain") or "").strip()
        if raw_dom and not _is_hcmut_cookie_domain(raw_dom):
            continue
        dom = raw_dom or MYBK_HOST
        path = str(item.get("path") or "").strip() or "/"
        raw_exp = item.get("expires")
        if isinstance(raw_exp, (int, float)) and not isinstance(raw_exp, bool) and raw_exp > 0:
            if raw_exp <= now_ts:
                continue
            expires: float | int = float(raw_exp)
        else:
            expires = -1
        raw_same_site = item.get("sameSite")
        same_site = (
            raw_same_site
            if isinstance(raw_same_site, str) and raw_same_site in valid_same_site
            else "Lax"
        )
        clean_cookies.append(
            {
                "name": name.strip(),
                "value": value,
                "domain": dom,
                "path": path,
                "expires": expires,
                "httpOnly": bool(item.get("httpOnly", False)),
                "secure": bool(item.get("secure", False)),
                "sameSite": same_site,
            }
        )
    return {"cookies": clean_cookies, "origins": origins}


def _is_http_client_request_allowed(method: str, url: str) -> bool:
    """Strict read-only gate for the stdlib HTTP client (exact positive allowlist)."""
    if not is_request_allowed_readonly(method, url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    m = method.upper()
    clean_path = _normalize_and_validate_path(parts.path)
    if clean_path is None:
        return False
    low_path = clean_path.lower()
    if host == SSO_HOST:
        if clean_path == "/cas/login" and m in {"GET", "POST"}:
            return True
        return m == "GET" and clean_path.startswith("/cas/")
    if host != MYBK_HOST:
        return False
    if "/dkmh/" in low_path or low_path.startswith("/dkmh"):
        if m == "GET":
            return clean_path in ALLOWED_DKMH_GET
        if m == "POST":
            return clean_path in ALLOWED_DKMH_POST
        return False
    if clean_path == "/app" or clean_path.startswith("/app/"):
        if m != "GET":
            return False
        return not any(kw in low_path for kw in _SPA_MUTATION_KEYWORDS)
    if clean_path == "/my/homeSSO.action":
        return m == "GET"
    if clean_path.startswith("/api/"):
        if m == "GET":
            return clean_path in ALLOWED_MYBK_API_GET
        if m == "POST":
            return clean_path in ALLOWED_MYBK_API_POST
        return False
    return False


def _is_sso_login_response(final_url: str, html: str, status: int = 200) -> bool:
    """Return True if an HTTP or fetch response indicates CAS/MyBK session expiry."""
    if status in {401, 403}:
        return True
    try:
        host = urlsplit(final_url).netloc.lower()
    except ValueError:
        host = ""
    if host == SSO_HOST or SSO_HOST in host:
        return True
    low = html.lower()
    if "/cas/login" in low and (
        'name="password"' in low or "name='password'" in low or 'id="fm1"' in low
    ):
        return True
    return ('name="username"' in low or "name='username'" in low) and (
        'name="password"' in low or "name='password'" in low
    )


def _decompress_http_body(raw: bytes, content_encoding: str) -> bytes:
    """Decompress gzip/deflate HTTP response bodies transparently."""
    enc = content_encoding.strip().lower()
    if not raw or not enc:
        return raw
    if "gzip" in enc:
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if "deflate" in enc:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                return raw
    return raw


class _ThreadSafeCookieProcessor(HTTPCookieProcessor):
    """Serialize stdlib ``CookieJar`` access across concurrent HTTP worker threads."""

    def __init__(
        self,
        cookiejar: CookieJar | None = None,
        *,
        lock: threading.RLock | None = None,
    ) -> None:
        super().__init__(cookiejar)
        self._lock = lock or threading.RLock()

    def http_request(self, request: Request) -> Request:
        with self._lock:
            return super().http_request(request)

    def http_response(self, request: Request, response: Any) -> Any:
        with self._lock:
            return super().http_response(request, response)

    https_request = http_request
    https_response = http_response


class _KeepAliveHTTPSHandler(HTTPSHandler):
    """Per-thread persistent HTTP/1.1 keep-alive HTTPS handler with gzip & stale retry."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        context: ssl.SSLContext | None = None,
    ) -> None:
        ctx = context if context is not None else ssl.create_default_context()
        super().__init__(context=ctx)
        self._ssl_context = ctx
        self._default_timeout = timeout
        self._local = threading.local()
        self._all_lock = threading.Lock()
        self._all_conns: set[HTTPSConnection] = set()

    def _pool(self) -> dict[tuple[str, int], HTTPSConnection]:
        pool: dict[tuple[str, int], HTTPSConnection] | None = getattr(self._local, "pool", None)
        if pool is None:
            pool = {}
            self._local.pool = pool
        return pool

    def _acquire_conn(self, host: str, port: int, timeout: float) -> tuple[HTTPSConnection, bool]:
        pool = self._pool()
        key = (host, port)
        conn = pool.get(key)
        if conn is not None:
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
            return conn, True
        conn = HTTPSConnection(host, port, timeout=timeout, context=self._ssl_context)
        pool[key] = conn
        with self._all_lock:
            self._all_conns.add(conn)
        return conn, False

    def _discard_conn(self, key: tuple[str, int], conn: HTTPSConnection) -> None:
        pool = self._pool()
        if pool.get(key) is conn:
            pool.pop(key, None)
        with self._all_lock:
            self._all_conns.discard(conn)
        try:
            conn.close()
        except OSError:
            pass

    def close(self) -> None:
        """Close all persistent HTTPS connections opened across worker threads."""
        with self._all_lock:
            conns = list(self._all_conns)
            self._all_conns.clear()
        pool: dict[tuple[str, int], HTTPSConnection] | None = getattr(self._local, "pool", None)
        if pool is not None:
            pool.clear()
        for conn in conns:
            try:
                conn.close()
            except OSError:
                pass

    def https_open(self, req: Request) -> Any:
        parts = urlsplit(req.full_url)
        host = parts.hostname or ""
        port = parts.port or 443
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        method = req.get_method().upper()
        body = req.data
        raw_timeout = getattr(req, "timeout", None)
        timeout = (
            float(raw_timeout)
            if isinstance(raw_timeout, (int, float)) and raw_timeout > 0
            else self._default_timeout
        )

        hdrs: dict[str, str] = {}
        lower_keys: set[str] = set()
        for k, v in req.header_items():
            kl = k.lower()
            if kl == "host":
                continue
            hdrs[k] = v
            lower_keys.add(kl)
        if "connection" not in lower_keys:
            hdrs["Connection"] = "keep-alive"
        if "accept-encoding" not in lower_keys:
            hdrs["Accept-Encoding"] = "gzip, deflate"

        key = (host, port)
        last_exc: Exception | None = None
        for attempt in range(2):
            conn, reused = self._acquire_conn(host, port, timeout)
            try:
                conn.request(method, target, body=body, headers=hdrs)
                r = conn.getresponse()
                raw_bytes = r.read()
                ce = str(r.getheader("Content-Encoding") or "")
                body_bytes = _decompress_http_body(raw_bytes, ce)
                resp_headers = HTTPMessage()
                for hk, hv in r.getheaders():
                    hkl = hk.lower()
                    if ce and hkl in {"content-encoding", "content-length"}:
                        continue
                    resp_headers.add_header(hk, hv)
                if ce:
                    resp_headers["Content-Length"] = str(len(body_bytes))
                conn_hdr = str(r.getheader("Connection") or "").lower()
                if r.will_close or "close" in conn_hdr:
                    self._discard_conn(key, conn)
                resp: Any = addinfourl(
                    io.BytesIO(body_bytes),
                    resp_headers,
                    req.full_url,
                    code=r.status,
                )
                resp.msg = r.reason
                return resp
            except (
                RemoteDisconnected,
                BadStatusLine,
                CannotSendRequest,
                ConnectionResetError,
                BrokenPipeError,
            ) as exc:
                self._discard_conn(key, conn)
                last_exc = exc
                if attempt == 0 and reused:
                    continue
                raise URLError(exc) from exc
            except (HTTPException, OSError) as exc:
                self._discard_conn(key, conn)
                raise URLError(exc) from exc
        raise URLError(last_exc or "HTTPS request failed")


def _upgrade_safe_mybk_app_http_url(method: str, url: str) -> str | None:
    """Return an ``https://`` URL if ``url`` is a safe read-only MyBK ``/app/`` or ``/my/homeSSO.action`` HTTP GET."""
    if method.upper() != "GET":
        return None
    if not isinstance(url, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return None
    try:
        res_parts = urlsplit(url)
    except ValueError:
        return None
    if res_parts.scheme != "http":
        return None
    res_hostname = (res_parts.hostname or "").lower()
    res_port = res_parts.port
    res_clean_path = _normalize_and_validate_path(res_parts.path)
    if res_clean_path is None:
        return None
    low_path = res_clean_path.lower()
    if "/dkmh/" in low_path or low_path.startswith("/dkmh"):
        return None
    is_safe_app_get = (res_clean_path == "/app" or res_clean_path.startswith("/app/")) and not any(
        kw in low_path for kw in _SPA_MUTATION_KEYWORDS
    )
    is_my_sso_get = res_clean_path == "/my/homeSSO.action"
    if res_hostname == MYBK_HOST and res_port in (None, 80) and (is_safe_app_get or is_my_sso_get):
        return urlunsplit(("https", MYBK_HOST, res_parts.path, res_parts.query, res_parts.fragment))
    return None


class _ReadOnlyRedirectHandler(HTTPRedirectHandler):
    """Redirect handler that enforces the strict read-only MyBK/CAS policy on every hop."""

    def __init__(
        self,
        prog: ScanProgress | None = None,
        *,
        lock: threading.RLock | None = None,
    ) -> None:
        super().__init__()
        self.prog = prog
        self._lock = lock or threading.RLock()

    def _record_blocked(self, method: str, url: str) -> None:
        if self.prog is None:
            return
        safe_path = _sanitize_path_for_log(url)
        with self._lock:
            self.prog.blocked_requests += 1
            if len(self.prog.blocked_urls) < 25:
                self.prog.blocked_urls.append(f"{method} {safe_path}")

    def _record_allowed(self, url: str) -> None:
        if self.prog is None:
            return
        try:
            clean_p = urlsplit(url).path.split(";", 1)[0]
        except ValueError:
            clean_p = ""
        if clean_p.endswith(".action"):
            with self._lock:
                self.prog.allowed_requests += 1

    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> Request | None:
        resolved = urljoin(req.full_url, newurl)
        orig_method = req.get_method().upper()
        next_method = "GET" if code in (301, 302, 303) else orig_method
        # MyBK Spring Boot behind TLS-terminating reverse proxy can emit
        # 302 Location: http://mybk.hcmut.edu.vn[:80]/app/... or /my/homeSSO.action —
        # upgrade strictly to HTTPS (stripping :80) so zero plaintext traffic is ever sent
        # while /dkmh/ downgrades, POST /app/*, mutations, and third-party hosts stay blocked.
        upgraded = _upgrade_safe_mybk_app_http_url(next_method, resolved)
        if upgraded is not None:
            resolved = upgraded
        if not _is_http_client_request_allowed(next_method, resolved):
            self._record_blocked(next_method, resolved)
            raise ValueError(
                f"Chặn chuyển hướng ngoài danh mục chỉ đọc: {next_method} {_sanitize_url_for_log(resolved)}"
            )

        new_req = super().redirect_request(req, fp, code, msg, headers, resolved)
        if new_req is None:
            return None
        actual_method = new_req.get_method().upper()
        actual_url = new_req.full_url
        if not _is_http_client_request_allowed(actual_method, actual_url):
            self._record_blocked(actual_method, actual_url)
            raise ValueError(
                f"Chặn chuyển hướng ngoài danh mục chỉ đọc: {actual_method} {_sanitize_url_for_log(actual_url)}"
            )
        self._record_allowed(actual_url)
        return new_req


class _ReadOnlyHttpClient:
    """Guarded stdlib urllib HTTP client enforcing the exact MyBK read-only allowlist."""

    def __init__(
        self,
        storage_state: dict[str, Any] | None,
        *,
        prog: ScanProgress | None = None,
        timeout: float = 15.0,
        opener: Any | None = None,
    ) -> None:
        self.base_state = storage_state
        self.prog = prog
        self.timeout = timeout
        self.jar = _cookiejar_from_storage_state(storage_state)
        self._cookie_lock = threading.RLock()
        self._prog_lock = threading.RLock()
        self._opener_lock = threading.RLock()
        self.redirect_handler = _ReadOnlyRedirectHandler(prog=prog, lock=self._prog_lock)
        self._tls = threading.local()
        self._keep_alive_handler: _KeepAliveHTTPSHandler | None = None
        if opener is not None:
            self._opener = opener
            self._default_opener: Any | None = None
        else:
            self._keep_alive_handler = _KeepAliveHTTPSHandler(timeout=timeout)
            self._opener = build_opener(
                _ThreadSafeCookieProcessor(self.jar, lock=self._cookie_lock),
                self.redirect_handler,
                self._keep_alive_handler,
            )
            self._default_opener = self._opener

    @property
    def last_api_code(self) -> str:
        return str(getattr(self._tls, "last_api_code", ""))

    @last_api_code.setter
    def last_api_code(self, value: str) -> None:
        self._tls.last_api_code = value

    @property
    def is_custom_opener(self) -> bool:
        """True when a test/custom opener was injected or monkeypatched onto the client."""
        return self._default_opener is None or self._opener is not self._default_opener

    def close(self) -> None:
        if self._keep_alive_handler is not None:
            self._keep_alive_handler.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _check_allowed(self, method: str, url: str) -> None:
        if not _is_http_client_request_allowed(method, url):
            safe_loc = _sanitize_url_for_log(url)
            safe_path = _sanitize_path_for_log(url)
            if self.prog is not None:
                with self._prog_lock:
                    self.prog.blocked_requests += 1
                    if len(self.prog.blocked_urls) < 25:
                        self.prog.blocked_urls.append(f"{method.upper()} {safe_path}")
            raise ValueError(f"Chặn yêu cầu ngoài danh mục chỉ đọc: {method.upper()} {safe_loc}")

    def request(
        self,
        method: str,
        url: str,
        data: dict[str, str] | None = None,
        *,
        headers: dict[str, str] | None = None,
        body_bytes: bytes | None = None,
        as_ajax: bool = True,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        m = method.upper()
        self._check_allowed(m, url)
        req_headers: dict[str, str] = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        payload: bytes | None = body_bytes
        if m == "POST":
            if payload is None:
                payload = urlencode(data or {}).encode("utf-8")
                req_headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            if as_ajax:
                req_headers["X-Requested-With"] = "XMLHttpRequest"
                req_headers["Origin"] = f"https://{MYBK_HOST}"
                req_headers["Referer"] = URL_DKMH
        if headers:
            req_headers.update(headers)
        if self.prog is not None and urlsplit(url).path.split(";", 1)[0].endswith(".action"):
            with self._prog_lock:
                self.prog.allowed_requests += 1
        eff_timeout = self.timeout if timeout is None else float(timeout)
        req = Request(url, data=payload, headers=req_headers, method=m)
        if self.is_custom_opener:
            with self._opener_lock, self._opener.open(req, timeout=eff_timeout) as resp:
                raw = resp.read()
                final_url = str(getattr(resp, "url", None) or url)
                status = int(getattr(resp, "status", 200) or 200)
                ce = str(resp.headers.get("Content-Encoding", "") if resp.headers else "")
        else:
            with self._opener.open(req, timeout=eff_timeout) as resp:
                raw = resp.read()
                final_url = str(getattr(resp, "url", None) or url)
                status = int(getattr(resp, "status", 200) or 200)
                ce = str(resp.headers.get("Content-Encoding", "") if resp.headers else "")
        raw = _decompress_http_body(raw, ce)
        return status, final_url, raw.decode("utf-8", errors="replace")

    def get(self, url: str, *, timeout: float | None = None) -> tuple[int, str, str]:
        return self.request("GET", url, timeout=timeout)

    def post_dkmh(
        self,
        action: str,
        data: dict[str, str],
        *,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        return self.request(
            "POST", urljoin(URL_DKMH, action), data=data, as_ajax=True, timeout=timeout
        )

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        referer: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        """Submit a standard HTML form POST (e.g. CAS login) with browser-faithful headers."""
        parts = urlsplit(url)
        extra: dict[str, str] = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        if parts.scheme and parts.netloc:
            extra["Origin"] = f"{parts.scheme}://{parts.netloc}"
        if referer:
            extra["Referer"] = referer
        if headers:
            extra.update(headers)
        return self.request("POST", url, data=data, headers=extra, as_ajax=False)

    def request_json(
        self,
        method: str,
        url: str,
        *,
        bearer_token: str = "",
        body: Any = None,
    ) -> Any:
        """Call a read-only allowlisted MyBK JSON API endpoint and unwrap ``{code, data}``."""
        self.last_api_code = ""
        m = method.upper()
        req_headers: dict[str, str] = {
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://{MYBK_HOST}/app/",
        }
        if bearer_token:
            req_headers["Authorization"] = f"Bearer {bearer_token}"
        payload_bytes: bytes | None = None
        if m == "POST":
            if body is not None:
                payload_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
                req_headers["Content-Type"] = "application/json; charset=utf-8"
            else:
                payload_bytes = b""
            req_headers["Origin"] = f"https://{MYBK_HOST}"
        try:
            status, final_url, text = self.request(
                m,
                url,
                headers=req_headers,
                body_bytes=payload_bytes,
                as_ajax=False,
            )
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise ValueError(_SESSION_EXPIRED_MSG) from exc
            raise
        if _is_sso_login_response(final_url, text, status):
            raise ValueError(_SESSION_EXPIRED_MSG)
        stripped = text.strip()
        if not stripped:
            return None
        parsed = json.loads(stripped)
        if isinstance(parsed, dict) and "code" in parsed:
            code_str = str(parsed.get("code") or "").strip()
            self.last_api_code = code_str
            if code_str in {"401", "403"}:
                raise ValueError(_SESSION_EXPIRED_MSG)
            if code_str in {"200", "204"}:
                return parsed.get("data") if "data" in parsed else None
            return None
        return parsed

    def export_storage_state(self) -> dict[str, Any]:
        with self._cookie_lock:
            return _merge_cookiejar_into_storage_state(self.base_state, self.jar)


def _normalize_hcmut_username(raw: str) -> str:
    """Normalize a BKNetID username by stripping whitespace and trailing ``@hcmut.edu.vn``."""
    u = str(raw or "").strip()
    u = re.sub(r"@hcmut\.edu\.vn$", "", u, flags=re.IGNORECASE).strip()
    if "@" in u:
        raise RuntimeError(
            "Tài khoản MyBK dùng BKNetID (không nhập email ngoài @hcmut.edu.vn, vd: ten.nguyen123)."
        )
    return u


def _extract_cas_error_text(html_text: str) -> str:
    """Extract a concise, secret-free error message from a CAS HTML response."""
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    err_el = soup.select_one("#msg.errors, .errors, #msg, .alert-danger, .alert-error")
    if err_el is None:
        return ""
    cleaned = " ".join(err_el.get_text(" ", strip=True).split()).strip()
    return cleaned[:220]


def _cas_mssv_hint(norm_user: str) -> str:
    if re.fullmatch(r"\d{6,9}", norm_user):
        return " (Lưu ý: MyBK SSO dùng BKNetID như ten.nguyen123, không dùng MSSV)"
    return ""


def _clear_sso_session_cookies(http: _ReadOnlyHttpClient) -> None:
    """Remove stale ``sso.hcmut.edu.vn`` session cookies before a fresh CAS WebFlow retry."""
    with http._cookie_lock:
        to_remove: list[tuple[str, str, str]] = [
            (ck.domain, ck.path, ck.name)
            for ck in http.jar
            if ck.domain.lstrip(".").lower() == SSO_HOST
        ]
        for dom, path, name in to_remove:
            try:
                http.jar.clear(dom, path, name)
            except KeyError:
                pass


def _cas_login_via_http(
    http: _ReadOnlyHttpClient,
    *,
    username: str,
    password: str,
    service_url: str,
) -> tuple[int, str, str]:
    """Authenticate against HCMUT CAS SSO over pure HTTP (0 Playwright, RAM-only creds)."""
    form_data: dict[str, str] = {}
    norm_user = ""
    pw_buf = password
    try:
        norm_user = _normalize_hcmut_username(username)
        mssv_note = _cas_mssv_hint(norm_user)

        for attempt in range(2):
            try:
                status, final_url, html = http.get(service_url)
            except HTTPError as exc:
                if exc.code in {401, 403}:
                    raise ValueError(f"Cổng SSO HCMUT từ chối truy cập (HTTP {exc.code}).") from exc
                raise
            if not _is_sso_login_response(final_url, html, status):
                return status, final_url, html

            soup = BeautifulSoup(html, "html.parser")
            form = soup.find("form", id="fm1")
            if form is None:
                for cand in soup.find_all("form"):
                    if cand.find("input", attrs={"name": "password"}):
                        form = cand
                        break
            if form is None:
                form = soup.find("form")
            if form is None:
                raise ValueError(
                    "Đăng nhập SSO không thành công: không tìm thấy biểu mẫu đăng nhập CAS."
                )

            form_data.clear()
            for inp in form.find_all("input"):
                name = str(inp.get("name") or "").strip()
                if not name:
                    continue
                itype = str(inp.get("type") or "text").strip().lower()
                if itype in {"reset", "button", "image", "file"}:
                    continue
                if itype in {"checkbox", "radio"} and not inp.has_attr("checked"):
                    continue
                form_data[name] = str(inp.get("value") or "")

            form_data["username"] = norm_user
            form_data["password"] = pw_buf
            form_data.setdefault("_eventId", "submit")
            action_url = urljoin(final_url, str(form.get("action") or final_url))

            try:
                post_status, post_final_url, post_html = http.post_form(
                    action_url, form_data, referer=final_url
                )
            except HTTPError as exc:
                try:
                    raw_err = exc.read()
                    err_body = (
                        raw_err.decode("utf-8", errors="replace")
                        if isinstance(raw_err, (bytes, bytearray))
                        else str(raw_err or "")
                    )
                except (OSError, AttributeError, ValueError):
                    err_body = ""
                err_txt = _extract_cas_error_text(err_body)
                if exc.code == 403:
                    suffix = (
                        f": {err_txt}"
                        if err_txt
                        else " — thử lại sau hoặc dùng Đăng nhập bằng Edge trên máy cá nhân"
                    )
                    raise ValueError(f"Cổng SSO HCMUT từ chối yêu cầu (HTTP 403){suffix}.") from exc
                if exc.code == 401:
                    if err_txt:
                        raise ValueError(
                            f"Đăng nhập SSO không thành công (HTTP 401): {err_txt}{mssv_note}"
                        ) from exc
                    raise ValueError(
                        "Đăng nhập SSO không thành công (HTTP 401) — kiểm tra lại BKNetID/mật khẩu "
                        f"và tắt bộ gõ Tiếng Việt (Unikey){mssv_note}."
                    ) from exc
                if 400 <= exc.code < 600:
                    suffix = f": {err_txt}" if err_txt else ""
                    raise ValueError(f"Cổng SSO HCMUT trả về lỗi HTTP {exc.code}{suffix}.") from exc
                raise
            finally:
                form_data["username"] = ""
                form_data["password"] = ""
                form_data.clear()

            if not _is_sso_login_response(post_final_url, post_html, post_status):
                return post_status, post_final_url, post_html

            err_txt = _extract_cas_error_text(post_html)
            if err_txt:
                raise ValueError(f"Đăng nhập SSO không thành công: {err_txt}{mssv_note}")

            # Silent HTTP 200 Spring WebFlow reset without error message: refresh session & retry once.
            if attempt == 0:
                _clear_sso_session_cookies(http)
                continue

            raise ValueError(
                "Cổng SSO HCMUT đặt lại phiên đăng nhập (HTTP 200 không kèm thông báo lỗi) — "
                "hãy thử lại hoặc kiểm tra lại BKNetID/mật khẩu (tắt bộ gõ Tiếng Việt nếu cần)."
            )

        raise ValueError(
            "Cổng SSO HCMUT đặt lại phiên đăng nhập (HTTP 200 không kèm thông báo lỗi) — "
            "hãy thử lại hoặc kiểm tra lại BKNetID/mật khẩu (tắt bộ gõ Tiếng Việt nếu cần)."
        )
    finally:
        username = ""
        password = ""
        pw_buf = ""
        form_data["username"] = ""
        form_data["password"] = ""
        form_data.clear()


_JWT_PATTERN = r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
_HID_TOKEN_JS_RE = re.compile(
    rf"""(?:hid_Token|access_token)["']?\s*[:=]\s*["']({_JWT_PATTERN})["']"""
    rf"""|\bBearer\s+({_JWT_PATTERN})""",
    re.IGNORECASE,
)


def _extract_hid_token(html: str) -> str:
    """Extract JWT bearer token from MyBK ``/app/`` HTML ``hid_Token`` input or inline JS."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    inp = soup.find("input", id="hid_Token") or soup.find("input", attrs={"name": "hid_Token"})
    if inp is not None:
        val = str(inp.get("value") or "").strip()
        if val:
            return val
    m = re.search(
        r"""<input[^>]+(?:id|name)=["']hid_Token["'][^>]+value=["']([^"']+)["']""",
        html,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).strip()
    m_rev = re.search(
        r"""<input[^>]+value=["']([^"']+)["'][^>]+(?:id|name)=["']hid_Token["']""",
        html,
        re.IGNORECASE,
    )
    if m_rev:
        return m_rev.group(1).strip()
    m_js = _HID_TOKEN_JS_RE.search(html)
    if m_js:
        return (m_js.group(1) or m_js.group(2) or "").strip()
    return ""


def _post_mybk_api_json(
    http: _ReadOnlyHttpClient,
    url: str,
    *,
    bearer_token: str,
    student_code: str = "",
) -> Any:
    """POST a read-only MyBK API with JSON-encoded MSSV string body (falling back on 400/415) and 1 transient 5xx/timeout retry."""
    clean_mssv = student_code.strip()
    candidate_bodies: list[Any] = [clean_mssv, None, {}] if clean_mssv else [None, {}]

    def _call_with_transient_retry(body_val: Any) -> Any:
        for attempt in range(2):
            try:
                return http.request_json("POST", url, bearer_token=bearer_token, body=body_val)
            except HTTPError as exc:
                if exc.code >= 500 and attempt == 0:
                    if not http.is_custom_opener:
                        time.sleep(0.25)
                    continue
                raise
            except (URLError, TimeoutError):
                if attempt == 0:
                    if not http.is_custom_opener:
                        time.sleep(0.25)
                    continue
                raise
        return None

    last_4xx: HTTPError | None = None
    for idx, body_val in enumerate(candidate_bodies):
        try:
            return _call_with_transient_retry(body_val)
        except HTTPError as exc:
            if exc.code in {400, 415} and idx + 1 < len(candidate_bodies):
                last_4xx = exc
                continue
            raise
    if last_4xx is not None:
        raise last_4xx
    return None


def _extract_tables_from_html(html: str) -> tuple[str, list[list[list[str]]]]:
    """Extract normalized body text and all HTML tables from raw HTML via BeautifulSoup."""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)
    tables: list[list[list[str]]] = []
    for tbl in soup.find_all("table"):
        rows: list[list[str]] = []
        for tr in tbl.find_all("tr"):
            cells = [
                re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()
                for cell in tr.find_all(["td", "th"])
            ]
            if cells:
                rows.append(cells)
        if rows:
            tables.append(rows)
    return text, tables


def _parse_int_opt(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip()
    if not s:
        return None
    m = re.match(r"(\d+)(?:\.\d+)?(?:\s*/\s*\d+)?", s)
    return int(m.group(1)) if m else None


def _parse_float_opt(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", ".")
    if not s or s in {"--", "-", "N/A", "n/a"}:
        return None
    m = re.match(r"(\d+(?:\.\d+)?)(?:\s*/\s*\d+(?:\.\d+)?)?", s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _extract_student_profile_from_info(
    student_info: Any,
) -> tuple[str, str, str, str]:
    """Extract ``(student_id, student_code, student_class, major_name)`` from MyBK student info."""
    if not isinstance(student_info, dict):
        return "", "", "", ""
    raw_sid = student_info.get("id") or student_info.get("studentId") or student_info.get("svId")
    student_id = str(raw_sid).strip() if raw_sid is not None else ""
    student_code = str(
        student_info.get("code")
        or student_info.get("mssv")
        or student_info.get("maSv")
        or student_info.get("maSV")
        or student_info.get("studentCode")
        or ""
    ).strip()

    raw_class = (
        student_info.get("classCode") or student_info.get("maLop") or student_info.get("lop") or ""
    )
    if not str(raw_class).strip():
        nested_class = student_info.get("class")
        if isinstance(nested_class, dict):
            raw_class = nested_class.get("code") or nested_class.get("name") or ""
    if not str(raw_class).strip():
        nested_lop = student_info.get("lopHoc")
        if isinstance(nested_lop, dict):
            raw_class = nested_lop.get("maLop") or nested_lop.get("code") or ""
    student_class = str(raw_class).strip().upper()

    raw_major = student_info.get("majorName") or student_info.get("tenNganh") or ""
    if not str(raw_major).strip():
        nested_major = student_info.get("major")
        if isinstance(nested_major, dict):
            raw_major = nested_major.get("nameVi") or nested_major.get("name") or ""
    if not str(raw_major).strip():
        nested_nganh = student_info.get("nganh")
        if isinstance(nested_nganh, dict):
            raw_major = nested_nganh.get("tenNganh") or nested_nganh.get("name") or ""
    major_name = str(raw_major).strip()
    return student_id, student_code, student_class, major_name


def _extract_student_name_from_info(student_info: dict[str, Any]) -> str:
    """Extract sanitized display name from MyBK ``get-student-info`` (RAM-only, never MSSV)."""
    if not isinstance(student_info, dict):
        return ""

    def _clean(raw: Any) -> str:
        if raw is None or isinstance(raw, (bool, dict, list)):
            return ""
        text = str(raw)
        text = re.sub(r"<[^>]*>", " ", text)
        text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    last_name = _clean(student_info.get("lastName"))
    first_name = _clean(student_info.get("firstName"))
    if last_name or first_name:
        candidate = f"{last_name} {first_name}".strip()
    else:
        candidate = ""
        for key in ("fullName", "hoVaTen", "hoTen", "studentName", "name"):
            val = _clean(student_info.get(key))
            if val:
                candidate = val
                break

    if not candidate or re.fullmatch(r"\d+", candidate):
        return ""
    id_tokens = {
        _clean(student_info.get(k)).lower()
        for k in ("code", "mssv", "maSv", "maSV", "studentCode", "username", "userName")
        if _clean(student_info.get(k))
    }
    if candidate.lower() in id_tokens:
        return ""
    return candidate[:80].rstrip()


def _is_diem_dat_passed(val: Any) -> bool:
    """Return True strictly when MyBK ``diemdat`` / ``diemDat`` indicates passed (``1`` / ``"1"`` / True)."""
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val == 1
    return str(val or "").strip().lower() in {"1", "true", "dat", "đạt"}


_HCMUT_SPECIAL_SCORE_CODES: dict[float, str] = {
    12.0: "MT",
    13.0: "VT",
    17.0: "RT",
    21.0: "DT",
}


def _normalize_ctdt_api_grade(
    letter_val: Any,
    score_val: Any,
) -> tuple[str | None, float | None]:
    """Normalize MyBK CTĐT/grades JSON letter & score, guarding special codes > 10 (12/13/17/21)."""
    letter_str = str(letter_val).strip() if letter_val is not None else ""
    score_str = str(score_val).strip() if score_val is not None else ""
    if letter_str in {"", "--", "-", "N/A", "n/a"}:
        letter_str = ""
    if score_str in {"", "--", "-", "N/A", "n/a"}:
        score_str = ""
    if not letter_str and not score_str:
        return None, None

    canon_letter = canonicalize_mybk_grade_letter(letter_str)
    if score_str:
        try:
            num_score = float(score_str.replace(",", "."))
        except ValueError:
            num_score = None
        if num_score is not None and num_score > 10.0:
            mapped_letter = _HCMUT_SPECIAL_SCORE_CODES.get(num_score)
            clean_lt = (canon_letter or mapped_letter) if (canon_letter or mapped_letter) else None
            return clean_lt, None

    lt_n, sc_n = normalize_mybk_grade(letter_str or None, score_str or None)
    if sc_n is not None and sc_n > 10.0:
        sc_n = None
    return lt_n or None, sc_n


def _is_ctdt_sentinel_row(row: dict[str, Any]) -> bool:
    """Return True if a curriculum row is a MyBK status sentinel (``msg != 'done'`` with no course code)."""
    msg = str(row.get("msg") or "").strip().lower()
    if not msg or msg == "done":
        return False
    has_code = any(str(row.get(k) or "").strip() for k in ("mamonhoc", "maMonHoc", "ma_mh", "code"))
    return not has_code


def _flatten_grade_items(raw: Any) -> list[dict[str, Any]]:
    """Collect flat grade dicts from either a flat list or semester-nested MyBK grade JSON."""
    out: list[dict[str, Any]] = []

    def _walk(node: Any, inherited_hk: str) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item, inherited_hk)
            return
        if not isinstance(node, dict):
            return
        cur_hk = str(
            node.get("maHocKy") or node.get("mahocky") or node.get("hocKy") or inherited_hk
        ).strip()
        if any(k in node for k in ("maMonHoc", "mamonhoc", "ma_mh", "courseCode")):
            item_copy = dict(node)
            if cur_hk and "maHocKy" not in item_copy:
                item_copy["maHocKy"] = cur_hk
            out.append(item_copy)
            return
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v, cur_hk)

    _walk(raw, "")
    return out


def parse_mybk_ctdt_api_json(
    student_info: Any,
    ctdt_info: Any,
    ctdt_rows: Any,
    grade_rows: Any,
    grade_terms: Any = None,
) -> dict[str, Any]:
    """Parse MyBK ``/api/`` CTĐT & grades JSON into the same schema as ``parse_mybk_ctdt_tables``."""
    s_info = student_info if isinstance(student_info, dict) else {}
    c_info: dict[str, Any] = {}
    if isinstance(ctdt_info, dict):
        c_info = ctdt_info
    elif isinstance(ctdt_info, list) and ctdt_info and isinstance(ctdt_info[0], dict):
        c_info = ctdt_info[0]

    _, _, student_class, fallback_major = _extract_student_profile_from_info(s_info)
    program_code = str(
        c_info.get("mactdt") or c_info.get("maCtdt") or c_info.get("programCode") or ""
    ).strip()
    program_name = str(
        c_info.get("tenctdt")
        or c_info.get("tenCtdt")
        or c_info.get("programName")
        or program_code
        or fallback_major
        or ""
    ).strip()
    if not program_code:
        program_code = _extract_program_code_from_text(program_name)

    raw_fac = (
        c_info.get("tenkhoa")
        or c_info.get("tenKhoa")
        or c_info.get("facultyName")
        or s_info.get("facultyName")
        or s_info.get("tenKhoa")
        or ""
    )
    if not str(raw_fac).strip():
        nested_fac = s_info.get("faculty") or s_info.get("khoa")
        if isinstance(nested_fac, dict):
            raw_fac = (
                nested_fac.get("nameVi")
                or nested_fac.get("tenKhoa")
                or nested_fac.get("name")
                or ""
            )
    faculty_name = str(raw_fac).strip()

    cohort_year = _parse_cohort_year_opt(
        c_info.get("namapdung")
        if c_info.get("namapdung") is not None
        else (
            c_info.get("namApDung")
            or c_info.get("cohortYear")
            or s_info.get("cohortYear")
            or s_info.get("khoaHoc")
        )
    )

    raw_sotctl = (
        c_info.get("sotctl")
        if c_info.get("sotctl") is not None
        else (c_info.get("soTcTl") or c_info.get("earnedCredits"))
    )
    earned_credits, parsed_total_req = _parse_credit_pair(raw_sotctl)
    if parsed_total_req is None:
        for tot_key in (
            "tongtc",
            "tongTc",
            "tongSoTc",
            "tongSoTinChi",
            "soTcYeuCau",
            "soTinChiYeuCau",
            "totalCredits",
        ):
            if c_info.get(tot_key) is not None:
                parsed_total_req = _parse_int_opt(c_info.get(tot_key))
                if parsed_total_req is not None:
                    break
    total_credits_required = (
        parsed_total_req if (parsed_total_req is not None and parsed_total_req > 0) else 0
    )
    gpa_4 = _parse_float_opt(
        c_info.get("tbtlhe4")
        if c_info.get("tbtlhe4") is not None
        else (c_info.get("tbtlHe4") or c_info.get("gpa4"))
    )
    gpa_10 = _parse_float_opt(
        c_info.get("tbtlhe10")
        if c_info.get("tbtlhe10") is not None
        else (c_info.get("tbtlHe10") or c_info.get("gpa10"))
    )

    courses: dict[str, WorkspaceCourse] = {}
    grades: dict[str, Grade] = {}

    if isinstance(ctdt_rows, list):
        for row in ctdt_rows:
            if not isinstance(row, dict) or _is_ctdt_sentinel_row(row):
                continue
            raw_code = str(
                row.get("mamonhoc")
                or row.get("maMonHoc")
                or row.get("ma_mh")
                or row.get("code")
                or ""
            ).strip()
            m_code = _CTDT_OR_GRADE_CODE_RE.search(raw_code.upper())
            if not m_code:
                continue
            code = m_code.group(1)
            name = str(
                row.get("tenmonhoc")
                or row.get("tenMonHoc")
                or row.get("ten_mh")
                or row.get("name")
                or code
            ).strip()
            tc_parsed = _parse_int_opt(
                row.get("sotc")
                if row.get("sotc") is not None
                else (row.get("soTc") or row.get("soTinChi") or row.get("credits"))
            )
            credits_val = tc_parsed if (tc_parsed is not None and 0 <= tc_parsed <= 12) else 0
            catalog = str(
                row.get("tenkhoikienthuc")
                or row.get("tenKhoiKienThuc")
                or row.get("khoikienthuc")
                or row.get("catalog")
                or ""
            ).strip()
            mand_raw = row.get("khoikienthucbatbuoc")
            is_mand = bool(
                mand_raw is True
                or str(mand_raw or "").strip().lower() in {"1", "true", "bắt buộc", "bat buoc"}
            )

            prev = courses.get(code)
            if prev is not None:
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=prev.name if len(prev.name) >= len(name) else (name or code),
                    credits=credits_val if credits_val > 0 else prev.credits,
                    catalog=prev.catalog or catalog,
                    is_mandatory=prev.is_mandatory or is_mand,
                )
            else:
                courses[code] = WorkspaceCourse(
                    code=code,
                    name=name or code,
                    credits=credits_val,
                    catalog=catalog,
                    is_mandatory=is_mand,
                )

            letter_val = (
                row.get("diemchu") if row.get("diemchu") is not None else row.get("diemChu")
            )
            score_val = row.get("diemso") if row.get("diemso") is not None else row.get("diemSo")
            ctdt_diem_dat_raw = (
                row.get("diemdat") if row.get("diemdat") is not None else row.get("diemDat")
            )
            try:
                lt_n, sc_n = _normalize_ctdt_api_grade(letter_val, score_val)
                ctdt_synthesized_dt = (
                    lt_n is None and sc_n is None and _is_diem_dat_passed(ctdt_diem_dat_raw)
                )
                if ctdt_synthesized_dt:
                    lt_n = "DT"
                if lt_n is not None or sc_n is not None:
                    grades[code] = _merge_best_grade(
                        grades.get(code),
                        code,
                        lt_n,
                        sc_n,
                        synthesized_dt=ctdt_synthesized_dt,
                    )
            except ValueError:
                pass

    flat_grades = _flatten_grade_items(grade_rows)
    flat_grades.sort(key=lambda item: str(item.get("maHocKy") or item.get("mahocky") or ""))
    grade_row_attempt_keys: dict[str, set[tuple[str, str, float | None]]] = defaultdict(set)
    for row_idx, row in enumerate(flat_grades):
        raw_code = str(
            row.get("maMonHoc")
            or row.get("mamonhoc")
            or row.get("ma_mh")
            or row.get("courseCode")
            or ""
        ).strip()
        m_code = _CTDT_OR_GRADE_CODE_RE.search(raw_code.upper())
        if not m_code:
            continue
        code = m_code.group(1)
        name = str(
            row.get("tenMonHoc") or row.get("tenmonhoc") or row.get("ten_mh") or code
        ).strip()
        tc_parsed = _parse_int_opt(
            row.get("soTinChi") if row.get("soTinChi") is not None else row.get("sotc")
        )
        credits_val = tc_parsed if (tc_parsed is not None and 0 <= tc_parsed <= 12) else 0
        if code not in courses:
            courses[code] = WorkspaceCourse(
                code=code, name=name or code, credits=credits_val, outside_ctdt=True
            )
        elif courses[code].credits == 0 and credits_val > 0:
            courses[code] = courses[code].model_copy(update={"credits": credits_val})

        letter_val = row.get("diemChu") if row.get("diemChu") is not None else row.get("diemchu")
        score_val = row.get("diemSo") if row.get("diemSo") is not None else row.get("diemso")
        diem_dat_raw = row.get("diemDat") if row.get("diemDat") is not None else row.get("diemdat")
        diem_dat = _is_diem_dat_passed(diem_dat_raw)
        row_hk = str(row.get("maHocKy") or row.get("mahocky") or row.get("hocKy") or "").strip()
        try:
            lt_n, sc_n = _normalize_ctdt_api_grade(letter_val, score_val)
            synthesized_dt = lt_n is None and sc_n is None and diem_dat
            if synthesized_dt:
                lt_n = "DT"
            if lt_n is not None or sc_n is not None:
                attempt_key = (row_hk if row_hk else f"row:{row_idx}", lt_n or "", sc_n)
                grade_row_attempt_keys[code].add(attempt_key)
                next_attempts = max(1, len(grade_row_attempt_keys[code]))
                grades[code] = _merge_best_grade(
                    grades.get(code),
                    code,
                    lt_n,
                    sc_n,
                    synthesized_dt=synthesized_dt,
                    attempts=next_attempts,
                )
        except ValueError:
            pass

    # Fallback earned_credits / GPA from BANGDIEM_HOCKY term summaries (latest non-null term)
    term_items: list[dict[str, Any]] = []
    if isinstance(grade_terms, list):
        term_items = [x for x in grade_terms if isinstance(x, dict)]
    elif isinstance(grade_terms, dict):
        if any(
            k in grade_terms
            for k in (
                "soTCTLChung",
                "diemTBTLChung",
                "diemTBTLChungHe4",
                "maNamHocHocKy",
                "maHocKy",
            )
        ):
            term_items = [grade_terms]
        else:
            for v in grade_terms.values():
                if isinstance(v, list):
                    term_items.extend(x for x in v if isinstance(x, dict))
    term_items.sort(
        key=lambda item: str(
            item.get("maNamHocHocKy")
            or item.get("maHocKy")
            or item.get("mahocky")
            or item.get("hocKy")
            or ""
        ),
        reverse=True,
    )
    for term_row in term_items:
        if earned_credits is None:
            tctl_val = _parse_int_opt(
                term_row.get("soTCTLChung")
                if term_row.get("soTCTLChung") is not None
                else (term_row.get("sotctlchung") or term_row.get("soTcTlChung"))
            )
            if tctl_val is not None:
                earned_credits = tctl_val
        has_explicit_gpa4 = any(
            term_row.get(k) is not None
            for k in ("diemTBTLChungHe4", "diemTbtlChungHe4", "tbtlHe4", "tbtlhe4")
        )
        if gpa_4 is None and has_explicit_gpa4:
            for k4 in ("diemTBTLChungHe4", "diemTbtlChungHe4", "tbtlHe4", "tbtlhe4"):
                v4 = _parse_float_opt(term_row.get(k4))
                if v4 is not None:
                    gpa_4 = v4
                    break
        tbtl_chung = _parse_float_opt(
            term_row.get("diemTBTLChung")
            if term_row.get("diemTBTLChung") is not None
            else term_row.get("diemTbtlChung")
        )
        if tbtl_chung is not None and gpa_10 is None:
            gpa_10 = tbtl_chung

    return {
        "program_name": program_name,
        "program_code": program_code,
        "faculty_name": faculty_name,
        "cohort_year": cohort_year,
        "student_class": student_class,
        "earned_credits": earned_credits,
        "total_credits_required": total_credits_required,
        "gpa_4": gpa_4,
        "gpa_10": gpa_10,
        "courses": courses,
        "grades": grades,
    }


def parse_mybk_schedule_api_json(
    schedule_rows: Any,
    *,
    active_term: str = "",
    student_class: str = "",
) -> dict[str, Any]:
    """Parse MyBK ``/api/v1/student/schedule`` JSON into the same schema as ``parse_mybk_tkb_tables``."""
    raw_items: list[dict[str, Any]] = []
    if isinstance(schedule_rows, list):
        raw_items = [x for x in schedule_rows if isinstance(x, dict)]
    elif isinstance(schedule_rows, dict):
        for v in schedule_rows.values():
            if isinstance(v, list):
                raw_items.extend(x for x in v if isinstance(x, dict))

    normalized: list[dict[str, Any]] = []
    prefixes: list[str] = []
    for item in raw_items:
        raw_subj = item.get("subject")
        subj: dict[str, Any] = raw_subj if isinstance(raw_subj, dict) else {}
        code = str(
            subj.get("code")
            or item.get("maMonHoc")
            or item.get("subjectCode")
            or item.get("code")
            or ""
        ).strip()
        name = str(
            subj.get("nameVi")
            or subj.get("name")
            or item.get("tenMonHoc")
            or item.get("subjectName")
            or code
        ).strip()
        credits_raw = (
            subj.get("numOfCredits")
            if subj.get("numOfCredits") is not None
            else (item.get("soTinChi") if item.get("soTinChi") is not None else item.get("credits"))
        )
        group = str(
            item.get("classGroup")
            or item.get("group")
            or item.get("nhomTo")
            or item.get("nhom")
            or ""
        ).strip()
        m_grp = re.fullmatch(r"([A-Z]{1,2})\d{2}(?:_[A-Z]{1,2}\d{2})?", group.upper())
        if m_grp:
            prefixes.append(m_grp.group(1))

        day_val = (
            item.get("dayOfWeek")
            if item.get("dayOfWeek") is not None
            else (item.get("thu") if item.get("thu") is not None else item.get("weekday"))
        )
        start_time = str(item.get("startTime") or "").strip()
        end_time = str(item.get("endTime") or "").strip()
        gio_hoc = (
            f"{start_time} - {end_time}"
            if (start_time and end_time)
            else str(item.get("gioHoc") or item.get("time") or "").strip()
        )
        start_lesson = _parse_int_opt(item.get("startLesson"))
        num_lesson = _parse_int_opt(item.get("numOfLesson"))
        if start_lesson is not None and num_lesson is not None and num_lesson > 0:
            tiet = f"{start_lesson}-{start_lesson + num_lesson - 1}"
        else:
            tiet = str(item.get("tiet") or item.get("periods") or "").strip()

        room_obj = item.get("room")
        if isinstance(room_obj, dict):
            room_code = str(room_obj.get("code") or room_obj.get("name") or "").strip()
            raw_bldg = room_obj.get("building")
            bldg: dict[str, Any] = raw_bldg if isinstance(raw_bldg, dict) else {}
            raw_campus = bldg.get("campus")
            campus_obj: dict[str, Any] = raw_campus if isinstance(raw_campus, dict) else {}
            campus_code = str(campus_obj.get("code") or campus_obj.get("name") or "").strip()
        else:
            room_code = str(room_obj or item.get("phong") or "").strip()
            campus_code = str(item.get("coSo") or item.get("campus") or "").strip()

        weeks_val = (
            item.get("weekSeriesDisplay")
            if item.get("weekSeriesDisplay") is not None
            else (item.get("tuanHoc") if item.get("tuanHoc") is not None else item.get("weeks"))
        )
        normalized.append(
            {
                "hocKy": active_term or str(item.get("semesterYear") or item.get("hocKy") or ""),
                "maMonHoc": code,
                "tenMonHoc": name,
                "soTinChi": credits_raw if credits_raw is not None else 0,
                "nhomTo": group,
                "thu": day_val if day_val is not None else "",
                "gioHoc": gio_hoc,
                "tiet": tiet,
                "phong": room_code,
                "coSo": campus_code,
                "tuanHoc": weeks_val if weeks_val is not None else "",
            }
        )

    payloads: list[Any] = [normalized]
    if raw_items:
        payloads.append(raw_items)
    active_codes, active_courses = extract_active_from_tkb_json(payloads, active_term)
    tkb_rows = extract_tkb_rows_from_json(payloads, active_term)
    for row in tkb_rows:
        if row.code not in active_codes:
            active_codes.append(row.code)
        prev_pair = active_courses.get(row.code)
        if prev_pair is None or (prev_pair[1] == 0 and row.credits > 0):
            active_courses[row.code] = (row.name or row.code, row.credits)
        m_grp = re.fullmatch(r"([A-Z]{1,2})\d{2}(?:_[A-Z]{1,2}\d{2})?", row.group.upper())
        if m_grp:
            prefixes.append(m_grp.group(1))

    detected_prefix = Counter(prefixes).most_common(1)[0][0] if prefixes else ""
    return {
        "active_term": active_term,
        "student_class": student_class,
        "active": active_codes,
        "active_courses": active_courses,
        "detected_prefix": detected_prefix,
        "tkb_rows": tkb_rows,
    }


def _ranked_semesters_from_api(semesters_raw: Any) -> list[str]:
    """Return candidate semester codes: current term first, then descending codes."""
    items: list[dict[str, Any]] = []
    if isinstance(semesters_raw, list):
        items = [x for x in semesters_raw if isinstance(x, dict)]
    elif isinstance(semesters_raw, dict):
        for v in semesters_raw.values():
            if isinstance(v, list):
                items.extend(x for x in v if isinstance(x, dict))
    if not items:
        return []

    def _code_of(it: dict[str, Any]) -> str:
        for k in ("semesterYear", "code", "maHocKy", "hocKy", "value", "id"):
            v = it.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
        return ""

    current_codes: list[str] = []
    other_codes: list[str] = []
    for it in items:
        code = _code_of(it)
        if not code:
            continue
        is_cur = any(
            bool(it.get(flag))
            for flag in ("isCurrent", "current", "hienHanh", "isActive", "active")
        )
        label = str(it.get("name") or it.get("label") or it.get("tenHocKy") or "")
        if is_cur or re.search(r"hi[eệ]n\s*h[aà]nh", label, re.IGNORECASE):
            current_codes.append(code)
        else:
            other_codes.append(code)

    current_codes.sort(key=lambda c: int(c) if c.isdigit() else 0, reverse=True)
    other_codes.sort(key=lambda c: int(c) if c.isdigit() else 0, reverse=True)
    return list(dict.fromkeys([*current_codes, *other_codes]))


def _select_active_semester_from_api(semesters_raw: Any) -> str:
    """Pick the current/latest semester code (e.g. '20261') from ``/api/v1/semester-year/short``."""
    ranked = _ranked_semesters_from_api(semesters_raw)
    return ranked[0] if ranked else ""


def _fetch_ctdt_and_tkb_via_http(
    http: _ReadOnlyHttpClient,
    *,
    mode: str,
    need_ctdt: bool,
    need_tkb: bool,
    emit: Callable[[str, int, str], None],
    username: str = "",
    password: str = "",
    initial_app_response: tuple[int, str, str] | None = None,
    prog: ScanProgress | None = None,
    degraded: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Fetch MyBK CTĐT and TKB via pure HTTP (Layer A: JSON API; Layer B: HTML fallback)."""
    ctdt_data: dict[str, Any] = {
        "program_name": "",
        "program_code": "",
        "faculty_name": "",
        "cohort_year": None,
        "student_class": "",
        "earned_credits": None,
        "total_credits_required": 0,
        "gpa_4": None,
        "gpa_10": None,
        "courses": {},
        "grades": {},
    }
    tkb_data: dict[str, Any] = {
        "active_term": "",
        "student_class": "",
        "active": [],
        "active_courses": {},
        "detected_prefix": "",
        "tkb_rows": [],
    }
    if not need_ctdt and not need_tkb:
        username = ""
        password = ""
        return ctdt_data, tkb_data, ""

    emit("ctdt" if need_ctdt else "tkb", 30, "Đang đồng bộ phiên SSO sang cổng sinh viên MyBK...")
    hid_token = ""
    app_landing_path = "none"
    fetched_app_home = False
    cached_ctdt_html: str | None = None
    cached_tkb_html: str | None = None
    info_status = "skip"
    terms_count = 0
    ctdt_rows_ready = False

    try:
        try:
            if initial_app_response is not None:
                st_app, url_app, html_app = initial_app_response
            else:
                st_app, url_app, html_app = http.get(URL_APP_CAS_LOGIN)
            if _is_sso_login_response(url_app, html_app, st_app):
                if mode == "session":
                    raise ValueError(_SESSION_EXPIRED_MSG)
                if mode == "credentials" and username.strip() and password:
                    st_app, url_app, html_app = _cas_login_via_http(
                        http,
                        username=username,
                        password=password,
                        service_url=URL_APP_CAS_LOGIN,
                    )

            if not _is_sso_login_response(url_app, html_app, st_app):
                cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                app_landing_path = cur_path
                hid_token = _extract_hid_token(html_app)
                # Real HCMUT MyBK can land on /app/login, /app/401, or /my/... without hid_Token
                # before SESSION cookie primes — bounce once to URL_APP_CAS_LOGIN then URL_APP_HOME.
                if not hid_token and (
                    cur_path in {"/app/login", "/app/401"} or cur_path.startswith("/my/")
                ):
                    try:
                        st_b, url_b, html_b = http.get(URL_APP_CAS_LOGIN)
                        if _is_sso_login_response(url_b, html_b, st_b):
                            if mode == "session":
                                raise ValueError(_SESSION_EXPIRED_MSG)
                            if mode == "credentials" and username.strip() and password:
                                st_d, url_d, html_d = _cas_login_via_http(
                                    http,
                                    username=username,
                                    password=password,
                                    service_url=URL_APP_CAS_DIRECT,
                                )
                                username = ""
                                password = ""
                                if not _is_sso_login_response(url_d, html_d, st_d):
                                    url_app, html_app = url_d, html_d
                                    cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                                    app_landing_path = cur_path
                                    hid_token = _extract_hid_token(html_app)
                        else:
                            url_app, html_app = url_b, html_b
                            cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                            app_landing_path = cur_path
                            hid_token = _extract_hid_token(html_app)
                            if (
                                not hid_token
                                and cur_path in {"/app/login", "/app/401"}
                                and mode == "credentials"
                                and username.strip()
                                and password
                            ):
                                st_d, url_d, html_d = _cas_login_via_http(
                                    http,
                                    username=username,
                                    password=password,
                                    service_url=URL_APP_CAS_DIRECT,
                                )
                                username = ""
                                password = ""
                                if not _is_sso_login_response(url_d, html_d, st_d):
                                    url_app, html_app = url_d, html_d
                                    cur_path = urlsplit(url_app).path.split(";", 1)[0] or "/"
                                    app_landing_path = cur_path
                                    hid_token = _extract_hid_token(html_app)
                            if not hid_token and (
                                cur_path in {"/app/login", "/app/401"}
                                or cur_path.startswith("/my/")
                            ):
                                st_h, url_h, html_h = http.get(URL_APP_HOME)
                                fetched_app_home = True
                                if not _is_sso_login_response(url_h, html_h, st_h):
                                    url_app, html_app = url_h, html_h
                                    app_landing_path = (
                                        urlsplit(url_app).path.split(";", 1)[0] or "/"
                                    )
                                    hid_token = _extract_hid_token(html_app)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise

                # Scrub transient credentials immediately before subsequent page/API calls.
                username = ""
                password = ""

                if not hid_token and not fetched_app_home:
                    try:
                        st_h, url_h, html_h = http.get(URL_APP_HOME)
                        fetched_app_home = True
                        if not _is_sso_login_response(url_h, html_h, st_h):
                            app_landing_path = (
                                urlsplit(url_h).path.split(";", 1)[0] or app_landing_path
                            )
                            hid_token = _extract_hid_token(html_h)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise

                if not hid_token and need_ctdt:
                    try:
                        st_c0, url_c0, html_c0 = http.get(URL_CTDT)
                        if not _is_sso_login_response(url_c0, html_c0, st_c0):
                            cached_ctdt_html = html_c0
                            hid_token = _extract_hid_token(html_c0)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise

                if not hid_token and need_tkb:
                    try:
                        st_t0, url_t0, html_t0 = http.get(URL_TKB)
                        if not _is_sso_login_response(url_t0, html_t0, st_t0):
                            cached_tkb_html = html_t0
                            hid_token = _extract_hid_token(html_t0)
                    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            if "SESSION_EXPIRED" in str(exc):
                raise
            logger.warning("Skipping /app/ CAS handshake after HTTP read error: %s", exc)
    finally:
        username = ""
        password = ""

    # Layer A: Isolated structured JSON API calls with Bearer hid_Token
    student_info: Any = None
    student_id = ""
    student_code = ""
    student_class = ""
    fallback_prog_name = ""
    ctdt_info_status = "skip"
    ctdt_rows_status = "skip"
    grades_status = "skip"
    terms_status = "skip"
    if hid_token:
        for _info_attempt in range(2):
            try:
                raw_student_info = http.request_json(
                    "GET", URL_API_STUDENT_INFO, bearer_token=hid_token
                )
                if (
                    isinstance(raw_student_info, list)
                    and raw_student_info
                    and isinstance(raw_student_info[0], dict)
                ):
                    student_info = raw_student_info[0]
                else:
                    student_info = raw_student_info
                if isinstance(student_info, dict):
                    info_status = "ok"
                    student_id, student_code, student_class, fallback_prog_name = (
                        _extract_student_profile_from_info(student_info)
                    )
                    student_name = _extract_student_name_from_info(student_info)
                    if student_name and prog is not None:
                        prog.student_name = student_name
                    emit(
                        "profile", 30, "Đã nhận diện tài khoản MyBK — đang tải CTĐT & bảng điểm..."
                    )
                    if student_class:
                        ctdt_data["student_class"] = student_class
                        tkb_data["student_class"] = student_class
                    if fallback_prog_name:
                        ctdt_data["program_name"] = fallback_prog_name
                else:
                    info_status = f"code={http.last_api_code}" if http.last_api_code else "err"
                break
            except HTTPError as exc:
                if "SESSION_EXPIRED" in str(exc):
                    raise
                if _info_attempt == 0 and exc.code in _TRANSIENT_HTTP_CODES:
                    if not http.is_custom_opener:
                        time.sleep(0.45)
                    continue
                info_status = f"http={exc.code}"
                logger.warning("MyBK student-info API HTTP %s; continuing isolated calls", exc.code)
                break
            except (
                URLError,
                TimeoutError,
                OSError,
                ValueError,
                json.JSONDecodeError,
            ) as exc:
                if "SESSION_EXPIRED" in str(exc):
                    raise
                if _info_attempt == 0 and isinstance(exc, (URLError, TimeoutError, OSError)):
                    if not http.is_custom_opener:
                        time.sleep(0.45)
                    continue
                info_status = "err"
                logger.warning(
                    "MyBK student-info API read error; continuing isolated calls: %s", exc
                )
                break

        if need_ctdt or need_tkb:
            if need_ctdt and need_tkb:
                emit("ctdt", 36, "Đang tải song song CTĐT, bảng điểm & TKB (HTTP API)...")
            elif need_ctdt:
                emit("ctdt", 36, "Đang quét Chương trình đào tạo & điểm tích lũy (HTTP API)...")
            else:
                emit("tkb", 48, "Đang quét Thời khóa biểu học kỳ hiện tại (HTTP API)...")

            def _isolated_post(url: str, label: str) -> tuple[Any, str]:
                data_val: Any = None
                for _api_attempt in range(2):
                    try:
                        data_val = _post_mybk_api_json(
                            http,
                            url,
                            bearer_token=hid_token,
                            student_code=student_code,
                        )
                        break
                    except HTTPError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        if _api_attempt == 0 and exc.code in _TRANSIENT_HTTP_CODES:
                            if not http.is_custom_opener:
                                time.sleep(0.45)
                            continue
                        logger.warning("MyBK %s API HTTP %s", label, exc.code)
                        return None, f"http={exc.code}"
                    except (
                        URLError,
                        TimeoutError,
                        OSError,
                        ValueError,
                        json.JSONDecodeError,
                    ) as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        if _api_attempt == 0 and isinstance(exc, (URLError, TimeoutError, OSError)):
                            if not http.is_custom_opener:
                                time.sleep(0.45)
                            continue
                        logger.warning("MyBK %s API read error: %s", label, exc)
                        return None, "err"
                if (
                    data_val is None
                    and http.last_api_code
                    and http.last_api_code not in {"200", "204"}
                ):
                    return None, f"code={http.last_api_code}"
                if data_val is None:
                    return None, "empty"
                return data_val, "ok"

            def _fetch_tkb_api_chain() -> dict[str, Any] | None:
                try:
                    semesters_raw = http.request_json(
                        "GET", URL_API_SEMESTERS, bearer_token=hid_token
                    )
                    cand_sems = _ranked_semesters_from_api(semesters_raw)[:3] or [""]
                    latest_parsed: dict[str, Any] | None = None
                    for cand_sem in cand_sems:
                        query_parts: list[str] = []
                        if student_id:
                            query_parts.append(f"studentId={quote(student_id, safe='')}")
                        if cand_sem:
                            query_parts.append(f"semesterYear={quote(cand_sem, safe='')}")
                        sched_url = (
                            f"{URL_API_SCHEDULE}?{'&'.join(query_parts)}"
                            if query_parts
                            else URL_API_SCHEDULE
                        )
                        sched_rows = http.request_json("GET", sched_url, bearer_token=hid_token)
                        parsed_tkb = parse_mybk_schedule_api_json(
                            sched_rows, active_term=cand_sem, student_class=student_class
                        )
                        latest_parsed = parsed_tkb
                        if parsed_tkb["tkb_rows"] or parsed_tkb["active"]:
                            break
                    return latest_parsed
                except (
                    HTTPError,
                    URLError,
                    TimeoutError,
                    OSError,
                    ValueError,
                    json.JSONDecodeError,
                ) as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    logger.warning("MyBK TKB JSON API fallback to HTML after error: %s", exc)
                    return None

            ctdt_info: Any = None
            ctdt_rows: Any = None
            grade_rows: Any = None
            grade_terms: Any = None
            parsed_tkb_result: dict[str, Any] | None = None

            dag_tasks: dict[str, Callable[[], Any]] = {}
            if need_ctdt:
                dag_tasks["ctdt_info"] = lambda: _isolated_post(URL_API_CTDT_INFO, "CTĐT info")
                dag_tasks["ctdt_rows"] = lambda: _isolated_post(
                    URL_API_CTDT_COURSES, "CTĐT courses"
                )
                dag_tasks["grade_rows"] = lambda: _isolated_post(URL_API_CTDT_GRADES, "CTĐT grades")
                dag_tasks["grade_terms"] = lambda: _isolated_post(
                    URL_API_CTDT_GRADES_TERMS, "CTĐT term summary"
                )
            if need_tkb:
                dag_tasks["tkb"] = _fetch_tkb_api_chain

            dag_results: dict[str, Any] = {}
            api_max_workers = min(2 if degraded else 5, len(dag_tasks))
            if len(dag_tasks) > 1 and not http.is_custom_opener:
                with ThreadPoolExecutor(max_workers=api_max_workers) as api_pool:
                    fut_by_name = {name: api_pool.submit(fn) for name, fn in dag_tasks.items()}
                    session_exc: ValueError | None = None
                    for name, fut in fut_by_name.items():
                        try:
                            dag_results[name] = fut.result()
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                session_exc = exc
                            else:
                                raise
                    if session_exc is not None:
                        raise session_exc
            else:
                for name, fn in dag_tasks.items():
                    dag_results[name] = fn()

            if need_ctdt:
                ctdt_info, ctdt_info_status = dag_results["ctdt_info"]
                ctdt_rows, ctdt_rows_status = dag_results["ctdt_rows"]
                grade_rows, grades_status = dag_results["grade_rows"]
                grade_terms, terms_status = dag_results["grade_terms"]

                if isinstance(grade_terms, list):
                    terms_count = len(grade_terms)
                elif isinstance(grade_terms, dict):
                    terms_count = 1

                if isinstance(ctdt_rows, list) and ctdt_rows:
                    real_course_rows = [
                        r for r in ctdt_rows if isinstance(r, dict) and not _is_ctdt_sentinel_row(r)
                    ]
                    ctdt_rows_ready = bool(real_course_rows)
                    if not real_course_rows and ctdt_rows_status == "ok":
                        ctdt_rows_status = "pending"

                ctdt_data = parse_mybk_ctdt_api_json(
                    student_info, ctdt_info, ctdt_rows, grade_rows, grade_terms
                )
                if student_class and not ctdt_data["student_class"]:
                    ctdt_data["student_class"] = student_class
                if fallback_prog_name and not ctdt_data["program_name"]:
                    ctdt_data["program_name"] = fallback_prog_name

            if need_tkb:
                parsed_tkb_result = dag_results.get("tkb")
                if parsed_tkb_result is not None:
                    tkb_data = parsed_tkb_result
                if student_class and not tkb_data["student_class"]:
                    tkb_data["student_class"] = student_class

    grades_api_failed = bool(
        need_ctdt
        and hid_token
        and grades_status not in {"ok", "skip", "empty"}
        and not ctdt_data["grades"]
    )
    # Layer B: Server-rendered HTML fallback (merges WITHOUT wiping Layer A data!)
    if need_ctdt and (not ctdt_data["courses"] or not ctdt_rows_ready or grades_api_failed):
        emit("ctdt", 40, "Đang đọc Chương trình đào tạo từ HTML MyBK...")
        try:
            html_c: str | None = cached_ctdt_html
            if html_c is None:
                st_c, url_c, raw_html_c = http.get(URL_CTDT)
                if _is_sso_login_response(url_c, raw_html_c, st_c):
                    if mode == "session":
                        raise ValueError(_SESSION_EXPIRED_MSG)
                else:
                    html_c = raw_html_c
            if html_c is not None:
                c_text, c_tables = _extract_tables_from_html(html_c)
                parsed_html_ctdt = parse_mybk_ctdt_tables(c_text, c_tables)
                if parsed_html_ctdt["courses"] or parsed_html_ctdt["grades"]:
                    merged_courses: dict[str, WorkspaceCourse] = dict(ctdt_data["courses"])
                    for code_h, course_h in parsed_html_ctdt["courses"].items():
                        prev_c = merged_courses.get(code_h)
                        if prev_c is None:
                            merged_courses[code_h] = course_h
                        else:
                            merged_courses[code_h] = prev_c.model_copy(
                                update={
                                    "name": prev_c.name
                                    if len(prev_c.name) >= len(course_h.name)
                                    else course_h.name,
                                    "credits": prev_c.credits
                                    if prev_c.credits > 0
                                    else course_h.credits,
                                    "catalog": prev_c.catalog or course_h.catalog,
                                }
                            )
                    merged_grades: dict[str, Grade] = dict(ctdt_data["grades"])
                    for code_g, grade_g in parsed_html_ctdt["grades"].items():
                        prev_mg = merged_grades.get(code_g)
                        if prev_mg is None:
                            merged_grades[code_g] = grade_g
                        else:
                            merged_grades[code_g] = _merge_best_grade(
                                prev_mg,
                                code_g,
                                grade_g.letter,
                                grade_g.score,
                                attempts=max(prev_mg.attempts, grade_g.attempts),
                            )
                    ctdt_data = {
                        "program_name": ctdt_data["program_name"]
                        or parsed_html_ctdt["program_name"],
                        "program_code": ctdt_data.get("program_code")
                        or parsed_html_ctdt.get("program_code")
                        or "",
                        "faculty_name": ctdt_data.get("faculty_name")
                        or parsed_html_ctdt.get("faculty_name")
                        or "",
                        "cohort_year": (
                            ctdt_data.get("cohort_year")
                            if ctdt_data.get("cohort_year") is not None
                            else parsed_html_ctdt.get("cohort_year")
                        ),
                        "student_class": ctdt_data["student_class"]
                        or parsed_html_ctdt["student_class"]
                        or student_class,
                        "earned_credits": (
                            ctdt_data["earned_credits"]
                            if ctdt_data["earned_credits"] is not None
                            else parsed_html_ctdt["earned_credits"]
                        ),
                        "total_credits_required": (
                            int(ctdt_data.get("total_credits_required") or 0)
                            or int(parsed_html_ctdt.get("total_credits_required") or 0)
                        ),
                        "gpa_4": (
                            ctdt_data["gpa_4"]
                            if ctdt_data["gpa_4"] is not None
                            else parsed_html_ctdt["gpa_4"]
                        ),
                        "gpa_10": (
                            ctdt_data["gpa_10"]
                            if ctdt_data["gpa_10"] is not None
                            else parsed_html_ctdt["gpa_10"]
                        ),
                        "courses": merged_courses,
                        "grades": merged_grades,
                    }
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            if "SESSION_EXPIRED" in str(exc):
                raise
            logger.warning("Skipping CTĐT HTML fallback after HTTP read error: %s", exc)
    if need_ctdt and (
        grades_api_failed and not ctdt_data["grades"] and ctdt_data["earned_credits"] is None
    ):
        ctdt_data["grades_unavailable"] = True

    if need_tkb and not tkb_data["tkb_rows"] and not tkb_data["active"]:
        emit("tkb", 52, "Đang đọc Thời khóa biểu từ HTML MyBK...")
        try:
            html_t: str | None = cached_tkb_html
            if html_t is None:
                st_t, url_t, raw_html_t = http.get(URL_TKB)
                if _is_sso_login_response(url_t, raw_html_t, st_t):
                    if mode == "session":
                        raise ValueError(_SESSION_EXPIRED_MSG)
                else:
                    html_t = raw_html_t
            if html_t is not None:
                t_text, t_tables = _extract_tables_from_html(html_t)
                parsed_html_tkb = parse_mybk_tkb_tables(t_text, t_tables)
                if parsed_html_tkb["tkb_rows"] or parsed_html_tkb["active"]:
                    tkb_data = {
                        "active_term": tkb_data["active_term"] or parsed_html_tkb["active_term"],
                        "student_class": tkb_data["student_class"]
                        or parsed_html_tkb["student_class"]
                        or student_class,
                        "active": parsed_html_tkb["active"],
                        "active_courses": parsed_html_tkb["active_courses"],
                        "detected_prefix": tkb_data["detected_prefix"]
                        or parsed_html_tkb["detected_prefix"],
                        "tkb_rows": parsed_html_tkb["tkb_rows"],
                    }
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            if "SESSION_EXPIRED" in str(exc):
                raise
            logger.warning("Skipping TKB HTML fallback after HTTP read error: %s", exc)

    diag_note = (
        f"MyBK /app/: path={app_landing_path}, token={'ok' if hid_token else 'none'}, "
        f"info={info_status}, mssv={'ok' if student_code else 'none'}, "
        f"ctdt_info={ctdt_info_status}, ctdt={len(ctdt_data['courses'])}({ctdt_rows_status}), "
        f"grades={len(ctdt_data['grades'])}({grades_status}), "
        f"terms={terms_count}({terms_status}), tkb={len(tkb_data['tkb_rows'])}"
    )
    return ctdt_data, tkb_data, diag_note


def _extract_real_hocky_ids(form_page_html: str) -> list[str]:
    """Extract sorted descending numeric hocKyId values actually present in DKMH HTML."""
    if not form_page_html:
        return []
    hocky_matches = re.findall(
        r"ketQuaDangKyView\s*\(\s*this\s*,\s*(\d+)\s*\)"
        r"|getDanhSachDotDK\s*\(\s*this\s*,\s*(\d+)\s*\)"
        r"|hocKyId['\"]?\s*[:=]\s*['\"]?(\d+)"
        r"|data-hocky-id=['\"]?(\d+)",
        form_page_html,
    )
    hocky_ids = list(
        dict.fromkeys(next((g for g in groups if g), "") for groups in hocky_matches if any(groups))
    )
    soup = BeautifulSoup(form_page_html, "html.parser")
    for sel in soup.find_all("select"):
        sel_meta = f"{sel.get('id') or ''} {sel.get('name') or ''}".lower()
        sel_text = sel.get_text(" ", strip=True).lower()
        if any(tok in sel_meta for tok in ("hocky", "hoc_ky", "semester")) or any(
            tok in sel_text for tok in ("học kỳ", "hoc ky", "hk2", "202")
        ):
            for opt in sel.find_all("option"):
                val = str(opt.get("value") or "").strip()
                if re.fullmatch(r"\d{3,4}", val) and val not in hocky_ids:
                    hocky_ids.append(val)
    hocky_ids.sort(key=lambda x: int(x) if x.isdigit() else 0, reverse=True)
    return hocky_ids


def _extract_hocky_ids(form_page_html: str) -> list[str]:
    """Extract sorted descending numeric hocKyId candidates from DKMH form HTML."""
    return _extract_real_hocky_ids(form_page_html) or ["710"]


_DKMH_MHID_ONCLICK_RE = re.compile(
    r"getThongTinNhomLopMonHoc\s*\(\s*this\s*,\s*['\"]?(\d+)['\"]?\s*(?:,|\))"
)


def _extract_dkmh_row_mhid(tr: Any) -> str:
    """Extract numeric monHocId from a search row's onclick or any clickable descendant."""
    onclick = str(tr.get("onclick") or "")
    m = _DKMH_MHID_ONCLICK_RE.search(onclick)
    if m:
        return m.group(1)
    for child in tr.find_all(onclick=True):
        m_ch = _DKMH_MHID_ONCLICK_RE.search(str(child.get("onclick") or ""))
        if m_ch:
            return m_ch.group(1)
    return ""


def _parse_dkmh_search_quick_ids(search_html: str, quick_codes: tuple[str, ...]) -> dict[str, str]:
    """Extract {course_code: monHocId} for requested quick_codes from searchMonHocDangKy HTML."""
    found: dict[str, str] = {}
    soup = BeautifulSoup(search_html, "html.parser")
    for tr in soup.find_all("tr"):
        mh_id = _extract_dkmh_row_mhid(tr)
        if not mh_id:
            continue
        for td in tr.find_all("td"):
            cell = td.get_text(" ", strip=True).upper()
            if cell in quick_codes:
                found[cell] = mh_id
                break
            m_c = _COURSE_CODE_RE.search(cell)
            if m_c and m_c.group(1) in quick_codes:
                found[m_c.group(1)] = mh_id
                break
    return found


def _parse_dkmh_search_all_ids(search_html: str) -> dict[str, tuple[str, str, int]]:
    """Extract {course_code: (monHocId, name, credits)} from searchMonHocDangKy HTML."""
    found: dict[str, tuple[str, str, int]] = {}
    soup = BeautifulSoup(search_html, "html.parser")
    for tr in soup.find_all("tr"):
        mh_id = _extract_dkmh_row_mhid(tr)
        if not mh_id:
            continue
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        code_idx = -1
        code = ""
        for idx_c, cell in enumerate(cells):
            if re.fullmatch(r"[A-Z]{2}\d{3}[0-9A-Z]", cell.strip().upper()):
                code_idx = idx_c
                code = cell.strip().upper()
                break
        if code_idx < 0:
            for idx_c, cell in enumerate(cells):
                m_c = _COURSE_CODE_RE.search(cell.strip().upper())
                if m_c:
                    code_idx = idx_c
                    code = m_c.group(1)
                    break
        if code_idx >= 0 and code:
            name_c = cells[code_idx + 1] if code_idx + 1 < len(cells) else ""
            tc_c = 3
            if code_idx + 2 < len(cells):
                try:
                    tc_c = int(float(cells[code_idx + 2]))
                except ValueError:
                    tc_c = 3
            found[code] = (mh_id, name_c, tc_c)
    return found


def _expand_sparse_search_prefixes(
    wanted_codes: set[str],
    registered_d1: dict[str, str],
    active_set: set[str],
) -> list[str]:
    """Build resilient 4-char DKMH search prefixes when CTĐT returns few or zero courses."""
    prefixes: set[str] = {c[:4] for c in wanted_codes if len(c) >= 4}
    faculties: set[str] = set()
    for code in wanted_codes | set(registered_d1) | active_set:
        if len(code) >= 2 and code[:2].isalpha():
            fac = code[:2].upper()
            if fac not in {"LA", "PE", "MI", "SA", "SK"}:
                faculties.add(fac)
    if not faculties:
        faculties.add("CO")
    for fac in sorted(faculties):
        prefixes.update({f"{fac}10", f"{fac}20", f"{fac}30"})
        if fac == "CO":
            prefixes.add("CO31")
    prefixes.update({"SP10", "IM10", "MT10", "MT20", "LA10", "LA20"})
    return sorted(prefixes)


def _normalize_optional_term(raw: Any) -> str:
    """Normalize a term-like value ('20261', '261', 'HK261') into 'HK261', or '' if unrecognized."""
    if raw is None:
        return ""
    s = str(raw).strip()
    m = _DOT_TERM_ONLY_RE.search(s)
    return _normalize_term_code(m.group(1)) if m else ""


def extract_active_from_tkb_json(
    payloads: list[Any], active_term_hint: str = ""
) -> tuple[list[str], dict[str, tuple[str, int]]]:
    """Extract active-term course codes and (name, credits) from passive MyBK TKB JSON responses."""
    target_term = _normalize_optional_term(active_term_hint)
    codes: list[str] = []
    seen: set[str] = set()
    courses: dict[str, tuple[str, int]] = {}

    code_keys = ("maMonHoc", "ma_mh", "maMH", "msmh", "courseCode", "course_code", "code")
    name_keys = ("tenMonHoc", "ten_mh", "tenMH", "courseName", "course_name", "name")
    tc_keys = ("soTinChi", "so_tc", "soTC", "tinChi", "credits", "tc")
    term_keys = ("hocKy", "maHocKy", "hk", "hoc_ky", "term", "namHocHocKy", "semester")

    def _walk(node: Any, inherited_term: str) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item, inherited_term)
            return
        if not isinstance(node, dict):
            return

        cur_term = inherited_term
        for tk in term_keys:
            if tk in node:
                parsed_t = _normalize_optional_term(node.get(tk))
                if parsed_t:
                    cur_term = parsed_t
                    break

        found_code = ""
        for ck in code_keys:
            val = node.get(ck)
            if isinstance(val, str):
                m = _COURSE_CODE_RE.fullmatch(val.strip().upper())
                if m:
                    found_code = m.group(1)
                    break

        if found_code and (not target_term or not cur_term or cur_term == target_term):
            name_val = ""
            for nk in name_keys:
                v = node.get(nk)
                if isinstance(v, str) and v.strip():
                    name_val = v.strip()
                    break
            tc_val = 0
            for tck in tc_keys:
                v = node.get(tck)
                if isinstance(v, (int, float)) and 0 <= int(v) <= 12:
                    tc_val = int(v)
                    break
                if isinstance(v, str) and re.fullmatch(r"\d+(?:\.0+)?", v.strip()):
                    parsed_tc = int(float(v.strip()))
                    if 0 <= parsed_tc <= 12:
                        tc_val = parsed_tc
                        break
            if found_code not in seen:
                seen.add(found_code)
                codes.append(found_code)
            prev = courses.get(found_code)
            if prev is None or (prev[1] == 0 and tc_val > 0):
                courses[found_code] = (name_val or (prev[0] if prev else found_code), tc_val)

        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v, cur_term)

    for payload in payloads:
        _walk(payload, "")
    return codes, courses


def parse_dkmh_semester_map(form_html: str) -> dict[str, str]:
    """Map canonical term codes (e.g. 'HK261' -> '700') from DKMH dangKyMonHocForm HTML."""
    soup = BeautifulSoup(form_html, "html.parser")
    sem_map: dict[str, str] = {}
    id_re = re.compile(r"(?:ketQuaDangKyView|getDanhSachDotDK)\s*\(\s*this\s*,\s*(\d+)\s*\)")
    for elem in soup.find_all(onclick=True):
        onclick = str(elem.get("onclick") or "")
        m = id_re.search(onclick)
        if not m:
            continue
        hk_id = m.group(1)
        row_node = elem if elem.name == "tr" else (elem.find_parent("tr") or elem)
        row_text = row_node.get_text(" ", strip=True)
        term_canon = _normalize_optional_term(row_text)
        if term_canon and term_canon not in sem_map:
            sem_map[term_canon] = hk_id
    return sem_map


def parse_dkmh_term_courses_html(html: str) -> tuple[list[str], dict[str, tuple[str, int]]]:
    """Parse all registered courses and credits from a read-only DKMH ketQuaDangKyView response."""
    soup = BeautifulSoup(html, "html.parser")
    codes: list[str] = []
    seen: set[str] = set()
    courses: dict[str, tuple[str, int]] = {}

    # 1. Panel titles (same markup as getKetQuaDangKy.action)
    for panel in soup.find_all("div", class_="panel"):
        title = panel.find(class_="panel-title")
        if title is None:
            continue
        txt = title.get_text(" ", strip=True)
        m_code = _COURSE_CODE_RE.search(txt.upper())
        if not m_code:
            continue
        code = m_code.group(1)
        name_clean = re.sub(
            r"^\s*" + re.escape(code) + r"\s*[-:]?\s*", "", txt, flags=re.IGNORECASE
        ).strip()
        if code not in seen:
            seen.add(code)
            codes.append(code)
        if code not in courses:
            courses[code] = (name_clean or code, 0)

    # 2. Table rows (handles both summary table and detail tables)
    for tbl in soup.find_all("table"):
        rows = [
            [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            for tr in tbl.find_all("tr")
        ]
        if not rows:
            continue
        parsed_tbl = parse_mybk_tkb_tables("", [rows])
        for code in parsed_tbl["active"]:
            if code not in seen:
                seen.add(code)
                codes.append(code)
            name_c, tc_c = parsed_tbl["active_courses"].get(code, (code, 0))
            prev = courses.get(code)
            if prev is None or (prev[1] == 0 and tc_c > 0):
                courses[code] = (
                    name_c
                    if len(name_c) >= len(prev[0] if prev else "")
                    else (prev[0] if prev else code),
                    tc_c if tc_c > 0 else (prev[1] if prev else 0),
                )

    return codes, courses


_LOW_MEM_CHROMIUM_ARGS: tuple[str, ...] = (
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-background-networking",
    "--renderer-process-limit=1",
)


def _launch_browser(pw: Any, *, headless: bool) -> Any:
    """Launch Edge on Windows desktop (with bundled Chromium fallback) for interactive login."""
    use_bundled = os.environ.get("HCMUT_USE_BUNDLED_CHROMIUM") == "1"
    if sys.platform == "win32" and not use_bundled:
        try:
            return pw.chromium.launch(channel="msedge", headless=headless)
        except Exception as exc:
            if not _is_playwright_error(exc):
                raise
            logger.warning("Microsoft Edge unavailable; falling back to bundled Chromium.")
    return pw.chromium.launch(headless=headless, args=list(_LOW_MEM_CHROMIUM_ARGS))


def _interactive_login_via_edge(
    *,
    storage_state: dict[str, Any] | None,
    session_out: dict[str, Any] | None,
    prog: ScanProgress,
    emit: Callable[[str, int, str], None],
    timeout_seconds: int = 180,
    tkb_only: bool = False,
) -> dict[str, Any]:
    """Open visible Edge strictly for interactive SSO/2FA login, capture cookies, and close."""
    emit("launching", 5, "Đang mở trình duyệt Edge để bạn tự đăng nhập MyBK (100% Chỉ đọc)...")
    with sync_playwright() as pw:
        browser = _launch_browser(pw, headless=False)
        try:
            ctx_kwargs: dict[str, Any] = {
                "service_workers": "block",
                "accept_downloads": False,
            }
            if storage_state:
                ctx_kwargs["storage_state"] = storage_state
            context = browser.new_context(**ctx_kwargs)

            def _on_route(route: Any) -> None:
                req = route.request
                upgraded = _upgrade_safe_mybk_app_http_url(req.method, req.url)
                if upgraded is not None:
                    route.continue_(url=upgraded)
                    return
                if not is_request_allowed_readonly(req.method, req.url):
                    prog.blocked_requests += 1
                    if len(prog.blocked_urls) < 25:
                        prog.blocked_urls.append(f"{req.method} {urlsplit(req.url).path}")
                    route.abort()
                    return
                if req.resource_type in {"image", "media", "font"}:
                    route.abort()
                    return
                if urlsplit(req.url).path.endswith(".action"):
                    prog.allowed_requests += 1
                route.continue_()

            context.route("**/*", _on_route)
            context.route_web_socket("**/*", lambda ws: ws.close())
            page = context.new_page()

            emit("login", 12, "Đang mở cổng đăng nhập SSO HCMUT trên Edge...")
            entry_url = URL_APP_CAS_LOGIN if tkb_only else URL_DKMH
            page.goto(entry_url, wait_until="domcontentloaded", timeout=30000)
            emit("login", 18, "Đang chờ bạn tự đăng nhập trong cửa sổ Edge vừa mở...")
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline and not page.is_closed():
                if MYBK_HOST in page.url and SSO_HOST not in page.url:
                    break
                page.wait_for_timeout(400)
            if SSO_HOST in page.url or page.is_closed():
                raise ValueError("Hết thời gian chờ đăng nhập MyBK hoặc trình duyệt đã đóng.")

            captured = context.storage_state()
        finally:
            browser.close()

    if not has_valid_mybk_cookies(captured):
        raise ValueError(_SESSION_EXPIRED_MSG)
    if session_out is not None:
        session_out.clear()
        session_out.update(captured)
    return captured


_LOCAL_DKMH_LOCK = threading.Lock()
_LOCAL_DKMH_SESSION: dict[str, Any] | None = None


def open_dkmh_with_cached_session_browser(
    storage_state: dict[str, Any],
    payload: dict[str, Any],
    userscript_source: str,
    target_url: str = URL_DKMH,
) -> dict[str, Any]:
    """Localhost-only helper: open visible Edge with cached MyBK cookies & read-only highlighter."""
    global _LOCAL_DKMH_SESSION

    parsed_target = urlsplit(target_url)
    if (
        parsed_target.scheme != "https"
        or parsed_target.netloc.lower() != MYBK_HOST
        or not parsed_target.path.startswith("/dkmh/")
    ):
        raise ValueError("Chỉ cho phép mở trang ĐKMH hợp lệ trên mybk.hcmut.edu.vn/dkmh/.")

    sanitized_state = sanitize_playwright_storage_state(storage_state)
    if not has_valid_mybk_cookies(sanitized_state):
        raise ValueError(_SESSION_EXPIRED_MSG)

    payload_copy = copy.deepcopy(payload) if isinstance(payload, dict) else {}
    raw_targets = payload_copy.get("targets")
    targets_count = len(raw_targets) if isinstance(raw_targets, list) else 0

    with _LOCAL_DKMH_LOCK:
        existing = _LOCAL_DKMH_SESSION
        if existing is not None and existing["alive"].is_set():
            existing["queue"].put(payload_copy)
            return {
                "ok": True,
                "reused": True,
                "url": target_url,
                "targets_count": targets_count,
            }

        update_q: queue.Queue[dict[str, Any]] = queue.Queue()
        alive_ev = threading.Event()
        ready_ev = threading.Event()
        err_box: list[str] = []
        session_entry: dict[str, Any] = {
            "queue": update_q,
            "alive": alive_ev,
            "ready": ready_ev,
        }
        _LOCAL_DKMH_SESSION = session_entry

    serialized_initial = json.dumps(payload_copy, ensure_ascii=False)
    seeder_js = (
        "(() => {\n"
        "  try {\n"
        '    if (location.hostname === "mybk.hcmut.edu.vn" && location.pathname.startsWith("/dkmh/")) {\n'
        f'      localStorage.setItem("bkplan_dkmh_targets_v1", {json.dumps(serialized_initial)});\n'
        "    }\n"
        "  } catch (_) {}\n"
        "})();\n"
    )
    script_text = str(userscript_source or "")

    def _browser_worker() -> None:
        global _LOCAL_DKMH_SESSION
        try:
            with sync_playwright() as pw:
                browser = _launch_browser(pw, headless=False)
                try:
                    context = browser.new_context(
                        storage_state=sanitized_state,
                        viewport=None,
                    )
                    context.add_init_script(seeder_js)
                    if script_text.strip():
                        context.add_init_script(script_text)

                    page = context.new_page()
                    page.goto(target_url, wait_until="domcontentloaded", timeout=11000)
                    alive_ev.set()
                    ready_ev.set()

                    while browser.is_connected():
                        active_pages = [p for p in context.pages if not p.is_closed()]
                        if not active_pages:
                            break
                        active_page = page if not page.is_closed() else active_pages[-1]

                        latest_payload: dict[str, Any] | None = None
                        while True:
                            try:
                                latest_payload = update_q.get_nowait()
                            except queue.Empty:
                                break

                        if latest_payload is not None:
                            raw_json = json.dumps(latest_payload, ensure_ascii=False)
                            for pg in active_pages:
                                try:
                                    if urlsplit(pg.url).netloc.lower() == MYBK_HOST:
                                        pg.evaluate(
                                            "([raw, obj]) => {"
                                            " try {"
                                            "   localStorage.setItem('bkplan_dkmh_targets_v1', raw);"
                                            "   window.postMessage("
                                            "     { type: 'bkplan-local-sync', payload: obj },"
                                            "     window.location.origin"
                                            "   );"
                                            " } catch (_) {}"
                                            "}",
                                            [raw_json, latest_payload],
                                        )
                                except Exception:
                                    logger.debug(
                                        "Could not live-sync highlighter payload to local Edge tab.",
                                        exc_info=True,
                                    )
                            try:
                                active_page.bring_to_front()
                            except Exception:
                                logger.debug(
                                    "Could not bring local Edge DKMH window to front.",
                                    exc_info=True,
                                )

                        try:
                            active_page.wait_for_timeout(200)
                        except Exception as exc:
                            if not isinstance(
                                exc, (OSError, RuntimeError, ValueError)
                            ) and not _is_playwright_error(exc):
                                raise
                            logger.debug("Local Edge DKMH poll stopped: %s", exc)
                            break
                finally:
                    try:
                        browser.close()
                    except Exception as exc:
                        if not isinstance(
                            exc, (OSError, RuntimeError)
                        ) and not _is_playwright_error(exc):
                            raise
                        logger.debug("Local Edge DKMH close cleanup ignored: %s", exc)
        except Exception as exc:
            if not ready_ev.is_set():
                err_box.append(str(exc))
                logger.warning("Local cached Edge DKMH launch failed", exc_info=True)
            else:
                logger.debug("Local cached Edge DKMH session ended", exc_info=True)
        finally:
            alive_ev.clear()
            ready_ev.set()
            with _LOCAL_DKMH_LOCK:
                if _LOCAL_DKMH_SESSION is session_entry:
                    _LOCAL_DKMH_SESSION = None

    worker = threading.Thread(
        target=_browser_worker,
        name="hcmut-local-dkmh-browser",
        daemon=True,
    )
    worker.start()

    if not ready_ev.wait(timeout=12.0):
        raise RuntimeError(
            "Quá thời gian khởi chạy trình duyệt Edge cục bộ (12 giây). "
            "Vui lòng kiểm tra trình duyệt Microsoft Edge và thử lại."
        )
    if err_box or not alive_ev.is_set():
        detail = err_box[0] if err_box else "Không thể mở cửa sổ Edge cục bộ."
        raise RuntimeError(f"Không thể mở Edge với phiên MyBK đã lưu: {detail}")

    return {
        "ok": True,
        "reused": False,
        "url": target_url,
        "targets_count": targets_count,
    }


def ping_mybk_session_readonly(
    storage_state: dict[str, Any] | None,
    *,
    timeout: float = 10.0,
    client: _ReadOnlyHttpClient | None = None,
) -> tuple[Literal["alive", "expired", "transient_error"], dict[str, Any] | None]:
    """Check and warm a RAM MyBK session via a single guarded GET URL_DKMH (0 Playwright)."""
    if not has_valid_mybk_cookies(storage_state):
        return "expired", None
    owns_client = client is None
    http = client or _ReadOnlyHttpClient(storage_state, timeout=timeout)
    try:
        try:
            status, final_url, html = http.get(URL_DKMH)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                return "expired", None
            return "transient_error", storage_state
        except (URLError, TimeoutError, OSError, ValueError):
            return "transient_error", storage_state

        if _is_sso_login_response(final_url, html, status):
            return "expired", None
        merged = http.export_storage_state()
        if not has_valid_mybk_cookies(merged):
            return "expired", None
        return "alive", merged
    finally:
        if owns_client:
            http.close()


def _dkmh_http_worker_count(http: _ReadOnlyHttpClient) -> int:
    """Return safe concurrent HTTP worker count (1 for injected/mocked openers, 2 in cloud, 3 local)."""
    if http.is_custom_opener:
        return 1
    default_workers = "2" if os.environ.get("HCMUT_CLOUD_MODE") == "1" else "3"
    try:
        return max(1, min(5, int(os.environ.get("HCMUT_DKMH_HTTP_WORKERS", default_workers))))
    except ValueError:
        return int(default_workers)


_TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
_DKMH_SECTION_TIMEOUT_SECONDS = 12.0
_DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS = 22.0
_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS = 25.0
_DEGRADED_MYBK_HEALTH_STATES = frozenset({"SLOW", "DOWN", "CHALLENGE", "DKMH_OK_SSO_DOWN"})


@dataclass(frozen=True)
class _DkmhScanProfile:
    degraded: bool
    workers: int
    http_timeout: float
    section_timeout: float
    max_transient_retries: int
    backoff_base: float
    backoff_cap: float
    reprime_wait_timeout: float


def _is_degraded_mybk_health(mybk_health: str) -> bool:
    """Return True when MyBK health status signals slowness, overload, or challenge backoff."""
    return str(mybk_health or "").strip().upper() in _DEGRADED_MYBK_HEALTH_STATES


def _resolve_dkmh_scan_profile(
    http: _ReadOnlyHttpClient | None = None,
    *,
    mybk_health: str = "",
) -> _DkmhScanProfile:
    """Select DKMH concurrency, timeouts, and retry backoff tuned to current MyBK health."""
    degraded = _is_degraded_mybk_health(mybk_health)
    if degraded:
        return _DkmhScanProfile(
            degraded=True,
            workers=1,
            http_timeout=_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS,
            section_timeout=_DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS,
            max_transient_retries=3,
            backoff_base=0.75,
            backoff_cap=5.0,
            reprime_wait_timeout=90.0,
        )
    base_workers = (
        _dkmh_http_worker_count(http)
        if http is not None
        else (2 if os.environ.get("HCMUT_CLOUD_MODE") == "1" else 3)
    )
    return _DkmhScanProfile(
        degraded=False,
        workers=base_workers,
        http_timeout=15.0,
        section_timeout=_DKMH_SECTION_TIMEOUT_SECONDS,
        max_transient_retries=2,
        backoff_base=0.35,
        backoff_cap=2.5,
        reprime_wait_timeout=60.0,
    )


_DKMH_OVERLOAD_PHRASES: tuple[str, ...] = (
    "he thong dkmh dang qua tai",
    "he thong dang qua tai",
    "he thong qua tai",
    "may chu dang qua tai",
    "server dang qua tai",
    "he thong dang ban",
    "may chu dang ban",
    "he thong dkmh dang dong",
    "dkmh dang dong",
    "he thong dang dong",
    "he thong dang bao tri",
    "dang bao tri he thong",
    "he thong tam dong",
    "tam ngung phuc vu",
    "qua nhieu nguoi truy cap",
    "vui long thu lai sau",
    "khong the ket noi den may chu",
    "system is overloaded",
    "temporarily unavailable",
    "service unavailable",
    "too many requests",
    "bad gateway",
    "502 bad gateway",
    "503 service",
    "504 gateway",
    "gateway timeout",
    "gateway time-out",
    "connection timed out",
    "http status 500",
    "internal server error",
    "struts problem report",
    "apache tomcat",
)
_DKMH_OVERLOAD_WAIT_RE = re.compile(
    r"vui\s+long\s+cho\s+\d+\s*giay(?:\s+roi\s+thu\s+lai)?",
    re.ASCII,
)
_DKMH_NO_CLASS_PHRASES: tuple[str, ...] = (
    "khong co nhom",
    "chua mo lop",
    "khong mo lop",
    "khong tim thay",
    "khong co du lieu",
    "chua co nhom",
    "khong co lop",
    "0 nhom",
)


def _fold_dkmh_html_ascii(text: str) -> str:
    """Unescape HTML entities, fold Vietnamese diacritics, and collapse whitespace."""
    unescaped = html_mod.unescape(text)
    folded = unescaped.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFKD", folded)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", plain).strip()


def _is_dkmh_transient_http200(action: str, body: str) -> bool:
    """Return True when a MyBK DKMH HTTP 200 body signals overload, empty, or missing markup."""
    act_name = action.rsplit("/", 1)[-1]
    stripped = body.strip() if isinstance(body, str) else ""
    if not stripped:
        return act_name in {
            "getThongTinNhomLopMonHoc.action",
            "searchMonHocDangKy.action",
            "getDanhSachDotDK.action",
            "dangKyMonHocForm.action",
            "getKetQuaDangKy.action",
            "ketQuaDangKyView.action",
            "getDanhSachMonHocDangKy.action",
        }
    low_raw = stripped.lower()
    # Never misclassify responses carrying legitimate DKMH markup for that action.
    if act_name == "getThongTinNhomLopMonHoc.action" and "gridtable" in low_raw:
        return False
    if act_name == "searchMonHocDangKy.action" and "getthongtinnhomlopmonhoc(" in low_raw:
        return False
    if act_name == "getDanhSachDotDK.action" and "getlichdangkybydotdkid(" in low_raw:
        return False
    if act_name == "dangKyMonHocForm.action" and "getdanhsachdotdk(" in low_raw:
        return False
    if act_name == "getKetQuaDangKy.action" and "panel-title" in low_raw:
        return False

    folded = _fold_dkmh_html_ascii(stripped)
    if any(phrase in folded for phrase in _DKMH_OVERLOAD_PHRASES):
        return True
    if _DKMH_OVERLOAD_WAIT_RE.search(folded):
        return True
    return (
        act_name == "getThongTinNhomLopMonHoc.action"
        and "<table" not in low_raw
        and not any(phrase in folded for phrase in _DKMH_NO_CLASS_PHRASES)
    )


def _format_dkmh_http_error(action_or_url: str, exc: HTTPError) -> str:
    """Build a sanitized Vietnamese error message for a failed DKMH endpoint (zero secrets/HTML)."""
    raw_url = urljoin(URL_DKMH, action_or_url)
    clean_path = urlsplit(raw_url).path.split(";", 1)[0] or "/dkmh/"
    code = int(getattr(exc, "code", 500) or 500)
    return (
        f"MyBK ({clean_path}) đang trả lỗi HTTP {code} — "
        "máy chủ ĐKMH có thể đang quá tải hoặc phiên tạm lỗi. Hãy thử quét lại."
    )


def _make_dkmh_http_caller(
    http: _ReadOnlyHttpClient,
    reauth_ctx: dict[str, str],
    *,
    aimd: _AimdConcurrencyController | None = None,
    max_transient_retries: int = 2,
    backoff_base: float = 0.35,
    backoff_cap: float = 2.5,
    reprime_wait_timeout: float = 60.0,
    overload_timeout: float = _DKMH_OVERLOAD_SECTION_TIMEOUT_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Callable[[], str], Callable[..., str]]:
    """Create thread-safe ``(_ensure_dkmh_form, _post_with_retry)`` with CAS re-auth & AIMD retries."""
    reauth_lock = threading.Lock()
    auth_gen = [0]
    reprime_ready = threading.Event()
    reprime_ready.set()
    eff_backoff_cap = max(float(backoff_base), float(backoff_cap))
    eff_reprime_wait = max(5.0, float(reprime_wait_timeout))
    eff_overload_timeout = max(1.0, float(overload_timeout))

    def _ensure_dkmh_form() -> str:
        retries = max(0, int(max_transient_retries))
        for attempt in range(retries + 1):
            form_timeout = (
                max(http.timeout, _DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS)
                if (aimd is not None and aimd.congestion_count >= 2)
                else None
            )
            try:
                status, final_url, html = http.get(URL_DKMH, timeout=form_timeout)
            except HTTPError as exc:
                if exc.code in {401, 403}:
                    raise ValueError(_SESSION_EXPIRED_MSG) from exc
                if exc.code in _TRANSIENT_HTTP_CODES:
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        continue
                raise
            except (URLError, TimeoutError, OSError):
                if aimd is not None:
                    aimd.on_congestion()
                if attempt < retries:
                    cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                    sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                    continue
                raise
            if status in _TRANSIENT_HTTP_CODES:
                if aimd is not None:
                    aimd.on_congestion()
                if attempt < retries:
                    cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                    sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                    continue
                raise HTTPError(
                    URL_DKMH,
                    status,
                    f"MyBK transient HTTP {status}",
                    HTTPMessage(),
                    None,
                )
            if _is_sso_login_response(final_url, html, status):
                raise ValueError(_SESSION_EXPIRED_MSG)
            if status == 200 and _is_dkmh_transient_http200("dangKyMonHocForm.action", html):
                if aimd is not None:
                    aimd.on_congestion()
                if attempt < retries:
                    cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                    sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                    continue
                raise HTTPError(
                    URL_DKMH,
                    503,
                    "MyBK transient HTTP 200 overload/empty response",
                    HTTPMessage(),
                    None,
                )
            return html
        raise RuntimeError("Unreachable retry exhaustion")  # pragma: no cover

    def _reprime_struts_session(action: str, my_gen: int, *, tolerate_errors: bool = False) -> None:
        with reauth_lock:
            if auth_gen[0] != my_gen:
                return
            reprime_ready.clear()
            try:
                _ensure_dkmh_form()
                if reauth_ctx["hk_id"] and action not in {
                    "getDanhSachDotDK.action",
                    "ketQuaDangKyView.action",
                }:
                    st_kq, url_kq, html_kq = http.post_dkmh(
                        "ketQuaDangKyView.action", {"hocKyId": reauth_ctx["hk_id"]}
                    )
                    if _is_sso_login_response(url_kq, html_kq, st_kq):
                        raise ValueError(_SESSION_EXPIRED_MSG)
                    if st_kq in _TRANSIENT_HTTP_CODES or (
                        st_kq == 200
                        and _is_dkmh_transient_http200("ketQuaDangKyView.action", html_kq)
                    ):
                        raise HTTPError(
                            urljoin(URL_DKMH, "ketQuaDangKyView.action"),
                            st_kq if st_kq in _TRANSIENT_HTTP_CODES else 503,
                            "MyBK transient re-prime error",
                            HTTPMessage(),
                            None,
                        )
                if reauth_ctx["dot_id"] and action in {
                    "getKetQuaDangKy.action",
                    "searchMonHocDangKy.action",
                    "getThongTinNhomLopMonHoc.action",
                }:
                    st_dm, url_dm, html_dm = http.post_dkmh(
                        "getDanhSachMonHocDangKy.action", {"dotDKId": reauth_ctx["dot_id"]}
                    )
                    if _is_sso_login_response(url_dm, html_dm, st_dm):
                        raise ValueError(_SESSION_EXPIRED_MSG)
                    if st_dm in _TRANSIENT_HTTP_CODES or (
                        st_dm == 200
                        and _is_dkmh_transient_http200("getDanhSachMonHocDangKy.action", html_dm)
                    ):
                        raise HTTPError(
                            urljoin(URL_DKMH, "getDanhSachMonHocDangKy.action"),
                            st_dm if st_dm in _TRANSIENT_HTTP_CODES else 503,
                            "MyBK transient re-prime error",
                            HTTPMessage(),
                            None,
                        )
                auth_gen[0] += 1
            except HTTPError as exc:
                if exc.code in {401, 403}:
                    raise ValueError(_SESSION_EXPIRED_MSG) from exc
                if not tolerate_errors:
                    raise
            except (URLError, TimeoutError, OSError):
                if not tolerate_errors:
                    raise
            finally:
                reprime_ready.set()

    def _post_with_retry(
        action: str,
        data: dict[str, str],
        *,
        timeout: float | None = None,
    ) -> str:
        def _call_once() -> tuple[int, str, str]:
            reprime_ready.wait(timeout=eff_reprime_wait)
            slot_cm = aimd.slot() if aimd is not None else nullcontext()
            with slot_cm:
                reprime_ready.wait(timeout=eff_reprime_wait)
                eff_timeout = timeout
                if (
                    eff_timeout is not None
                    and aimd is not None
                    and aimd.congestion_count >= 2
                    and eff_timeout < eff_overload_timeout
                ):
                    eff_timeout = eff_overload_timeout
                try:
                    return http.post_dkmh(action, data, timeout=eff_timeout)
                except HTTPError as exc:
                    if exc.code in {401, 403}:
                        return exc.code, str(exc.url or URL_DKMH), ""
                    raise

        def _call_with_transient_retry() -> tuple[int, str, str, int]:
            retries = max(0, int(max_transient_retries))
            reprimed_500 = False
            for attempt in range(retries + 1):
                reprime_ready.wait(timeout=eff_reprime_wait)
                attempt_gen = auth_gen[0]
                try:
                    st, final_url, body = _call_once()
                except HTTPError as exc:
                    if exc.code in _TRANSIENT_HTTP_CODES:
                        if aimd is not None:
                            aimd.on_congestion()
                        if attempt < retries:
                            cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                            sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                            if exc.code == 500 and not reprimed_500:
                                reprimed_500 = True
                                _reprime_struts_session(action, attempt_gen, tolerate_errors=True)
                            continue
                    raise
                except (URLError, TimeoutError, OSError):
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        continue
                    raise
                if st in _TRANSIENT_HTTP_CODES:
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        if st == 500 and not reprimed_500:
                            reprimed_500 = True
                            _reprime_struts_session(action, attempt_gen, tolerate_errors=True)
                        continue
                    raise HTTPError(
                        urljoin(URL_DKMH, action),
                        st,
                        f"MyBK transient HTTP {st}",
                        HTTPMessage(),
                        None,
                    )
                if (
                    st == 200
                    and not _is_sso_login_response(final_url, body, st)
                    and _is_dkmh_transient_http200(action, body)
                ):
                    if aimd is not None:
                        aimd.on_congestion()
                    if attempt < retries:
                        cap = min(eff_backoff_cap, backoff_base * (2**attempt))
                        sleep_fn(random.uniform(0.0, cap) if cap > 0.0 else 0.0)
                        continue
                    raise HTTPError(
                        urljoin(URL_DKMH, action),
                        503,
                        "MyBK transient HTTP 200 overload/empty response",
                        HTTPMessage(),
                        None,
                    )
                return st, final_url, body, attempt_gen
            raise RuntimeError("Unreachable retry exhaustion")  # pragma: no cover

        status, final_url, html, last_gen = _call_with_transient_retry()
        if _is_sso_login_response(final_url, html, status):
            _reprime_struts_session(action, last_gen, tolerate_errors=False)
            status, final_url, html, _ = _call_with_transient_retry()
            if _is_sso_login_response(final_url, html, status):
                raise ValueError(_SESSION_EXPIRED_MSG)
        if aimd is not None:
            aimd.on_success()
        return html

    return _ensure_dkmh_form, _post_with_retry


def _quick_refresh_dkmh_via_http(
    *,
    quick_codes: tuple[str, ...],
    existing_workspace: WorkspaceData,
    storage_state: dict[str, Any] | None,
    target_dot_hint: str = "",
    session_out: dict[str, Any] | None = None,
    prog: ScanProgress | None = None,
    emit: Callable[[str, int, str], None] | None = None,
    client: _ReadOnlyHttpClient | None = None,
    audit_mode: str = "session",
    initial_form_html: str | None = None,
    mybk_health: str = "",
) -> WorkspaceData:
    """Fast 0-Playwright read-only DKMH quick seat refresh using guarded stdlib HTTP + CAS TGC."""
    if client is None and not has_valid_mybk_cookies(storage_state):
        raise ValueError(_SESSION_EXPIRED_MSG)

    quick_codes = tuple(
        dict.fromkeys(c.strip().upper() for c in quick_codes if isinstance(c, str) and c.strip())
    )
    eff_prog = prog if prog is not None else ScanProgress()
    emit_lock = threading.Lock()

    def _emit_local(stage: str, pct: int, msg: str) -> None:
        with emit_lock:
            if emit is not None:
                emit(stage, pct, msg)
            else:
                eff_prog.stage = stage
                eff_prog.percent = pct
                eff_prog.message = msg

    init_degraded = _is_degraded_mybk_health(mybk_health)
    _emit_local(
        "dkmh",
        15,
        (
            f"MyBK đang chậm/quá tải — đang kiểm tra tuần tự sĩ số {len(quick_codes)} môn..."
            if init_degraded
            else f"Đang kiểm tra nhanh sĩ số {len(quick_codes)} môn qua HTTP chỉ đọc..."
        ),
    )
    owns_client = client is None
    http = client or _ReadOnlyHttpClient(
        storage_state,
        prog=eff_prog,
        timeout=_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS if init_degraded else 15.0,
    )
    profile = _resolve_dkmh_scan_profile(http, mybk_health=mybk_health)
    workers = profile.workers
    aimd = _AimdConcurrencyController(initial_limit=workers, min_limit=1, max_limit=workers)
    reauth_ctx: dict[str, str] = {"hk_id": "", "dot_id": ""}
    _ensure_dkmh_form, _post_with_retry = _make_dkmh_http_caller(
        http,
        reauth_ctx,
        aimd=aimd,
        max_transient_retries=profile.max_transient_retries,
        backoff_base=profile.backoff_base,
        backoff_cap=profile.backoff_cap,
        reprime_wait_timeout=profile.reprime_wait_timeout,
    )

    try:
        form_page_html = initial_form_html if initial_form_html is not None else _ensure_dkmh_form()
        eff_dot_hint = target_dot_hint or existing_workspace.dot_dk_name or ""
        semester_map = parse_dkmh_semester_map(form_page_html)
        real_hocky_ids = _extract_real_hocky_ids(form_page_html)
        if not real_hocky_ids:
            try:
                st_home, url_home, home_html = http.get(URL_DKMH_HOME)
                if not _is_sso_login_response(url_home, home_html, st_home):
                    home_hk_ids = _extract_real_hocky_ids(home_html)
                    if home_hk_ids:
                        real_hocky_ids = home_hk_ids
                    for k_sem, v_hk in parse_dkmh_semester_map(home_html).items():
                        semester_map.setdefault(k_sem, v_hk)
            except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                pass
        hocky_ids = real_hocky_ids or ["710"]

        hint_term = _normalize_optional_term(eff_dot_hint) or _normalize_optional_term(
            existing_workspace.term
        )
        preferred_hk_id = semester_map.get(hint_term, "") if hint_term else ""

        def _fetch_q_dots(hk_id: str) -> list[dict[str, Any]]:
            # Always fetch per user session: dot list carries student-specific dotDKHocVienId & is_open.
            try:
                dot_html = _post_with_retry("getDanhSachDotDK.action", {"hocKyId": hk_id})
            except HTTPError as exc:
                raise RuntimeError(_format_dkmh_http_error("getDanhSachDotDK.action", exc)) from exc
            return parse_dkmh_dot_list_html(hk_id, dot_html)

        cache_hits_lock = threading.Lock()
        shared_cache_hits = [0]

        all_dots: list[dict[str, Any]] = []
        probed_hk_ids: list[str] = []
        chosen_dot: dict[str, Any] | None = None
        if preferred_hk_id:
            probed_hk_ids.append(preferred_hk_id)
            all_dots.extend(_fetch_q_dots(preferred_hk_id))
            chosen_dot = select_latest_dkmh_dot(all_dots, eff_dot_hint)

        if chosen_dot is None:
            fallback_hk_ids = [hk for hk in hocky_ids[:8] if hk != preferred_hk_id]
            for hk_id in fallback_hk_ids:
                probed_hk_ids.append(hk_id)
                all_dots.extend(_fetch_q_dots(hk_id))
                if eff_dot_hint and select_latest_dkmh_dot(all_dots, eff_dot_hint) is not None:
                    break
                if (not eff_dot_hint) and any(d.get("is_open") for d in all_dots):
                    break
            chosen_dot = select_latest_dkmh_dot(all_dots, eff_dot_hint)
            if chosen_dot is None and all_dots:
                chosen_dot = select_latest_dkmh_dot(all_dots, "")

        if chosen_dot is None:
            if target_dot_hint and all_dots:
                avail_str = ", ".join(
                    dict.fromkeys(
                        d["dot_code"]
                        for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
                    )
                )
                raise ValueError(
                    f"Không tìm thấy đợt '{target_dot_hint}'. Các đợt hiện có trên MyBK: {avail_str}."
                )
            diag_parts = [f"Đã kiểm tra {len(probed_hk_ids)} học kỳ trên MyBK DKMH"]
            if eff_prog.blocked_urls:
                diag_parts.append(f"URL bị chặn: {', '.join(eff_prog.blocked_urls[:4])}")
            diag_suffix = f" ({'; '.join(diag_parts)})"
            raise ValueError(
                f"Không tìm thấy đợt đăng ký môn học đang mở trên MyBK DKMH (đã giữ nguyên 0 lệnh ghi){diag_suffix}."
            )

        discovered_dots = tuple(
            dict.fromkeys(
                d["dot_code"] for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
            )
        )
        available_dots = tuple(
            dict.fromkeys((*discovered_dots, *existing_workspace.available_dots))
        )
        selected_hk_id = str(chosen_dot["hoc_ky_id"])
        selected_dot_id = str(chosen_dot["dot_id"])
        selected_hv_id = str(chosen_dot["hv_id"])
        dot_dk_name = str(chosen_dot["dot_code"])
        term_code = str(chosen_dot["term_code"])

        _emit_local("dkmh", 35, f"Đang đọc dữ liệu đợt {dot_dk_name} (chỉ đọc)...")
        try:
            _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
        except HTTPError as exc:
            raise RuntimeError(_format_dkmh_http_error("ketQuaDangKyView.action", exc)) from exc
        reauth_ctx["hk_id"] = selected_hk_id

        try:
            lich_dk_html = _post_with_retry(
                "getLichDangKy.action",
                {"dotDKId": selected_dot_id, "dotDKHocVienId": selected_hv_id},
            )
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            logger.warning("MyBK getLichDangKy.action degraded to dot label fallback: %s", exc)
            lich_dk_html = ""
        dot_start, dot_end = parse_dkmh_schedule_window(lich_dk_html)
        if not dot_start and not dot_end:
            dot_start, dot_end = parse_dkmh_schedule_window(str(chosen_dot.get("label", "")))
        dot_is_open = bool(chosen_dot.get("is_open", False))
        dot_status_note = str(chosen_dot.get("reason") or "").strip()

        try:
            _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
        except HTTPError as exc:
            raise RuntimeError(
                _format_dkmh_http_error("getDanhSachMonHocDangKy.action", exc)
            ) from exc
        reauth_ctx["dot_id"] = selected_dot_id

        ketqua_ok = False
        try:
            ketqua_html = _post_with_retry("getKetQuaDangKy.action", {})
            registered_d1 = parse_dkmh_ketqua_html(ketqua_html)
            ketqua_ok = True
        except HTTPError as exc:
            if not dot_is_open:
                logger.warning(
                    "MyBK getKetQuaDangKy.action HTTP %s on closed dot %s; degrading gracefully",
                    exc.code,
                    dot_dk_name,
                )
                registered_d1 = {}
            else:
                raise RuntimeError(_format_dkmh_http_error("getKetQuaDangKy.action", exc)) from exc

        quick_set = {c.upper() for c in quick_codes}
        q_cache_ttl = _dkmh_cache_ttl_seconds(quick=True)

        q_found: dict[str, str] = {}
        q_found_meta: dict[str, tuple[str, str, int]] = {}
        for qc in quick_codes:
            hit_mh, cached_mh = _SHARED_MONHOC_ID_CACHE.get(("monhoc_id", str(selected_dot_id), qc))
            if hit_mh and isinstance(cached_mh, tuple) and cached_mh:
                q_found[qc] = str(cached_mh[0])
                if len(cached_mh) >= 3:
                    q_found_meta[qc] = (str(cached_mh[0]), str(cached_mh[1]), int(cached_mh[2]))
                else:
                    q_found_meta[qc] = (str(cached_mh[0]), qc, 3)
                with cache_hits_lock:
                    shared_cache_hits[0] += 1

        unknown_quick = sorted(c for c in quick_set if c not in q_found)
        q_prefixes, q_prefix_expected = _build_adaptive_search_prefixes(unknown_quick)
        q_prefixes = q_prefixes[:40]

        def _fetch_q_prefix(pref: str, *, bypass: bool = False) -> dict[str, tuple[str, str, int]]:
            def _load() -> dict[str, tuple[str, str, int]]:
                s_html = _post_with_retry(
                    "searchMonHocDangKy.action",
                    {"msmh": pref},
                    timeout=profile.section_timeout,
                )
                parsed_all = _parse_dkmh_search_all_ids(s_html)
                for q_code, q_mhid in _parse_dkmh_search_quick_ids(s_html, quick_codes).items():
                    parsed_all.setdefault(q_code, (q_mhid, q_code, 3))
                return parsed_all

            parsed_map, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("prefix", str(selected_dot_id), pref.upper()),
                _load,
                ttl_seconds=q_cache_ttl,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            for c_code, triple in parsed_map.items():
                _SHARED_MONHOC_ID_CACHE.put(
                    ("monhoc_id", str(selected_dot_id), c_code.upper()),
                    triple,
                    ttl_seconds=1800.0,
                )
            return parsed_map

        def _fetch_q_sections(
            code: str, mh_id: str, *, bypass: bool = False
        ) -> list[WorkspaceSection]:
            secs, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("course", str(selected_dot_id), code.upper()),
                lambda: _scrub_sections_for_shared_cache(
                    parse_dkmh_sections_html(
                        code,
                        _post_with_retry(
                            "getThongTinNhomLopMonHoc.action",
                            {"monHocId": mh_id},
                            timeout=profile.section_timeout,
                        ),
                    )
                ),
                ttl_seconds=q_cache_ttl,
                negative_ttl_seconds=0.0,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            return secs

        _emit_local(
            "dkmh_search",
            55,
            f"Đang quét nhanh sĩ số {len(quick_codes)} môn trong {dot_dk_name}...",
        )

        sections_by_code: dict[str, list[WorkspaceSection]] = {}
        failed_codes: set[str] = set()
        attempted_ops = 0
        failed_ops = 0
        searched_q_prefixes: set[str] = set(q_prefixes)
        scheduled_q: set[str] = set()
        completed_q = 0
        est_total_q = max(1, len(quick_codes))

        if workers > 1 and (len(q_prefixes) + len(q_found)) > 1:
            q_prefix_hits_count = 0
            q_prefix_failed_ops = 0
            pass1_q_failed_prefixes: list[str] = []
            pass1_q_failed_courses: list[str] = []
            with ThreadPoolExecutor(max_workers=workers) as pool:
                pending: dict[Future[Any], tuple[str, str]] = {}
                for code, mh_id in sorted(q_found.items()):
                    scheduled_q.add(code)
                    attempted_ops += 1
                    pending[pool.submit(_fetch_q_sections, code, mh_id)] = ("course", code)
                for pref in q_prefixes:
                    attempted_ops += 1
                    pending[pool.submit(_fetch_q_prefix, pref)] = ("prefix", pref)

                while pending:
                    done_futs, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in done_futs:
                        kind, key_str = pending.pop(fut)
                        if kind in {"prefix", "fallback_prefix"}:
                            try:
                                parsed_map = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                q_prefix_failed_ops += 1
                                pass1_q_failed_prefixes.append(key_str)
                                for exp_c in q_prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_q:
                                        failed_codes.add(exp_c)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                q_prefix_failed_ops += 1
                                pass1_q_failed_prefixes.append(key_str)
                                for exp_c in q_prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_q:
                                        failed_codes.add(exp_c)
                                continue

                            q_prefix_hits_count += len(parsed_map)
                            for c_code, triple in parsed_map.items():
                                if c_code in quick_set:
                                    q_found[c_code] = triple[0]
                                    q_found_meta[c_code] = triple
                                    if c_code not in scheduled_q:
                                        scheduled_q.add(c_code)
                                        attempted_ops += 1
                                        pending[
                                            pool.submit(_fetch_q_sections, c_code, triple[0])
                                        ] = ("course", c_code)

                            for sub_p, sub_expected in _compute_truncation_subprefixes(
                                key_str,
                                parsed_map,
                                q_prefix_expected.get(key_str, ()),
                                q_found,
                                searched_q_prefixes,
                            ):
                                searched_q_prefixes.add(sub_p)
                                q_prefix_expected[sub_p] = sub_expected
                                attempted_ops += 1
                                pending[pool.submit(_fetch_q_prefix, sub_p)] = (
                                    "fallback_prefix",
                                    sub_p,
                                )
                        else:
                            try:
                                sections_by_code[key_str] = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_q_failed_courses.append(key_str)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_q_failed_courses.append(key_str)
                                continue
                            completed_q += 1
                            _emit_local(
                                "dkmh_sections",
                                65 + int(30 * min(completed_q, est_total_q) / est_total_q),
                                f"Đang cập nhật sĩ số {key_str} ({completed_q}/{max(len(scheduled_q), 1)})...",
                            )

            if q_prefixes and q_prefix_hits_count == 0 and q_prefix_failed_ops < len(q_prefixes):
                # Contention fallback: re-establish Struts2 DKMH state and retry sequentially.
                pass1_q_prefix_failed = q_prefix_failed_ops
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    q_retry_queue = list(q_prefixes)
                    q_retry_searched = set(q_prefixes)
                    q_retry_hits = 0
                    while q_retry_queue:
                        pref = q_retry_queue.pop(0)
                        attempted_ops += 1
                        try:
                            parsed_map = _fetch_q_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            for exp_c in q_prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_q:
                                    failed_codes.add(exp_c)
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            for exp_c in q_prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_q:
                                    failed_codes.add(exp_c)
                            continue
                        q_retry_hits += len(parsed_map)
                        for exp_c in q_prefix_expected.get(pref, ()):
                            failed_codes.discard(exp_c)
                        for c_code, triple in parsed_map.items():
                            if c_code in quick_set:
                                q_found[c_code] = triple[0]
                                q_found_meta[c_code] = triple
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            q_prefix_expected.get(pref, ()),
                            q_found,
                            q_retry_searched,
                        ):
                            q_retry_searched.add(sub_p)
                            searched_q_prefixes.add(sub_p)
                            q_prefix_expected[sub_p] = sub_expected
                            q_retry_queue.append(sub_p)
                    if q_retry_hits > 0 and pass1_q_prefix_failed > 0:
                        failed_ops = max(0, failed_ops - pass1_q_prefix_failed)
                        attempted_ops = max(1, attempted_ops - len(q_prefixes))
                    retry_q_codes = sorted(c for c in q_found if c not in sections_by_code)
                    for idx_q, code in enumerate(retry_q_codes, 1):
                        _emit_local(
                            "dkmh_sections",
                            65 + int(30 * idx_q / max(1, len(retry_q_codes))),
                            f"Đang cập nhật sĩ số {code} ({idx_q}/{len(retry_q_codes)})...",
                        )
                        scheduled_q.add(code)
                        attempted_ops += 1
                        try:
                            sections_by_code[code] = _fetch_q_sections(code, q_found[code])
                            failed_codes.discard(code)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            failed_codes.add(code)
            elif (
                (pass1_q_failed_prefixes or pass1_q_failed_courses)
                and attempted_ops > 0
                and (failed_ops / attempted_ops) < 0.5
            ):
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    recovered_q_courses: list[str] = []
                    partial_q_queue = list(dict.fromkeys(pass1_q_failed_prefixes))[:6]
                    while partial_q_queue:
                        pref = partial_q_queue.pop(0)
                        try:
                            parsed_map = _fetch_q_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            continue
                        failed_ops = max(0, failed_ops - 1)
                        is_trunc_q = len(parsed_map) >= 35
                        for exp_c in q_prefix_expected.get(pref, ()):
                            if (not is_trunc_q) or (exp_c in parsed_map):
                                failed_codes.discard(exp_c)
                        for c_code, triple in parsed_map.items():
                            if c_code in quick_set:
                                q_found[c_code] = triple[0]
                                q_found_meta[c_code] = triple
                                if c_code not in sections_by_code:
                                    recovered_q_courses.append(c_code)
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            q_prefix_expected.get(pref, ()),
                            q_found,
                            searched_q_prefixes,
                        ):
                            searched_q_prefixes.add(sub_p)
                            q_prefix_expected[sub_p] = sub_expected
                            if len(partial_q_queue) < 6:
                                partial_q_queue.append(sub_p)
                    partial_qc_queue = list(
                        dict.fromkeys([*pass1_q_failed_courses, *recovered_q_courses])
                    )[:10]
                    for code in partial_qc_queue:
                        if code in sections_by_code or code not in q_found:
                            continue
                        was_failed_before = code in failed_codes
                        scheduled_q.add(code)
                        try:
                            sections_by_code[code] = _fetch_q_sections(
                                code, q_found[code], bypass=True
                            )
                            failed_codes.discard(code)
                            if was_failed_before:
                                failed_ops = max(0, failed_ops - 1)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            if not was_failed_before:
                                failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            if not was_failed_before:
                                failed_codes.add(code)
        else:
            q_queue = list(q_prefixes)
            while q_queue:
                pref = q_queue.pop(0)
                attempted_ops += 1
                try:
                    parsed_map = _fetch_q_prefix(pref)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.update(q_prefix_expected.get(pref, ()))
                    continue
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.update(q_prefix_expected.get(pref, ()))
                    continue
                for c_code, triple in parsed_map.items():
                    if c_code in quick_set:
                        q_found[c_code] = triple[0]
                        q_found_meta[c_code] = triple
                for sub_p, sub_expected in _compute_truncation_subprefixes(
                    pref,
                    parsed_map,
                    q_prefix_expected.get(pref, ()),
                    q_found,
                    searched_q_prefixes,
                ):
                    searched_q_prefixes.add(sub_p)
                    q_prefix_expected[sub_p] = sub_expected
                    q_queue.append(sub_p)

            q_to_fetch = sorted(q_found)
            total_q = max(1, len(q_to_fetch))
            for idx_q, code in enumerate(q_to_fetch, 1):
                _emit_local(
                    "dkmh_sections",
                    65 + int(30 * idx_q / total_q),
                    f"Đang cập nhật sĩ số {code} ({idx_q}/{len(q_to_fetch)})...",
                )
                attempted_ops += 1
                try:
                    sections_by_code[code] = _fetch_q_sections(code, q_found[code])
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.add(code)
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.add(code)

        # Guarded exact-code rescue (only when prior hits exist and small batch <=15 preserves prefix cap)
        if (
            q_found
            and len(quick_set) <= 15
            and (attempted_ops <= 0 or (failed_ops / attempted_ops) < 0.5)
        ):
            missing_q_rescue = [
                c for c in sorted(quick_set) if c not in q_found and c not in searched_q_prefixes
            ][:10]
            for code in missing_q_rescue:
                searched_q_prefixes.add(code)
                try:
                    parsed_map = _fetch_q_prefix(code, bypass=True)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    continue
                except (HTTPError, URLError, TimeoutError, OSError):
                    continue
                for c_code, triple in parsed_map.items():
                    if c_code in quick_set:
                        q_found[c_code] = triple[0]
                        q_found_meta[c_code] = triple
                if code in q_found and code not in sections_by_code:
                    failed_codes.discard(code)
                    scheduled_q.add(code)
                    try:
                        sections_by_code[code] = _fetch_q_sections(code, q_found[code], bypass=True)
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        failed_codes.add(code)
                    except (HTTPError, URLError, TimeoutError, OSError):
                        failed_codes.add(code)

        if attempted_ops > 0 and (failed_ops / attempted_ops) >= 0.5:
            raise RuntimeError(
                f"MyBK DKMH phản hồi lỗi quá nhiều ({failed_ops}/{attempted_ops} truy vấn thất bại). Vui lòng thử lại."
            )

        if failed_codes:
            eff_prog.partial_failed_codes = sorted(failed_codes)

        refreshed_sections: list[WorkspaceSection] = []
        refreshed_codes: set[str] = set()
        for code in sorted(sections_by_code):
            refreshed_sections.extend(sections_by_code[code])
            refreshed_codes.add(code)

        merged_sections = [
            s for s in existing_workspace.sections if s.code.upper() not in refreshed_codes
        ]
        merged_sections.extend(refreshed_sections)

        existing_course_codes = {c.code.upper() for c in existing_workspace.courses}
        missing_refreshed_codes = [
            c
            for c in sorted(refreshed_codes)
            if c not in existing_course_codes and sections_by_code.get(c)
        ]
        merged_courses = list(existing_workspace.courses)
        if missing_refreshed_codes:
            shared_courses = load_shared_courses()
            for code in missing_refreshed_codes:
                meta_triple = q_found_meta.get(code)
                name_c = meta_triple[1] if meta_triple else code
                tc_c = meta_triple[2] if meta_triple else 3
                merged_courses.append(
                    _build_dkmh_workspace_course(
                        code, name_c, tc_c, shared_courses, outside_ctdt=True
                    )
                )

        q_notes_list = [
            (
                f"Quét nhanh sĩ số chỉ đọc 100% — HTTP trực tiếp (0 Chromium): "
                f"{eff_prog.allowed_requests} yêu cầu .action, {eff_prog.blocked_requests} bị chặn."
            ),
            (
                f"Đã cập nhật mới sĩ số cho {len(refreshed_codes)}/{len(quick_codes)} môn "
                f"({len(refreshed_sections)} nhóm lớp) trong {dot_dk_name}."
            ),
        ]
        if profile.degraded:
            q_notes_list.append(
                f"Chế độ chống nghẽn MyBK: tự chuyển sang 1 luồng tuần tự (chờ tối đa {int(profile.section_timeout)}s/truy vấn)."
            )
        if shared_cache_hits[0] > 0:
            q_notes_list.append(
                f"Tối ưu dùng chung dữ liệu lớp mở ĐKMH: {shared_cache_hits[0]} lượt đọc từ cache RAM (giảm tải MyBK)."
            )
        if failed_codes:
            q_notes_list.append(
                f"Bỏ qua an toàn {len(failed_codes)} môn phản hồi chậm từ MyBK: {', '.join(sorted(failed_codes)[:8])}."
            )
        q_notes = tuple(q_notes_list)

        if session_out is not None:
            fresh_state = http.export_storage_state()
            session_out.clear()
            session_out.update(fresh_state)

        _emit_local(
            "done",
            100,
            f"Đã cập nhật nhanh sĩ số {len(refreshed_codes)} môn trong {dot_dk_name}.",
        )
        return existing_workspace.model_copy(
            update={
                "term": term_code,
                "dot_dk_name": dot_dk_name,
                "available_dots": available_dots or existing_workspace.available_dots,
                "dot_start": dot_start or existing_workspace.dot_start,
                "dot_end": dot_end or existing_workspace.dot_end,
                "dot_is_open": dot_is_open,
                "dot_status_note": dot_status_note,
                "courses": tuple(merged_courses),
                "registered_d1": registered_d1 if ketqua_ok else existing_workspace.registered_d1,
                "sections": tuple(merged_sections),
                "scan_audit": ScanAudit(
                    source_mode=f"mybk_quick_{audit_mode}",
                    read_only_verified=True,
                    allowed_requests=eff_prog.allowed_requests,
                    blocked_requests=eff_prog.blocked_requests,
                    scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
                    notes=q_notes,
                ),
            }
        )
    finally:
        if owns_client:
            http.close()


_CAPSTONE_THESIS_RE = re.compile(
    r"(?:đồ\s*án\s*tốt\s*nghiệp|luận\s*văn\s*tốt\s*nghiệp|thực\s*tập\s*tốt\s*nghiệp|"
    r"\bđatn\b|\blvtn\b|\btttn\b|\bcapstone\b)",
    re.IGNORECASE,
)


def _has_unsatisfied_strict_prereq(
    c_obj: WorkspaceCourse,
    effective_passed: set[str],
    attempted_codes: set[str] | None = None,
) -> bool:
    """Return True iff ``c_obj`` has an unmet TQ (prerequisite) or unattempted HT (prior).

    - ``prerequisite`` (TQ): target must be in ``effective_passed``.
    - ``prior`` (HT): target must be in ``attempted_codes`` (any recorded attempt including F, or active).
    NEVER prunes on ``corequisite``, ``recommended``, or ``unresolved`` rules.
    """
    studied = effective_passed if attempted_codes is None else attempted_codes
    own_code = c_obj.code.strip().upper()
    for rule in c_obj.rules:
        if rule.kind not in {"prerequisite", "prior"}:
            continue
        req_code = rule.code.strip().upper()
        if not req_code or req_code == own_code:
            continue
        if rule.kind == "prerequisite" and req_code not in effective_passed:
            return True
        if rule.kind == "prior" and req_code not in studied:
            return True
    return False


def _is_capstone_or_thesis_course(c_obj: WorkspaceCourse) -> bool:
    """Return True for capstone / graduation thesis / graduation internship courses."""
    if c_obj.canonical_category in {"thesis", "capstone", "internship_grad"}:
        return True
    return bool(_CAPSTONE_THESIS_RE.search(c_obj.name or ""))


def _build_adaptive_search_prefixes(
    unknown_codes: Iterable[str],
) -> tuple[list[str], dict[str, list[str]]]:
    """Build adaptive 3-char prefix set-cover when >=2 distinct 4-char prefixes share ``code[:3]``, else 4-char."""
    cleaned = sorted(
        {c.strip().upper() for c in unknown_codes if isinstance(c, str) and len(c.strip()) >= 4}
    )
    by_p3: dict[str, list[str]] = {}
    for code in cleaned:
        by_p3.setdefault(code[:3], []).append(code)

    prefixes: list[str] = []
    prefix_expected: dict[str, list[str]] = {}
    for p3 in sorted(by_p3):
        grp = by_p3[p3]
        distinct_p4 = sorted({c[:4] for c in grp})
        if len(distinct_p4) >= 2:
            prefixes.append(p3)
            prefix_expected[p3] = grp
        else:
            p4 = distinct_p4[0]
            if p4 not in prefix_expected:
                prefixes.append(p4)
                prefix_expected[p4] = []
            prefix_expected[p4].extend(grp)
    return prefixes, prefix_expected


def _compute_truncation_subprefixes(
    pref: str,
    parsed_map: dict[str, tuple[str, str, int]],
    expected_codes: Iterable[str],
    already_found: dict[str, Any],
    already_searched: set[str],
    *,
    truncation_threshold: int = 35,
) -> list[tuple[str, list[str]]]:
    """Return finer sub-prefixes (3->4 or 4->5/exact-6) when MyBK search truncates high row counts."""
    if len(parsed_map) < truncation_threshold:
        return []
    missed = [c for c in expected_codes if c not in parsed_map and c not in already_found]
    if not missed:
        return []
    out: list[tuple[str, list[str]]] = []
    if len(pref) == 3:
        for p4 in sorted({c[:4] for c in missed if len(c) >= 4}):
            if p4 not in already_searched:
                out.append((p4, [c for c in missed if c.startswith(p4)]))
    elif len(pref) == 4:
        by_p5: dict[str, list[str]] = {}
        for c in missed:
            if len(c) >= 5:
                by_p5.setdefault(c[:5], []).append(c)
        for p5 in sorted(by_p5):
            grp = by_p5[p5]
            sub_p = grp[0] if len(grp) == 1 else p5
            if sub_p not in already_searched:
                out.append((sub_p, grp))
    return out


def _build_dkmh_workspace_course(
    code: str,
    name_c: str,
    tc_c: int,
    shared_courses: dict[str, dict[str, Any]],
    *,
    outside_ctdt: bool = False,
) -> WorkspaceCourse:
    """Build a WorkspaceCourse for a DKMH-discovered course absent from CTĐT, using catalog metadata."""
    upper = code.strip().upper()
    base = shared_courses.get(upper)
    clean_name = name_c.strip() if name_c else ""
    if base is not None:
        base_name = str(base.get("name") or "").strip()
        if clean_name and clean_name != upper and len(clean_name) > len(base_name):
            eff_name = clean_name
        else:
            eff_name = base_name or clean_name or upper
        base_cr = int(base.get("credits", 0))
        # Use catalog credits when DKMH row fell back to bare placeholder (name==code or default 3 != catalog)
        # or reported 0 while catalog has positive credits; otherwise preserve explicit DKMH credits.
        if ((clean_name == upper or tc_c == 3) and 0 <= base_cr <= 12) or (
            tc_c <= 0 and base_cr > 0
        ):
            eff_credits = base_cr
        else:
            eff_credits = tc_c if 0 <= tc_c <= 12 else base_cr
        home_cat = str(base.get("cat") or "")
    else:
        eff_name = clean_name or upper
        eff_credits = tc_c if 0 <= tc_c <= 12 else 0
        home_cat = ""

    zc_extra = classify_zero_credit_course(
        upper, eff_name, credits=eff_credits, canonical_category=home_cat
    )
    is_aux_non_tctd = upper.startswith("LA") or zc_extra.bucket in {
        "pe",
        "defense",
        "sk_skills",
        "sp_oisp",
        "shcd",
        "jp_lang",
        "jp_culture",
        "remedial_en",
        "cntn_d3",
    }
    if is_aux_non_tctd:
        bucket_to_cat = {
            "pe": "pe",
            "defense": "defense",
            "sk_skills": "soft_skills_env",
            "sp_oisp": "soft_skills_env",
            "jp_culture": "soft_skills_env",
            "jp_lang": "foreign_lang",
            "remedial_en": "foreign_lang",
            "shcd": "grad_condition",
            "cntn_d3": "major_core" if upper[2:3] in {"3", "4"} else "major_foundation",
        }
        cat = (
            "foreign_lang"
            if upper.startswith("LA")
            else bucket_to_cat.get(zc_extra.bucket, home_cat)
        )
        return WorkspaceCourse(
            code=upper,
            name=eff_name,
            credits=0 if zc_extra.is_zero_credit else eff_credits,
            mandatory_term=None,
            canonical_category=cat,
            is_mandatory=False if outside_ctdt else None,
            outside_ctdt=bool(outside_ctdt) if upper.startswith("LA100") else False,
        )

    if outside_ctdt:
        cat = "foreign_lang" if upper.startswith("LA") else "free_elective"
        return WorkspaceCourse(
            code=upper,
            name=eff_name,
            credits=eff_credits,
            mandatory_term=None,
            canonical_category=cat,
            is_mandatory=False,
            outside_ctdt=True,
        )

    cat = "foreign_lang" if upper.startswith("LA") else home_cat
    return WorkspaceCourse(
        code=upper,
        name=eff_name,
        credits=eff_credits,
        canonical_category=cat,
        outside_ctdt=False,
    )


def _prepare_course_enrichment(
    *,
    ctdt_data: dict[str, Any],
    tkb_data: dict[str, Any],
    registered_d1: dict[str, str],
    enrichment: dict[str, dict[str, Any]],
    protected_codes: Iterable[str] = (),
    target_term: str = "",
) -> dict[str, Any]:
    """Merge CTĐT + TKB + universal 13-faculty catalog enrichment and compute search prefixes."""
    courses_map: dict[str, WorkspaceCourse] = dict(ctdt_data["courses"])
    for act_code, (act_name, act_tc) in tkb_data.get("active_courses", {}).items():
        if act_code not in courses_map:
            courses_map[act_code] = WorkspaceCourse(
                code=act_code, name=act_name or act_code, credits=act_tc
            )
        elif courses_map[act_code].credits == 0 and act_tc > 0:
            prev_c = courses_map[act_code]
            courses_map[act_code] = prev_c.model_copy(update={"credits": act_tc})

    prog_raw_name = ctdt_data.get("program_name") or ""
    prog_raw_code = str(ctdt_data.get("program_code") or "").strip()
    match_name_query = (
        f"{prog_raw_name} {prog_raw_code}".strip()
        if prog_raw_code and prog_raw_code.upper() not in prog_raw_name.upper()
        else prog_raw_name
    )
    raw_ctdt_cohort = ctdt_data.get("cohort_year")
    preferred_cohort = int(raw_ctdt_cohort) if raw_ctdt_cohort else None
    detected_student_class = str(
        tkb_data.get("student_class") or ctdt_data.get("student_class") or ""
    ).strip()
    all_seen_codes = set(courses_map) | set(registered_d1) | set(tkb_data["active"])
    matched_prog = match_program_for_workspace(
        match_name_query,
        all_seen_codes,
        preferred_cohort=preferred_cohort,
        student_class=detected_student_class,
    )
    matched_program_id = ""
    matched_program_code = prog_raw_code
    matched_faculty_name = str(ctdt_data.get("faculty_name") or "").strip()
    matched_cohort_year: int | None = preferred_cohort
    matched_primary_prefixes: list[str] = []
    matched_prog_note = ""
    matched_prog_enr: dict[str, Any] | None = None

    if matched_prog is not None:
        prog_enr = build_program_enrichment(matched_prog)
        matched_prog_enr = prog_enr
        matched_program_id = str(prog_enr.get("program_id") or "")
        matched_program_code = prog_raw_code or str(prog_enr.get("program_code") or "")
        matched_faculty_name = str(prog_enr.get("faculty") or "") or matched_faculty_name
        raw_cy = prog_enr.get("cohort_year")
        matched_cohort_year = int(raw_cy) if raw_cy else matched_cohort_year
        matched_primary_prefixes = list(prog_enr.get("primary_prefixes") or [])
        matched_prog_note = (
            f"Khớp CTĐT chính thức: {prog_enr['major']} "
            f"({prog_enr['cohort']} · {prog_enr['faculty']})."
        )
        # Protect real MyBK CTĐT for non-CQ tracks (CTQT 2+2, CTTA, ĐHNB, CNTN):
        # enrich metadata on MyBK courses while keeping MyBK's is_mandatory flag and
        # never injecting extra CQ-only courses absent from the student's actual MyBK CTĐT.
        early_track = resolve_student_track_profile(
            program_name=prog_raw_name,
            program_id=matched_program_id,
            program_code=prog_raw_code,
            faculty_id=str(matched_prog.get("faculty_id") or ""),
            faculty_name=matched_faculty_name,
            student_class=detected_student_class,
            detected_prefix=str(tkb_data.get("detected_prefix") or ""),
            cohort_year=matched_cohort_year,
            course_codes=all_seen_codes,
            course_names=[c.name for c in courses_map.values()],
            registered_d1=registered_d1,
            primary_prefixes=matched_primary_prefixes,
        )
        protect_non_cq_ctdt = (
            early_track.track in {"CTQT", "CTTA", "DHNB", "CNTN"} and len(ctdt_data["courses"]) >= 5
        )
        for code, meta in prog_enr["courses"].items():
            code_u = code.strip().upper()
            valid_rules = tuple(
                Rule.model_validate(r)
                for r in meta.get("rules", ())
                if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", str(r.get("code", "")))
            )
            eff_cat = "foreign_lang" if code_u.startswith("LA") else str(meta.get("category") or "")
            meta_mand = bool(meta.get("mandatory", False))
            meta_credits = int(meta["credits"])
            meta_groups = tuple(meta.get("groups", ()))
            force_zero_non_gpa = meta_credits == 0 and is_non_gpa_category_or_code(
                code_u, str(meta["name"]), meta_groups, canonical_category=eff_cat
            )
            if code in courses_map:
                old = courses_map[code]
                if protect_non_cq_ctdt and old.is_mandatory is not None:
                    eff_mand: bool | None = old.is_mandatory
                elif code_u in _CTDT_ENGLISH_CODES:
                    eff_mand = bool(old.is_mandatory) or meta_mand
                else:
                    eff_mand = meta_mand
                eff_credits = (
                    0
                    if force_zero_non_gpa
                    else (old.credits if (old.credits > 0 or meta_credits == 0) else meta_credits)
                )
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=old.name if len(old.name) > len(str(meta["name"])) else str(meta["name"]),
                    credits=eff_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=valid_rules,
                    catalog=old.catalog,
                    canonical_category=eff_cat,
                    is_mandatory=eff_mand,
                    outside_ctdt=False,
                )
            elif not protect_non_cq_ctdt:
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=str(meta["name"]),
                    credits=meta_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=valid_rules,
                    canonical_category=eff_cat,
                    is_mandatory=meta_mand,
                    outside_ctdt=False,
                )
    else:
        prog_low = prog_raw_name.lower()
        cs_major_codes = sum(1 for c in all_seen_codes if re.fullmatch(r"CO[23]\d{3}", c.upper()))
        is_cs_student = (
            any(k in prog_low for k in ("khoa học máy tính", "khmt", "7480101", "_mt_"))
            or cs_major_codes >= 2
        )
        for code, meta in enrichment.items():
            code_u = code.strip().upper()
            enr_cat = "foreign_lang" if code_u.startswith("LA") else ""
            meta_credits = int(meta["credits"])
            meta_groups = tuple(meta.get("groups", ()))
            force_zero_non_gpa = meta_credits == 0 and is_non_gpa_category_or_code(
                code_u, str(meta["name"]), meta_groups, canonical_category=enr_cat
            )
            if code in courses_map:
                old = courses_map[code]
                eff_credits = (
                    0
                    if force_zero_non_gpa
                    else (old.credits if (old.credits > 0 or meta_credits == 0) else meta_credits)
                )
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=old.name if len(old.name) > len(str(meta["name"])) else str(meta["name"]),
                    credits=eff_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=tuple(Rule.model_validate(r) for r in meta.get("rules", ())),
                    catalog=old.catalog,
                    canonical_category=enr_cat or old.canonical_category,
                    is_mandatory=(
                        (bool(old.is_mandatory) or meta.get("mandatory_term") is not None)
                        if code_u in _CTDT_ENGLISH_CODES
                        else old.is_mandatory
                    ),
                    outside_ctdt=old.outside_ctdt,
                )
            elif is_cs_student:
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=str(meta["name"]),
                    credits=meta_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=tuple(Rule.model_validate(r) for r in meta.get("rules", ())),
                    canonical_category=enr_cat,
                    is_mandatory=(
                        meta.get("mandatory_term") is not None
                        if code_u in _CTDT_ENGLISH_CODES
                        else None
                    ),
                )

    for code, c_obj in list(courses_map.items()):
        if (
            code.strip().upper() in _CTDT_ENGLISH_CODES
            and c_obj.canonical_category != "foreign_lang"
        ):
            courses_map[code] = c_obj.model_copy(update={"canonical_category": "foreign_lang"})

    matched_faculty_id = (
        str(matched_prog.get("faculty_id") or "") if matched_prog is not None else ""
    )
    detected_prefix = str(
        detect_class_prefix_from_progress(
            registered_d1=registered_d1,
            course_codes=all_seen_codes,
            course_names=[c.name for c in courses_map.values()],
            program_name=prog_raw_name,
            student_class=detected_student_class,
            faculty_id=matched_faculty_id,
            fallback_prefix=str(tkb_data.get("detected_prefix") or ""),
        )["prefix"]
    )

    grades_map: dict[str, Grade] = ctdt_data["grades"]
    active_set = set(tkb_data["active"])
    active_term_canon = _normalize_optional_term(tkb_data.get("active_term"))
    target_term_canon = _normalize_optional_term(target_term)
    same_term_as_active = bool(
        target_term_canon and active_term_canon and target_term_canon == active_term_canon
    )
    prior_active_set = set() if same_term_as_active else active_set
    grades_unavailable = bool(ctdt_data.get("grades_unavailable"))
    prog_tctl_gates: dict[str, int] = (
        {
            str(k).strip().upper(): int(v)
            for k, v in (matched_prog_enr.get("tctl_gates") or {}).items()
            if str(k).strip() and v is not None
        }
        if matched_prog_enr is not None
        else {}
    )

    def _is_grad_cond(c_obj: WorkspaceCourse) -> bool:
        zc = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
        )
        return not zc.schedulable

    def _is_non_tctl(c_obj: WorkspaceCourse) -> bool:
        return is_non_gpa_course(
            c_obj.code,
            c_obj.name,
            c_obj.credits,
            c_obj.groups,
            canonical_category=c_obj.canonical_category,
        )

    def _is_grade_passed(g: Grade) -> bool:
        canon_lt = canonicalize_mybk_grade_letter(g.letter) or ""
        return canon_lt in _PASSED_GRADE_LETTERS or (
            not canon_lt and g.score is not None and g.score >= 4.0
        )

    earned_codes = {c for c, g in grades_map.items() if _is_grade_passed(g)}
    computed_ctdt_earned = sum(
        courses_map[c].credits
        for c in earned_codes
        if c in courses_map and not _is_non_tctl(courses_map[c])
    )
    reconciled_earned, tctl_fix_note = reconcile_earned_credits(
        ctdt_data["earned_credits"],
        computed_ctdt_earned,
        total_courses=len(ctdt_data["courses"]),
    )
    earned_est = reconciled_earned if reconciled_earned is not None else computed_ctdt_earned
    active_est = sum(
        courses_map[c].credits
        for c in (prior_active_set - earned_codes)
        if c in courses_map and not _is_non_tctl(courses_map[c])
    )
    standing = evaluate_standing(earned_est, active_est, True)
    effective_passed = earned_codes | prior_active_set
    attempted_codes: set[str] = (
        {
            c
            for c, g in grades_map.items()
            if g.attempted or g.score is not None or bool(g.letter and g.letter.strip())
        }
        | effective_passed
        | active_set
    )
    protected_set = set(registered_d1) | {
        c.strip().upper() for c in protected_codes if isinstance(c, str) and c.strip()
    }

    wanted_codes: set[str] = set(protected_set)
    pruned_count = 0
    for code, c_obj in courses_map.items():
        if code in protected_set:
            wanted_codes.add(code)
            continue
        if code in prior_active_set or _is_grad_cond(c_obj):
            continue
        if code.strip().upper() in _CTDT_ENGLISH_CODES:
            wanted_codes.add(code)
            continue
        g = grades_map.get(code)
        if g is not None and _is_grade_passed(g):
            lt = canonicalize_mybk_grade_letter(g.letter) or ""
            is_imp = lt in {"B+", "B", "C+", "C", "D+", "D"} or (
                not lt and g.score is not None and 4.0 <= g.score < 8.5
            )
            if not is_imp:
                continue
        if code not in grades_map and not grades_unavailable:
            if _has_unsatisfied_strict_prereq(c_obj, effective_passed, attempted_codes):
                pruned_count += 1
                continue
            code_u = code.strip().upper()
            if code_u in prog_tctl_gates:
                if standing.projected_tctl < prog_tctl_gates[code_u]:
                    pruned_count += 1
                    continue
            else:
                exempt_tctl_zero = (
                    code.startswith("SK")
                    or is_japanese_language_course(code, c_obj.name)
                    or is_shcd_schedulable_code(code)
                )
                if not exempt_tctl_zero:
                    if (
                        re.fullmatch(r"[A-Z]{2}3\d{3}", code)
                        and not standing.unlocks_3xxx
                        and not (c_obj.mandatory_term is not None and c_obj.mandatory_term <= 4)
                    ):
                        pruned_count += 1
                        continue
                    if (
                        re.fullmatch(r"[A-Z]{2}4\d{3}", code)
                        and standing.projected_tctl < 80
                        and not (c_obj.mandatory_term is not None and c_obj.mandatory_term <= 6)
                    ):
                        pruned_count += 1
                        continue
                if _is_capstone_or_thesis_course(c_obj) and standing.projected_tctl < 90:
                    pruned_count += 1
                    continue
        wanted_codes.add(code)

    is_sparse_ctdt = len(wanted_codes) <= len(registered_d1) + 5
    if is_sparse_ctdt:
        search_prefixes = _expand_sparse_search_prefixes(wanted_codes, registered_d1, active_set)
    else:
        search_prefixes, _ = _build_adaptive_search_prefixes(wanted_codes)
    if not search_prefixes:
        if matched_primary_prefixes:
            search_prefixes = [
                *(f"{p}20" for p in matched_primary_prefixes[:2]),
                *(f"{p}30" for p in matched_primary_prefixes[:2]),
                "SP10",
                "IM10",
                "MT10",
                "LA10",
                "LA20",
            ]
        else:
            search_prefixes = ["CO20", "CO30", "CO31", "SP10", "IM10", "MT10", "LA10", "LA20"]

    auto_tctd_codes: tuple[str, ...] = ()
    is_dual_degree_prog = (
        matched_prog_enr is not None and "song_nganh" in matched_program_id.lower()
    )
    if not is_dual_degree_prog and (matched_prog_enr is not None or len(courses_map) >= 15):
        if matched_prog_enr is not None:
            eff_tctd_primaries = matched_primary_prefixes
            block_quotas_tctd = compute_canonical_block_quotas(
                matched_prog_enr, courses_map, primary_prefixes=eff_tctd_primaries
            )
            eff_prog_ctdt_codes = {
                str(c).strip().upper()
                for c in (matched_prog_enr.get("courses") or {})
                if str(c).strip()
            }
        else:
            pfx_counts = Counter(
                c[:2].upper()
                for c in courses_map
                if len(c) >= 4
                and c[:2].isalpha()
                and c[:2].upper() not in {"MT", "PH", "SP", "LA", "PE", "MI", "SA", "SK"}
            )
            eff_tctd_primaries = [pfx for pfx, cnt in pfx_counts.most_common(2) if cnt >= 3]
            block_quotas_tctd = {}
            eff_prog_ctdt_codes = set()

        fe_quota_tctd = int(block_quotas_tctd.get("free_elective", 0) or 0)
        b23_done_tctd = any(
            is_management_b23(
                c,
                courses_map[c].groups if c in courses_map else (),
                canonical_category=(courses_map[c].canonical_category if c in courses_map else ""),
                primary_prefixes=eff_tctd_primaries,
            )
            for c in (effective_passed | set(registered_d1))
        )
        shared_for_tctd = load_shared_courses()
        tctd_audit = audit_tctd_progress(
            block_quotas=block_quotas_tctd,
            courses_by_code=courses_map,
            grades=grades_map.values(),
            active_codes=prior_active_set,
            d1_codes=set(registered_d1),
            shared_courses=shared_for_tctd,
            program_enrichment=matched_prog_enr,
            program_id=matched_program_id,
            faculty_name=matched_faculty_name,
            primary_prefixes=eff_tctd_primaries,
            b23_done=b23_done_tctd,
            projected_tctl=standing.projected_tctl,
            assume_current_term_passed=True,
        )
        needs_auto_tctd = (
            (tctd_audit["status"] != "satisfied" and int(tctd_audit["remaining"]) > 0)
            if fe_quota_tctd > 0
            else (int(tctd_audit["done"]) < 9)
        )
        if needs_auto_tctd:
            ctdt_codes_for_auto = eff_prog_ctdt_codes | {
                c_code.strip().upper()
                for c_code, c_item in courses_map.items()
                if not c_item.outside_ctdt and c_item.canonical_category != "free_elective"
            }
            tctd_ctx = TctdStudentContext(
                program_id=matched_program_id,
                faculty_name=matched_faculty_name,
                primary_prefixes=frozenset(p.strip().upper() for p in eff_tctd_primaries if p),
                ctdt_codes=frozenset(ctdt_codes_for_auto),
                taken_codes=frozenset(effective_passed | set(registered_d1)),
                effective_passed_codes=frozenset(effective_passed),
                b23_done=b23_done_tctd,
                projected_tctl=standing.projected_tctl,
                free_elective_quota=fe_quota_tctd,
                free_elective_remaining=(
                    int(tctd_audit["remaining"]) if fe_quota_tctd > 0 else None
                ),
                free_elective_satisfied=False,
            )
            auto_tctd_codes = select_auto_scan_tctd_codes(
                shared_for_tctd,
                ctx=tctd_ctx,
                exclude_codes=(
                    set(courses_map)
                    | set(grades_map)
                    | active_set
                    | set(registered_d1)
                    | protected_set
                ),
                max_codes=8,
            )

    # Auto-scan K25+ Supplementary Skills (SK1001..SK4003) when student is K25+ and still needs SK quota
    auto_sk_codes: tuple[str, ...] = ()
    scan_track_profile = resolve_student_track_profile(
        program_name=prog_raw_name,
        program_id=matched_program_id,
        program_code=matched_program_code,
        faculty_id=matched_faculty_id,
        faculty_name=matched_faculty_name,
        student_class=detected_student_class,
        detected_prefix=detected_prefix,
        cohort_year=matched_cohort_year,
        course_codes=all_seen_codes,
        course_names=[c.name for c in courses_map.values()],
        registered_d1=registered_d1,
        primary_prefixes=matched_primary_prefixes,
    )
    if scan_track_profile.sk_quota > 0 and (matched_prog_enr is not None or len(courses_map) >= 15):
        sk_done_codes = {
            c for c in (effective_passed | set(registered_d1)) if c.strip().upper().startswith("SK")
        }
        if len(sk_done_codes) < scan_track_profile.sk_quota:
            missing_sk = tuple(
                sorted(
                    c
                    for c in SK_SUPPLEMENTARY_CODES
                    if c not in sk_done_codes and c not in active_set
                )
            )
            if missing_sk:
                auto_sk_codes = missing_sk
                wanted_codes.update(missing_sk)
                if not any(p.startswith("SK") for p in search_prefixes):
                    search_prefixes.append("SK")

    return {
        "courses_map": courses_map,
        "grades_map": grades_map,
        "active_set": active_set,
        "detected_student_class": detected_student_class,
        "detected_prefix": detected_prefix,
        "matched_program_id": matched_program_id,
        "matched_program_code": matched_program_code,
        "matched_faculty_name": matched_faculty_name,
        "matched_cohort_year": matched_cohort_year,
        "matched_prog_note": matched_prog_note,
        "reconciled_earned": reconciled_earned,
        "tctl_fix_note": tctl_fix_note,
        "standing": standing,
        "wanted_codes": wanted_codes,
        "auto_tctd_codes": auto_tctd_codes,
        "auto_sk_codes": auto_sk_codes,
        "pruned_count": pruned_count,
        "is_sparse_ctdt": is_sparse_ctdt,
        "search_prefixes": search_prefixes,
    }


def _finalize_workspace_from_scan(
    *,
    ctdt_data: dict[str, Any],
    tkb_data: dict[str, Any],
    enriched: dict[str, Any],
    registered_d1: dict[str, str],
    all_sections: list[WorkspaceSection],
    to_fetch_count: int,
    term_code: str,
    dot_dk_name: str,
    available_dots: tuple[str, ...],
    dot_start: str,
    dot_end: str,
    dot_is_open: bool,
    dot_status_note: str,
    prog: ScanProgress,
    audit_mode: str,
    app_diag_note: str = "",
    shared_cache_hits: int = 0,
    lag_mode_note: str = "",
) -> WorkspaceData:
    """Assemble final ``WorkspaceData`` and ``ScanAudit`` from pure-HTTP scan results."""
    courses_map: dict[str, WorkspaceCourse] = enriched["courses_map"]
    grades_map: dict[str, Grade] = enriched["grades_map"]
    active_set: set[str] = enriched["active_set"]
    standing = enriched["standing"]

    audit_notes = [
        (
            f"Đã xác minh chỉ đọc 100% — HTTP trực tiếp (0 Chromium): "
            f"{prog.allowed_requests} yêu cầu .action cho phép, "
            f"{prog.blocked_requests} yêu cầu ngoài danh mục bị chặn."
        ),
        (
            f"Nguồn quét: CTĐT {len(ctdt_data['courses'])} môn ({len(grades_map)} điểm) · "
            f"TKB {len(active_set)} môn đang học · "
            f"ĐKMH {to_fetch_count} môn ({len(all_sections)} nhóm lớp)."
        ),
    ]
    if lag_mode_note:
        audit_notes.append(lag_mode_note)
    if shared_cache_hits > 0:
        audit_notes.append(
            f"Tối ưu dùng chung dữ liệu lớp mở ĐKMH: {shared_cache_hits} lượt đọc từ cache RAM (giảm tải MyBK)."
        )
    if prog.partial_failed_codes:
        audit_notes.append(
            f"Bỏ qua an toàn {len(prog.partial_failed_codes)} môn phản hồi chậm từ MyBK: "
            f"{', '.join(prog.partial_failed_codes[:8])}."
        )
    if app_diag_note:
        audit_notes.append(app_diag_note)
    if enriched["matched_prog_note"]:
        audit_notes.append(str(enriched["matched_prog_note"]))
    if enriched["tctl_fix_note"]:
        audit_notes.append(str(enriched["tctl_fix_note"]))
    if prog.blocked_urls:
        audit_notes.append(f"URL bị chặn: {', '.join(prog.blocked_urls[:6])}")

    _, inferred_target_sem = infer_student_semesters(
        courses_by_code=courses_map,
        active_codes=active_set,
        registered_d1=registered_d1,
        earned_credits=standing.earned_credits,
        active_credits=standing.active_credits,
        term=term_code,
        active_term=tkb_data["active_term"],
        target_semester=None,
        program_name=ctdt_data["program_name"] or "",
        student_class=enriched["detected_student_class"],
    )

    return WorkspaceData(
        term=term_code,
        dot_dk_name=dot_dk_name,
        available_dots=available_dots,
        dot_start=dot_start,
        dot_end=dot_end,
        dot_is_open=dot_is_open,
        dot_status_note=dot_status_note,
        active_term=tkb_data["active_term"],
        program_name=ctdt_data["program_name"] or "Chương trình đào tạo HCMUT",
        program_id=enriched["matched_program_id"],
        program_code=enriched.get("matched_program_code") or ctdt_data.get("program_code") or "",
        faculty_name=enriched["matched_faculty_name"],
        cohort_year=enriched["matched_cohort_year"],
        total_credits_required=int(ctdt_data.get("total_credits_required") or 0),
        student_class=enriched["detected_student_class"],
        detected_prefix=enriched["detected_prefix"],
        target_semester=inferred_target_sem,
        earned_credits=enriched["reconciled_earned"],
        gpa_4=ctdt_data["gpa_4"],
        gpa_10=ctdt_data["gpa_10"],
        courses=tuple(courses_map.values()),
        grades=tuple(grades_map.values()),
        active=tuple(tkb_data["active"]),
        registered_d1=registered_d1,
        sections=tuple(all_sections),
        current_tkb_rows=tuple(tkb_data.get("tkb_rows") or ()),
        scan_audit=ScanAudit(
            source_mode=f"mybk_live_{audit_mode}",
            read_only_verified=True,
            allowed_requests=prog.allowed_requests,
            blocked_requests=prog.blocked_requests,
            scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
            notes=tuple(audit_notes),
        ),
    )


def _scan_mybk_via_http(
    *,
    mode: Literal["credentials", "session"],
    audit_mode: str,
    username: str = "",
    password: str = "",
    root_dir: Path | None = None,
    target_dot_hint: str = "",
    quick_codes: tuple[str, ...] = (),
    extra_codes: tuple[str, ...] = (),
    is_quick_refresh: bool = False,
    existing_workspace: WorkspaceData | None = None,
    storage_state: dict[str, Any] | None = None,
    session_out: dict[str, Any] | None = None,
    prog: ScanProgress,
    emit: Callable[[str, int, str], None],
    tkb_only: bool = False,
    client: _ReadOnlyHttpClient | None = None,
    cached_ctdt_tkb: tuple[dict[str, Any], dict[str, Any], str] | None = None,
    ctdt_tkb_out: dict[str, Any] | None = None,
    mybk_health: str = "",
) -> WorkspaceData:
    """Full / TKB-only / quick-refresh MyBK scanner over pure stdlib HTTP (0 Playwright)."""
    emit_lock = threading.Lock()

    def _emit_safe(stage: str, pct: int, msg: str) -> None:
        with emit_lock:
            emit(stage, pct, msg)

    init_degraded = _is_degraded_mybk_health(mybk_health)
    owns_client = client is None
    http = client or _ReadOnlyHttpClient(
        storage_state,
        prog=prog,
        timeout=_DKMH_OVERLOAD_HTTP_TIMEOUT_SECONDS if init_degraded else 15.0,
    )
    profile = _resolve_dkmh_scan_profile(http, mybk_health=mybk_health)
    workers = profile.workers
    aimd = _AimdConcurrencyController(initial_limit=workers, min_limit=1, max_limit=workers)
    reauth_ctx: dict[str, str] = {"hk_id": "", "dot_id": ""}
    _ensure_dkmh_form, _post_with_retry = _make_dkmh_http_caller(
        http,
        reauth_ctx,
        aimd=aimd,
        max_transient_retries=profile.max_transient_retries,
        backoff_base=profile.backoff_base,
        backoff_cap=profile.backoff_cap,
        reprime_wait_timeout=profile.reprime_wait_timeout,
    )

    def _snapshot_cookies() -> None:
        if session_out is None:
            return
        fresh = http.export_storage_state()
        if has_valid_mybk_cookies(fresh):
            session_out.clear()
            session_out.update(fresh)

    try:
        # Stage 1: Authenticate via pure-HTTP CAS SSO or verify existing RAM cookies
        initial_form_html: str | None = None
        initial_app_response: tuple[int, str, str] | None = None
        if mode == "credentials":
            _emit_safe(
                "login",
                14,
                "Đang xác thực tài khoản SSO qua HTTP chỉ đọc (chỉ giữ trong RAM)...",
            )
            login_service = URL_APP_CAS_LOGIN if tkb_only else URL_DKMH
            st_login, post_final_url, post_html = _cas_login_via_http(
                http,
                username=username,
                password=password,
                service_url=login_service,
            )
            _snapshot_cookies()
            if tkb_only:
                initial_app_response = (st_login, post_final_url, post_html)
            elif urlsplit(post_final_url).path.split(";", 1)[0] == "/dkmh/dangKyMonHocForm.action":
                initial_form_html = post_html
        else:
            if client is None and not has_valid_mybk_cookies(storage_state):
                raise ValueError(_SESSION_EXPIRED_MSG)
            _emit_safe("login", 14, "Đang dùng lại phiên MyBK trong RAM (HTTP chỉ đọc)...")

        if is_quick_refresh and existing_workspace is not None:
            username = ""
            password = ""
            merged_quick_codes = tuple(dict.fromkeys((*quick_codes, *extra_codes)))
            return _quick_refresh_dkmh_via_http(
                quick_codes=merged_quick_codes,
                existing_workspace=existing_workspace,
                storage_state=storage_state,
                target_dot_hint=target_dot_hint,
                session_out=session_out,
                prog=prog,
                emit=_emit_safe,
                client=http,
                audit_mode=audit_mode,
                initial_form_html=initial_form_html,
                mybk_health=mybk_health,
            )

        # Stage 2 & 3: Reuse per-session RAM CTĐT and TKB caches independently on warm rescan
        cached_ctdt_raw = cached_ctdt_tkb[0] if cached_ctdt_tkb is not None else None
        cached_tkb_raw = cached_ctdt_tkb[1] if cached_ctdt_tkb is not None else None
        cached_diag_raw = cached_ctdt_tkb[2] if cached_ctdt_tkb is not None else ""
        reuse_ctdt = bool(
            (not tkb_only) and isinstance(cached_ctdt_raw, dict) and cached_ctdt_raw.get("courses")
        )
        reuse_tkb = bool(
            (not tkb_only)
            and isinstance(cached_tkb_raw, dict)
            and (cached_tkb_raw.get("tkb_rows") or cached_tkb_raw.get("active"))
        )

        if (
            reuse_ctdt
            and reuse_tkb
            and isinstance(cached_ctdt_raw, dict)
            and isinstance(cached_tkb_raw, dict)
        ):
            ctdt_data = copy.deepcopy(cached_ctdt_raw)
            tkb_data = copy.deepcopy(cached_tkb_raw)
            app_diag_note = f"{cached_diag_raw} [ctdt_tkb=ram_cache]".strip()
            _emit_safe("ctdt", 48, "Đang dùng lại CTĐT & TKB trong phiên RAM (bỏ qua 7 API)...")
        else:
            ctdt_data, tkb_data, app_diag_note = _fetch_ctdt_and_tkb_via_http(
                http,
                mode=mode,
                need_ctdt=(not tkb_only) and (not reuse_ctdt),
                need_tkb=tkb_only or (not reuse_tkb),
                emit=_emit_safe,
                username=username,
                password=password,
                initial_app_response=initial_app_response,
                prog=prog,
                degraded=profile.degraded,
            )
            if reuse_ctdt and isinstance(cached_ctdt_raw, dict):
                ctdt_data = copy.deepcopy(cached_ctdt_raw)
                app_diag_note = f"{app_diag_note} [ctdt=ram_cache]".strip()
            if reuse_tkb and isinstance(cached_tkb_raw, dict):
                tkb_data = copy.deepcopy(cached_tkb_raw)
                app_diag_note = f"{app_diag_note} [tkb=ram_cache]".strip()
            if ctdt_tkb_out is not None and not tkb_only:
                ctdt_tkb_out.clear()
                has_ctdt = bool(ctdt_data.get("courses")) and not bool(
                    ctdt_data.get("grades_unavailable")
                )
                has_tkb = bool(tkb_data.get("tkb_rows") or tkb_data.get("active"))
                if has_ctdt:
                    ctdt_tkb_out["ctdt_data"] = copy.deepcopy(ctdt_data)
                if has_tkb:
                    ctdt_tkb_out["tkb_data"] = copy.deepcopy(tkb_data)
                if has_ctdt or has_tkb:
                    ctdt_tkb_out["diag_note"] = app_diag_note
        # Immediately scrub credentials once Stage 1 + Stage 2 /app/ CAS handshake complete.
        username = ""
        password = ""
        _snapshot_cookies()

        if tkb_only:
            _snapshot_cookies()
            tkb_rows_out = tuple(tkb_data.get("tkb_rows") or ())
            if not tkb_rows_out:
                raise ValueError("Không tìm thấy buổi học nào trên trang Thời khóa biểu MyBK.")
            _emit_safe(
                "done",
                100,
                f"Đã quét {len(tkb_rows_out)} buổi học từ TKB MyBK ({tkb_data['active_term'] or 'kỳ hiện tại'}).",
            )
            if existing_workspace is not None:
                merged_courses_tkb: dict[str, WorkspaceCourse] = {
                    c.code.upper(): c for c in existing_workspace.courses
                }
                for act_code, (act_name, act_tc) in tkb_data.get("active_courses", {}).items():
                    cu = act_code.strip().upper()
                    if cu and cu not in merged_courses_tkb:
                        merged_courses_tkb[cu] = WorkspaceCourse(
                            code=cu, name=act_name or cu, credits=max(0, int(act_tc or 0))
                        )
                for row_t in tkb_rows_out:
                    cu = row_t.code.strip().upper()
                    if cu and cu not in merged_courses_tkb:
                        merged_courses_tkb[cu] = WorkspaceCourse(
                            code=cu, name=row_t.name or cu, credits=max(0, int(row_t.credits or 0))
                        )
                return existing_workspace.model_copy(
                    update={
                        "current_tkb_rows": tkb_rows_out,
                        "active_term": tkb_data["active_term"] or existing_workspace.active_term,
                        "active": (
                            tuple(tkb_data["active"])
                            if tkb_data["active"]
                            else existing_workspace.active
                        ),
                        "courses": tuple(merged_courses_tkb.values()),
                    }
                )
            eff_term = tkb_data["active_term"] or "HK261"
            tkb_courses_map: dict[str, WorkspaceCourse] = {}
            for act_code, (act_name, act_tc) in tkb_data.get("active_courses", {}).items():
                cu = act_code.strip().upper()
                if cu:
                    tkb_courses_map[cu] = WorkspaceCourse(
                        code=cu, name=act_name or cu, credits=max(0, int(act_tc or 0))
                    )
            for row_t in tkb_rows_out:
                cu = row_t.code.strip().upper()
                if not cu:
                    continue
                prev_c = tkb_courses_map.get(cu)
                if prev_c is None:
                    tkb_courses_map[cu] = WorkspaceCourse(
                        code=cu, name=row_t.name or cu, credits=max(0, int(row_t.credits or 0))
                    )
                elif prev_c.credits == 0 and row_t.credits > 0:
                    tkb_courses_map[cu] = prev_c.model_copy(update={"credits": int(row_t.credits)})
            tkb_student_class = str(
                tkb_data.get("student_class") or ctdt_data.get("student_class") or ""
            ).strip()
            tkb_prog_name = str(ctdt_data.get("program_name") or "").strip()
            tkb_notes = [
                (
                    f"Quét TKB chỉ đọc 100% — HTTP trực tiếp (0 Chromium): "
                    f"{len(tkb_rows_out)} buổi học."
                )
            ]
            if app_diag_note:
                tkb_notes.append(app_diag_note)
            return WorkspaceData(
                term=eff_term,
                active_term=eff_term,
                program_name=tkb_prog_name,
                student_class=tkb_student_class,
                detected_prefix=str(tkb_data.get("detected_prefix") or "L"),
                courses=tuple(tkb_courses_map.values()),
                active=tuple(tkb_data["active"]),
                current_tkb_rows=tkb_rows_out,
                scan_audit=ScanAudit(
                    source_mode=f"mybk_tkb_{audit_mode}",
                    read_only_verified=True,
                    allowed_requests=prog.allowed_requests,
                    blocked_requests=prog.blocked_requests,
                    scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
                    notes=tuple(tkb_notes),
                ),
            )

        # Stage 4: Scan DKMH (strictly read-only 8-endpoint allowlist)
        _emit_safe(
            "dkmh",
            56,
            "Đang kiểm tra các đợt đăng ký môn học gần nhất (HTTP chỉ đọc)...",
        )
        # Always refresh GET URL_DKMH after Stage 2/3 touched /app/ so Struts2 session is active.
        try:
            form_page_html = _ensure_dkmh_form()
        except HTTPError as exc:
            raise RuntimeError(_format_dkmh_http_error(URL_DKMH, exc)) from exc
        if (
            not _extract_real_hocky_ids(form_page_html)
            and initial_form_html
            and _extract_real_hocky_ids(initial_form_html)
        ):
            form_page_html = initial_form_html
        real_hocky_ids = _extract_real_hocky_ids(form_page_html)
        semester_map = parse_dkmh_semester_map(form_page_html)
        if not real_hocky_ids:
            try:
                st_home, url_home, home_html = http.get(URL_DKMH_HOME)
                if not _is_sso_login_response(url_home, home_html, st_home):
                    home_hk_ids = _extract_real_hocky_ids(home_html)
                    if home_hk_ids:
                        real_hocky_ids = home_hk_ids
                    for k_sem, v_hk in parse_dkmh_semester_map(home_html).items():
                        semester_map.setdefault(k_sem, v_hk)
            except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                pass
        hocky_ids = real_hocky_ids or ["710"]

        cache_hits_lock = threading.Lock()
        shared_cache_hits = [0]

        def _fetch_dots_for_hk(hk_id: str) -> list[dict[str, Any]]:
            # Always fetch per user session: dot list carries student-specific dotDKHocVienId & is_open.
            try:
                dot_html = _post_with_retry("getDanhSachDotDK.action", {"hocKyId": hk_id})
            except HTTPError as exc:
                raise RuntimeError(_format_dkmh_http_error("getDanhSachDotDK.action", exc)) from exc
            return parse_dkmh_dot_list_html(hk_id, dot_html)

        # Probe getDanhSachDotDK.action sequentially, breaking immediately once the newest open dot is found.
        probe_hk_ids = hocky_ids[:8]
        probed_hk_ids: list[str] = []
        all_dots: list[dict[str, Any]] = []
        for hk_id in probe_hk_ids:
            probed_hk_ids.append(hk_id)
            all_dots.extend(_fetch_dots_for_hk(hk_id))
            if target_dot_hint:
                if select_latest_dkmh_dot(all_dots, target_dot_hint) is not None:
                    break
            elif any(d.get("is_open") for d in all_dots) or (len(probed_hk_ids) >= 3 and all_dots):
                break

        chosen_dot = select_latest_dkmh_dot(all_dots, target_dot_hint)
        if chosen_dot is None:
            if target_dot_hint and all_dots:
                avail_str = ", ".join(
                    dict.fromkeys(
                        d["dot_code"]
                        for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
                    )
                )
                raise ValueError(
                    f"Không tìm thấy đợt '{target_dot_hint}'. Các đợt hiện có trên MyBK: {avail_str}."
                )
            diag_parts = [f"Đã kiểm tra {len(probed_hk_ids)} học kỳ trên MyBK DKMH"]
            if prog.blocked_urls:
                diag_parts.append(f"URL bị chặn: {', '.join(prog.blocked_urls[:4])}")
            diag_suffix = f" ({'; '.join(diag_parts)})"
            raise ValueError(
                f"Không tìm thấy đợt đăng ký môn học đang mở trên MyBK DKMH (đã giữ nguyên 0 lệnh ghi){diag_suffix}."
            )

        available_dots = tuple(
            dict.fromkeys(
                d["dot_code"] for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
            )
        )
        selected_hk_id = str(chosen_dot["hoc_ky_id"])
        selected_dot_id = str(chosen_dot["dot_id"])
        selected_hv_id = str(chosen_dot["hv_id"])
        dot_dk_name = str(chosen_dot["dot_code"])
        term_code = str(chosen_dot["term_code"])

        _emit_safe(
            "dkmh",
            62,
            f"Phát hiện {len(available_dots)} đợt ĐK — đang đọc đợt mới nhất: {dot_dk_name}...",
        )
        # Layer 3 active-course cross-check: read complete registration list for active_term
        active_term_canon = _normalize_optional_term(tkb_data.get("active_term"))
        active_hk_id = semester_map.get(active_term_canon, "")
        if (
            active_term_canon
            and active_term_canon != term_code
            and active_hk_id
            and active_hk_id != selected_hk_id
        ):
            try:
                act_html = _post_with_retry("ketQuaDangKyView.action", {"hocKyId": active_hk_id})
                act_codes, act_courses = parse_dkmh_term_courses_html(act_html)
                for ac in act_codes:
                    if ac not in tkb_data["active"]:
                        tkb_data["active"].append(ac)
                for ac, (aname, atc) in act_courses.items():
                    prev_p = tkb_data["active_courses"].get(ac)
                    if prev_p is None or (prev_p[1] == 0 and atc > 0):
                        tkb_data["active_courses"][ac] = (aname or ac, atc)
            except (HTTPError, URLError, TimeoutError, OSError):
                pass

        # Stateful DKMH session setup (strictly sequential)
        try:
            _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
        except HTTPError as exc:
            raise RuntimeError(_format_dkmh_http_error("ketQuaDangKyView.action", exc)) from exc
        reauth_ctx["hk_id"] = selected_hk_id
        try:
            lich_dk_html = _post_with_retry(
                "getLichDangKy.action",
                {"dotDKId": selected_dot_id, "dotDKHocVienId": selected_hv_id},
            )
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            logger.warning("MyBK getLichDangKy.action degraded to dot label fallback: %s", exc)
            lich_dk_html = ""
        dot_start, dot_end = parse_dkmh_schedule_window(lich_dk_html)
        if not dot_start and not dot_end:
            dot_start, dot_end = parse_dkmh_schedule_window(str(chosen_dot.get("label", "")))
        dot_is_open = bool(chosen_dot.get("is_open", False))
        dot_status_note = str(chosen_dot.get("reason") or "").strip()

        try:
            _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
        except HTTPError as exc:
            raise RuntimeError(
                _format_dkmh_http_error("getDanhSachMonHocDangKy.action", exc)
            ) from exc
        reauth_ctx["dot_id"] = selected_dot_id
        try:
            ketqua_html = _post_with_retry("getKetQuaDangKy.action", {})
            registered_d1 = parse_dkmh_ketqua_html(ketqua_html)
        except HTTPError as exc:
            if not dot_is_open:
                logger.warning(
                    "MyBK getKetQuaDangKy.action HTTP %s on closed dot %s; degrading gracefully",
                    exc.code,
                    dot_dk_name,
                )
                registered_d1 = {}
            else:
                raise RuntimeError(_format_dkmh_http_error("getKetQuaDangKy.action", exc)) from exc

        repo_root = root_dir or Path.cwd()
        enrichment = load_local_khmt_enrichment(repo_root)
        merged_protected_codes = tuple(dict.fromkeys((*quick_codes, *extra_codes)))
        enriched = _prepare_course_enrichment(
            ctdt_data=ctdt_data,
            tkb_data=tkb_data,
            registered_d1=registered_d1,
            enrichment=enrichment,
            protected_codes=merged_protected_codes,
            target_term=term_code,
        )
        courses_map: dict[str, WorkspaceCourse] = enriched["courses_map"]
        grades_map: dict[str, Grade] = enriched["grades_map"]
        active_set: set[str] = enriched["active_set"]
        standing = enriched["standing"]
        wanted_codes: set[str] = enriched["wanted_codes"]
        is_sparse_ctdt = bool(enriched["is_sparse_ctdt"])
        raw_auto_tctd = tuple(enriched.get("auto_tctd_codes") or ())
        active_auto_tctd: tuple[str, ...] = (
            (raw_auto_tctd[:3] if profile.degraded else raw_auto_tctd[:8])
            if (not is_quick_refresh and not quick_codes)
            else ()
        )
        target_codes = (
            wanted_codes | set(registered_d1) | set(merged_protected_codes) | set(active_auto_tctd)
        )

        # Resolve any wanted courses already indexed in shared public monHocId cache (0 prefix POST!)
        found_ids: dict[str, tuple[str, str, int]] = {}
        pre_resolved_codes: set[str] = set()
        for code in sorted(target_codes):
            hit_mh, cached_mh = _SHARED_MONHOC_ID_CACHE.get(
                ("monhoc_id", str(selected_dot_id), code.upper())
            )
            if hit_mh and isinstance(cached_mh, tuple) and len(cached_mh) == 3:
                found_ids[code] = (str(cached_mh[0]), str(cached_mh[1]), int(cached_mh[2]))
                pre_resolved_codes.add(code)
                with cache_hits_lock:
                    shared_cache_hits[0] += 1

        unknown_wanted = sorted(target_codes - pre_resolved_codes)
        adaptive_prefixes, prefix_expected = _build_adaptive_search_prefixes(unknown_wanted)
        protected_unknown = sorted(
            (set(registered_d1) | set(merged_protected_codes)) - pre_resolved_codes
        )
        protected_prefixes = [
            p for p in adaptive_prefixes if any(c.startswith(p) for c in protected_unknown)
        ]
        wanted_unknown = sorted(
            (wanted_codes - set(registered_d1) - set(merged_protected_codes)) - pre_resolved_codes
        )
        wanted_prefixes = [
            p for p in adaptive_prefixes if any(c.startswith(p) for c in wanted_unknown)
        ]
        if is_sparse_ctdt:
            raw_prefixes = list(enriched["search_prefixes"])
            search_prefixes: list[str] = list(
                dict.fromkeys(
                    [*protected_prefixes, *wanted_prefixes, *adaptive_prefixes, *raw_prefixes]
                )
            )[:60]
        else:
            search_prefixes = list(
                dict.fromkeys([*protected_prefixes, *wanted_prefixes, *adaptive_prefixes])
            )[:60]

        dkmh_cache_ttl = _dkmh_cache_ttl_seconds(quick=False)
        swr_stale_ttl = 300.0 if dkmh_cache_ttl > 0.0 else 0.0

        def _fetch_prefix(pref: str, *, bypass: bool = False) -> dict[str, tuple[str, str, int]]:
            parsed_map, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("prefix", str(selected_dot_id), pref.upper()),
                lambda: _parse_dkmh_search_all_ids(
                    _post_with_retry(
                        "searchMonHocDangKy.action",
                        {"msmh": pref},
                        timeout=profile.section_timeout,
                    )
                ),
                ttl_seconds=dkmh_cache_ttl,
                stale_ttl_seconds=swr_stale_ttl,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            for c_code, triple in parsed_map.items():
                _SHARED_MONHOC_ID_CACHE.put(
                    ("monhoc_id", str(selected_dot_id), c_code.upper()),
                    triple,
                    ttl_seconds=1800.0,
                )
            return parsed_map

        def _fetch_sections(
            code: str, mh_id: str, *, bypass: bool = False
        ) -> list[WorkspaceSection]:
            secs, from_cache = _SHARED_DKMH_CACHE.get_or_fetch(
                ("course", str(selected_dot_id), code.upper()),
                lambda: _scrub_sections_for_shared_cache(
                    parse_dkmh_sections_html(
                        code,
                        _post_with_retry(
                            "getThongTinNhomLopMonHoc.action",
                            {"monHocId": mh_id},
                            timeout=profile.section_timeout,
                        ),
                    )
                ),
                ttl_seconds=dkmh_cache_ttl,
                stale_ttl_seconds=swr_stale_ttl,
                negative_ttl_seconds=0.0,
                bypass_cache=bypass,
                sync_revalidate=True,
            )
            if from_cache:
                with cache_hits_lock:
                    shared_cache_hits[0] += 1
            return secs

        _emit_safe(
            "dkmh_search",
            68,
            (
                f"MyBK đang chậm/quá tải — quét tuần tự {dot_dk_name} ({len(search_prefixes)} nhóm mã)..."
                if profile.degraded
                else f"Đang tìm danh sách môn mở lớp trong {dot_dk_name} ({len(search_prefixes)} nhóm mã)..."
            ),
        )

        # Stage 5: Single persistent warm-TLS producer–consumer pipeline
        sections_by_code: dict[str, list[WorkspaceSection]] = {}
        scheduled_courses: set[str] = set()
        failed_codes: set[str] = set()
        searched_prefixes: set[str] = set(search_prefixes)
        attempted_ops = 0
        failed_ops = 0
        completed_courses = 0
        est_total_courses = max(1, len(target_codes))

        if workers > 1 and (len(search_prefixes) + len(pre_resolved_codes)) > 1:
            prefix_hits_count = 0
            pass1_prefix_failed_ops = 0
            pass1_failed_prefixes: list[str] = []
            pass1_failed_courses: list[str] = []
            with ThreadPoolExecutor(max_workers=workers) as pool:
                pending: dict[Future[Any], tuple[str, str]] = {}
                prefix_inflight = 0
                sparse_submitted = False

                # Immediately launch section fetches for courses already resolved in monHocId cache!
                for code in sorted(pre_resolved_codes):
                    scheduled_courses.add(code)
                    attempted_ops += 1
                    pending[pool.submit(_fetch_sections, code, found_ids[code][0])] = (
                        "course",
                        code,
                    )

                for pref in search_prefixes:
                    attempted_ops += 1
                    prefix_inflight += 1
                    pending[pool.submit(_fetch_prefix, pref)] = ("prefix", pref)

                while pending:
                    done_futs, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in done_futs:
                        kind, key_str = pending.pop(fut)
                        if kind in {"prefix", "fallback_prefix"}:
                            prefix_inflight -= 1
                            try:
                                parsed_map = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                pass1_prefix_failed_ops += 1
                                pass1_failed_prefixes.append(key_str)
                                for exp_c in prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_courses:
                                        failed_codes.add(exp_c)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                pass1_prefix_failed_ops += 1
                                pass1_failed_prefixes.append(key_str)
                                for exp_c in prefix_expected.get(key_str, ()):
                                    if exp_c not in scheduled_courses:
                                        failed_codes.add(exp_c)
                                continue

                            prefix_hits_count += len(parsed_map)
                            found_ids.update(parsed_map)

                            # Stream newly discovered target courses into the SAME warm pool immediately!
                            for c_code, triple in parsed_map.items():
                                if c_code in target_codes and c_code not in scheduled_courses:
                                    scheduled_courses.add(c_code)
                                    attempted_ops += 1
                                    pending[pool.submit(_fetch_sections, c_code, triple[0])] = (
                                        "course",
                                        c_code,
                                    )

                            # Adaptive 3->4 and 4->5/exact-6 fallback when MyBK search truncates rows
                            for sub_p, sub_expected in _compute_truncation_subprefixes(
                                key_str,
                                parsed_map,
                                prefix_expected.get(key_str, ()),
                                found_ids,
                                searched_prefixes,
                            ):
                                searched_prefixes.add(sub_p)
                                prefix_expected[sub_p] = sub_expected
                                attempted_ops += 1
                                prefix_inflight += 1
                                pending[pool.submit(_fetch_prefix, sub_p)] = (
                                    "fallback_prefix",
                                    sub_p,
                                )
                        else:
                            try:
                                sections_by_code[key_str] = fut.result()
                            except ValueError as exc:
                                if "SESSION_EXPIRED" in str(exc):
                                    for rem_f in pending:
                                        rem_f.cancel()
                                    raise
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_failed_courses.append(key_str)
                                continue
                            except (HTTPError, URLError, TimeoutError, OSError):
                                failed_ops += 1
                                failed_codes.add(key_str)
                                pass1_failed_courses.append(key_str)
                                continue
                            completed_courses += 1
                            denom = max(est_total_courses, len(scheduled_courses))
                            pct = 74 + int(20 * min(completed_courses, denom) / denom)
                            _emit_safe(
                                "dkmh_sections",
                                pct,
                                f"Đang quét lịch lớp {key_str} ({completed_courses}/{len(scheduled_courses)})...",
                            )

                    # Once all prefixes complete on sparse CTĐT, stream extra_open[:45] on the SAME pool
                    if is_sparse_ctdt and prefix_inflight == 0 and not sparse_submitted:
                        sparse_submitted = True
                        extra_open = [
                            c
                            for c in sorted(found_ids)
                            if c not in wanted_codes
                            and c not in registered_d1
                            and c not in active_set
                            and c not in grades_map
                            and not (
                                re.fullmatch(r"[A-Z]{2}4\d{3}", c) and standing.projected_tctl < 80
                            )
                        ]
                        for c_extra in extra_open[:45]:
                            if c_extra not in scheduled_courses:
                                scheduled_courses.add(c_extra)
                                attempted_ops += 1
                                pending[
                                    pool.submit(_fetch_sections, c_extra, found_ids[c_extra][0])
                                ] = ("course", c_extra)

            if (
                search_prefixes
                and prefix_hits_count == 0
                and pass1_prefix_failed_ops < len(search_prefixes)
            ):
                # Contention fallback: re-establish Struts2 DKMH state and retry sequentially.
                pass1_prefix_failed = pass1_prefix_failed_ops
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    retry_p_queue = list(search_prefixes)
                    retry_searched = set(search_prefixes)
                    retry_hits_count = 0
                    while retry_p_queue:
                        pref = retry_p_queue.pop(0)
                        attempted_ops += 1
                        try:
                            parsed_map = _fetch_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            for exp_c in prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_courses:
                                    failed_codes.add(exp_c)
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            for exp_c in prefix_expected.get(pref, ()):
                                if exp_c not in scheduled_courses:
                                    failed_codes.add(exp_c)
                            continue
                        retry_hits_count += len(parsed_map)
                        for exp_c in prefix_expected.get(pref, ()):
                            failed_codes.discard(exp_c)
                        found_ids.update(parsed_map)
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            prefix_expected.get(pref, ()),
                            found_ids,
                            retry_searched,
                        ):
                            retry_searched.add(sub_p)
                            searched_prefixes.add(sub_p)
                            prefix_expected[sub_p] = sub_expected
                            retry_p_queue.append(sub_p)
                    if retry_hits_count > 0 and pass1_prefix_failed > 0:
                        failed_ops = max(0, failed_ops - pass1_prefix_failed)
                        attempted_ops = max(1, attempted_ops - len(search_prefixes))
                    retry_targets = {c for c in found_ids if c in target_codes}
                    if is_sparse_ctdt:
                        extra_open_retry = [
                            c
                            for c in sorted(found_ids)
                            if c not in wanted_codes
                            and c not in registered_d1
                            and c not in active_set
                            and c not in grades_map
                            and not (
                                re.fullmatch(r"[A-Z]{2}4\d{3}", c) and standing.projected_tctl < 80
                            )
                        ]
                        retry_targets.update(extra_open_retry[:45])
                    retry_codes = sorted(c for c in retry_targets if c not in sections_by_code)
                    for idx_r, code in enumerate(retry_codes, 1):
                        _emit_safe(
                            "dkmh_sections",
                            74 + int(20 * idx_r / max(1, len(retry_codes))),
                            f"Đang quét lịch lớp {code} ({idx_r}/{len(retry_codes)})...",
                        )
                        scheduled_courses.add(code)
                        attempted_ops += 1
                        try:
                            sections_by_code[code] = _fetch_sections(code, found_ids[code][0])
                            failed_codes.discard(code)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_ops += 1
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_ops += 1
                            failed_codes.add(code)
            elif (
                (pass1_failed_prefixes or pass1_failed_courses)
                and attempted_ops > 0
                and (failed_ops / attempted_ops) < 0.5
            ):
                # Bounded sequential recovery pass for partial Pass-1 prefix/section failures
                reprime_ok = True
                try:
                    _ensure_dkmh_form()
                    _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                    _post_with_retry("getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    reprime_ok = False
                except (HTTPError, URLError, TimeoutError, OSError):
                    reprime_ok = False
                if reprime_ok:
                    recovered_courses: list[str] = []
                    partial_p_queue = list(dict.fromkeys(pass1_failed_prefixes))[:6]
                    while partial_p_queue:
                        pref = partial_p_queue.pop(0)
                        try:
                            parsed_map = _fetch_prefix(pref, bypass=True)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            continue
                        except (HTTPError, URLError, TimeoutError, OSError):
                            continue
                        failed_ops = max(0, failed_ops - 1)
                        is_trunc_p = len(parsed_map) >= 35
                        for exp_c in prefix_expected.get(pref, ()):
                            if (not is_trunc_p) or (exp_c in parsed_map):
                                failed_codes.discard(exp_c)
                        found_ids.update(parsed_map)
                        for c_code in parsed_map:
                            if c_code in target_codes and c_code not in sections_by_code:
                                recovered_courses.append(c_code)
                        for sub_p, sub_expected in _compute_truncation_subprefixes(
                            pref,
                            parsed_map,
                            prefix_expected.get(pref, ()),
                            found_ids,
                            searched_prefixes,
                        ):
                            searched_prefixes.add(sub_p)
                            prefix_expected[sub_p] = sub_expected
                            if len(partial_p_queue) < 6:
                                partial_p_queue.append(sub_p)
                    partial_c_queue = list(
                        dict.fromkeys([*pass1_failed_courses, *recovered_courses])
                    )[:10]
                    for code in partial_c_queue:
                        if code in sections_by_code or code not in found_ids:
                            continue
                        was_failed_before = code in failed_codes
                        scheduled_courses.add(code)
                        try:
                            sections_by_code[code] = _fetch_sections(
                                code, found_ids[code][0], bypass=True
                            )
                            failed_codes.discard(code)
                            if was_failed_before:
                                failed_ops = max(0, failed_ops - 1)
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            if not was_failed_before:
                                failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            if not was_failed_before:
                                failed_codes.add(code)
        else:
            p_queue = list(search_prefixes)
            while p_queue:
                pref = p_queue.pop(0)
                attempted_ops += 1
                try:
                    parsed_map = _fetch_prefix(pref)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.update(prefix_expected.get(pref, ()))
                    continue
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.update(prefix_expected.get(pref, ()))
                    continue
                found_ids.update(parsed_map)
                for sub_p, sub_expected in _compute_truncation_subprefixes(
                    pref,
                    parsed_map,
                    prefix_expected.get(pref, ()),
                    found_ids,
                    searched_prefixes,
                ):
                    searched_prefixes.add(sub_p)
                    prefix_expected[sub_p] = sub_expected
                    p_queue.append(sub_p)

            if is_sparse_ctdt:
                extra_open = [
                    c
                    for c in sorted(found_ids)
                    if c not in wanted_codes
                    and c not in registered_d1
                    and c not in active_set
                    and c not in grades_map
                    and not (re.fullmatch(r"[A-Z]{2}4\d{3}", c) and standing.projected_tctl < 80)
                ]
                seq_to_fetch = sorted(
                    {
                        *(c for c in found_ids if c in target_codes),
                        *extra_open[:45],
                    }
                )
            else:
                seq_to_fetch = sorted(c for c in found_ids if c in target_codes)

            total_fetch = max(1, len(seq_to_fetch))
            for idx_f, code in enumerate(seq_to_fetch, 1):
                pct = 74 + int(20 * idx_f / total_fetch)
                _emit_safe(
                    "dkmh_sections",
                    pct,
                    f"Đang quét lịch lớp {code} ({idx_f}/{len(seq_to_fetch)})...",
                )
                scheduled_courses.add(code)
                attempted_ops += 1
                mh_id, _, _ = found_ids[code]
                try:
                    sections_by_code[code] = _fetch_sections(code, mh_id)
                except ValueError as exc:
                    if "SESSION_EXPIRED" in str(exc):
                        raise
                    failed_ops += 1
                    failed_codes.add(code)
                except (HTTPError, URLError, TimeoutError, OSError):
                    failed_ops += 1
                    failed_codes.add(code)

        # Exact-code rescue for critical D1 or manually added extra courses missed by prefix search
        if attempted_ops <= 0 or (failed_ops / attempted_ops) < 0.5:
            critical_d1_missing = sorted(
                c for c in registered_d1 if c not in found_ids and c not in searched_prefixes
            )
            critical_extra_missing = (
                sorted(
                    c
                    for c in merged_protected_codes
                    if c not in found_ids
                    and c not in searched_prefixes
                    and c not in critical_d1_missing
                )
                if found_ids
                else []
            )
            rescue_codes = [*critical_d1_missing, *critical_extra_missing][:12]
            if rescue_codes:
                if critical_d1_missing:
                    try:
                        _ensure_dkmh_form()
                        _post_with_retry("ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                        _post_with_retry(
                            "getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id}
                        )
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                    except (HTTPError, URLError, TimeoutError, OSError):
                        pass
                for code in rescue_codes:
                    searched_prefixes.add(code)
                    try:
                        parsed_map = _fetch_prefix(code, bypass=True)
                    except ValueError as exc:
                        if "SESSION_EXPIRED" in str(exc):
                            raise
                        continue
                    except (HTTPError, URLError, TimeoutError, OSError):
                        continue
                    found_ids.update(parsed_map)
                    if code in found_ids and code not in sections_by_code:
                        failed_codes.discard(code)
                        scheduled_courses.add(code)
                        try:
                            sections_by_code[code] = _fetch_sections(
                                code, found_ids[code][0], bypass=True
                            )
                        except ValueError as exc:
                            if "SESSION_EXPIRED" in str(exc):
                                raise
                            failed_codes.add(code)
                        except (HTTPError, URLError, TimeoutError, OSError):
                            failed_codes.add(code)

        if attempted_ops > 0 and (failed_ops / attempted_ops) >= 0.5:
            raise RuntimeError(
                f"MyBK DKMH phản hồi lỗi quá nhiều ({failed_ops}/{attempted_ops} truy vấn thất bại). Vui lòng thử lại."
            )

        if failed_codes:
            prog.partial_failed_codes = sorted(failed_codes)

        to_fetch = sorted(scheduled_courses)
        active_auto_tctd_only = (
            set(active_auto_tctd) - set(registered_d1) - set(merged_protected_codes)
        )
        missing_fetched_codes = [
            code
            for code in to_fetch
            if code in found_ids
            and code not in courses_map
            and (code not in active_auto_tctd_only or bool(sections_by_code.get(code)))
        ]
        if missing_fetched_codes:
            shared_courses = load_shared_courses()
            for code in missing_fetched_codes:
                _, name_c, tc_c = found_ids[code]
                courses_map[code] = _build_dkmh_workspace_course(
                    code, name_c, tc_c, shared_courses, outside_ctdt=True
                )

        all_sections: list[WorkspaceSection] = []
        for code in sorted(sections_by_code):
            all_sections.extend(sections_by_code[code])

        if (
            dot_is_open
            and not all_sections
            and attempted_ops > 0
            and (failed_ops > 0 or (len(target_codes) >= 3 and not found_ids))
        ):
            raise RuntimeError(
                f"MyBK DKMH không trả về nhóm lớp nào trong đợt {dot_dk_name} "
                "(máy chủ có thể đang quá tải hoặc phiên tạm nghẽn). "
                "Dữ liệu cũ vẫn được giữ nguyên — hãy thử quét lại sau vài giây."
            )

        lag_mode_note = (
            f"Chế độ chống nghẽn MyBK: tự chuyển sang 1 luồng tuần tự (chờ tối đa {int(profile.section_timeout)}s/truy vấn)."
            if profile.degraded
            else ""
        )

        _snapshot_cookies()
        ws = _finalize_workspace_from_scan(
            ctdt_data=ctdt_data,
            tkb_data=tkb_data,
            enriched=enriched,
            registered_d1=registered_d1,
            all_sections=all_sections,
            to_fetch_count=len(to_fetch),
            term_code=term_code,
            dot_dk_name=dot_dk_name,
            available_dots=available_dots,
            dot_start=dot_start,
            dot_end=dot_end,
            dot_is_open=dot_is_open,
            dot_status_note=dot_status_note,
            prog=prog,
            audit_mode=audit_mode,
            app_diag_note=app_diag_note,
            shared_cache_hits=shared_cache_hits[0],
            lag_mode_note=lag_mode_note,
        )
        _emit_safe("done", 100, f"Quét hoàn tất {dot_dk_name}: {len(all_sections)} nhóm lớp.")
        return ws
    finally:
        username = ""
        password = ""
        if owns_client:
            http.close()


def scan_mybk_readonly(
    *,
    mode: Literal["credentials", "interactive", "session"],
    username: str = "",
    password: str = "",
    headless: bool = True,
    root_dir: Path | None = None,
    target_dot_hint: str = "",
    only_codes: tuple[str, ...] = (),
    extra_codes: tuple[str, ...] = (),
    existing_workspace: WorkspaceData | None = None,
    storage_state: dict[str, Any] | None = None,
    session_out: dict[str, Any] | None = None,
    progress_cb: Callable[[ScanProgress], None] | None = None,
    timeout_seconds: int = 180,
    tkb_only: bool = False,
    cached_ctdt_tkb: tuple[dict[str, Any], dict[str, Any], str] | None = None,
    ctdt_tkb_out: dict[str, Any] | None = None,
    mybk_health: str = "",
) -> WorkspaceData:
    """Log into MyBK (pure-HTTP RAM creds/session, or interactive Edge login + pure-HTTP scan)."""
    _ = headless  # Kept for backwards-compatible signature; credentials/session use 0 Chromium.
    prog = ScanProgress()
    quick_codes = tuple(
        dict.fromkeys(
            c.strip().upper()
            for c in only_codes
            if isinstance(c, str) and _COURSE_CODE_RE.fullmatch(c.strip().upper())
        )
    )
    extra_codes_norm = tuple(
        dict.fromkeys(
            c.strip().upper()
            for c in extra_codes
            if isinstance(c, str) and _COURSE_CODE_RE.fullmatch(c.strip().upper())
        )
    )
    is_quick_refresh = bool((not tkb_only) and quick_codes and existing_workspace is not None)

    def _emit(stage: str, pct: int, msg: str) -> None:
        prog.stage = stage
        prog.percent = pct
        prog.message = msg
        if progress_cb is not None:
            progress_cb(prog)

    if mode == "credentials" and (not username.strip() or not password):
        raise ValueError("Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.")

    try:
        if (
            not tkb_only
            and mode == "session"
            and is_quick_refresh
            and storage_state
            and existing_workspace is not None
        ):
            merged_quick_codes = tuple(dict.fromkeys((*quick_codes, *extra_codes_norm)))
            return _quick_refresh_dkmh_via_http(
                quick_codes=merged_quick_codes,
                existing_workspace=existing_workspace,
                storage_state=storage_state,
                target_dot_hint=target_dot_hint,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                mybk_health=mybk_health,
            )

        if mode == "interactive":
            captured_state = _interactive_login_via_edge(
                storage_state=storage_state,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                timeout_seconds=timeout_seconds,
                tkb_only=tkb_only,
            )
            return _scan_mybk_via_http(
                mode="session",
                audit_mode="interactive",
                root_dir=root_dir,
                target_dot_hint=target_dot_hint,
                quick_codes=quick_codes,
                extra_codes=extra_codes_norm,
                is_quick_refresh=is_quick_refresh,
                existing_workspace=existing_workspace,
                storage_state=captured_state,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                tkb_only=tkb_only,
                cached_ctdt_tkb=cached_ctdt_tkb,
                ctdt_tkb_out=ctdt_tkb_out,
                mybk_health=mybk_health,
            )

        return _scan_mybk_via_http(
            mode=mode,
            audit_mode=mode,
            username=username,
            password=password,
            root_dir=root_dir,
            target_dot_hint=target_dot_hint,
            quick_codes=quick_codes,
            extra_codes=extra_codes_norm,
            is_quick_refresh=is_quick_refresh,
            existing_workspace=existing_workspace,
            storage_state=storage_state,
            session_out=session_out,
            prog=prog,
            emit=_emit,
            tkb_only=tkb_only,
            cached_ctdt_tkb=cached_ctdt_tkb,
            ctdt_tkb_out=ctdt_tkb_out,
            mybk_health=mybk_health,
        )
    except Exception:
        if progress_cb is not None:
            progress_cb(prog)
        raise
    finally:
        # Ensure credentials are never retained even if an exception occurs.
        username = ""
        password = ""


def quick_fetch_extra_courses_via_http(
    existing_workspace: WorkspaceData,
    extra_codes: Iterable[str],
    *,
    storage_state: dict[str, Any] | None = None,
    session: dict[str, Any] | None = None,
    username: str = "",
    password: str = "",
    target_dot_hint: str = "",
    dot_dk_id: str = "",
    session_out: dict[str, Any] | None = None,
    progress_cb: Callable[[ScanProgress], None] | None = None,
    client: _ReadOnlyHttpClient | None = None,
    mybk_health: str = "",
) -> WorkspaceData:
    """Fetch 1-10 extra DKMH courses over pure-HTTP read-only endpoints without rescanning CTĐT/TKB/grades.

    Preserves all existing courses and all sections for courses outside ``extra_codes``,
    and tags newly discovered non-CTĐT courses with ``outside_ctdt=True`` and
    ``canonical_category="free_elective"`` (or ``"foreign_lang"`` for ``LA*``).
    """
    cleaned_codes = tuple(
        dict.fromkeys(
            c.strip().upper()
            for c in extra_codes
            if isinstance(c, str) and _COURSE_CODE_RE.fullmatch(c.strip().upper())
        )
    )[:10]
    if not cleaned_codes:
        raise ValueError("Vui lòng chọn ít nhất 1 mã học phần hợp lệ (VD: IM1003).")

    eff_storage = storage_state if storage_state is not None else session
    eff_dot_hint = (target_dot_hint or dot_dk_id or "").strip()
    prog = ScanProgress()

    def _emit(stage: str, pct: int, msg: str) -> None:
        prog.stage = stage
        prog.percent = pct
        prog.message = msg
        if progress_cb is not None:
            progress_cb(prog)

    try:
        if client is not None or has_valid_mybk_cookies(eff_storage):
            return _quick_refresh_dkmh_via_http(
                quick_codes=cleaned_codes,
                existing_workspace=existing_workspace,
                storage_state=eff_storage,
                target_dot_hint=eff_dot_hint,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                client=client,
                audit_mode="session",
                mybk_health=mybk_health,
            )
        if username.strip() and password:
            return _scan_mybk_via_http(
                mode="credentials",
                audit_mode="credentials",
                username=username,
                password=password,
                target_dot_hint=eff_dot_hint,
                quick_codes=cleaned_codes,
                is_quick_refresh=True,
                existing_workspace=existing_workspace,
                storage_state=eff_storage,
                session_out=session_out,
                prog=prog,
                emit=_emit,
                mybk_health=mybk_health,
            )
        raise ValueError(_SESSION_EXPIRED_MSG)
    except Exception:
        if progress_cb is not None:
            progress_cb(prog)
        raise
    finally:
        username = ""
        password = ""

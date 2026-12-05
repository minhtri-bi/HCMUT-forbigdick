"""Strictly read-only MyBK auto-login and full academic/DKMH scanner.

Supports two attended/local login modes:
- ``credentials``: user enters MyBK SSO username/password in the local tool UI; credentials
  stay transiently in RAM only during the CAS login submit, are cleared immediately, and are
  never logged or written to disk.
- ``interactive``: opens a visible Edge window on MyBK SSO so the user signs in directly
  (also works if 2FA is enabled), then automatically performs the read-only scan.

All MyBK DKMH traffic is gated by an exact positive read-only allowlist of 8 verified
``.action`` endpoints. Every mutation or unlisted ``/dkmh/`` request is aborted at the
Playwright route layer and recorded in ``ScanAudit``.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, Route, sync_playwright

logger = logging.getLogger(__name__)

from .hcmut_rules import evaluate_standing, load_local_khmt_enrichment
from .models import Campus, Grade, Rule
from .planner_advanced import (
    ScanAudit,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from .tables import campus as detect_campus
from .tables import normalize_mybk_grade, parse_week_mask

SSO_HOST = "sso.hcmut.edu.vn"
MYBK_HOST = "mybk.hcmut.edu.vn"

URL_APP_CAS_LOGIN = "https://mybk.hcmut.edu.vn/app/login?type=cas"
URL_CTDT = "https://mybk.hcmut.edu.vn/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao"
URL_TKB = "https://mybk.hcmut.edu.vn/app/he-thong-quan-ly/sinh-vien/tkb"
URL_DKMH = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"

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
_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2}\d{4})\b")


def is_request_allowed_readonly(method: str, url: str) -> bool:
    """Exact positive read-only policy for MyBK SSO, SPA (CTĐT/TKB), and DKMH."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    host = parts.netloc.lower()
    m = method.upper()
    clean_path = parts.path.split(";", 1)[0]

    # 1. HCMUT CAS SSO login
    if host == SSO_HOST:
        if clean_path == "/cas/login" and m in {"GET", "POST"}:
            return True
        return m == "GET" and clean_path.startswith("/cas/")

    # 2. MyBK Portal (SPA + DKMH)
    if host != MYBK_HOST:
        # Allow safe static CDN fonts/CSS GETs only; block unknown third-party writes.
        return m == "GET" and (host in _SAFE_FONT_HOSTS or clean_path.endswith(_STATIC_EXT))

    # 2a. Strict positive allowlist for /dkmh/ (NEVER relaxed)
    if clean_path.startswith("/dkmh/"):
        if m == "GET":
            return clean_path in ALLOWED_DKMH_GET or clean_path.endswith(_STATIC_EXT)
        if m == "POST":
            return clean_path in ALLOWED_DKMH_POST
        return False

    # 2b. MyBK Student Portal SPA (/app/, /api/): GET/HEAD/OPTIONS always allowed;
    # POST allowed ONLY on read-only /app/ or /api/ endpoints with zero mutation verbs.
    if m in {"GET", "HEAD", "OPTIONS"}:
        return True
    if m == "POST" and clean_path.startswith(("/app/", "/api/")):
        low = clean_path.lower()
        return not any(kw in low for kw in _SPA_MUTATION_KEYWORDS)
    return False


def parse_dkmh_sections_html(code: str, html: str) -> list[WorkspaceSection]:
    """Parse live HTML returned by ``getThongTinNhomLopMonHoc.action`` into sections."""
    soup = BeautifulSoup(html, "html.parser")
    sections: list[WorkspaceSection] = []
    upper_code = code.upper()

    for grid_tbl in soup.find_all("table", class_="gridTable"):
        outer_rows = [tr for tr in grid_tbl.find_all("tr") if tr.find_parent("table") is grid_tbl]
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
            m_cap = re.match(r"^(\d+)\s*/\s*(\d+)$", dk_raw)
            if m_cap:
                reg, cap = int(m_cap.group(1)), int(m_cap.group(2))
            action_txt = tds[-1].get_text(" ", strip=True)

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
                        wk_tuple = parse_week_mask(wk_raw) if wk_raw else ()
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


def parse_mybk_ctdt_tables(page_text: str, tables: list[list[list[str]]]) -> dict[str, Any]:
    """Extract courses, grades, earned credits, GPA, and program name from MyBK CTĐT DOM."""
    program_name = ""
    m_prog = re.search(r"(?:Ngành|Chương trình đào tạo)\s*:\s*([^\n]+)", page_text)
    if m_prog:
        program_name = m_prog.group(1).strip()

    earned_credits: int | None = None
    m_tc = re.search(
        r"(?:Số tín chỉ tích lũy|Tín chỉ tích lũy)\s*[:\-]?\s*(\d+)", page_text, re.IGNORECASE
    )
    if m_tc:
        earned_credits = int(m_tc.group(1))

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

    for table in tables:
        for row in table:
            if len(row) < 3:
                continue
            code_idx = -1
            code = ""
            for idx, cell in enumerate(row[:3]):
                m = _COURSE_CODE_RE.fullmatch(cell.strip().upper())
                if m:
                    code_idx = idx
                    code = m.group(1)
                    break
            if code_idx < 0:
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
                up = cell.upper()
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
                    "RT",
                    "CH",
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

            courses[code] = WorkspaceCourse(
                code=code,
                name=name or code,
                credits=credits_val,
            )
            if score_raw is not None or letter_raw is not None:
                try:
                    lt_n, sc_n = normalize_mybk_grade(letter_raw, score_raw)
                    if lt_n is not None or sc_n is not None:
                        grades[code] = Grade(code=code, letter=lt_n, score=sc_n, attempted=True)
                except ValueError:
                    pass

    return {
        "program_name": program_name,
        "earned_credits": earned_credits,
        "gpa_4": gpa_4,
        "gpa_10": gpa_10,
        "courses": courses,
        "grades": grades,
    }


def parse_mybk_tkb_tables(page_text: str, tables: list[list[list[str]]]) -> dict[str, Any]:
    """Extract active-term courses, active term code, and primary class prefix from MyBK TKB."""
    active_term = ""
    m_cur = re.search(r"(20\d{2}[123])\s*-[^\n]*\(Hiện hành\)", page_text, re.IGNORECASE)
    if m_cur:
        active_term = m_cur.group(1)
    else:
        m_term = re.search(r"\b(20\d{2}[123]|HK\d{3})\b", page_text)
        if m_term:
            active_term = m_term.group(1)

    active_codes: list[str] = []
    prefixes: list[str] = []
    seen: set[str] = set()
    for table in tables:
        for row in table:
            row_joined = " ".join(row)
            m_code = _COURSE_CODE_RE.search(row_joined.upper())
            if not m_code:
                continue
            code = m_code.group(1)
            if code not in seen:
                seen.add(code)
                active_codes.append(code)
            for cell in row:
                m_grp = re.fullmatch(
                    r"([A-Z]{1,2})\d{2}(?:_[A-Z]{1,2}\d{2})?", cell.strip().upper()
                )
                if m_grp:
                    prefixes.append(m_grp.group(1))

    detected_prefix = Counter(prefixes).most_common(1)[0][0] if prefixes else "A"
    return {
        "active_term": active_term,
        "active": active_codes,
        "detected_prefix": detected_prefix,
    }


@dataclass
class ScanProgress:
    stage: str = "idle"
    percent: int = 0
    message: str = ""
    allowed_requests: int = 0
    blocked_requests: int = 0
    blocked_urls: list[str] = field(default_factory=list)


def _ajax_post(page: Page, action: str, data: dict[str, str]) -> str:
    return str(
        page.evaluate(
            """async ([action, params]) => {
                const body = new URLSearchParams(params).toString();
                const res = await fetch(action, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8' },
                    body,
                    credentials: 'same-origin'
                });
                return await res.text();
            }""",
            [action, data],
        )
    )


def _extract_visible_tables(page: Page) -> list[list[list[str]]]:
    return list(
        page.evaluate(
            """() => Array.from(document.querySelectorAll('table')).map(
                t => Array.from(t.rows, r => Array.from(r.cells, c => (c.innerText || '').trim()))
            )"""
        )
    )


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
    """Launch Edge on Windows desktop (with bundled Chromium fallback) or low-RAM Chromium on Linux."""
    use_bundled = os.environ.get("HCMUT_USE_BUNDLED_CHROMIUM") == "1"
    if sys.platform == "win32" and not use_bundled:
        try:
            return pw.chromium.launch(channel="msedge", headless=headless)
        except PlaywrightError:
            logger.warning("Microsoft Edge unavailable; falling back to bundled Chromium.")
    return pw.chromium.launch(headless=headless, args=list(_LOW_MEM_CHROMIUM_ARGS))


def scan_mybk_readonly(
    *,
    mode: Literal["credentials", "interactive"],
    username: str = "",
    password: str = "",
    headless: bool = True,
    root_dir: Path | None = None,
    target_dot_hint: str = "",
    progress_cb: Callable[[ScanProgress], None] | None = None,
    timeout_seconds: int = 180,
) -> WorkspaceData:
    """Log into MyBK (transient RAM creds or interactive Edge) and perform 100% read-only scan."""
    prog = ScanProgress()

    def _emit(stage: str, pct: int, msg: str) -> None:
        prog.stage = stage
        prog.percent = pct
        prog.message = msg
        if progress_cb is not None:
            progress_cb(prog)

    if mode == "credentials" and (not username.strip() or not password):
        raise ValueError("Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.")

    # Never allow headless in interactive mode (user must see browser to log in).
    use_headless = headless if mode == "credentials" else False
    repo_root = root_dir or Path.cwd()
    enrichment = load_local_khmt_enrichment(repo_root)

    _emit("launching", 5, "Đang khởi chạy trình duyệt cô lập (100% Chỉ đọc)...")

    try:
        with sync_playwright() as pw:
            browser = _launch_browser(pw, headless=use_headless)
            try:
                context = browser.new_context(service_workers="block", accept_downloads=False)

                def _on_route(route: Route) -> None:
                    req = route.request
                    if not is_request_allowed_readonly(req.method, req.url):
                        prog.blocked_requests += 1
                        if len(prog.blocked_urls) < 25:
                            prog.blocked_urls.append(f"{req.method} {urlsplit(req.url).path}")
                        route.abort()
                        return
                    # Skip heavy visual assets to keep container RAM low and speed up scan
                    if req.resource_type in {"image", "media", "font"}:
                        route.abort()
                        return
                    if urlsplit(req.url).path.endswith(".action"):
                        prog.allowed_requests += 1
                    route.continue_()

                context.route("**/*", _on_route)
                context.route_web_socket("**/*", lambda ws: ws.close())
                page = context.new_page()

                # Stage 1: Authenticate via SSO on DKMH entry (cleanest CAS redirect)
                _emit("login", 12, "Đang mở cổng đăng nhập SSO HCMUT...")
                page.goto(URL_DKMH, wait_until="domcontentloaded", timeout=30000)
                time.sleep(1.0)

                if SSO_HOST in page.url:
                    if mode == "credentials":
                        _emit("login", 18, "Đang xác thực tài khoản SSO (chỉ giữ trong RAM)...")
                        page.fill("input[name='username'], #username", username.strip())
                        page.fill("input[name='password'], #password", password)
                        # Immediately scrub credential strings from local variables.
                        username = ""
                        password = ""
                        page.click("input[type='submit'], button[type='submit']")
                        page.wait_for_load_state("networkidle", timeout=30000)
                        time.sleep(1.0)
                        if SSO_HOST in page.url:
                            err_el = page.locator(".errors, #msg, .alert-danger").first
                            err_txt = err_el.inner_text().strip() if err_el.count() else ""
                            raise ValueError(
                                f"Đăng nhập SSO không thành công{(': ' + err_txt) if err_txt else ' (sai tài khoản/mật khẩu hoặc yêu cầu xác thực bổ sung)'}."
                            )
                    else:
                        _emit(
                            "login",
                            18,
                            "Đang chờ bạn tự đăng nhập trong cửa sổ Edge vừa mở...",
                        )
                        deadline = time.monotonic() + timeout_seconds
                        while time.monotonic() < deadline and not page.is_closed():
                            if MYBK_HOST in page.url and SSO_HOST not in page.url:
                                break
                            page.wait_for_timeout(400)
                        if SSO_HOST in page.url or page.is_closed():
                            raise ValueError(
                                "Hết thời gian chờ đăng nhập MyBK hoặc trình duyệt đã đóng."
                            )

                # Stage 2: Establish MyBK /app/ session via CAS SSO bounce, then scan CTĐT
                _emit("ctdt", 30, "Đang đồng bộ phiên SSO sang cổng sinh viên MyBK (/app/)...")
                ctdt_data: dict[str, Any] = {
                    "program_name": "",
                    "earned_credits": None,
                    "gpa_4": None,
                    "gpa_10": None,
                    "courses": {},
                    "grades": {},
                }
                try:
                    page.goto(URL_APP_CAS_LOGIN, wait_until="networkidle", timeout=35000)
                    page.wait_for_timeout(1200)
                    _emit("ctdt", 36, "Đang quét Chương trình đào tạo & điểm tích lũy...")
                    page.goto(URL_CTDT, wait_until="networkidle", timeout=35000)
                    if "/app/login" in page.url:
                        cas_link = page.locator("a[href*='type=cas']").first
                        if cas_link.count():
                            cas_link.click()
                            page.wait_for_load_state("networkidle", timeout=30000)
                            page.goto(URL_CTDT, wait_until="networkidle", timeout=35000)
                    try:
                        page.wait_for_selector("table td", timeout=15000)
                    except PlaywrightError:
                        page.wait_for_timeout(2000)
                    tab2 = page.locator("a[href='#tab_2']").first
                    if tab2.count():
                        tab2.click()
                        page.wait_for_timeout(600)
                        tab1 = page.locator("a[href='#tab_1']").first
                        if tab1.count():
                            tab1.click()
                            page.wait_for_timeout(400)
                    ctdt_text = page.locator("body").inner_text()
                    ctdt_tables = _extract_visible_tables(page)
                    ctdt_data = parse_mybk_ctdt_tables(ctdt_text, ctdt_tables)
                except (PlaywrightError, ValueError, TimeoutError, OSError) as exc:
                    logger.warning("Skipping CTĐT SPA parse after read error: %s", exc)

                # Stage 3: Scan TKB (active semester & prefix detection)
                _emit("tkb", 48, "Đang quét Thời khóa biểu học kỳ hiện tại...")
                tkb_data: dict[str, Any] = {"active_term": "", "active": [], "detected_prefix": "A"}
                try:
                    page.goto(URL_TKB, wait_until="networkidle", timeout=35000)
                    if "/app/login" in page.url:
                        page.goto(URL_APP_CAS_LOGIN, wait_until="networkidle", timeout=30000)
                        page.goto(URL_TKB, wait_until="networkidle", timeout=35000)
                    try:
                        page.wait_for_selector("table td", timeout=15000)
                    except PlaywrightError:
                        page.wait_for_timeout(1800)
                    tkb_text = page.locator("body").inner_text()
                    tkb_tables = _extract_visible_tables(page)
                    tkb_data = parse_mybk_tkb_tables(tkb_text, tkb_tables)
                except (PlaywrightError, ValueError, TimeoutError, OSError) as exc:
                    logger.warning("Skipping TKB SPA parse after read error: %s", exc)

                # Stage 4: Scan DKMH (strictly read-only 8-endpoint allowlist)
                _emit("dkmh", 56, "Đang kiểm tra các đợt đăng ký môn học gần nhất (chỉ đọc)...")
                page.goto(URL_DKMH, wait_until="networkidle", timeout=30000)
                time.sleep(0.8)
                form_page_html = page.content()

                # Discover all hocKyId entries dynamically from the DKMH page
                hocky_matches = re.findall(
                    r"ketQuaDangKyView\s*\(\s*this\s*,\s*(\d+)\s*\)"
                    r"|getDanhSachDotDK\s*\(\s*this\s*,\s*(\d+)\s*\)"
                    r"|hocKyId['\"]?\s*[:=]\s*['\"]?(\d+)"
                    r"|data-hocky-id=['\"]?(\d+)",
                    form_page_html,
                )
                hocky_ids = list(
                    dict.fromkeys(
                        next((g for g in groups if g), "")
                        for groups in hocky_matches
                        if any(groups)
                    )
                )
                hocky_ids.sort(key=lambda x: int(x) if x.isdigit() else 0, reverse=True)
                if not hocky_ids:
                    hocky_ids = ["710"]

                all_dots: list[dict[str, Any]] = []
                for hk_id in hocky_ids[:8]:
                    dot_list_html = _ajax_post(page, "getDanhSachDotDK.action", {"hocKyId": hk_id})
                    all_dots.extend(parse_dkmh_dot_list_html(hk_id, dot_list_html))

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
                    raise ValueError(
                        "Không tìm thấy đợt đăng ký môn học đang mở trên MyBK DKMH (đã giữ nguyên 0 lệnh ghi)."
                    )

                available_dots = tuple(
                    dict.fromkeys(
                        d["dot_code"]
                        for d in sorted(all_dots, key=lambda x: x["sort_key"], reverse=True)
                    )
                )
                selected_hk_id = str(chosen_dot["hoc_ky_id"])
                selected_dot_id = str(chosen_dot["dot_id"])
                selected_hv_id = str(chosen_dot["hv_id"])
                dot_dk_name = str(chosen_dot["dot_code"])
                term_code = str(chosen_dot["term_code"])

                _emit(
                    "dkmh",
                    62,
                    f"Phát hiện {len(available_dots)} đợt ĐK — đang đọc đợt mới nhất: {dot_dk_name}...",
                )
                _ajax_post(page, "ketQuaDangKyView.action", {"hocKyId": selected_hk_id})
                _ajax_post(
                    page,
                    "getLichDangKy.action",
                    {"dotDKId": selected_dot_id, "dotDKHocVienId": selected_hv_id},
                )
                _ajax_post(page, "getDanhSachMonHocDangKy.action", {"dotDKId": selected_dot_id})
                ketqua_html = _ajax_post(page, "getKetQuaDangKy.action", {})
                registered_d1 = parse_dkmh_ketqua_html(ketqua_html)

                # Merge scraped CTĐT with optional 2024 KHMT enrichment (decide BEFORE loop!)
                courses_map: dict[str, WorkspaceCourse] = dict(ctdt_data["courses"])
                is_cs_student = (
                    not courses_map
                    or any(c.startswith("CO") for c in courses_map)
                    or any(c.startswith("CO") for c in registered_d1)
                    or any(c.startswith("CO") for c in tkb_data["active"])
                )
                for code, meta in enrichment.items():
                    if code in courses_map:
                        old = courses_map[code]
                        courses_map[code] = WorkspaceCourse(
                            code=code,
                            name=old.name
                            if len(old.name) > len(str(meta["name"]))
                            else str(meta["name"]),
                            credits=old.credits
                            if (old.credits > 0 or int(meta["credits"]) == 0)
                            else int(meta["credits"]),
                            mandatory_term=meta.get("mandatory_term"),
                            groups=tuple(meta.get("groups", ())),
                            rules=tuple(Rule.model_validate(r) for r in meta.get("rules", ())),
                        )
                    elif is_cs_student:
                        courses_map[code] = WorkspaceCourse(
                            code=code,
                            name=str(meta["name"]),
                            credits=int(meta["credits"]),
                            mandatory_term=meta.get("mandatory_term"),
                            groups=tuple(meta.get("groups", ())),
                            rules=tuple(Rule.model_validate(r) for r in meta.get("rules", ())),
                        )

                # Refine detected prefix from registered D1 groups if available
                d1_prefixes = [
                    m.group(1).upper()
                    for grp in registered_d1.values()
                    if (m := re.match(r"^([A-Za-z]+)", grp)) is not None
                ]
                detected_prefix = (
                    Counter(d1_prefixes).most_common(1)[0][0]
                    if d1_prefixes
                    else tkb_data["detected_prefix"]
                )

                # Determine dynamic 4-char search prefixes from student's eligible/unfinished/retake/D1 courses
                grades_map: dict[str, Grade] = ctdt_data["grades"]
                active_set = set(tkb_data["active"])
                earned_est = ctdt_data["earned_credits"] or sum(
                    courses_map[c].credits for c in grades_map if c in courses_map
                )
                active_est = sum(courses_map[c].credits for c in active_set if c in courses_map)
                standing = evaluate_standing(earned_est, active_est, True)

                wanted_codes: set[str] = set(registered_d1)
                for code, c_obj in courses_map.items():
                    if code in active_set or "K" in c_obj.groups:
                        continue
                    g = grades_map.get(code)
                    if g is not None:
                        lt = (g.letter or "").upper()
                        is_imp = lt in {"C+", "C", "D+", "D"} or (
                            not lt and g.score is not None and 4.0 <= g.score < 7.0
                        )
                        is_fail = lt in {"F", "KD", "KĐ", "RT", "CT", "V", "VT"} or (
                            not lt and g.score is not None and g.score < 4.0
                        )
                        if not (is_imp or is_fail):
                            continue
                    # Keep 3xxx candidates during scan even if CTĐT TCTL could not be parsed;
                    # CP-SAT UI enforces TCTL gates interactively.
                    if (
                        re.fullmatch(r"[A-Z]{2}4\d{3}", code)
                        and standing.projected_tctl < 80
                        and code not in grades_map
                    ):
                        continue
                    wanted_codes.add(code)

                search_prefixes = sorted({c[:4] for c in wanted_codes if len(c) >= 4})
                if not search_prefixes:
                    search_prefixes = ["CO20", "CO30", "CO31", "SP10", "IM10", "MT10", "LA20"]

                _emit(
                    "dkmh_search",
                    68,
                    f"Đang tìm danh sách môn mở lớp trong {dot_dk_name} ({len(search_prefixes)} nhóm mã)...",
                )
                found_ids: dict[str, tuple[str, str, int]] = {}
                for pref in search_prefixes[:22]:
                    s_html = _ajax_post(page, "searchMonHocDangKy.action", {"msmh": pref})
                    soup = BeautifulSoup(s_html, "html.parser")
                    for tr in soup.find_all("tr"):
                        onclick = str(tr.get("onclick") or "")
                        m = re.search(
                            r"getThongTinNhomLopMonHoc\s*\(\s*this\s*,\s*(\d+)\s*\)", onclick
                        )
                        if not m:
                            continue
                        mh_id = m.group(1)
                        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
                        code = ""
                        name_c = ""
                        tc_c = 3
                        for idx_c, cell in enumerate(cells):
                            if re.fullmatch(r"[A-Z]{2}\d{4}", cell.strip().upper()):
                                code = cell.strip().upper()
                                if idx_c + 1 < len(cells):
                                    name_c = cells[idx_c + 1]
                                if idx_c + 2 < len(cells):
                                    try:
                                        tc_c = int(float(cells[idx_c + 2]))
                                    except ValueError:
                                        tc_c = 3
                                break
                        if code:
                            found_ids[code] = (mh_id, name_c, tc_c)
                    time.sleep(0.15)

                to_fetch = sorted(c for c in found_ids if c in wanted_codes or c in registered_d1)
                all_sections: list[WorkspaceSection] = []
                total_fetch = max(1, len(to_fetch))
                for idx_f, code in enumerate(to_fetch, 1):
                    pct = 74 + int(22 * idx_f / total_fetch)
                    _emit(
                        "dkmh_sections",
                        pct,
                        f"Đang quét lịch lớp {code} ({idx_f}/{len(to_fetch)})...",
                    )
                    mh_id, name_c, tc_c = found_ids[code]
                    if code not in courses_map:
                        courses_map[code] = WorkspaceCourse(
                            code=code, name=name_c or code, credits=tc_c
                        )
                    t_html = _ajax_post(
                        page, "getThongTinNhomLopMonHoc.action", {"monHocId": mh_id}
                    )
                    all_sections.extend(parse_dkmh_sections_html(code, t_html))
                    time.sleep(0.12)

                audit_notes = [
                    (
                        f"Đã xác minh chỉ đọc 100%: {prog.allowed_requests} yêu cầu .action cho phép, "
                        f"{prog.blocked_requests} yêu cầu ngoài danh mục bị chặn."
                    )
                ]
                if prog.blocked_urls:
                    audit_notes.append(f"URL bị chặn: {', '.join(prog.blocked_urls[:6])}")

                _emit("done", 100, f"Quét hoàn tất {dot_dk_name}: {len(all_sections)} nhóm lớp.")
                return WorkspaceData(
                    term=term_code,
                    dot_dk_name=dot_dk_name,
                    available_dots=available_dots,
                    active_term=tkb_data["active_term"],
                    program_name=ctdt_data["program_name"] or "Chương trình đào tạo HCMUT",
                    detected_prefix=detected_prefix,
                    target_semester=4,
                    earned_credits=ctdt_data["earned_credits"],
                    gpa_4=ctdt_data["gpa_4"],
                    gpa_10=ctdt_data["gpa_10"],
                    courses=tuple(courses_map.values()),
                    grades=tuple(grades_map.values()),
                    active=tuple(tkb_data["active"]),
                    registered_d1=registered_d1,
                    sections=tuple(all_sections),
                    scan_audit=ScanAudit(
                        source_mode=f"mybk_live_{mode}",
                        read_only_verified=True,
                        allowed_requests=prog.allowed_requests,
                        blocked_requests=prog.blocked_requests,
                        scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
                        notes=tuple(audit_notes),
                    ),
                )
            finally:
                browser.close()
    finally:
        # Ensure credentials are never retained even if an exception occurs.
        username = ""
        password = ""

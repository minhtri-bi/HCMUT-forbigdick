"""BKalendar-compatible timetable parser, ISO-week resolver, RFC 5545 .ics, and Google Calendar exporter.

MIT License Attribution:
    ISO-week anchor resolution (`resolve_start_monday_utc`, `_find_index0_and_week1`,
    `_find_monday_of_index0`), `date_of_index`, Student 2024+ / Legacy MyBK paste parsing,
    and RRULE/EXDATE/VTIMEZONE formatting are adapted from ``bkalendar/core``
    (Copyright (c) 2022 BKalendar, MIT License).

No third-party Google API keys or OAuth client IDs are embedded in this module.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import urlencode

from .domain.models import TkbCalendarRow
from .domain.schedule import safe_parse_week_mask

ASIA_HO_CHI_MINH = "Asia/Ho_Chi_Minh"
_HCM_TZ = timezone(timedelta(hours=7))
URL_DKMH_FORM = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"

# Google Calendar 11-color event palette ("1".."11") used by BKalendar rainbow mode.
BKALENDAR_COLOR_IDS: tuple[str, ...] = (
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
    "10",
    "11",
)
_MONO_COLOR_ID = "9"  # Blueberry (BK Blue)
_DKMH_REMINDER_COLOR_ID = "11"  # Tomato (high-priority deadline)
_CUSTOM_COLOR_TO_GCAL_ID: dict[str, str] = {
    "violet": "3",
    "emerald": "10",
    "amber": "5",
    "rose": "11",
    "cobalt": "9",
    "slate": "8",
}

_COURSE_CODE_RE = re.compile(r"\b([A-Z]{2}\d{3}[0-9A-Z])\b")
_SEM_LONG_RE = re.compile(
    r"Học\s*kỳ\s*([123])\s*Năm\s*học\s*(\d{4})\s*[-–]\s*(\d{4})", re.IGNORECASE
)
_SEM_SHORT_RE = re.compile(r"\b(?:HK)?(20\d{2}[123]|\d{2}[123])\b", re.IGNORECASE)
_TIME_RANGE_RE = re.compile(r"(\d{1,2})\s*:\s*(\d{2})\s*[-–]\s*(\d{1,2})\s*:\s*(\d{2})")
_VN_DT_RE = re.compile(
    r"(?P<d1>\d{1,2})/(?P<m1>\d{1,2})/(?P<y1>\d{4})(?:\s+(?P<h1>\d{1,2}):(?P<min1>\d{2})(?::\d{2})?)?"
    r"|(?P<h2>\d{1,2}):(?P<min2>\d{2})(?::\d{2})?\s+(?P<d2>\d{1,2})/(?P<m2>\d{1,2})/(?P<y2>\d{4})"
    r"|(?P<y3>\d{4})-(?P<m3>\d{2})-(?P<d3>\d{2})(?:[ T](?P<h3>\d{1,2}):(?P<min3>\d{2})(?::\d{2})?)?"
)


def period_to_hm(start_period: int, end_period: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """Convert HCMUT period bounds (1..16) to exact GMT+7 (hour, minute) pairs.

    Tiết ``p`` runs from ``(5 + p):00`` to ``(5 + p):50``, clamped safely to ``1..16``.
    """
    sp = max(1, min(16, int(start_period)))
    ep = max(sp, min(16, int(end_period)))
    return (5 + sp, 0), (5 + ep, 50)


def parse_semester_number(term_or_sem: str | int | None, *, default: int | None = None) -> int:
    """Parse HCMUT semester identifiers into 3-digit numeric code (e.g. 'HK262' -> 262)."""
    if isinstance(term_or_sem, int) and not isinstance(term_or_sem, bool):
        if 20000 <= term_or_sem <= 20999:
            return term_or_sem % 1000
        if 100 <= term_or_sem <= 999 and (term_or_sem % 10) in {1, 2, 3}:
            return term_or_sem
    text = str(term_or_sem or "").strip()
    if text:
        m_long = _SEM_LONG_RE.search(text)
        if m_long:
            sem_digit = int(m_long.group(1))
            start_year = int(m_long.group(2))
            return (start_year % 100) * 10 + sem_digit
        m_short = _SEM_SHORT_RE.search(text)
        if m_short:
            raw = m_short.group(1)
            if len(raw) == 5 and raw.startswith("20"):
                raw = raw[2:]
            val = int(raw)
            if (val % 10) in {1, 2, 3}:
                return val
    if default is not None:
        return default
    now_hcm = datetime.now(_HCM_TZ)
    if now_hcm.month >= 8:
        return (now_hcm.year % 100) * 10 + 1
    if now_hcm.month <= 5:
        return ((now_hcm.year - 1) % 100) * 10 + 2
    return ((now_hcm.year - 1) % 100) * 10 + 3


def format_semester_label(semester: int) -> str:
    """Format 3-digit semester code (e.g. 262) as canonical 'HK262'."""
    return f"HK{semester:03d}"


def _parse_weekday_cell(raw: str) -> int | None:
    cleaned = raw.strip().lower()
    if not cleaned or cleaned in {"--", "-", "0", "none", "chưa có"}:
        return None
    if (
        cleaned in {"cn", "chủ nhật", "chu nhat", "8"}
        or "chủ nhật" in cleaned
        or "chu nhat" in cleaned
    ):
        return 8
    m = re.search(r"(\d)", cleaned)
    if not m:
        return None
    val = int(m.group(1))
    return val if 2 <= val <= 8 else None


def _parse_time_range(raw: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    m = _TIME_RANGE_RE.search(raw.strip())
    if not m:
        return None
    sh, sm, eh, em = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    if sh == 0 and sm == 0 and eh == 0 and em == 0:
        return None
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        return None
    return (sh, sm), (eh, em)


def _parse_periods_to_hm(raw: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    cleaned = raw.strip()
    if not cleaned or cleaned in {"--", "-", "0-0", "0 - 0"}:
        return None
    nums = [int(x) for x in re.findall(r"\d+", cleaned)]
    nums = [n for n in nums if 1 <= n <= 16]
    if not nums:
        return None
    return period_to_hm(min(nums), max(nums))


def parse_week_pipe_string(
    raw: str,
    *,
    semester: int | str | None = None,
) -> tuple[int | None, ...]:
    """Parse MyBK pipe-separated week mask (e.g. '--|09|10|--|12|') preserving None gaps."""
    s = raw.strip()
    if not s:
        return ()
    if "|" in s:
        s = s.removesuffix("|")
        out: list[int | None] = []
        for tok in s.split("|"):
            t = tok.strip()
            if not t or t in {"--", "-", "0", "00"}:
                out.append(None)
            elif t.isdigit():
                val = int(t)
                out.append(val if 1 <= val <= 53 else None)
            else:
                out.append(None)
        return tuple(out)
    # Compact dash/digit mask or range notation (e.g. '1-15', '1 - 5', or '1,2,3,5')
    if re.fullmatch(r"\d+(?:\s*[-–]\s*\d+)?(?:\s*[,;\s]\s*\d+(?:\s*[-–]\s*\d+)?)*", s):
        nums: list[int] = []
        for m in re.finditer(r"(\d+)(?:\s*[-–]\s*(\d+))?", s):
            a = int(m.group(1))
            b = int(m.group(2) or m.group(1))
            if 1 <= a <= b <= 53:
                nums.extend(range(a, b + 1))
        if nums:
            return _weeks_list_to_indexed_tuple(nums, semester=semester)
    return ()


def _weeks_list_to_indexed_tuple(
    weeks: Sequence[int],
    *,
    semester: int | str | None = None,
    start_year: int | None = None,
) -> tuple[int | None, ...]:
    """Convert a list of active week numbers into an indexed tuple with None for skipped weeks.

    Detects HK1 cross-year ISO rollovers (e.g. weeks ``35..52, 1..2`` or ``42..53, 1..4``) using
    largest-gap analysis on the circular week ring so early-semester weeks ``35..39`` are NEVER dropped.
    """
    clean = [int(w) for w in weeks if isinstance(w, int) and 1 <= w <= 53]
    if not clean:
        return ()
    unique_set = set(clean)
    sorted_w = sorted(unique_set)
    if len(sorted_w) >= 2:
        resolved_year: int | None = None
        if (
            isinstance(start_year, int)
            and not isinstance(start_year, bool)
            and 1900 <= start_year <= 9999
        ):
            resolved_year = start_year
        elif semester is not None:
            sem_num = parse_semester_number(semester, default=-1)
            if sem_num >= 100:
                resolved_year = 2000 + (sem_num // 10)
        if resolved_year is not None:
            iso_weeks_in_year = date(resolved_year, 12, 28).isocalendar().week
            max_year_week = max(iso_weeks_in_year, 53 if 53 in unique_set else 52)
        else:
            max_year_week = 53 if 53 in unique_set else 52

        wrap_gap = (max_year_week - sorted_w[-1]) + sorted_w[0]
        best_gap = -1
        best_idx = -1
        for idx in range(len(sorted_w) - 1):
            gap = sorted_w[idx + 1] - sorted_w[idx]
            if gap > best_gap:
                best_gap = gap
                best_idx = idx
        if (
            best_idx >= 0
            and best_gap > wrap_gap
            and sorted_w[best_idx + 1] >= 26
            and sorted_w[best_idx] <= 20
        ):
            high_start = sorted_w[best_idx + 1]
            low_end = sorted_w[best_idx]
            seq: list[int | None] = [
                w if w in unique_set else None for w in range(high_start, max_year_week + 1)
            ]
            seq.extend(w if w in unique_set else None for w in range(1, low_end + 1))
            return tuple(seq)
    lo, hi = sorted_w[0], sorted_w[-1]
    return tuple(w if w in unique_set else None for w in range(lo, hi + 1))


def _is_row_unresolvable(row: TkbCalendarRow) -> bool:
    return not row.weeks or all(w is None for w in row.weeks)


def _find_index0_and_week1(weeks: Sequence[int | None]) -> tuple[int | None, int | None]:
    """Port of BKalendar ``findIndex0AndWeek1`` from ``resolver.ts``."""
    week_of_index0: int | None = None
    index_of_week1: int | None = None
    for index, week in enumerate(weeks):
        if week is None:
            continue
        if week - index <= 0:
            index_of_week1 = index - week + 1
            break
        if week_of_index0 is None:
            week_of_index0 = week - index
    return week_of_index0, index_of_week1


def _monday_of_iso_week(year: int, iso_week: int) -> datetime:
    """Return UTC midnight of the Monday of ISO ``iso_week`` in ``year`` via Jan 4 anchor."""
    jan4 = datetime(year, 1, 4, tzinfo=UTC)
    target = jan4 + timedelta(weeks=iso_week - 1)
    return target - timedelta(days=target.weekday())


def _find_monday_of_index0(
    index_of_week1: int | None,
    week_of_index0: int | None,
    semester: int,
) -> datetime:
    """Port of BKalendar ``findMondayOfIndex0`` from ``resolver.ts`` using Jan 4 ISO anchor."""
    year = 2000 + (semester // 10)
    sem_digit = semester % 10

    if index_of_week1 is not None:
        d = datetime(year + 1, 1, 4, tzinfo=UTC) - timedelta(weeks=index_of_week1)
        return d - timedelta(days=d.weekday())

    w0 = week_of_index0 if week_of_index0 is not None else 1
    if sem_digit == 1:
        # HK1 starts in Aug/Sep of `year`, so January-only sessions (ISO week <= 15) fall in `year + 1`.
        anchor_year = (year + 1) if w0 <= 15 else year
    elif sem_digit == 2:
        # HK2 runs in Jan-Jun of (year + 1); only late-Dec early starts (ISO week >= 45) belong to `year`.
        anchor_year = year if w0 >= 45 else (year + 1)
    elif sem_digit == 3:
        anchor_year = year + 1
    else:
        anchor_year = year
    return _monday_of_iso_week(anchor_year, w0)


def _fallback_semester_monday_utc(semester: int) -> datetime:
    """Canonical HCMUT fallback Monday UTC when weeks are synthetic (1..15) or missing."""
    year = 2000 + (semester // 10)
    sem_digit = semester % 10
    if sem_digit == 1:
        return _monday_of_iso_week(year, 36)
    if sem_digit == 2:
        return _monday_of_iso_week(year + 1, 2)
    if sem_digit == 3:
        return _monday_of_iso_week(year + 1, 24)
    return _monday_of_iso_week(year, 36)


def _is_synthetic_relative_row(
    row: TkbCalendarRow,
    semester: int,
    week_of_index0: int | None,
    index_of_week1: int | None,
) -> bool:
    """Detect synthetic relative week ranges (e.g. 1..15 or late-start 3..15) on HK1/HK3."""
    sem_digit = semester % 10
    active_weeks = [w for w in row.weeks if w is not None]
    if not active_weeks:
        return False
    return (
        index_of_week1 is None
        and week_of_index0 is not None
        and week_of_index0 <= 15
        and max(active_weeks) <= 20
        and sem_digit in {1, 3}
    )


def resolve_start_monday_utc(semester: int, rows: Sequence[TkbCalendarRow]) -> datetime:
    """Resolve the UTC midnight Monday of week index 0 for ``rows`` in ``semester``.

    Uses exact BKalendar Jan 4 ISO-week anchoring (handling HK1 year rollover ``49->03``,
    early/late HK2 ``weekOfIndex0 >= 26``, and HK3), plus a graceful fallback for synthetic
    relative ``1..15`` demo week lists or empty week masks.
    """
    candidates: list[datetime] = []
    synthetic_only = True

    for row in rows:
        if _is_row_unresolvable(row):
            continue
        active_weeks = [w for w in row.weeks if w is not None]
        if not active_weeks:
            continue
        week_of_index0, index_of_week1 = _find_index0_and_week1(row.weeks)

        # Detect synthetic relative week lists on HK1 (normally ISO weeks >= 30)
        # or HK3 (normally ISO weeks >= 20), including late-start labs (e.g. 3..15).
        is_synthetic_relative = _is_synthetic_relative_row(
            row, semester, week_of_index0, index_of_week1
        )
        if not is_synthetic_relative:
            synthetic_only = False
            monday = _find_monday_of_index0(index_of_week1, week_of_index0, semester)
            candidates.append(monday)

    if candidates:
        # If multiple rows resolve, choose the earliest/most common consistent Monday.
        counts: dict[datetime, int] = {}
        for cand in candidates:
            counts[cand] = counts.get(cand, 0) + 1
        return max(counts.items(), key=lambda kv: (kv[1], -kv[0].timestamp()))[0]

    if synthetic_only or not candidates:
        return _fallback_semester_monday_utc(semester)
    return _fallback_semester_monday_utc(semester)


def date_of_index(
    index: int,
    hm: tuple[int, int],
    start_monday_utc: datetime,
    weekday: int,
) -> datetime:
    """Compute exact UTC datetime for week ``index``, HCMUT ``weekday`` (2..8), and GMT+7 ``hm``."""
    base = (
        start_monday_utc.astimezone(UTC)
        if start_monday_utc.tzinfo is not None
        else start_monday_utc.replace(tzinfo=UTC)
    )
    return base + timedelta(
        weeks=index,
        days=weekday - 2,
        hours=hm[0] - 7,
        minutes=hm[1],
    )


def format_utc_ical(dt: datetime) -> str:
    """Format a datetime as RFC 5545 UTC timestamp ``YYYYMMDDTHHMMSSZ``."""
    u = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return u.strftime("%Y%m%dT%H%M%SZ")


def format_hcm_ical(dt: datetime) -> str:
    """Format a datetime as RFC 5545 local ``Asia/Ho_Chi_Minh`` timestamp ``YYYYMMDDTHHMMSS``."""
    h = dt.astimezone(_HCM_TZ) if dt.tzinfo is not None else dt.replace(tzinfo=_HCM_TZ)
    return h.strftime("%Y%m%dT%H%M%S")


def format_hcm_iso(dt: datetime) -> str:
    """Format a datetime as ISO-8601 string in ``Asia/Ho_Chi_Minh`` (+07:00)."""
    h = dt.astimezone(_HCM_TZ) if dt.tzinfo is not None else dt.replace(tzinfo=_HCM_TZ)
    return h.isoformat(timespec="seconds")


def _normalize_header_token(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text.strip().lower())
    return re.sub(r"\s+", " ", nfd)


def _safe_credits(raw: str) -> int:
    s = raw.strip().replace(",", ".")
    if not s or s in {"--", "-"}:
        return 0
    try:
        val = round(float(s))
        return val if 0 <= val <= 30 else 0
    except ValueError:
        return 0


def _build_row_from_cells(
    *,
    semester_str: str,
    code_raw: str,
    name_raw: str,
    credits_raw: str,
    group_raw: str,
    weekday_raw: str,
    periods_raw: str,
    time_raw: str,
    room_raw: str,
    campus_raw: str,
    weeks_raw: str,
) -> TkbCalendarRow | None:
    m_code = _COURSE_CODE_RE.search(code_raw.strip().upper())
    if not m_code:
        return None
    weekday = _parse_weekday_cell(weekday_raw)
    if weekday is None:
        return None

    time_clean = time_raw.strip()
    if time_clean in {"--", "-", "0:00 - 0:00", "00:00 - 00:00"}:
        return None
    hm_pair = _parse_time_range(time_clean) if time_clean else None
    if hm_pair is None:
        hm_pair = _parse_periods_to_hm(periods_raw)
    if hm_pair is None:
        return None

    weeks = parse_week_pipe_string(weeks_raw, semester=semester_str or None)
    if not weeks or all(w is None for w in weeks):
        return None

    return TkbCalendarRow(
        semester=semester_str.strip(),
        code=m_code.group(1),
        name=name_raw.strip() or m_code.group(1),
        credits=_safe_credits(credits_raw),
        group=group_raw.strip(),
        weekday=weekday,
        start_hm=hm_pair[0],
        end_hm=hm_pair[1],
        periods=periods_raw.strip(),
        room=room_raw.strip(),
        campus=campus_raw.strip(),
        weeks=weeks,
    )


def parse_bkalendar_paste(
    raw_text: str,
    semester_hint: str = "",
) -> tuple[int, list[TkbCalendarRow]]:
    """Parse MyBK Student 2024+ (12-col) or Legacy (11-col) tab-separated timetable paste."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Vui lòng dán nội dung thời khóa biểu từ trang MyBK (Ctrl+A → Ctrl+V).")

    lines = [ln.rstrip("\r") for ln in raw_text.splitlines()]
    detected_sem: int | None = None
    if semester_hint.strip():
        parsed_hint = parse_semester_number(semester_hint, default=-1)
        if parsed_hint != -1:
            detected_sem = parsed_hint

    if detected_sem is None:
        for ln in lines:
            m_long = _SEM_LONG_RE.search(ln)
            if m_long:
                detected_sem = (int(m_long.group(2)) % 100) * 10 + int(m_long.group(1))
                break

    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()
    mode: Literal["unknown", "student_2024", "student_legacy"] = "unknown"

    for ln in lines:
        stripped = ln.strip()
        if not stripped:
            continue
        low_nfd = _normalize_header_token(stripped)
        if "\t" in ln:
            cols = [c.strip() for c in ln.split("\t")]
            hdr_norm = [_normalize_header_token(c) for c in cols]
            if (
                len(cols) >= 12
                and "hoc"
                in unicodedata.normalize("NFKD", hdr_norm[0]).encode("ascii", "ignore").decode()
                and "ma"
                in unicodedata.normalize("NFKD", hdr_norm[1]).encode("ascii", "ignore").decode()
            ):
                mode = "student_2024"
                continue
            if (
                len(cols) == 11
                and "ma"
                in unicodedata.normalize("NFKD", hdr_norm[0]).encode("ascii", "ignore").decode()
                and "ten"
                in unicodedata.normalize("NFKD", hdr_norm[1]).encode("ascii", "ignore").decode()
            ):
                mode = "student_legacy"
                continue

            if stripped.startswith(("Trình bày từ dòng", "Tổng số tín chỉ đăng ký")):
                continue

            row_obj: TkbCalendarRow | None = None
            if len(cols) >= 12 and (
                mode == "student_2024"
                or (
                    re.fullmatch(r"20\d{2}[123]", cols[0])
                    and _COURSE_CODE_RE.search(cols[1].upper())
                )
            ):
                row_sem_num = (
                    parse_semester_number(cols[0], default=-1)
                    if re.fullmatch(r"20\d{2}[123]", cols[0])
                    else -1
                )
                if detected_sem is None and row_sem_num != -1:
                    detected_sem = row_sem_num
                if detected_sem is not None and row_sem_num != -1 and row_sem_num != detected_sem:
                    continue
                row_obj = _build_row_from_cells(
                    semester_str=cols[0],
                    code_raw=cols[1],
                    name_raw=cols[2],
                    credits_raw=cols[3],
                    group_raw=cols[5],
                    weekday_raw=cols[6],
                    periods_raw=cols[7],
                    time_raw=cols[8],
                    room_raw=cols[9],
                    campus_raw=cols[10],
                    weeks_raw=cols[11],
                )
            elif len(cols) == 11 and (
                mode == "student_legacy" or _COURSE_CODE_RE.search(cols[0].upper())
            ):
                row_obj = _build_row_from_cells(
                    semester_str=str(detected_sem or ""),
                    code_raw=cols[0],
                    name_raw=cols[1],
                    credits_raw=cols[2],
                    group_raw=cols[4],
                    weekday_raw=cols[5],
                    periods_raw=cols[6],
                    time_raw=cols[7],
                    room_raw=cols[8],
                    campus_raw=cols[9],
                    weeks_raw=cols[10],
                )
            if row_obj is not None:
                dedupe_key = (
                    row_obj.code,
                    row_obj.group,
                    row_obj.weekday,
                    row_obj.start_hm,
                    row_obj.end_hm,
                    row_obj.room,
                    row_obj.weeks,
                )
                if dedupe_key not in seen_keys:
                    seen_keys.add(dedupe_key)
                    rows.append(row_obj)
        elif "hoc ky" in unicodedata.normalize("NFKD", low_nfd).encode("ascii", "ignore").decode():
            m_long = _SEM_LONG_RE.search(stripped)
            if m_long and detected_sem is None:
                detected_sem = (int(m_long.group(2)) % 100) * 10 + int(m_long.group(1))

    if not rows:
        raise ValueError(
            "Không nhận diện được bảng Thời khóa biểu MyBK hợp lệ. "
            "Hãy mở trang Thời khóa biểu trên MyBK, bấm Ctrl+A rồi Ctrl+C và dán toàn bộ vào ô."
        )
    semester = detected_sem if detected_sem is not None else parse_semester_number(semester_hint)
    return semester, rows


def parse_tkb_rows_from_tables(
    page_text: str,
    tables: list[list[list[str]]],
    *,
    semester_hint: str = "",
) -> list[TkbCalendarRow]:
    """Extract structured ``TkbCalendarRow`` entries from MyBK DOM HTML tables."""
    active_term_raw = ""
    target_sem: int | None = None
    m_cur = re.search(r"(20\d{2}[123])\s*-[^\n]*\(Hiện hành\)", page_text, re.IGNORECASE)
    if m_cur:
        active_term_raw = m_cur.group(1)
        parsed_cur = parse_semester_number(active_term_raw, default=-1)
        target_sem = parsed_cur if parsed_cur != -1 else None
    if target_sem is None and semester_hint.strip():
        parsed_hint = parse_semester_number(semester_hint, default=-1)
        if parsed_hint != -1:
            active_term_raw = semester_hint.strip()
            target_sem = parsed_hint
    if target_sem is None:
        m_t = _SEM_SHORT_RE.search(page_text)
        if m_t:
            active_term_raw = m_t.group(1)
            parsed_t = parse_semester_number(active_term_raw, default=-1)
            target_sem = parsed_t if parsed_t != -1 else None

    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()

    for table in tables:
        if not table:
            continue
        col_map: dict[str, int] = {}
        start_row = 0
        first_row = table[0]
        header_hits = 0
        for idx, hdr in enumerate(first_row):
            norm = (
                unicodedata.normalize("NFKD", hdr.strip().lower())
                .encode("ascii", "ignore")
                .decode()
            )
            norm = re.sub(r"\s+", " ", norm).strip()
            if norm in {"hoc ky", "hk"}:
                col_map["semester"] = idx
                header_hits += 1
            elif norm in {"ma mh", "ma mon hoc", "msmh"} or "ma mh" in norm or "ma mon" in norm:
                col_map["code"] = idx
                header_hits += 1
            elif "ten mon" in norm:
                col_map["name"] = idx
                header_hits += 1
            elif norm in {"tin chi", "tc", "so tc", "so tin chi"} and "hoc phi" not in norm:
                col_map["credits"] = idx
                header_hits += 1
            elif "nhom" in norm:
                col_map["group"] = idx
                header_hits += 1
            elif norm == "thu" or norm.startswith("thu "):
                col_map["weekday"] = idx
                header_hits += 1
            elif norm == "tiet" or "tiet hoc" in norm:
                col_map["periods"] = idx
                header_hits += 1
            elif "gio" in norm:
                col_map["time"] = idx
                header_hits += 1
            elif "phong" in norm:
                col_map["room"] = idx
                header_hits += 1
            elif "co so" in norm:
                col_map["campus"] = idx
                header_hits += 1
            elif "tuan" in norm:
                col_map["weeks"] = idx
                header_hits += 1
        if header_hits >= 3:
            start_row = 1

        for raw_row in table[start_row:]:
            cells = [c.strip() for c in raw_row]
            if len(cells) < 7:
                continue

            row_obj: TkbCalendarRow | None = None
            if "code" in col_map and "weekday" in col_map and "weeks" in col_map:

                def _cell(key: str, _cm: dict[str, int] = col_map, _row: list[str] = cells) -> str:
                    i = _cm.get(key)
                    return _row[i] if i is not None and i < len(_row) else ""

                sem_cell = _cell("semester")
                if sem_cell and target_sem is not None:
                    row_sem = parse_semester_number(sem_cell, default=target_sem)
                    if row_sem != target_sem:
                        continue
                row_obj = _build_row_from_cells(
                    semester_str=sem_cell or active_term_raw,
                    code_raw=_cell("code"),
                    name_raw=_cell("name"),
                    credits_raw=_cell("credits"),
                    group_raw=_cell("group"),
                    weekday_raw=_cell("weekday"),
                    periods_raw=_cell("periods"),
                    time_raw=_cell("time"),
                    room_raw=_cell("room"),
                    campus_raw=_cell("campus"),
                    weeks_raw=_cell("weeks"),
                )
            elif len(cells) >= 12 and _COURSE_CODE_RE.search(cells[1].upper()):
                if (
                    re.fullmatch(r"20\d{2}[123]", cells[0])
                    and target_sem is not None
                    and parse_semester_number(cells[0], default=target_sem) != target_sem
                ):
                    continue
                row_obj = _build_row_from_cells(
                    semester_str=cells[0] or active_term_raw,
                    code_raw=cells[1],
                    name_raw=cells[2],
                    credits_raw=cells[3],
                    group_raw=cells[5],
                    weekday_raw=cells[6],
                    periods_raw=cells[7],
                    time_raw=cells[8],
                    room_raw=cells[9],
                    campus_raw=cells[10],
                    weeks_raw=cells[11],
                )
            elif len(cells) == 11 and _COURSE_CODE_RE.search(cells[0].upper()):
                row_obj = _build_row_from_cells(
                    semester_str=active_term_raw,
                    code_raw=cells[0],
                    name_raw=cells[1],
                    credits_raw=cells[2],
                    group_raw=cells[4],
                    weekday_raw=cells[5],
                    periods_raw=cells[6],
                    time_raw=cells[7],
                    room_raw=cells[8],
                    campus_raw=cells[9],
                    weeks_raw=cells[10],
                )

            if row_obj is not None:
                dedupe_key = (
                    row_obj.code,
                    row_obj.group,
                    row_obj.weekday,
                    row_obj.start_hm,
                    row_obj.end_hm,
                    row_obj.room,
                    row_obj.weeks,
                )
                if dedupe_key not in seen_keys:
                    seen_keys.add(dedupe_key)
                    rows.append(row_obj)

    return rows


def extract_tkb_rows_from_json(
    payloads: list[Any],
    active_term_hint: str = "",
) -> list[TkbCalendarRow]:
    """Extract structured ``TkbCalendarRow`` entries from passive MyBK TKB JSON payloads."""
    target_sem: int | None = None
    if active_term_hint.strip():
        parsed_hint = parse_semester_number(active_term_hint, default=-1)
        if parsed_hint != -1:
            target_sem = parsed_hint
    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()

    code_keys = ("maMonHoc", "ma_mh", "maMH", "msmh", "courseCode", "course_code", "code")
    name_keys = ("tenMonHoc", "ten_mh", "tenMH", "courseName", "course_name", "name")
    tc_keys = ("soTinChi", "so_tc", "soTC", "tinChi", "credits", "tc")
    term_keys = ("hocKy", "maHocKy", "hk", "hoc_ky", "term", "namHocHocKy", "semester")
    group_keys = ("nhomTo", "nhom_to", "nhomLop", "nhom", "group")
    day_keys = ("thu", "ngayHoc", "weekday", "day")
    time_keys = ("gioHoc", "gio_hoc", "time", "khungGio")
    period_keys = ("tiet", "tietHoc", "tiet_hoc", "periods")
    room_keys = ("phong", "phongHoc", "phong_hoc", "room")
    campus_keys = ("coSo", "co_so", "campus")
    week_keys = ("tuanHoc", "tuan_hoc", "tuan", "weeks", "weeks_raw")

    def _first_str(node: dict[str, Any], keys: tuple[str, ...]) -> str:
        for k in keys:
            val = node.get(k)
            if val is not None and str(val).strip():
                return str(val).strip()
        return ""

    def _walk(node: Any, inherited_term: str) -> None:
        if isinstance(node, list):
            for item in node:
                _walk(item, inherited_term)
            return
        if not isinstance(node, dict):
            return

        cur_term = inherited_term
        for tk in term_keys:
            if tk in node and node.get(tk) is not None:
                s = str(node.get(tk)).strip()
                if s:
                    cur_term = s
                    break

        code_raw = _first_str(node, code_keys)
        day_raw = _first_str(node, day_keys)
        weeks_val = next((node.get(wk) for wk in week_keys if node.get(wk) is not None), None)
        if code_raw and day_raw and weeks_val is not None:
            if target_sem is not None and cur_term:
                row_sem = parse_semester_number(cur_term, default=target_sem)
                if row_sem != target_sem:
                    return
            time_raw = _first_str(node, time_keys)
            periods_raw = _first_str(node, period_keys)
            if not periods_raw and node.get("tietBatDau") and node.get("tietKetThuc"):
                periods_raw = f"{node['tietBatDau']}-{node['tietKetThuc']}"
            if isinstance(weeks_val, list):
                wk_nums = [
                    int(x)
                    for x in weeks_val
                    if isinstance(x, (int, str)) and str(x).strip().isdigit()
                ]
                weeks_tuple = _weeks_list_to_indexed_tuple(
                    wk_nums,
                    semester=(cur_term or active_term_hint or None),
                )
                weeks_raw_str = "|".join(str(w) if w is not None else "--" for w in weeks_tuple)
            else:
                weeks_raw_str = str(weeks_val)

            row_obj = _build_row_from_cells(
                semester_str=cur_term or active_term_hint,
                code_raw=code_raw,
                name_raw=_first_str(node, name_keys),
                credits_raw=_first_str(node, tc_keys),
                group_raw=_first_str(node, group_keys),
                weekday_raw=day_raw,
                periods_raw=periods_raw,
                time_raw=time_raw,
                room_raw=_first_str(node, room_keys),
                campus_raw=_first_str(node, campus_keys),
                weeks_raw=weeks_raw_str,
            )
            if row_obj is not None:
                dedupe_key = (
                    row_obj.code,
                    row_obj.group,
                    row_obj.weekday,
                    row_obj.start_hm,
                    row_obj.end_hm,
                    row_obj.room,
                    row_obj.weeks,
                )
                if dedupe_key not in seen_keys:
                    seen_keys.add(dedupe_key)
                    rows.append(row_obj)

        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk(v, cur_term)

    for payload in payloads:
        _walk(payload, "")
    return rows


def rows_from_selected_plan(plan: dict[str, Any], term: str = "") -> list[TkbCalendarRow]:
    """Convert a solved plan's ``day_schedule`` slots into ``TkbCalendarRow`` items."""
    day_schedule = plan.get("day_schedule")
    if not isinstance(day_schedule, dict):
        return []
    rows: list[TkbCalendarRow] = []
    seen_keys: set[tuple[Any, ...]] = set()
    for day_key in sorted(day_schedule.keys(), key=lambda x: int(x) if str(x).isdigit() else 99):
        items = day_schedule.get(day_key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "").strip().upper()
            if not code:
                continue
            day_val = int(item.get("day") or (int(day_key) if str(day_key).isdigit() else 2))
            if not (2 <= day_val <= 8):
                continue
            st_p = int(item.get("start") or 2)
            en_p = int(item.get("end") or st_p)
            start_hm, end_hm = period_to_hm(st_p, en_p)

            weeks_raw = str(item.get("weeks") or "").strip()
            weeks_tuple: tuple[int | None, ...] = ()
            if "|" in weeks_raw:
                weeks_tuple = parse_week_pipe_string(weeks_raw, semester=term or None)
            if not weeks_tuple or all(w is None for w in weeks_tuple):
                wl = item.get("week_list")
                if isinstance(wl, list) and wl:
                    weeks_tuple = _weeks_list_to_indexed_tuple(
                        [int(w) for w in wl if isinstance(w, int)],
                        semester=term or None,
                    )
            if (not weeks_tuple or all(w is None for w in weeks_tuple)) and weeks_raw:
                weeks_tuple = parse_week_pipe_string(weeks_raw, semester=term or None)
            if not weeks_tuple or all(w is None for w in weeks_tuple):
                weeks_tuple = tuple(range(1, 16))

            row = TkbCalendarRow(
                semester=term,
                code=code,
                name=str(item.get("name") or code),
                credits=max(0, min(30, int(item.get("credits") or 0))),
                group=str(item.get("group") or ""),
                weekday=day_val,
                start_hm=start_hm,
                end_hm=end_hm,
                periods=f"{st_p}-{en_p}",
                room=str(item.get("room") or ""),
                campus=str(item.get("campus") or ""),
                weeks=weeks_tuple,
            )
            key = (row.code, row.group, row.weekday, row.start_hm, row.end_hm, row.room, row.weeks)
            if key not in seen_keys:
                seen_keys.add(key)
                rows.append(row)
    return rows


def _build_recurrence_lines(
    row: TkbCalendarRow,
    start_monday_utc: datetime,
) -> tuple[int, list[str], int]:
    """Build RFC 5545 RRULE + EXDATE lines (port of BKalendar ``icalRrule``).

    Returns ``(first_active_idx, recurrence_lines, excluded_holiday_weeks_count)``.
    """
    active_indices = [i for i, w in enumerate(row.weeks) if w is not None]
    if not active_indices:
        return 0, [], 0
    first_idx = active_indices[0]
    last_idx = active_indices[-1]
    if first_idx == last_idx:
        return first_idx, [], 0

    until_utc = format_utc_ical(
        date_of_index(last_idx, row.start_hm, start_monday_utc, row.weekday)
    )
    recurrence: list[str] = [f"RRULE:FREQ=WEEKLY;UNTIL={until_utc}"]

    excluded_indices = [i for i in range(first_idx, last_idx + 1) if row.weeks[i] is None]
    if excluded_indices:
        exdates = ",".join(
            format_hcm_ical(date_of_index(ex_i, row.start_hm, start_monday_utc, row.weekday))
            for ex_i in excluded_indices
        )
        recurrence.append(f"EXDATE;TZID={ASIA_HO_CHI_MINH}:{exdates}")
    return first_idx, recurrence, len(excluded_indices)


def build_google_calendar_template_url(
    *,
    summary: str,
    start_dt: datetime,
    end_dt: datetime,
    location: str = "",
    description: str = "",
    rrule: str = "",
) -> str:
    """Build a 1-click Google Calendar web TEMPLATE URL (requires zero OAuth)."""
    params: dict[str, str] = {
        "action": "TEMPLATE",
        "text": summary,
        "dates": f"{format_utc_ical(start_dt)}/{format_utc_ical(end_dt)}",
        "ctz": ASIA_HO_CHI_MINH,
    }
    if details := description.strip():
        params["details"] = details
    if loc := location.strip():
        params["location"] = loc
    if rrule.strip():
        params["recur"] = rrule.strip()
    return f"https://calendar.google.com/calendar/render?{urlencode(params)}"


def parse_vn_datetime(
    raw: str, *, default_hour: int = 8, default_minute: int = 0
) -> datetime | None:
    """Parse Vietnamese/ISO date-time string into timezone-aware ``Asia/Ho_Chi_Minh`` datetime."""
    text = raw.strip()
    if not text:
        return None
    m = _VN_DT_RE.search(text)
    if not m:
        return None
    if m.group("d1"):
        day, month, year = int(m.group("d1")), int(m.group("m1")), int(m.group("y1"))
        hour = int(m.group("h1")) if m.group("h1") is not None else default_hour
        minute = int(m.group("min1")) if m.group("min1") is not None else default_minute
    elif m.group("d2"):
        day, month, year = int(m.group("d2")), int(m.group("m2")), int(m.group("y2"))
        hour, minute = int(m.group("h2")), int(m.group("min2"))
    else:
        year, month, day = int(m.group("y3")), int(m.group("m3")), int(m.group("d3"))
        hour = int(m.group("h3")) if m.group("h3") is not None else default_hour
        minute = int(m.group("min3")) if m.group("min3") is not None else default_minute
    try:
        return datetime(year, month, day, hour, minute, tzinfo=_HCM_TZ)
    except ValueError:
        return None


def build_dkmh_window_event(
    dot_dk_name: str,
    dot_start: str,
    dot_end: str = "",
    *,
    plan: dict[str, Any] | None = None,
    term: str = "",
) -> dict[str, Any] | None:
    """Build a 3-stage reminder event (1 day, 1 hour, 15 min) for an HCMUT DKMH registration window."""
    start_hcm = parse_vn_datetime(dot_start, default_hour=8, default_minute=0)
    if start_hcm is None:
        return None
    window_end_hcm = (
        parse_vn_datetime(dot_end, default_hour=17, default_minute=0) if dot_end else None
    )

    round_label = (dot_dk_name or term or "HCMUT").strip()
    title = f"Mở ĐKMH {round_label} — BK Plan"
    start_label = start_hcm.strftime("%d/%m/%Y %H:%M")
    end_label = (
        window_end_hcm.strftime("%d/%m/%Y %H:%M")
        if window_end_hcm is not None and window_end_hcm > start_hcm
        else ""
    )

    if (
        window_end_hcm is not None
        and window_end_hcm.date() == start_hcm.date()
        and timedelta(0) < (window_end_hcm - start_hcm) <= timedelta(hours=6)
    ):
        event_end_hcm = window_end_hcm
    else:
        event_end_hcm = start_hcm + timedelta(hours=1)

    desc_lines = [
        f"Đợt đăng ký: {round_label}",
        f"Thời gian mở: {start_label} → {end_label}"
        if end_label
        else f"Thời gian mở: {start_label}",
        f"Cổng ĐKMH: {URL_DKMH_FORM}",
        "Nhắc tự động: Trước 1 ngày · 1 tiếng · 15 phút.",
    ]
    if isinstance(plan, dict):
        steps = plan.get("steps")
        rank_val = plan.get("rank")
        tc_val = plan.get("total_credits")
        raw_var_idx = plan.get("variant_index")
        raw_var_total = plan.get("variant_total") or plan.get("variant_count")
        var_idx = (
            int(raw_var_idx)
            if isinstance(raw_var_idx, int) and not isinstance(raw_var_idx, bool)
            else 1
        )
        var_total = (
            int(raw_var_total)
            if isinstance(raw_var_total, int) and not isinstance(raw_var_total, bool)
            else 1
        )
        var_suffix = f" · Cách {var_idx}/{var_total}" if var_idx > 1 and var_total > 1 else ""
        has_steps = isinstance(steps, list) and bool(steps)
        if rank_val is not None or has_steps:
            desc_lines.append("")
        if rank_val is not None:
            if tc_val is not None:
                desc_lines.append(
                    f"Phương án đang chọn: Phương án #{rank_val}{var_suffix} ({tc_val} TC)"
                )
            else:
                desc_lines.append(f"Phương án đang chọn: Phương án #{rank_val}{var_suffix}")
        if has_steps:
            desc_lines.append("Danh sách thao tác dự kiến:")
            for idx, st in enumerate(steps[:12], 1):
                if not isinstance(st, dict):
                    continue
                code = str(st.get("code") or "")
                grp = str(st.get("group") or st.get("to_group") or "")
                act = str(st.get("action_label") or st.get("action") or "Đăng ký")
                if code:
                    desc_lines.append(
                        f"{idx}. {act}: {code} ({grp})" if grp else f"{idx}. {act}: {code}"
                    )

    description = "\n".join(desc_lines)
    alarm_minutes = [1440, 60, 15]
    google_url = build_google_calendar_template_url(
        summary=title,
        start_dt=start_hcm,
        end_dt=event_end_hcm,
        location=URL_DKMH_FORM,
        description=description,
    )
    gapi_event: dict[str, Any] = {
        "summary": title,
        "location": URL_DKMH_FORM,
        "description": description,
        "start": {"dateTime": format_hcm_iso(start_hcm), "timeZone": ASIA_HO_CHI_MINH},
        "end": {"dateTime": format_hcm_iso(event_end_hcm), "timeZone": ASIA_HO_CHI_MINH},
        "colorId": _DKMH_REMINDER_COLOR_ID,
        "recurrence": [],
        "reminders": {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": m} for m in alarm_minutes],
        },
    }
    return {
        "summary": title,
        "location": URL_DKMH_FORM,
        "description": description,
        "start_iso": format_hcm_iso(start_hcm),
        "end_iso": format_hcm_iso(event_end_hcm),
        "recurrence": [],
        "colorId": _DKMH_REMINDER_COLOR_ID,
        "is_dkmh_reminder": True,
        "is_custom_block": False,
        "custom_block_id": "",
        "custom_kind": "",
        "alarm_minutes": alarm_minutes,
        "start_label": start_label,
        "end_label": end_label,
        "google_url": google_url,
        "gapi_event": gapi_event,
        "code": "",
        "name": title,
        "group": "",
        "room": "",
        "campus": "",
        "weekday": None,
        "start_period": None,
        "end_period": None,
        "periods": "",
        "weeks_count": 1,
    }


_ICAL_CONTROL_AND_UNICODE_LB_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x85\u2028\u2029]+")
_ICAL_RECURRENCE_LINE_RE = re.compile(
    r"^(?:RRULE|EXDATE)(?:;[A-Za-z0-9_-]+=[^:;\r\n]+)*:[^\r\n]+\Z"
)


def _escape_ical_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    cleaned = _ICAL_CONTROL_AND_UNICODE_LB_RE.sub("", cleaned)
    cleaned = cleaned.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return cleaned.replace("\n", "\\n")


def _fold_ical_line(line: str, max_octets: int = 75) -> list[str]:
    """Fold a single iCalendar content line per RFC 5545 Section 3.1 (<=75 UTF-8 octets)."""
    raw = line.encode("utf-8")
    if len(raw) <= max_octets:
        return [line]
    out: list[str] = []
    cur: list[str] = []
    cur_bytes = 0
    limit = max_octets
    for ch in line:
        ch_b = len(ch.encode("utf-8"))
        if cur_bytes + ch_b > limit and cur:
            out.append("".join(cur))
            cur = [" ", ch]
            cur_bytes = 1 + ch_b
            limit = max_octets
        else:
            cur.append(ch)
            cur_bytes += ch_b
    if cur:
        out.append("".join(cur))
    return out


def _iso_to_hcm_ical(iso_str: str) -> str:
    dt = datetime.fromisoformat(iso_str)
    return format_hcm_ical(dt)


def _format_ical_trigger(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"-P{minutes // 1440}D"
    if minutes % 60 == 0:
        return f"-PT{minutes // 60}H"
    return f"-PT{minutes}M"


def format_ical_calendar(
    events_payload: Sequence[dict[str, Any]],
    *,
    calendar_name: str = "BK Plan",
) -> bytes:
    """Format preview event dicts into a valid RFC 5545 UTF-8 ``\\r\\n`` iCalendar byte string."""
    cal_title = (calendar_name or "BK Plan").strip()
    dtstamp = format_utc_ical(datetime.now(UTC))
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "PRODID:-//BK Plan//HCMUT DKMH Planner (BKalendar MIT)//VI",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ical_text(cal_title)}",
        f"X-WR-TIMEZONE:{ASIA_HO_CHI_MINH}",
        "BEGIN:VTIMEZONE",
        f"TZID:{ASIA_HO_CHI_MINH}",
        "X-LIC-LOCATION:Asia/Ho_Chi_Minh",
        "BEGIN:STANDARD",
        "TZOFFSETFROM:+0700",
        "TZOFFSETTO:+0700",
        "TZNAME:+07",
        "DTSTART:19700101T000000",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    for ev in events_payload:
        summary = str(ev.get("summary") or "Lịch học HCMUT")
        location = str(ev.get("location") or "")
        description = str(ev.get("description") or "")
        start_iso = str(ev.get("start_iso") or "")
        end_iso = str(ev.get("end_iso") or "")
        if not start_iso or not end_iso:
            continue
        recurrence = [
            r_str
            for r_raw in (ev.get("recurrence") or ())
            if (r_str := str(r_raw).strip())
            and _ICAL_RECURRENCE_LINE_RE.fullmatch(r_str)
            and not _ICAL_CONTROL_AND_UNICODE_LB_RE.search(r_str)
            and "\t" not in r_str
        ]
        uid_seed = f"{summary}|{start_iso}|{end_iso}|{location}|{','.join(recurrence)}"
        uid_hash = hashlib.sha256(uid_seed.encode("utf-8")).hexdigest()[:24]

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid_hash}@bkplan.hcmut",
                f"DTSTAMP:{dtstamp}",
                f"SUMMARY:{_escape_ical_text(summary)}",
                f"DESCRIPTION:{_escape_ical_text(description)}",
                f"LOCATION:{_escape_ical_text(location)}",
                f"DTSTART;TZID={ASIA_HO_CHI_MINH}:{_iso_to_hcm_ical(start_iso)}",
                f"DTEND;TZID={ASIA_HO_CHI_MINH}:{_iso_to_hcm_ical(end_iso)}",
            ]
        )
        lines.extend(recurrence)

        alarms_raw = ev.get("alarm_minutes")
        alarms: list[int] = []
        if isinstance(alarms_raw, (list, tuple)):
            for m in alarms_raw:
                if isinstance(m, int) and m > 0 and m not in alarms:
                    alarms.append(m)
        for mins in alarms:
            lines.extend(
                [
                    "BEGIN:VALARM",
                    "ACTION:DISPLAY",
                    f"DESCRIPTION:{_escape_ical_text(summary)}",
                    f"TRIGGER:{_format_ical_trigger(mins)}",
                    "END:VALARM",
                ]
            )
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    folded: list[str] = []
    for ln in lines:
        folded.extend(_fold_ical_line(ln))
    return ("\r\n".join(folded) + "\r\n").encode("utf-8")


def _course_color_id(
    code: str, color_map: dict[str, str], color_mode: Literal["rainbow", "mono"]
) -> str:
    if color_mode == "mono":
        return _MONO_COLOR_ID
    if code not in color_map:
        color_map[code] = BKALENDAR_COLOR_IDS[len(color_map) % len(BKALENDAR_COLOR_IDS)]
    return color_map[code]


def build_calendar_export_bundle(
    *,
    rows: Sequence[TkbCalendarRow],
    semester: int,
    calendar_name: str = "",
    reminder_minutes: int = 15,
    color_mode: Literal["rainbow", "mono"] = "rainbow",
    include_dkmh_window: bool = True,
    dot_dk_name: str = "",
    dot_start: str = "",
    dot_end: str = "",
    plan: dict[str, Any] | None = None,
    dkmh_only: bool = False,
    single_week_current: bool = False,
    reference_date: date | None = None,
    custom_blocks: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Assemble full calendar preview payload (events, Google URLs, GAPI payloads, DKMH reminder)."""
    sem_label = format_semester_label(semester)
    cal_name = calendar_name.strip() or (
        f"Nhắc ĐKMH {dot_dk_name or sem_label} — BK Plan"
        if dkmh_only
        else f"TKB {sem_label} — BK Plan"
    )
    use_single_week = bool(single_week_current and not dkmh_only)
    if use_single_week:
        ref_hcm = reference_date or datetime.now(_HCM_TZ).date()
        current_monday = ref_hcm - timedelta(days=ref_hcm.weekday())
        start_monday_utc = datetime(
            current_monday.year, current_monday.month, current_monday.day, tzinfo=UTC
        )
        start_monday_str = current_monday.strftime("%Y-%m-%d")
        week_range_label = (
            f"{current_monday.strftime('%d/%m')}–"
            f"{(current_monday + timedelta(days=6)).strftime('%d/%m/%Y')}"
        )
    else:
        start_monday_utc = resolve_start_monday_utc(semester, rows)
        start_monday_str = start_monday_utc.strftime("%Y-%m-%d")
        week_range_label = ""

    events: list[dict[str, Any]] = []
    excluded_holiday_weeks = 0
    all_active_mondays: set[date] = set()
    all_skipped_mondays: set[date] = set()
    color_map: dict[str, str] = {}

    if not dkmh_only:
        relative_week0s: list[int] = []
        if not use_single_week:
            for row in rows:
                if _is_row_unresolvable(row):
                    continue
                w0_scan, i1_scan = _find_index0_and_week1(row.weeks)
                if (
                    _is_synthetic_relative_row(row, semester, w0_scan, i1_scan)
                    and w0_scan is not None
                ):
                    relative_week0s.append(w0_scan)
        min_relative_week0 = min(relative_week0s) if relative_week0s else 1
        resolved_min_monday: datetime | None = None
        resolved_max_monday: datetime | None = None

        for row in rows:
            if _is_row_unresolvable(row):
                continue
            if use_single_week:
                row_start_monday_utc = start_monday_utc
                first_idx, recurrence, ex_count = 0, [], 0
            else:
                week_of_index0, index_of_week1 = _find_index0_and_week1(row.weeks)
                if _is_synthetic_relative_row(row, semester, week_of_index0, index_of_week1):
                    eff_w0 = week_of_index0 if week_of_index0 is not None else min_relative_week0
                    row_start_monday_utc = start_monday_utc + timedelta(
                        weeks=(eff_w0 - min_relative_week0)
                    )
                else:
                    row_start_monday_utc = _find_monday_of_index0(
                        index_of_week1, week_of_index0, semester
                    )
                first_idx, recurrence, ex_count = _build_recurrence_lines(row, row_start_monday_utc)
                active_indices = [i for i, w in enumerate(row.weeks) if w is not None]
                if active_indices:
                    for ai in active_indices:
                        all_active_mondays.add((row_start_monday_utc + timedelta(weeks=ai)).date())
                    for sk_i in range(active_indices[0], active_indices[-1] + 1):
                        if row.weeks[sk_i] is None:
                            all_skipped_mondays.add(
                                (row_start_monday_utc + timedelta(weeks=sk_i)).date()
                            )
                    row_first_mon = row_start_monday_utc + timedelta(weeks=active_indices[0])
                    row_last_mon = row_start_monday_utc + timedelta(weeks=active_indices[-1])
                    if resolved_min_monday is None or row_first_mon < resolved_min_monday:
                        resolved_min_monday = row_first_mon
                    if resolved_max_monday is None or row_last_mon > resolved_max_monday:
                        resolved_max_monday = row_last_mon

            start_utc = date_of_index(first_idx, row.start_hm, row_start_monday_utc, row.weekday)
            end_utc = date_of_index(first_idx, row.end_hm, row_start_monday_utc, row.weekday)
            summary = f"{row.name} ({row.code})" if row.code not in row.name else row.name
            loc_parts = [p for p in (row.room, row.campus) if p and p not in {"--", "UNKNOWN"}]
            location = " · ".join(loc_parts)

            desc_lines = [f"Mã môn học: {row.code}"]
            if row.group:
                desc_lines.append(f"Nhóm - Tổ: {row.group}")
            if row.credits > 0:
                desc_lines.append(f"Tín chỉ: {row.credits}")
            if row.periods:
                desc_lines.append(f"Tiết: {row.periods}")
            if row.campus and row.campus != "UNKNOWN":
                desc_lines.append(f"Cơ sở: {row.campus}")
            active_w = [str(w) for w in row.weeks if w is not None]
            if use_single_week:
                desc_lines.append(f"Xem thử 1 tuần (Tuần hiện tại: {week_range_label})")
            elif active_w:
                desc_lines.append(f"Tuần học ({len(active_w)} buổi): {', '.join(active_w)}")
            description = "\n".join(desc_lines)

            color_id = _course_color_id(row.code, color_map, color_mode)
            rrule_only = next((r for r in recurrence if r.startswith("RRULE:")), "")
            google_url = build_google_calendar_template_url(
                summary=summary,
                start_dt=start_utc,
                end_dt=end_utc,
                location=location,
                description=description,
                rrule=rrule_only,
            )

            alarm_list = [reminder_minutes] if reminder_minutes > 0 else []
            gapi_event: dict[str, Any] = {
                "summary": summary,
                "location": location,
                "description": description,
                "start": {"dateTime": format_hcm_iso(start_utc), "timeZone": ASIA_HO_CHI_MINH},
                "end": {"dateTime": format_hcm_iso(end_utc), "timeZone": ASIA_HO_CHI_MINH},
                "colorId": color_id,
                "recurrence": list(recurrence),
            }
            if reminder_minutes > 0:
                gapi_event["reminders"] = {
                    "useDefault": False,
                    "overrides": [{"method": "popup", "minutes": reminder_minutes}],
                }

            period_nums = [int(n) for n in re.findall(r"\d+", row.periods) if 1 <= int(n) <= 16]
            if period_nums:
                start_p, end_p = min(period_nums), max(period_nums)
            else:
                start_p = max(1, min(16, row.start_hm[0] - 5))
                end_p = max(start_p, min(16, row.end_hm[0] - 5))

            events.append(
                {
                    "summary": summary,
                    "location": location,
                    "description": description,
                    "start_iso": format_hcm_iso(start_utc),
                    "end_iso": format_hcm_iso(end_utc),
                    "recurrence": recurrence,
                    "has_exdate": bool(ex_count > 0),
                    "exdate_count": int(ex_count),
                    "colorId": color_id,
                    "is_dkmh_reminder": False,
                    "is_custom_block": False,
                    "custom_block_id": "",
                    "custom_kind": "",
                    "alarm_minutes": alarm_list,
                    "google_url": google_url,
                    "gapi_event": gapi_event,
                    "code": row.code,
                    "name": row.name,
                    "group": row.group,
                    "room": row.room,
                    "campus": row.campus,
                    "weekday": row.weekday,
                    "start_period": start_p,
                    "end_period": end_p,
                    "periods": row.periods or f"{start_p}-{end_p}",
                    "weeks_count": 1 if use_single_week else len(active_w),
                }
            )

        # Count unique holiday weeks across the whole schedule (excluding alternating-week Lab gaps
        # where other regular courses meet).
        excluded_holiday_weeks = len(all_skipped_mondays - all_active_mondays)

        if custom_blocks:
            for blk in custom_blocks:
                if not isinstance(blk, dict):
                    continue
                try:
                    day_val = int(blk.get("day", 0))
                    sp_val = int(blk.get("start_period", 0))
                    ep_val = int(blk.get("end_period", 0))
                except (TypeError, ValueError):
                    continue
                if not (2 <= day_val <= 8 and 1 <= sp_val <= ep_val <= 16):
                    continue
                title_val = str(blk.get("title") or "").strip()[:120]
                if not title_val:
                    continue
                code_val = str(blk.get("code") or "").strip().upper()[:24]
                room_val = str(blk.get("room") or "").strip()[:80]
                note_val = str(blk.get("note") or "").strip()[:300]
                blk_id = str(blk.get("id") or "").strip()[:64]
                kind_raw = str(blk.get("kind") or "custom").strip().lower()
                kind_val = "busy" if kind_raw == "busy" else "custom"
                color_key = str(blk.get("color") or "violet").strip().lower()
                blk_color_id = _CUSTOM_COLOR_TO_GCAL_ID.get(color_key, "3")

                start_hm, end_hm = period_to_hm(sp_val, ep_val)
                summary = f"[{code_val}] {title_val}" if code_val else title_val
                periods_str = f"{sp_val}-{ep_val}" if ep_val > sp_val else str(sp_val)

                blk_desc_lines = [
                    "Khối giờ bận — BK Plan" if kind_val == "busy" else "Khối lịch tự tạo — BK Plan"
                ]
                if code_val:
                    blk_desc_lines.append(f"Mã: {code_val}")
                blk_desc_lines.append(
                    f"Tiết: {periods_str} ({start_hm[0]:02d}:{start_hm[1]:02d}–{end_hm[0]:02d}:{end_hm[1]:02d})"
                )
                if room_val:
                    blk_desc_lines.append(f"Địa điểm: {room_val}")
                if note_val:
                    blk_desc_lines.append(f"Ghi chú: {note_val}")

                blk_raw_weeks = blk.get("weeks")
                blk_weeks_list: list[int] = []
                if isinstance(blk_raw_weeks, (list, tuple)):
                    for rw in blk_raw_weeks:
                        if isinstance(rw, bool):
                            continue
                        try:
                            wi = int(rw)
                        except (TypeError, ValueError):
                            continue
                        if 1 <= wi <= 53 and wi not in blk_weeks_list:
                            blk_weeks_list.append(wi)
                elif blk.get("weeks_raw"):
                    blk_weeks_list = list(safe_parse_week_mask(str(blk.get("weeks_raw") or "")))

                if blk_weeks_list:
                    blk_desc_lines.append(
                        f"Tuần áp dụng ({len(blk_weeks_list)} tuần): {', '.join(str(w) for w in blk_weeks_list)}"
                    )

                blk_ex_count = 0
                if use_single_week:
                    blk_anchor_monday = start_monday_utc
                    blk_weeks_count = 1
                    blk_recurrence: list[str] = []
                    blk_first_idx = 0
                    blk_desc_lines.append(f"Xem thử 1 tuần (Tuần hiện tại: {week_range_label})")
                elif blk_weeks_list:
                    blk_indexed = _weeks_list_to_indexed_tuple(blk_weeks_list, semester=semester)
                    blk_row = TkbCalendarRow(
                        code=code_val or "CUSTOM",
                        name=title_val,
                        group="Giờ bận" if kind_val == "busy" else "Tự tạo",
                        credits=0,
                        weekday=day_val,
                        periods=periods_str,
                        start_hm=start_hm,
                        end_hm=end_hm,
                        room=room_val,
                        campus="",
                        weeks=blk_indexed,
                    )
                    w0_blk, i1_blk = _find_index0_and_week1(blk_indexed)
                    if _is_synthetic_relative_row(blk_row, semester, w0_blk, i1_blk):
                        eff_w0 = w0_blk if w0_blk is not None else min_relative_week0
                        blk_anchor_monday = start_monday_utc + timedelta(
                            weeks=(eff_w0 - min_relative_week0)
                        )
                    else:
                        blk_anchor_monday = _find_monday_of_index0(i1_blk, w0_blk, semester)
                    blk_first_idx, blk_recurrence, blk_ex_count = _build_recurrence_lines(
                        blk_row, blk_anchor_monday
                    )
                    blk_weeks_count = len(blk_weeks_list)
                else:
                    blk_first_idx = 0
                    if resolved_min_monday is not None and resolved_max_monday is not None:
                        blk_anchor_monday = resolved_min_monday
                        blk_weeks_count = max(
                            1, ((resolved_max_monday - resolved_min_monday).days // 7) + 1
                        )
                    else:
                        blk_anchor_monday = start_monday_utc
                        blk_weeks_count = 15
                    blk_recurrence = (
                        [f"RRULE:FREQ=WEEKLY;COUNT={blk_weeks_count}"]
                        if blk_weeks_count > 1
                        else []
                    )

                blk_start_utc = date_of_index(blk_first_idx, start_hm, blk_anchor_monday, day_val)
                blk_end_utc = date_of_index(blk_first_idx, end_hm, blk_anchor_monday, day_val)
                blk_description = "\n".join(blk_desc_lines)
                blk_rrule = next((r for r in blk_recurrence if r.startswith("RRULE:")), "")
                blk_google_url = build_google_calendar_template_url(
                    summary=summary,
                    start_dt=blk_start_utc,
                    end_dt=blk_end_utc,
                    location=room_val,
                    description=blk_description,
                    rrule=blk_rrule,
                )
                blk_alarm_list = [reminder_minutes] if reminder_minutes > 0 else []
                blk_gapi_event: dict[str, Any] = {
                    "summary": summary,
                    "location": room_val,
                    "description": blk_description,
                    "start": {
                        "dateTime": format_hcm_iso(blk_start_utc),
                        "timeZone": ASIA_HO_CHI_MINH,
                    },
                    "end": {
                        "dateTime": format_hcm_iso(blk_end_utc),
                        "timeZone": ASIA_HO_CHI_MINH,
                    },
                    "colorId": blk_color_id,
                    "recurrence": list(blk_recurrence),
                }
                if reminder_minutes > 0:
                    blk_gapi_event["reminders"] = {
                        "useDefault": False,
                        "overrides": [{"method": "popup", "minutes": reminder_minutes}],
                    }

                events.append(
                    {
                        "summary": summary,
                        "location": room_val,
                        "description": blk_description,
                        "start_iso": format_hcm_iso(blk_start_utc),
                        "end_iso": format_hcm_iso(blk_end_utc),
                        "recurrence": blk_recurrence,
                        "has_exdate": bool(blk_ex_count > 0),
                        "exdate_count": int(blk_ex_count),
                        "colorId": blk_color_id,
                        "is_dkmh_reminder": False,
                        "is_custom_block": True,
                        "custom_block_id": blk_id,
                        "custom_kind": kind_val,
                        "alarm_minutes": blk_alarm_list,
                        "google_url": blk_google_url,
                        "gapi_event": blk_gapi_event,
                        "code": code_val,
                        "name": title_val,
                        "group": "Giờ bận" if kind_val == "busy" else "Tự tạo",
                        "room": room_val,
                        "campus": "",
                        "weekday": day_val,
                        "start_period": sp_val,
                        "end_period": ep_val,
                        "periods": periods_str,
                        "weeks_count": blk_weeks_count,
                    }
                )

    dkmh_ev = build_dkmh_window_event(
        dot_dk_name,
        dot_start,
        dot_end,
        plan=plan,
        term=sem_label,
    )
    if dkmh_ev is not None:
        dkmh_reminder: dict[str, Any] = {
            "available": True,
            "title": dkmh_ev["summary"],
            "start_label": dkmh_ev["start_label"],
            "end_label": dkmh_ev["end_label"],
            "google_url": dkmh_ev["google_url"],
            "gapi_event": dkmh_ev["gapi_event"],
        }
        if include_dkmh_window or dkmh_only:
            events.append(dkmh_ev)
    else:
        dkmh_reminder = {
            "available": False,
            "title": "",
            "start_label": "",
            "end_label": "",
            "google_url": "",
            "gapi_event": None,
        }

    return {
        "ok": True,
        "calendar_name": cal_name,
        "semester": sem_label,
        "start_monday": start_monday_str,
        "single_week_current": use_single_week,
        "week_range_label": week_range_label,
        "event_count": len(events),
        "excluded_holiday_weeks": excluded_holiday_weeks,
        "events": events,
        "dkmh_reminder": dkmh_reminder,
    }


def safe_ics_filename(label: str) -> str:
    """Sanitize a calendar label into a safe ASCII ``BKPlan_<safe>.ics`` download filename."""
    pre = label.replace("Đ", "D").replace("đ", "d")
    ascii_only = unicodedata.normalize("NFKD", pre).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_only).strip("_")
    slug = slug[:48] or "schedule"
    return f"BKPlan_{slug}.ics"

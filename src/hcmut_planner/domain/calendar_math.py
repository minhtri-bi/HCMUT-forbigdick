"""Pure BKalendar-compatible ISO-week, semester rollover, and datetime math (Layer 0).

MIT License Attribution:
    ISO-week anchor resolution (``resolve_start_monday_utc``, ``_find_index0_and_week1``,
    ``_find_monday_of_index0``) and ``date_of_index`` are adapted from ``bkalendar/core``
    (Copyright (c) 2022 BKalendar, MIT License).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

from .schedule import safe_parse_week_mask
from .text import _extract_term_code

ASIA_HO_CHI_MINH = "Asia/Ho_Chi_Minh"
_HCM_TZ = timezone(timedelta(hours=7))

_SEM_LONG_RE = re.compile(
    r"H[ọo]c\s*k[ỳy]\s*([123])[\s,–-]*(?:N[ăa]m\s*h[ọo]c\s*)?(\d{4})\s*[-–]\s*(\d{4})",
    re.IGNORECASE,
)
_SEM_SHORT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:HK\s*)?(20\d{2}[123]|(?:1[89]|[23]\d)[123])(?=$|[^A-Za-z0-9]|_)",
    re.IGNORECASE,
)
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
        code = _extract_term_code(text)
        if code is None:
            normalized = re.sub(r"(?i)(?<![A-Za-z0-9_])HK-(?=\d)", "HK ", text)
            code = _extract_term_code(normalized)
        if code is not None:
            return code
    if default is not None:
        return default
    now_hcm = datetime.now(_HCM_TZ)
    if now_hcm.month >= 8:
        return (now_hcm.year % 100) * 10 + 1
    if now_hcm.month <= 5:
        return ((now_hcm.year - 1) % 100) * 10 + 2
    return ((now_hcm.year - 1) % 100) * 10 + 3


def resolve_current_term(now: datetime | None = None) -> str:
    """Resolve the current HCMUT academic term using the HCM UTC+7 month rule."""
    if now is None:
        now_hcm = datetime.now(_HCM_TZ)
    elif now.tzinfo is None:
        now_hcm = now.replace(tzinfo=_HCM_TZ)
    else:
        now_hcm = now.astimezone(_HCM_TZ)
    if now_hcm.month >= 8:
        code = (now_hcm.year % 100) * 10 + 1
    elif now_hcm.month <= 5:
        code = ((now_hcm.year - 1) % 100) * 10 + 2
    else:
        code = ((now_hcm.year - 1) % 100) * 10 + 3
    return format_semester_label(code)


def advance_term(term: str | int | None, steps: int = 1) -> str:
    """Advance a canonical academic term across semester and academic-year boundaries."""
    code = parse_semester_number(None if term is None else term, default=0)
    if code == 0 or code % 10 not in {1, 2, 3}:
        raise ValueError(f"Invalid academic term: {term!r}")
    year = code // 10
    semester = code % 10
    idx = year * 3 + (semester - 1) + steps
    new_year, rem = divmod(idx, 3)
    return format_semester_label(new_year * 10 + rem + 1)


def format_semester_label(semester: int) -> str:
    """Format 3-digit semester code (e.g. 262) as canonical 'HK262'."""
    return f"HK{semester:03d}"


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
    # Compact dash/digit mask or range notation (e.g. '1-15', '1 - 5', '45-03', or '1,2,3,5')
    if re.fullmatch(r"\d+(?:\s*[-–]\s*\d+)?(?:\s*[,;\s]\s*\d+(?:\s*[-–]\s*\d+)?)*", s):
        nums: list[int] = []
        for m in re.finditer(r"(\d+)(?:\s*[-–]\s*(\d+))?", s):
            a = int(m.group(1))
            b = int(m.group(2) or m.group(1))
            if 1 <= a <= b <= 53:
                nums.extend(range(a, b + 1))
            elif 30 <= a <= 53 and 1 <= b <= 15:
                sem_num = (
                    parse_semester_number(semester, default=-1) if semester is not None else -1
                )
                last_week = (
                    date(2000 + sem_num // 10, 12, 28).isocalendar().week if sem_num >= 100 else 52
                )
                nums.extend(range(a, max(last_week, a) + 1))
                nums.extend(range(1, b + 1))
        if nums:
            return _weeks_list_to_indexed_tuple(nums, semester=semester)
    parsed = safe_parse_week_mask(s)
    return _weeks_list_to_indexed_tuple(parsed, semester=semester) if parsed else ()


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


def _is_row_unresolvable(row: Any) -> bool:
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
    row: Any,
    semester: int,
    week_of_index0: int | None,
    index_of_week1: int | None,
    *,
    has_iso_weeks_in_bundle: bool = False,
) -> bool:
    """Detect synthetic relative week ranges (e.g. 1..15 or late-start 3..15) on HK1/HK3."""
    sem_digit = semester % 10
    active_weeks = [w for w in row.weeks if w is not None]
    if not active_weeks:
        return False
    if has_iso_weeks_in_bundle and sem_digit == 1 and max(active_weeks) <= 15:
        return False
    return (
        index_of_week1 is None
        and week_of_index0 is not None
        and week_of_index0 <= 15
        and max(active_weeks) <= 20
        and sem_digit in {1, 3}
    )


def resolve_start_monday_utc(semester: int, rows: Sequence[Any]) -> datetime:
    """Resolve the UTC midnight Monday of week index 0 for ``rows`` in ``semester``.

    Uses exact BKalendar Jan 4 ISO-week anchoring (handling HK1 year rollover ``49->03``,
    early/late HK2 ``weekOfIndex0 >= 26``, and HK3), plus a graceful fallback for synthetic
    relative ``1..15`` demo week lists or empty week masks.
    """
    candidates: list[datetime] = []
    synthetic_only = True
    has_iso_weeks_in_bundle = any(
        w is not None and w >= 30
        for row in rows
        if not _is_row_unresolvable(row)
        for w in row.weeks
    )

    for row in rows:
        if _is_row_unresolvable(row):
            continue
        active_weeks = [w for w in row.weeks if w is not None]
        if not active_weeks:
            continue
        week_of_index0, index_of_week1 = _find_index0_and_week1(row.weeks)

        is_synthetic_relative = _is_synthetic_relative_row(
            row,
            semester,
            week_of_index0,
            index_of_week1,
            has_iso_weeks_in_bundle=has_iso_weeks_in_bundle,
        )
        if not is_synthetic_relative:
            synthetic_only = False
            monday = _find_monday_of_index0(index_of_week1, week_of_index0, semester)
            candidates.append(monday)

    if candidates:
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


def now_vn_iso(now: datetime | None = None) -> str:
    """Return second-precision ISO-8601 timestamp in ``Asia/Ho_Chi_Minh`` (+07:00)."""
    return format_hcm_iso(datetime.now(_HCM_TZ) if now is None else now)


def _parse_single_vn_datetime(
    raw: str, *, default_hour: int = 8, default_minute: int = 0
) -> datetime | None:
    text = raw.strip()
    if not text:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", text):
        try:
            iso_dt = datetime.fromisoformat(text)
        except ValueError:
            iso_dt = None
        if iso_dt is not None:
            return (
                iso_dt.replace(tzinfo=_HCM_TZ)
                if iso_dt.tzinfo is None
                else iso_dt.astimezone(_HCM_TZ)
            )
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


def parse_vn_datetime(
    raw: str,
    *,
    default_hour: int = 8,
    default_minute: int = 0,
    fallback: str | None = None,
) -> datetime | None:
    """Parse Vietnamese/ISO date-time string into timezone-aware ``Asia/Ho_Chi_Minh`` datetime."""
    parsed = _parse_single_vn_datetime(
        raw, default_hour=default_hour, default_minute=default_minute
    )
    if parsed is not None or not fallback:
        return parsed
    return _parse_single_vn_datetime(
        fallback, default_hour=default_hour, default_minute=default_minute
    )


__all__ = [
    "ASIA_HO_CHI_MINH",
    "_HCM_TZ",
    "_SEM_LONG_RE",
    "_SEM_SHORT_RE",
    "_VN_DT_RE",
    "_fallback_semester_monday_utc",
    "_find_index0_and_week1",
    "_find_monday_of_index0",
    "_is_row_unresolvable",
    "_is_synthetic_relative_row",
    "_monday_of_iso_week",
    "_weeks_list_to_indexed_tuple",
    "advance_term",
    "date_of_index",
    "format_hcm_ical",
    "format_hcm_iso",
    "format_semester_label",
    "format_utc_ical",
    "now_vn_iso",
    "parse_semester_number",
    "parse_vn_datetime",
    "parse_week_pipe_string",
    "period_to_hm",
    "resolve_current_term",
    "resolve_start_monday_utc",
]

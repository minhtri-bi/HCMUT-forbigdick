"""Pure text, term, and cohort normalization primitives (Layer 0 — zero internal deps)."""

from __future__ import annotations

import re
from functools import lru_cache
from unicodedata import combining, normalize


@lru_cache(maxsize=4096)
def fold_vi(text: str) -> str:
    """Accent-insensitive lowercase whitespace-normalized folding for Vietnamese text."""
    decomposed = normalize("NFKD", (text or "").casefold()).replace("đ", "d")
    return " ".join("".join(ch for ch in decomposed if not combining(ch)).split())


def norm_alnum(text: str) -> str:
    """Accent-insensitive lowercase alphanumeric token folding (for table header matching)."""
    decomposed = normalize("NFKD", (text or "").casefold().replace("đ", "d"))
    folded = "".join(ch for ch in decomposed if not combining(ch))
    return " ".join(re.findall(r"[a-z0-9]+", folded))


def slugify(text: str) -> str:
    """Convert Vietnamese/ASCII text into a stable lowercase underscore slug."""
    return re.sub(r"[^a-z0-9]+", "_", fold_vi(text)).strip("_")


COURSE_CODE_PATTERN = r"[A-Z]{2}\d{3}[0-9A-Z]"
COURSE_CODE_RE = re.compile(rf"^{COURSE_CODE_PATTERN}$")
COURSE_CODE_FIND_RE = re.compile(rf"\b({COURSE_CODE_PATTERN})\b")


_TERM_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:HK\s*(?P<hk>20(?:1[89]|2\d|3\d)[123]|(?:1[89]|2\d|3\d)[123])"
    r"|(?P<full>20(?:1[89]|2\d|3\d)[123])"
    r"|(?P<short>(?:1[89]|2\d|3\d)[123]))"
    r"(?=$|[^A-Za-z0-9]|_)",
    re.IGNORECASE,
)
_LONG_TERM_RE = re.compile(
    r"(?<![A-Za-z0-9_])hoc\s*ky\s+(?P<sem>[123])\s+nam\s*hoc\s+"
    r"(?P<start>20\d{2})\s*[-–]\s*(?P<end>20\d{2})(?=$|[^A-Za-z0-9_])",
    re.IGNORECASE,
)


def _extract_term_code(value: str) -> int | None:
    """Extract a validated HCMUT academic term code from a bounded label."""
    folded = fold_vi(value)
    long_match = _LONG_TERM_RE.search(folded)
    if long_match:
        start_year = int(long_match.group("start"))
        end_year = int(long_match.group("end"))
        if end_year == start_year + 1 and 18 <= start_year % 100 <= 39:
            return (start_year % 100) * 10 + int(long_match.group("sem"))
        return None
    sanitized = re.sub(r"\bphong\s+\d+[a-z0-9.-]*", " ", folded, flags=re.IGNORECASE)
    match = _TERM_CODE_RE.search(sanitized)
    if not match:
        normalized = re.sub(
            r"(?i)(?<![A-Za-z0-9_])HK-(?=\d)",
            "HK ",
            sanitized,
        )
        match = _TERM_CODE_RE.search(normalized)
    if not match:
        return None
    raw = match.group("hk") or match.group("full") or match.group("short")
    return int(raw[-3:])


def is_summer_term(term: str | int | None) -> bool:
    """Return True iff ``term`` denotes HCMUT Summer Semester (HK3 / *3, e.g. HK253, 20253)."""
    if isinstance(term, int) and not isinstance(term, bool):
        return term == 3 or (term % 10 == 3 and (100 <= term <= 999 or 20000 <= term <= 20999))
    raw = str(term or "").strip()
    if not raw:
        return False
    folded = fold_vi(raw)
    if "hoc ky he" in folded or "hoc ki he" in folded or re.search(r"\bhoc\s*k[yi]\s*3\b", folded):
        return True
    code = _extract_term_code(raw)
    if code is not None:
        return code % 10 == 3
    return bool(re.fullmatch(r"(?:HK\s*)?3", raw, re.IGNORECASE))


def canonical_term(value: str) -> str:
    """Normalize common MyBK labels without inventing an offering term."""
    if not isinstance(value, str):
        raise TypeError("term must be a string")
    raw = value.strip()
    if not raw:
        raise ValueError("term must not be empty")
    code = _extract_term_code(raw)
    return f"HK{code:03d}" if code is not None else raw


def normalize_course_code(code: str) -> str:
    """Canonical uppercase stripped HCMUT course code."""
    return (code or "").strip().upper()


def format_weekday_vi(day: int) -> str:
    """Format HCMUT weekday integer (2..8) as Vietnamese label (8 -> 'Chủ nhật')."""
    return "Chủ nhật" if int(day) == 8 else f"Thứ {int(day)}"


def format_weekday_short_vi(day: int) -> str:
    """Format HCMUT weekday integer (2..8) as short Vietnamese token (8 -> 'CN')."""
    return "CN" if int(day) == 8 else f"T{int(day)}"


def norm_group_key(group: str) -> str:
    """Normalize group/subgroup tokens so A01_A01, A01-A01, A01/A01 match cleanly."""
    cleaned = re.sub(r"[\s/_-]+", "_", str(group or "").strip().upper())
    return cleaned.strip("_")


def infer_student_intake_year(student_class: str = "", program_name: str = "") -> int | None:
    """Infer a student's verified intake year ONLY from explicit student-cohort markers.

    Parses ``K19..K29`` in ``student_class`` or ``program_name``, or HCMUT class codes
    such as ``MT25KH01`` / ``CK24CD02`` in ``student_class``. Never treats a bare 4-digit
    CTĐT edition year (e.g. ``_2024``, ``(Từ 2024)``) as the student's intake year.
    """
    sclass = (student_class or "").strip()
    if sclass:
        km = re.search(r"\bK(19|2[0-9])\b", sclass, re.IGNORECASE)
        if km:
            return 2000 + int(km.group(1))
        cm = re.search(r"(?:^|[\s_-])[A-Z]{2,4}(2[0-9])(?:[A-Z0-9]|$)", sclass.upper())
        if cm:
            return 2000 + int(cm.group(1))
    pname = (program_name or "").strip()
    if pname:
        km2 = re.search(r"\bK(19|2[0-9])\b", pname, re.IGNORECASE)
        if km2:
            return 2000 + int(km2.group(1))
    return None


def infer_intake_year(program_name: str = "", student_class: str = "") -> int | None:
    """Infer a cohort/CTĐT year, preferring verified student intake markers over CTĐT edition."""
    verified = infer_student_intake_year(student_class=student_class, program_name=program_name)
    if verified is not None:
        return verified
    pname = (program_name or "").strip()
    if pname:
        ym = re.search(r"(201\d|202\d)", pname)
        if ym:
            return int(ym.group(1))
    return None


def infer_target_semester_for_intake(term: str, intake_year: int, *, max_terms: int = 8) -> int:
    """Compute suggested curriculum semester (1..max_terms, clamped to 8..12) for an offering term & intake year."""
    compact = re.sub(r"[\s_-]+", "", (term or "").strip().upper())
    m4 = re.search(r"(?:HK)?(20\d{2})([123])", compact)
    if m4:
        year = int(m4.group(1))
        sem = int(m4.group(2))
    else:
        m2 = re.search(r"(?:HK)?(\d{2})([123])", compact)
        if not m2:
            return 4
        year = 2000 + int(m2.group(1))
        sem = int(m2.group(2))
    cap = max(8, min(12, int(max_terms)))
    raw_sem = (year - int(intake_year)) * 2 + min(2, sem)
    return max(1, min(cap, raw_sem))

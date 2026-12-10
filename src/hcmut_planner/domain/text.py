"""Pure text, term, cohort, and facade-hook primitives (Layer 0 — zero internal deps)."""

from __future__ import annotations

import re
import sys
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


def normalize_course_code(code: str) -> str:
    """Canonical uppercase stripped HCMUT course code."""
    return (code or "").strip().upper()


def canonical_term(value: str) -> str:
    """Normalize common MyBK labels without inventing an offering term."""
    if not isinstance(value, str):
        raise TypeError("term must be a string")
    compact = re.sub(r"[\s_-]+", "", value.strip().upper())
    if re.fullmatch(r"\d{3}", compact):
        return f"HK{compact}"
    if re.fullmatch(r"HK\d{3}", compact):
        return compact
    if not compact:
        raise ValueError("term must not be empty")
    return value.strip()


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


def facade_override[T](module_name: str, attr: str, default: T) -> T:
    """Return a runtime monkeypatched attribute from a legacy facade module when present.

    Keeps internal subpackages strictly acyclic while preserving full compatibility with
    ``monkeypatch.setattr(legacy_module, attr, fake)`` tests.
    """
    mod = sys.modules.get(module_name)
    if mod is not None and hasattr(mod, attr):
        val = getattr(mod, attr)
        if val is not default:
            return val
    return default

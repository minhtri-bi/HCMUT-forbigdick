"""Canonical HCMUT grade classification semantics (Layer 0 — zero upward imports).

Single Source of Truth shared across GPA, TCTD, academic progress, and planner eligibility:
- Passed: ``A+``, ``A``, ``B+``, ``B``, ``C+``, ``C``, ``D+``, ``D``, ``MT``, ``DT``, ``Đ`` (or 4.0..10.0)
- Failed (needs retake, counts as attempted for HT & 5% rule): ``F``, ``CT``, ``VT``, ``V``, ``KD``, ``KĐ`` (or 0.0..<4.0)
- Withdrawn (NOT failed, NOT passed, NOT attempted for HT/TQ/TCTL): ``RT``, ``W`` (or MyBK code 17.0)
- Ungraded / pending: ``CH``, ``I``, ``BL`` (or MyBK codes 13.0, 15.0)
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from typing import Any

from .schedule import canonicalize_mybk_grade_letter, normalize_mybk_grade

PASS_GRADE_LETTERS: frozenset[str] = frozenset({"A+", "A", "B+", "B", "C+", "C", "D+", "D"})
EXEMPT_PASS_LETTERS: frozenset[str] = frozenset({"MT", "DT"})
FAIL_GRADE_LETTERS: frozenset[str] = frozenset({"F", "KD", "KĐ", "CT", "VT", "V"})
WITHDRAWN_GRADE_LETTERS: frozenset[str] = frozenset({"RT", "W"})
UNGRADED_GRADE_LETTERS: frozenset[str] = frozenset({"CH", "I", "BL", "--", "-", "N/A"})

LETTER_TO_GPA4: dict[str, float] = {
    "A+": 4.0,
    "A": 4.0,
    "B+": 3.5,
    "B": 3.0,
    "C+": 2.5,
    "C": 2.0,
    "D+": 1.5,
    "D": 1.0,
    "F": 0.0,
}


def extract_grade_letter_and_score(grade_obj: Any) -> tuple[str | None, float | None, float | None]:
    """Extract ``(canonical_letter, normalized_score_10, raw_numeric_score)`` from a Grade or dict."""
    if grade_obj is None:
        return None, None, None
    if isinstance(grade_obj, Mapping):
        raw_letter = grade_obj.get("letter")
        raw_score = grade_obj.get("score")
    else:
        raw_letter = getattr(grade_obj, "letter", None)
        raw_score = getattr(grade_obj, "score", None)

    raw_num: float | None = None
    if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
        raw_num = float(raw_score)
    elif isinstance(raw_score, str):
        cleaned = raw_score.strip().replace(",", ".")
        try:
            raw_num = float(cleaned)
        except ValueError:
            raw_num = None

    letter_str = str(raw_letter) if raw_letter is not None else None
    try:
        norm_letter, norm_score = normalize_mybk_grade(letter_str, raw_score)
    except ValueError:
        norm_letter = canonicalize_mybk_grade_letter(letter_str)
        norm_score = raw_num if (raw_num is not None and 0.0 <= raw_num <= 10.0) else None
    if norm_letter is not None:
        norm_letter = unicodedata.normalize("NFC", norm_letter).strip().upper()
    return norm_letter, norm_score, raw_num


def is_grade_withdrawn(grade_obj: Any) -> bool:
    """Return True iff the grade represents an official course withdrawal (``RT``/``W``/MyBK 17)."""
    letter, _score, raw_num = extract_grade_letter_and_score(grade_obj)
    if letter in WITHDRAWN_GRADE_LETTERS:
        return True
    return letter is None and raw_num == 17.0


def is_grade_passed(grade_obj: Any) -> bool:
    """Return True iff the grade counts as passed under HCMUT regulations."""
    letter, score, _raw_num = extract_grade_letter_and_score(grade_obj)
    if letter in PASS_GRADE_LETTERS or letter in EXEMPT_PASS_LETTERS:
        return True
    if (
        letter in FAIL_GRADE_LETTERS
        or letter in WITHDRAWN_GRADE_LETTERS
        or letter in UNGRADED_GRADE_LETTERS
    ):
        return False
    return score is not None and 4.0 <= score <= 10.0


def is_grade_failed(grade_obj: Any) -> bool:
    """Return True iff the grade represents a failed attempt (``F``/``CT``/``VT``/``KD``/<4.0)."""
    letter, score, _raw_num = extract_grade_letter_and_score(grade_obj)
    if letter in FAIL_GRADE_LETTERS:
        return True
    if (
        letter in PASS_GRADE_LETTERS
        or letter in EXEMPT_PASS_LETTERS
        or letter in WITHDRAWN_GRADE_LETTERS
        or letter in UNGRADED_GRADE_LETTERS
    ):
        return False
    return score is not None and 0.0 <= score < 4.0


def is_grade_attempted(grade_obj: Any) -> bool:
    """Return True iff the student completed an attempt (passed or failed; NEVER ``RT``/``CH``)."""
    return is_grade_passed(grade_obj) or is_grade_failed(grade_obj)

"""Compatibility facade re-exporting TCTD free-elective rules from ``hcmut_planner.rules``."""

from .rules.config import load_tctd_curated
from .rules.tctd import (
    TCTD_B23_STRICT_DISALLOWED_CODES,
    TCTD_DISALLOWED_CODE_PREFIXES,
    TCTD_DISALLOWED_LEVEL1_PREFIXES,
    TCTD_EXACT_CODE_RE,
    TCTD_FACULTY_LABELS,
    TCTD_GRAD_NAME_KEYWORDS,
    TCTD_INTRO_ORIENTATION_PHRASES,
    TctdStudentContext,
    TctdVerdict,
    audit_tctd_progress,
    evaluate_tctd_eligibility,
    evaluate_tctd_solver_recommendation,
    get_tctd_conflict_pairs,
    infer_faculty_id,
    is_qlcn_program,
    recommend_tctd_courses,
    select_auto_scan_tctd_codes,
)

__all__ = [
    "TCTD_B23_STRICT_DISALLOWED_CODES",
    "TCTD_DISALLOWED_CODE_PREFIXES",
    "TCTD_DISALLOWED_LEVEL1_PREFIXES",
    "TCTD_EXACT_CODE_RE",
    "TCTD_FACULTY_LABELS",
    "TCTD_GRAD_NAME_KEYWORDS",
    "TCTD_INTRO_ORIENTATION_PHRASES",
    "TctdStudentContext",
    "TctdVerdict",
    "audit_tctd_progress",
    "evaluate_tctd_eligibility",
    "evaluate_tctd_solver_recommendation",
    "get_tctd_conflict_pairs",
    "infer_faculty_id",
    "is_qlcn_program",
    "load_tctd_curated",
    "recommend_tctd_courses",
    "select_auto_scan_tctd_codes",
]

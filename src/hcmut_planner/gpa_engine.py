"""Compatibility facade re-exporting HCMUT GPA engine from ``hcmut_planner.rules.gpa``."""

from .rules.gpa import (
    HCMUT_GRADE_SCALE,
    REPRESENTATIVE_SCORES,
    _solve_required_term_avg_gpa4,
    build_gpa_workspace_summary,
    calculate_course_target,
    classify_gpa4,
    next_gpa_tier,
    round_score_1,
    score_to_grade,
    simulate_gpa_projection,
)

__all__ = [
    "HCMUT_GRADE_SCALE",
    "REPRESENTATIVE_SCORES",
    "_solve_required_term_avg_gpa4",
    "build_gpa_workspace_summary",
    "calculate_course_target",
    "classify_gpa4",
    "next_gpa_tier",
    "round_score_1",
    "score_to_grade",
    "simulate_gpa_projection",
]

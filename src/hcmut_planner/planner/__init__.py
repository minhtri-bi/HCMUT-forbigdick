"""Layer 3 Planner package: eligibility, CP-SAT solver, rubric scoring, variants, and CSV export."""

from .eligibility import (
    _prepare_solve_context,
    build_workspace_from_d2_capture,
    workspace_from_snapshot,
)
from .export import (
    export_clusters_csv,
    export_plan_detail_csv,
)
from .scoring import (
    _compute_anchor_diff,
    _compute_friend_match_stats,
    _compute_safe_steps,
    _dedup_identical_sections,
    _grade_kind,
    _lunch_break_check,
    _section_matches_friend_group,
    score_plan_rubric,
)
from .solver import solve_interactive
from .upgrade_radar import discover_rubric_upgrade_targets, evaluate_seat_event_for_session
from .variants import enumerate_cluster_variants

__all__ = [
    "_compute_anchor_diff",
    "_compute_friend_match_stats",
    "_compute_safe_steps",
    "_dedup_identical_sections",
    "_grade_kind",
    "_lunch_break_check",
    "_prepare_solve_context",
    "_section_matches_friend_group",
    "build_workspace_from_d2_capture",
    "discover_rubric_upgrade_targets",
    "enumerate_cluster_variants",
    "evaluate_seat_event_for_session",
    "export_clusters_csv",
    "export_plan_detail_csv",
    "score_plan_rubric",
    "solve_interactive",
    "workspace_from_snapshot",
]

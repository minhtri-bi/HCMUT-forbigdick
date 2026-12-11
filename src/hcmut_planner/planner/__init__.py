"""Layer 3 Planner package: context, constraints, eligibility, rubric/steps/cluster, CP-SAT solver, variants, and CSV export."""

from .cluster import (
    _build_cluster_from_assignment,
    _dedup_identical_sections,
    _lunch_break_check,
    build_cluster_from_context,
)
from .constraints import (
    CourseConstraintSpec,
    ElectiveCreditCap,
    ZeroCreditGroupCap,
)
from .context import ScoringCounts, SolveContext
from .eligibility import (
    _prepare_solve_context,
    build_workspace_from_d2_capture,
    workspace_from_snapshot,
)
from .export import (
    export_clusters_csv,
    export_plan_detail_csv,
)
from .rubric import (
    _compute_anchor_diff,
    _compute_friend_match_stats,
    _grade_kind,
    _section_matches_friend_group,
    score_plan_rubric,
)
from .solver import (
    BuiltCpModel,
    ClusterSearchRunner,
    CpSatModelBuilder,
    SolveResponseAssembler,
    solve_interactive,
)
from .steps import _compute_safe_steps
from .upgrade_radar import discover_rubric_upgrade_targets, evaluate_seat_event_for_session
from .variants import enumerate_cluster_variants

__all__ = [
    "BuiltCpModel",
    "ClusterSearchRunner",
    "CourseConstraintSpec",
    "CpSatModelBuilder",
    "ElectiveCreditCap",
    "ScoringCounts",
    "SolveContext",
    "SolveResponseAssembler",
    "ZeroCreditGroupCap",
    "_build_cluster_from_assignment",
    "_compute_anchor_diff",
    "_compute_friend_match_stats",
    "_compute_safe_steps",
    "_dedup_identical_sections",
    "_grade_kind",
    "_lunch_break_check",
    "_prepare_solve_context",
    "_section_matches_friend_group",
    "build_cluster_from_context",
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

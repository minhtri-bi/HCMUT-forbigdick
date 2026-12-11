"""Layer 3 Planner package: context, constraints, eligibility, rubric/steps/cluster, CP-SAT solver, variants, ICS/GCal, and CSV export."""

from .calendar_ics import (
    BKALENDAR_COLOR_IDS,
    URL_DKMH_FORM,
    build_calendar_export_bundle,
    build_dkmh_window_event,
    build_google_calendar_template_url,
    format_ical_calendar,
    rows_from_selected_plan,
    safe_ics_filename,
)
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
    "BKALENDAR_COLOR_IDS",
    "URL_DKMH_FORM",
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
    "build_calendar_export_bundle",
    "build_cluster_from_context",
    "build_dkmh_window_event",
    "build_google_calendar_template_url",
    "build_workspace_from_d2_capture",
    "discover_rubric_upgrade_targets",
    "enumerate_cluster_variants",
    "evaluate_seat_event_for_session",
    "export_clusters_csv",
    "export_plan_detail_csv",
    "format_ical_calendar",
    "rows_from_selected_plan",
    "safe_ics_filename",
    "score_plan_rubric",
    "solve_interactive",
]

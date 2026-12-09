"""Compatibility facade re-exporting Layer 3 planner & Layer 0 workspace models."""

from .domain.models import (
    AnchorMode,
    BlockedSection,
    CustomBusySlot,
    EffectiveAnchorMode,
    FriendMatchMode,
    FriendTargetCourse,
    InteractiveFilter,
    ScanAudit,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from .domain.schedule import PERIOD_TIMES
from .domain.text import norm_group_key as _norm_group_key
from .planner.eligibility import (
    _prepare_solve_context,
    build_workspace_from_d2_capture,
    workspace_from_snapshot,
)
from .planner.export import (
    export_clusters_csv,
    export_plan_detail_csv,
)
from .planner.scoring import (
    _compute_anchor_diff,
    _compute_friend_match_stats,
    _compute_safe_steps,
    _dedup_identical_sections,
    _grade_kind,
    _lunch_break_check,
    _section_matches_friend_group,
    score_plan_rubric,
)
from .planner.solver import solve_interactive
from .planner.variants import enumerate_cluster_variants

__all__ = [
    "PERIOD_TIMES",
    "AnchorMode",
    "BlockedSection",
    "CustomBusySlot",
    "EffectiveAnchorMode",
    "FriendMatchMode",
    "FriendTargetCourse",
    "InteractiveFilter",
    "ScanAudit",
    "WorkspaceCourse",
    "WorkspaceData",
    "WorkspaceSection",
    "WorkspaceSlot",
    "_compute_anchor_diff",
    "_compute_friend_match_stats",
    "_compute_safe_steps",
    "_dedup_identical_sections",
    "_grade_kind",
    "_lunch_break_check",
    "_norm_group_key",
    "_prepare_solve_context",
    "_section_matches_friend_group",
    "build_workspace_from_d2_capture",
    "enumerate_cluster_variants",
    "export_clusters_csv",
    "export_plan_detail_csv",
    "score_plan_rubric",
    "solve_interactive",
    "workspace_from_snapshot",
]

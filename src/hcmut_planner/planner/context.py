"""Typed immutable solve context for Layer 3 planner pipelines."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, fields
from typing import Any, ClassVar

from ..domain.models import (
    EffectiveAnchorMode,
    Grade,
    Tier2Mode,
    WorkspaceCourse,
    WorkspaceSection,
)
from ..rules.academic import AcademicStanding, CourseAssessment
from ..rules.term_policy import TermPolicy
from ..rules.tracks import StudentTrackProfile
from ..rules.tuition import FeeItem
from ..rules.zero_credit import ZeroCreditClassification, ZeroCreditSolverPolicy


@dataclass(frozen=True, slots=True)
class ScoringCounts:
    """Shared eligible-course counts consumed by 4-pillar Rubric v2 scoring."""

    eligible_tier1_count: int
    eligible_credit_t1_count: int
    eligible_unlock_count: int
    eligible_overdue_count: int
    eligible_on_term_count: int


@dataclass(frozen=True)
class SolveContext(Mapping[str, Any]):
    """Typed, immutable output of ``_prepare_solve_context`` with read-only Mapping compatibility.

    All Layer 3 modules (``solver``, ``variants``, ``upgrade_radar``, ``constraints``, ``cluster``)
    access fields via strongly typed attributes (e.g. ``ctx.courses_by_code``). The read-only
    ``Mapping[str, Any]`` adapter preserves backwards compatibility for any legacy caller or test
    that reads ``ctx["courses_by_code"]`` or ``ctx.get("rubric_context")``.
    """

    courses_by_code: dict[str, WorkspaceCourse]
    program_enrichment: dict[str, Any] | None
    matched_applicable_label: str
    primary_prefixes: tuple[str, ...]
    track_labels: dict[str, str]
    has_tracks: bool
    grades_by_code: dict[str, Grade]
    active_set: set[str]
    d1_map: dict[str, str]
    locked_map: dict[str, str]
    pinned_set: set[str]
    force_include_set: set[str]
    eff_tier2_mode: Tier2Mode
    earned_codes: set[str]
    improvable: dict[str, tuple[Grade, int]]
    failed_codes: set[str]
    standing: AcademicStanding
    b23_done: bool
    block_quotas: dict[str, int]
    block_done_credits: dict[str, int]
    elective_block_cats: set[str]
    satisfied_elective_blocks: set[str]
    tctd_audit_early: dict[str, Any]
    tctd_satisfied_early: bool
    exempt_outside_tctd_codes: set[str]
    dhnb_jp_rule: dict[str, Any] | None
    excluded_reasons: dict[str, str]
    excluded_tags: dict[str, str]
    excluded_categories: dict[str, str]
    assessments: dict[str, CourseAssessment]
    sections_by_code: dict[str, list[WorkspaceSection]]
    usable_sections: dict[str, list[WorkspaceSection]]
    course_sections: dict[str, list[dict[str, Any]]]
    eligible_new_codes: list[str]
    corequisite_pairs: dict[str, tuple[str, ...]]
    d1_original_sec: dict[str, WorkspaceSection | None]
    d1_dropped_map: dict[str, str]
    d1_dropped_original_sec: dict[str, WorkspaceSection | None]
    friend_map: dict[str, str]
    anchor_map: dict[str, str]
    anchor_display_groups: dict[str, str]
    effective_anchor_mode: EffectiveAnchorMode
    blocked_keys: set[tuple[str, str]]
    uncounted_d1_codes: set[str]
    unlocks_by_code: dict[str, tuple[str, ...]]
    unlocks_tq_by_code: dict[str, tuple[str, ...]]
    transitive_unlocks: dict[str, tuple[tuple[str, ...], int]]
    d1_credits: int
    pin_errors: list[str]
    busy_lock_warnings: list[dict[str, str]]
    track_profile: StudentTrackProfile
    requirements_audit_early: dict[str, Any]
    zero_credit_classes: dict[str, ZeroCreditClassification]
    zero_credit_policies: dict[str, ZeroCreditSolverPolicy]
    rubric_context: dict[str, Any]
    policy: TermPolicy
    planning_state: str
    section_fees: dict[WorkspaceSection, FeeItem]
    # Remaining TQ/HT set and the additional TCTL needed to cross the academic gate.
    unlock_requirements: dict[str, tuple[frozenset[str], int]]

    def new_unlocks(self, selected: set[str], new_credits: int) -> list[str]:
        """Count completed prerequisite sets, not edges or advisory recommendations."""
        return sorted(
            target
            for target, (missing, required) in self.unlock_requirements.items()
            if target not in selected and required <= new_credits and missing.issubset(selected)
        )

    _FIELD_NAMES: ClassVar[tuple[str, ...]] = ()
    _FIELD_NAME_SET: ClassVar[frozenset[str]] = frozenset()

    # ---- Read-only Mapping compatibility adapter ----

    def __getitem__(self, key: str) -> Any:
        if key in self._FIELD_NAME_SET:
            return getattr(self, key)
        raise KeyError(key)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self._FIELD_NAME_SET

    def __iter__(self) -> Iterator[str]:
        return iter(self._FIELD_NAMES)

    def __len__(self) -> int:
        return len(self._FIELD_NAMES)

    def as_dict(self) -> dict[str, Any]:
        """Return a shallow dict copy of all context fields."""
        return {name: getattr(self, name) for name in self._FIELD_NAMES}

    # ---- Typed domain helpers shared across solver, variants, and upgrade_radar ----

    @property
    def has_d1(self) -> bool:
        return bool(self.d1_map)

    @property
    def solvable_codes(self) -> set[str]:
        return set(self.eligible_new_codes) | set(self.d1_map)

    @property
    def requested_new_codes(self) -> set[str]:
        return (self.pinned_set | self.force_include_set | set(self.d1_map)) - set(self.anchor_map)

    @property
    def has_zero_credit_pending(self) -> bool:
        return bool(self.rubric_context.get("has_zero_credit_pending", False))

    @property
    def graduation_path_codes(self) -> frozenset[str]:
        return frozenset(self.rubric_context.get("graduation_path_codes", ()))

    @property
    def pending_zero_credit_buckets(self) -> frozenset[str]:
        return frozenset(self.rubric_context.get("pending_zero_credit_buckets", ()))

    @property
    def total_terms_horizon(self) -> int:
        return max(8, int(self.rubric_context.get("total_terms", 8) or 8))

    def effective_passed(self, assume_current_term_passed: bool) -> set[str]:
        return (
            self.earned_codes | self.active_set
            if assume_current_term_passed
            else set(self.earned_codes)
        )

    def is_overdue_mandatory(self, code: str, target_semester: int) -> bool:
        c_obj = self.courses_by_code[code]
        a = self.assessments[code]
        return (
            not a.is_retake
            and a.tier == 1
            and c_obj.credits > 0
            and c_obj.mandatory_term is not None
            and c_obj.mandatory_term < target_semester
        )

    def is_on_term_mandatory(self, code: str, target_semester: int) -> bool:
        c_obj = self.courses_by_code[code]
        a = self.assessments[code]
        return (
            not a.is_retake
            and a.tier == 1
            and c_obj.credits > 0
            and c_obj.mandatory_term is not None
            and c_obj.mandatory_term == target_semester
        )

    def is_far_future(self, code: str, target_semester: int) -> bool:
        c_obj = self.courses_by_code[code]
        a = self.assessments[code]
        return (
            not a.is_retake
            and c_obj.credits > 0
            and c_obj.mandatory_term is not None
            and c_obj.mandatory_term >= target_semester + 2
        )

    def scoring_counts(self, target_semester: int) -> ScoringCounts:
        """Compute eligible-course rubric denominators consistently across all Layer 3 consumers."""
        eligible = self.eligible_new_codes
        assessments = self.assessments
        courses = self.courses_by_code
        return ScoringCounts(
            eligible_tier1_count=sum(
                1 for c in eligible if assessments[c].tier == 1 or assessments[c].is_failed_retake
            ),
            eligible_credit_t1_count=sum(
                1 for c in eligible if assessments[c].tier == 1 and courses[c].credits > 0
            ),
            eligible_unlock_count=sum(
                1 for c in eligible if not assessments[c].is_retake and assessments[c].unlocks_codes
            ),
            eligible_overdue_count=sum(
                1 for c in eligible if self.is_overdue_mandatory(c, target_semester)
            ),
            eligible_on_term_count=sum(
                1 for c in eligible if self.is_on_term_mandatory(c, target_semester)
            ),
        )


SolveContext._FIELD_NAMES = tuple(f.name for f in fields(SolveContext))
SolveContext._FIELD_NAME_SET = frozenset(SolveContext._FIELD_NAMES)

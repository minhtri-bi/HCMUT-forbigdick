"""Interactive multi-cluster CP-SAT solver, conflict analyzer, and Excel CSV exporters."""

from __future__ import annotations

import csv
import heapq
import io
import re
from collections import defaultdict
from collections.abc import Sequence
from itertools import combinations
from time import monotonic
from typing import Any, Literal, Self
from unicodedata import normalize

from ortools.sat.python import cp_model
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .calendar_export import TkbCalendarRow
from .curriculum_catalog import (
    build_program_enrichment,
    get_program_by_id,
    load_catalog_index,
    load_shared_courses,
    match_program_for_workspace,
)
from .gpa_engine import build_gpa_workspace_summary
from .hcmut_rules import (
    CANONICAL_CATEGORY_LABELS,
    HCMUT_CLASS_PREFIXES,
    PLAN_RANKING_LABELS,
    POLITICAL_CHAIN,
    WORKLOAD_RUBRIC,
    WORKLOAD_SCALE,
    AcademicStanding,
    CourseAssessment,
    FocusTrack,
    RankMode,
    RetakeThreshold,
    Tier2Mode,
    assess_course,
    assess_tctd_warning,
    build_plan_ranking_rubric,
    build_program_focus_tracks,
    check_tctl_gate_with_tag,
    compute_canonical_block_quotas,
    compute_transitive_unlocks,
    course_catalog_label,
    effective_plan_ranking_weights,
    evaluate_curriculum_health,
    evaluate_standing,
    focus_relevance,
    infer_student_registration_profile,
    is_japanese_language_course,
    is_management_b23,
    is_non_gpa_course,
    is_retake_eligible_course,
    pe_part,
    reconcile_earned_credits,
    resolve_dhnb_japanese_groups,
    section_matches_dhnb_japanese_rule,
    validate_focus_track,
)
from .models import Campus, Grade, Rule, Snapshot
from .requirements_engine import (
    ZERO_CREDIT_BUCKET_IDS,
    StudentTrackProfile,
    ZeroCreditBucket,
    ZeroCreditClassification,
    ZeroCreditMode,
    ZeroCreditSolverPolicy,
    audit_student_requirements,
    classify_zero_credit_course,
    evaluate_credit_floor_warning,
    resolve_student_track_profile,
    solver_policy_for_course,
)
from .tables import campus as detect_campus
from .tables import parse_week_mask
from .tctd_engine import (
    TctdStudentContext,
    audit_tctd_progress,
    evaluate_tctd_eligibility,
    evaluate_tctd_solver_recommendation,
    get_tctd_conflict_pairs,
    load_tctd_curated,
)

PERIOD_TIMES: dict[int, str] = {
    1: "06:00 - 06:50",
    2: "07:00 - 07:50",
    3: "08:00 - 08:50",
    4: "09:00 - 09:50",
    5: "10:00 - 10:50",
    6: "11:00 - 11:50",
    7: "12:00 - 12:50",
    8: "13:00 - 13:50",
    9: "14:00 - 14:50",
    10: "15:00 - 15:50",
    11: "16:00 - 16:50",
    12: "17:00 - 17:50",
    13: "18:00 - 18:50",
    14: "19:00 - 19:50",
    15: "20:00 - 20:50",
    16: "21:00 - 21:50",
}

_PHYSICAL_CAMPUSES = {"CS1", "CS2"}
_PASS_LETTERS = {"A+", "A"}
_EXEMPT_LETTERS = {"MT", "DT", "M", "MIỄN", "MIEN", "Đ", "ĐẠT", "DAT"}
_IMPROVABLE_LETTERS = {"B+", "B", "C+", "C", "D+", "D"}
_FAIL_LETTERS = {"F", "KD", "KĐ", "RT", "CT", "V", "VT"}
_IMPROVE_WEIGHT = {"D": 40, "D+": 32, "C": 24, "C+": 14, "B": 8, "B+": 4}
_RETAKE_THRESHOLDS: dict[str, set[str]] = {
    "B+": {"B+", "B", "C+", "C", "D+", "D"},
    "B": {"B", "C+", "C", "D+", "D"},
    "C+": {"C+", "C", "D+", "D"},
    "C": {"C", "D+", "D"},
    "D+": {"D+", "D"},
    "D": {"D"},
}
_RETAKE_SCORE_CEILING: dict[str, float] = {
    "B+": 8.5,
    "B": 8.0,
    "C+": 7.0,
    "C": 6.5,
    "D+": 5.5,
    "D": 5.0,
}
_LETTER_GPA4: dict[str, float] = {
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


def _grade_to_gpa4(grade: Grade | None) -> float:
    """Convert an HCMUT Grade (letter or 10-point score) into 4.0-scale GPA."""
    if grade is None:
        return 0.0
    if grade.letter:
        lt = grade.letter.strip().upper()
        if lt in _LETTER_GPA4:
            return _LETTER_GPA4[lt]
    if grade.score is not None:
        return max(0.0, min(4.0, round(grade.score / 10.0 * 4.0, 2)))
    return 0.0


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class WorkspaceSlot(_Base):
    day: int = Field(ge=2, le=8)
    start: int = Field(ge=1, le=16)
    end: int = Field(ge=1, le=16)
    room: str = ""
    campus: Campus = "UNKNOWN"
    weeks: tuple[int, ...] = ()
    weeks_raw: str = ""

    @model_validator(mode="after")
    def _validate_period_order(self) -> Self:
        if self.start > self.end:
            raise ValueError("start period exceeds end period")
        return self


def _safe_parse_week_mask(raw: str) -> tuple[int, ...]:
    """Parse a week mask/range safely, returning () on unrecognized free-text."""
    if not raw:
        return ()
    try:
        return parse_week_mask(raw)
    except ValueError:
        return ()


class WorkspaceSection(_Base):
    code: str
    group: str
    subgroup: str = ""
    registered: int | None = None
    capacity: int | None = None
    action: str = ""
    slots: tuple[WorkspaceSlot, ...] = ()

    @property
    def label(self) -> str:
        return f"{self.group}/{self.subgroup}" if self.subgroup else self.group

    @property
    def is_full(self) -> bool:
        if self.capacity == 0:
            return True
        if self.capacity is not None and self.registered is not None:
            return self.registered >= self.capacity
        return False

    @property
    def is_tight(self) -> bool:
        if self.capacity is None or self.registered is None or self.is_full:
            return False
        return (self.capacity - self.registered) <= 10


class WorkspaceCourse(_Base):
    code: str
    name: str
    credits: int = Field(ge=0, le=30)
    mandatory_term: int | None = None
    groups: tuple[str, ...] = ()
    rules: tuple[Rule, ...] = ()
    catalog: str = ""
    canonical_category: str = ""
    is_mandatory: bool | None = None
    outside_ctdt: bool = False


class ScanAudit(_Base):
    source_mode: str = "offline"
    read_only_verified: bool = True
    allowed_requests: int = 0
    blocked_requests: int = 0
    scanned_at: str = ""
    notes: tuple[str, ...] = ()


class WorkspaceData(_Base):
    term: str = "HK262"
    dot_dk_name: str = ""
    available_dots: tuple[str, ...] = ()
    dot_start: str = ""
    dot_end: str = ""
    dot_is_open: bool | None = None
    dot_status_note: str = ""
    active_term: str = ""
    program_name: str = ""
    program_id: str = ""
    program_code: str = ""
    faculty_name: str = ""
    cohort_year: int | None = None
    total_credits_required: int = Field(default=0, ge=0, le=300)
    manual_program_override: bool = False
    student_class: str = ""
    detected_prefix: str = "A"
    target_semester: int = 4
    earned_credits: int | None = None
    gpa_4: float | None = None
    gpa_10: float | None = None
    courses: tuple[WorkspaceCourse, ...] = ()
    grades: tuple[Grade, ...] = ()
    active: tuple[str, ...] = ()
    registered_d1: dict[str, str] = Field(default_factory=dict)
    sections: tuple[WorkspaceSection, ...] = ()
    current_tkb_rows: tuple[TkbCalendarRow, ...] = ()
    scan_audit: ScanAudit = Field(default_factory=ScanAudit)


FriendMatchMode = Literal["off", "important_first", "balanced", "max_match"]
AnchorMode = Literal["auto", "none", "edit", "backup"]
EffectiveAnchorMode = Literal["none", "edit", "backup"]

_FRIEND_MATCH_WEIGHTS: dict[str, tuple[int, int]] = {
    "important_first": (60, 140),
    "balanced": (240, 280),
    "max_match": (750, 650),
}

# Soft CP-SAT stability weights for minimum-diff preservation.
# Sized to strictly dominate normal schedule tie-breakers (~1,700 max swing) and single-course
# base scores (~2,300 max) while staying well inside crisp 64-bit CP-SAT objective scaling.
# Edit hierarchy: minimize dropped anchored courses -> minimize unrequested extra courses
# -> minimize section swaps on kept anchored courses -> normal rubric/schedule score.
_ANCHOR_EDIT_KEEP_COURSE_BONUS = 250_000
_ANCHOR_EDIT_EXTRA_COURSE_PENALTY = -80_000
_ANCHOR_EDIT_KEEP_SECTION_BONUS = 10_000

# Backup hierarchy (Seat-Loss Backup): preserve anchored courses over drop/substitute,
# preserve exact anchored sections over swapping, avoid gratuitous extra courses.
_ANCHOR_BACKUP_KEEP_COURSE_BONUS = 12_000
_ANCHOR_BACKUP_EXTRA_COURSE_PENALTY = -12_000
_ANCHOR_BACKUP_KEEP_SECTION_BONUS = 10_000

# Objective preference for user force-included courses (e.g. already-passed/exempt English
# explicitly brought into candidate/solution generation without hard-pinning every cluster).
_FORCE_INCLUDE_BONUS = 650


def _norm_group_key(group: str) -> str:
    """Normalize group/subgroup tokens so A01_A01, A01-A01, A01/A01 match cleanly."""
    cleaned = re.sub(r"[\s/_-]+", "_", str(group or "").strip().upper())
    return cleaned.strip("_")


class FriendTargetCourse(_Base):
    code: str = Field(..., min_length=2, max_length=24)
    group: str = Field(default="", max_length=32)

    @field_validator("code", "group", mode="after")
    @classmethod
    def _upper_clean(cls, value: str) -> str:
        return value.strip().upper()


class BlockedSection(_Base):
    code: str = Field(..., min_length=2, max_length=24)
    group: str = Field(..., min_length=1, max_length=32)

    @field_validator("code", "group", mode="after")
    @classmethod
    def _upper_clean(cls, value: str) -> str:
        return value.strip().upper()


class CustomBusySlot(_Base):
    day: int = Field(ge=2, le=8)
    start_period: int = Field(ge=1, le=16)
    end_period: int = Field(ge=1, le=16)

    @model_validator(mode="after")
    def _validate_period_order(self) -> Self:
        if self.end_period < self.start_period:
            raise ValueError("Tiết kết thúc phải lớn hơn hoặc bằng tiết bắt đầu.")
        return self


class InteractiveFilter(_Base):
    min_credits: int = Field(default=14, ge=0, le=30)
    max_credits: int = Field(default=18, ge=1, le=30)
    allowed_prefixes: tuple[str, ...] = ("A",)
    allow_d1_edits: bool = True
    max_d1_edits: int = Field(default=2, ge=0, le=10)
    assume_current_term_passed: bool = True
    enforce_tctl_gate: bool = True
    exclude_projects: bool = True
    exclude_full: bool = True
    tier2_mode: Tier2Mode = "prefer_new"
    retake_min_grade: RetakeThreshold = "C+"
    max_retakes: int | None = Field(default=None, ge=0, le=6)
    allow_retake: bool = True
    prefer_retake_over_hard_specialty: bool = False
    exclude_unmet_kn_specialty: bool = True
    exclude_political_skip: bool = True
    enforce_dhnb_japanese_groups: bool = True
    zero_credit_mode: ZeroCreditMode = "auto"
    zero_credit_buckets: tuple[ZeroCreditBucket, ...] = ()
    focus_track: FocusTrack = "all"
    max_workload: int = Field(default=5, ge=1, le=5)
    min_gap_periods: int = Field(default=2, ge=0, le=12)
    forbid_same_day_switch: bool = False
    pinned_codes: tuple[str, ...] = ()
    excluded_codes: tuple[str, ...] = ()
    force_include_codes: tuple[str, ...] = ()
    locked_groups: dict[str, str] = Field(default_factory=dict)
    custom_busy_slots: tuple[CustomBusySlot, ...] = Field(default=(), max_length=60)
    friend_targets: tuple[FriendTargetCourse, ...] = Field(default=(), max_length=25)
    friend_match_mode: FriendMatchMode = "off"
    blocked_sections: tuple[BlockedSection, ...] = Field(default=(), max_length=60)
    anchor_plan_courses: tuple[FriendTargetCourse, ...] = Field(default=(), max_length=25)
    anchor_mode: AnchorMode = "auto"
    rank_mode: RankMode = "balanced"
    max_clusters: int = Field(default=80, ge=5, le=200)
    time_limit_seconds: float = Field(default=8.0, gt=0.5, le=60.0)

    @field_validator("force_include_codes", mode="after")
    @classmethod
    def _validate_force_include_codes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        for raw in value:
            code = str(raw).strip().upper()
            if code and code not in cleaned:
                cleaned.append(code)
        return tuple(cleaned)

    @field_validator("locked_groups", mode="after")
    @classmethod
    def _validate_locked_groups(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for raw_code, raw_grp in value.items():
            code = str(raw_code).strip().upper()
            grp = str(raw_grp).strip().upper()
            if not code or not grp:
                continue
            cleaned[code] = grp
            if len(cleaned) >= 30:
                break
        return cleaned

    @field_validator("focus_track", mode="after")
    @classmethod
    def _validate_focus_track(cls, value: str) -> str:
        return validate_focus_track(value)

    @field_validator("zero_credit_buckets", mode="before")
    @classmethod
    def _validate_zero_credit_buckets(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        if isinstance(value, str):
            raw_items: list[Any] = [value]
        elif isinstance(value, (list, tuple, set)):
            raw_items = list(value)
        else:
            raise TypeError("Danh sách nhóm môn 0 TC không hợp lệ.")
        valid_set = set(ZERO_CREDIT_BUCKET_IDS)
        cleaned: list[str] = []
        for raw in raw_items:
            if not isinstance(raw, str):
                raise TypeError("Mã nhóm môn 0 TC phải là chuỗi ký tự.")
            token = raw.strip().lower()
            if not token:
                continue
            if token not in valid_set:
                valid_str = ", ".join(ZERO_CREDIT_BUCKET_IDS)
                raise ValueError(f"Nhóm môn 0 TC '{token}' không hợp lệ (chỉ nhận: {valid_str}).")
            if token not in cleaned:
                cleaned.append(token)
        return tuple(cleaned)

    @field_validator("allowed_prefixes", mode="after")
    @classmethod
    def _validate_hcmut_prefixes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned: list[str] = []
        for raw in value:
            code = raw.strip().upper()
            if not code:
                continue
            if code not in HCMUT_CLASS_PREFIXES:
                valid = ", ".join(HCMUT_CLASS_PREFIXES)
                raise ValueError(
                    f"Mã nhóm lớp '{code}' không thuộc hệ thống HCMUT (chỉ nhận: {valid})."
                )
            if code not in cleaned:
                cleaned.append(code)
        return tuple(cleaned)

    @model_validator(mode="after")
    def _validate_credit_bounds(self) -> Self:
        if self.min_credits > self.max_credits:
            raise ValueError("Số tín chỉ tối thiểu không được lớn hơn tối đa.")
        return self


def workspace_from_snapshot(snapshot: Snapshot, label: str = "demo") -> WorkspaceData:
    """Adapt an existing Snapshot (like demo.json) into WorkspaceData seamlessly."""
    courses = tuple(
        WorkspaceCourse(
            code=c.code,
            name=c.name,
            credits=c.credits,
            mandatory_term=c.mandatory_term,
            groups=(c.block,) if c.block else (),
            rules=c.rules,
        )
        for c in snapshot.courses
    )
    sections = tuple(
        WorkspaceSection(
            code=s.code,
            group=s.group,
            subgroup=s.subgroup,
            registered=s.registered,
            capacity=s.capacity,
            slots=tuple(
                WorkspaceSlot(
                    day=sl.day,
                    start=sl.start,
                    end=sl.end,
                    room=sl.room,
                    campus=sl.campus,
                    weeks=sl.weeks,
                )
                for sl in s.slots
            ),
        )
        for s in snapshot.sections
    )
    prefixes = [
        m.group(0).upper() for s in sections if (m := re.match(r"^[A-Za-z]+", s.group)) is not None
    ]
    detected = max(set(prefixes), key=prefixes.count) if prefixes else "L"
    return WorkspaceData(
        term=snapshot.term,
        dot_dk_name=f"{snapshot.term} ({label})",
        program_name="Dữ liệu mẫu HCMUT (Demo)",
        detected_prefix=detected,
        target_semester=5,
        courses=courses,
        grades=snapshot.grades,
        active=snapshot.active,
        registered_d1={},
        sections=sections,
        scan_audit=ScanAudit(source_mode=label, read_only_verified=True),
    )


def _grade_kind(grade: Grade, retake_min_grade: RetakeThreshold = "C+") -> tuple[str, int]:
    """Classify grade into ('passed'|'exempt'|'improvable'|'failed'|'ungraded', bonus)."""
    allowed_letters = _RETAKE_THRESHOLDS.get(retake_min_grade, _RETAKE_THRESHOLDS["C+"])
    score_ceil = _RETAKE_SCORE_CEILING.get(retake_min_grade, 7.0)
    if grade.letter:
        lt = normalize("NFC", grade.letter.strip()).upper()
        if lt in _PASS_LETTERS:
            return "passed", 0
        if lt in _EXEMPT_LETTERS:
            return "exempt", 0
        if lt in _IMPROVABLE_LETTERS:
            if lt in allowed_letters:
                return "improvable", _IMPROVE_WEIGHT[lt]
            return "passed", 0
        if lt in _FAIL_LETTERS:
            return "failed", 0
        return "ungraded", 0
    if grade.score is None:
        return "ungraded", 0
    if grade.score >= 8.5:
        return "passed", 0
    if grade.score >= 4.0:
        if grade.score < score_ceil:
            return "improvable", max(4, round(40 * (8.5 - grade.score) / 4.5))
        return "passed", 0
    return "failed", 0


def _slot_conflicts(
    left: WorkspaceSlot, right: WorkspaceSlot, min_gap: int, forbid_switch: bool
) -> bool:
    if left.day != right.day:
        return False
    gap = max(left.start, right.start) - min(left.end, right.end) - 1
    if gap < 0:
        return True
    return {left.campus, right.campus} == _PHYSICAL_CAMPUSES and (forbid_switch or gap < min_gap)


def _sections_conflict(
    a: WorkspaceSection, b: WorkspaceSection, min_gap: int, forbid_switch: bool
) -> bool:
    for sl_a in a.slots:
        for sl_b in b.slots:
            if _slot_conflicts(sl_a, sl_b, min_gap, forbid_switch):
                return True
    return False


def _section_hits_busy_slots(sec: WorkspaceSection, busy_slots: Sequence[CustomBusySlot]) -> bool:
    """Return True if any meeting slot of ``sec`` overlaps any user-defined busy interval."""
    if not busy_slots:
        return False
    for sl in sec.slots:
        for b in busy_slots:
            if sl.day == b.day and sl.start <= b.end_period and b.start_period <= sl.end:
                return True
    return False


def _build_friend_target_map(targets: Sequence[FriendTargetCourse]) -> dict[str, str]:
    """Deduplicate friend targets by course code -> normalized group (non-empty group wins)."""
    out: dict[str, str] = {}
    for target in targets:
        code = target.code.strip().upper()
        if not code:
            continue
        grp = _norm_group_key(target.group)
        if code not in out or grp:
            out[code] = grp
    return out


def _group_label_matches_target(group_label: str, target_grp_norm: str) -> bool:
    """Match a section/plan group label consistently with CP-SAT subgroup semantics."""
    if not target_grp_norm:
        return False
    cur_norm = _norm_group_key(group_label)
    if cur_norm == target_grp_norm:
        return True
    if "/" in group_label:
        base_part = group_label.split("/", 1)[0]
        if _norm_group_key(base_part) == target_grp_norm:
            return True
    return "_" not in target_grp_norm and cur_norm.startswith(f"{target_grp_norm}_")


def _section_matches_friend_group(sec: WorkspaceSection, target_grp_norm: str) -> bool:
    if not target_grp_norm:
        return False
    return _group_label_matches_target(sec.label, target_grp_norm) or _group_label_matches_target(
        sec.group, target_grp_norm
    )


def _extract_plan_course_groups(plan: dict[str, Any]) -> dict[str, str]:
    """Extract {course_code: group_label} for every active course scheduled in ``plan``."""
    course_groups: dict[str, str] = {}
    day_sched = plan.get("day_schedule")
    if isinstance(day_sched, dict):
        for items in day_sched.values():
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                code = str(it.get("code") or "").strip().upper()
                grp = str(it.get("group") or "").strip()
                if code and code not in course_groups:
                    course_groups[code] = grp
    steps = plan.get("steps")
    if isinstance(steps, list):
        for st in steps:
            if not isinstance(st, dict):
                continue
            if str(st.get("action") or "").strip().upper() == "HỦY MÔN Đ1":
                continue
            code = str(st.get("code") or "").strip().upper()
            grp = str(st.get("to_group") or "").strip()
            if code and code not in course_groups:
                course_groups[code] = grp
    return course_groups


def _compute_friend_match_stats(
    plan_courses: dict[str, str],
    friend_map: dict[str, str],
    eligible_codes: set[str],
    mode: str,
) -> dict[str, Any]:
    """Summarize course & exact-group overlap between a plan and a friend's target schedule."""
    matched_codes: list[str] = []
    exact_group_codes: list[str] = []
    for code, target_grp in friend_map.items():
        if code not in plan_courses:
            continue
        matched_codes.append(code)
        if target_grp and _group_label_matches_target(plan_courses[code], target_grp):
            exact_group_codes.append(code)
    return {
        "mode": mode,
        "total_targets": len(friend_map),
        "eligible_targets": sum(1 for c in friend_map if c in eligible_codes),
        "matched_courses": len(matched_codes),
        "matched_exact_groups": len(exact_group_codes),
        "matched_codes": matched_codes,
        "exact_group_codes": exact_group_codes,
    }


def _friend_adjusted_rubric_score(
    rubric_score: float, friend_match: dict[str, Any] | None, mode: str
) -> float:
    if not isinstance(friend_match, dict):
        return rubric_score
    exact = int(friend_match.get("matched_exact_groups", 0))
    courses = int(friend_match.get("matched_courses", 0))
    course_only = max(0, courses - exact)
    if mode == "balanced":
        return rubric_score + min(18.0, 4.5 * exact + 2.0 * course_only)
    if mode == "important_first":
        return rubric_score + min(6.0, 1.5 * exact + 0.5 * course_only)
    return rubric_score


def _build_blocked_section_keys(blocked: Sequence[BlockedSection]) -> set[tuple[str, str]]:
    """Return normalized ``(code, group_key)`` pairs for sections excluded by seat-loss backup."""
    out: set[tuple[str, str]] = set()
    for item in blocked:
        code = item.code.strip().upper()
        grp_norm = _norm_group_key(item.group)
        if code and grp_norm:
            out.add((code, grp_norm))
    return out


def _section_is_blocked(
    code: str,
    sec: WorkspaceSection,
    blocked_keys: set[tuple[str, str]],
) -> bool:
    if not blocked_keys:
        return False
    u_code = code.strip().upper()
    return (u_code, _norm_group_key(sec.label)) in blocked_keys or (
        u_code,
        _norm_group_key(sec.group),
    ) in blocked_keys


def _resolve_effective_anchor_mode(
    anchor_mode: AnchorMode,
    *,
    has_anchor_courses: bool,
    has_blocked_sections: bool,
) -> EffectiveAnchorMode:
    """Resolve explicit/auto anchor_mode into the active solver stability mode."""
    if anchor_mode == "none" or not has_anchor_courses:
        return "none"
    if anchor_mode == "backup":
        return "backup"
    if anchor_mode == "edit":
        return "edit"
    return "backup" if has_blocked_sections else "edit"


def _compute_anchor_diff(
    plan_courses: dict[str, str],
    anchor_map: dict[str, str],
    anchor_display_groups: dict[str, str],
    *,
    mode: EffectiveAnchorMode = "backup",
    requested_new_codes: set[str] | None = None,
) -> dict[str, Any]:
    """Measure minimal-diff disruption between a plan and an anchor plan."""
    kept_courses = 0
    kept_exact_groups = 0
    swapped_groups: list[dict[str, str]] = []
    dropped_courses: list[str] = []
    for code, target_norm in sorted(anchor_map.items()):
        if code not in plan_courses:
            dropped_courses.append(code)
            continue
        kept_courses += 1
        cur_grp = plan_courses[code]
        if not target_norm or _group_label_matches_target(cur_grp, target_norm):
            kept_exact_groups += 1
        else:
            swapped_groups.append(
                {
                    "code": code,
                    "from_group": anchor_display_groups.get(code, target_norm),
                    "to_group": cur_grp,
                }
            )
    req_new = requested_new_codes or set()
    if mode == "edit":
        added_requested_courses = sorted(
            c for c in plan_courses if c not in anchor_map and c in req_new
        )
        replaced_courses = sorted(
            c for c in plan_courses if c not in anchor_map and c not in req_new
        )
    else:
        added_requested_courses = []
        replaced_courses = sorted(c for c in plan_courses if c not in anchor_map)
    return {
        "mode": mode,
        "anchor_total": len(anchor_map),
        "kept_courses": kept_courses,
        "kept_exact_groups": kept_exact_groups,
        "anchor_matched": kept_exact_groups,
        "section_diff_count": len(swapped_groups),
        "swapped_groups": swapped_groups,
        "added_requested_courses": added_requested_courses,
        "replaced_courses": replaced_courses,
        "dropped_courses": dropped_courses,
        "diff_count": len(swapped_groups) + len(replaced_courses) + len(dropped_courses),
    }


def _dedup_identical_sections(
    code: str,
    secs: list[WorkspaceSection],
    current_d1_group: str | None,
    preferred_group_norm: str = "",
    anchor_group_norm: str = "",
) -> list[WorkspaceSection]:
    """Collapse exact time-duplicate sections, keeping current D1, friend match, and anchor match."""
    by_sig: dict[tuple[tuple[int, int, int, str], ...], list[WorkspaceSection]] = defaultdict(list)
    for s in secs:
        sig = tuple(sorted((sl.day, sl.start, sl.end, sl.campus) for sl in s.slots))
        by_sig[sig].append(s)
    kept: list[WorkspaceSection] = []
    for group_secs in by_sig.values():
        chosen_special: list[WorkspaceSection] = []
        if current_d1_group:
            cur = [
                s for s in group_secs if s.group == current_d1_group or s.label == current_d1_group
            ]
            if cur:
                chosen_special.append(cur[0])
        if preferred_group_norm:
            fr = [s for s in group_secs if _section_matches_friend_group(s, preferred_group_norm)]
            if fr and fr[0] not in chosen_special:
                chosen_special.append(fr[0])
        if anchor_group_norm:
            anc = [s for s in group_secs if _section_matches_friend_group(s, anchor_group_norm)]
            if anc and anc[0] not in chosen_special:
                chosen_special.append(anc[0])
        if chosen_special:
            kept.extend(chosen_special)
            if all(s.is_full or s.is_tight for s in chosen_special):
                open_cands = [s for s in group_secs if s not in chosen_special and not s.is_full]
                if open_cands:
                    open_cands.sort(
                        key=lambda s: (
                            s.is_tight,
                            -(
                                (s.capacity - s.registered)
                                if s.capacity is not None and s.registered is not None
                                else 0
                            ),
                            s.label,
                        )
                    )
                    kept.append(open_cands[0])
            continue
        # Prefer the section with most remaining seats.
        group_secs.sort(
            key=lambda s: (
                s.is_full,
                -(
                    (s.capacity - s.registered)
                    if s.capacity is not None and s.registered is not None
                    else 0
                ),
                s.label,
            )
        )
        kept.append(group_secs[0])
    return kept


def _compute_safe_steps(
    d1_map: dict[str, str],
    d1_chosen: dict[str, WorkspaceSection],
    d1_original: dict[str, WorkspaceSection | None],
    added: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
    min_gap: int,
    forbid_switch: bool,
    *,
    d1_dropped_map: dict[str, str] | None = None,
    d1_dropped_original: dict[str, WorkspaceSection | None] | None = None,
) -> list[dict[str, Any]]:
    """Order D2 actions safely: non-clashing adds -> D1 drops/swaps -> unlocked adds -> unchanged D1."""
    before_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    after_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    dropped_map = d1_dropped_map or {}
    dropped_orig = d1_dropped_original or {}
    orig_secs = [s for s in (*d1_original.values(), *dropped_orig.values()) if s is not None]

    for course, sec, assess in added:
        if any(_sections_conflict(sec, orig, min_gap, forbid_switch) for orig in orig_secs):
            after_add.append((course, sec, assess))
        else:
            before_add.append((course, sec, assess))

    steps: list[dict[str, Any]] = []
    step_no = 1

    def _slot_fmt(sec: WorkspaceSection) -> str:
        return "; ".join(
            f"Thứ {sl.day} P{sl.start}-{sl.end} ({sl.room or sl.campus})" for sl in sec.slots
        )

    def _seat_fmt(sec: WorkspaceSection) -> str:
        if sec.registered is None or sec.capacity is None:
            return "?"
        return f"{sec.registered}/{sec.capacity}"

    for course, sec, assess in before_add:
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "ĐĂNG KÝ MỚI Đ2",
                "code": course.code,
                "name": course.name,
                "credits": course.credits,
                "from_group": "(Chưa ĐK)",
                "to_group": sec.label,
                "seats": _seat_fmt(sec),
                "tight": sec.is_tight,
                "schedule": _slot_fmt(sec),
                "weeks": "; ".join(f"T{sl.day}: {sl.weeks_raw or '*'}" for sl in sec.slots),
                "note": "Giữ chỗ trước · không đụng Đ1",
                "note_detail": assess.reason.strip(),
            }
        )
        step_no += 1

    for code, cur_grp in dropped_map.items():
        orig_sec = dropped_orig.get(code)
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "HỦY MÔN Đ1",
                "code": code,
                "name": "",  # Filled by caller with course name
                "credits": 0,
                "from_group": cur_grp,
                "to_group": "",
                "seats": "",
                "tight": False,
                "schedule": _slot_fmt(orig_sec) if orig_sec is not None else "",
                "weeks": (
                    "; ".join(f"T{sl.day}: {sl.weeks_raw or '*'}" for sl in orig_sec.slots)
                    if orig_sec is not None
                    else ""
                ),
                "note": "Hủy trước khi đăng ký môn thay thế",
                "note_detail": "",
            }
        )
        step_no += 1

    raw_swaps: list[tuple[str, str, WorkspaceSection]] = []
    for code, cur_grp in d1_map.items():
        chosen = d1_chosen.get(code)
        if chosen is None:
            continue
        if chosen.group != cur_grp and chosen.label != cur_grp:
            raw_swaps.append((code, cur_grp, chosen))

    # Topologically sort dependent D1 swaps: if swap B's new slot conflicts with swap A's old slot,
    # A must move out first (edge A -> B) so MyBK does not reject B with a timetable overlap.
    ordered_swaps: list[tuple[str, str, WorkspaceSection, bool]] = []
    if len(raw_swaps) <= 1:
        ordered_swaps = [(c, cg, ch, False) for c, cg, ch in raw_swaps]
    else:
        n_sw = len(raw_swaps)
        adj_sw: list[list[int]] = [[] for _ in range(n_sw)]
        indeg_sw: list[int] = [0] * n_sw
        for i, (code_u, _cg_u, _ch_u) in enumerate(raw_swaps):
            orig_u = d1_original.get(code_u)
            if orig_u is None:
                continue
            for j, (_code_v, _cg_v, chosen_v) in enumerate(raw_swaps):
                if i == j:
                    continue
                if _sections_conflict(chosen_v, orig_u, min_gap, forbid_switch):
                    adj_sw[i].append(j)
                    indeg_sw[j] += 1
        ready: list[int] = [idx for idx in range(n_sw) if indeg_sw[idx] == 0]
        heapq.heapify(ready)
        visited_sw: set[int] = set()
        while ready:
            u_idx = heapq.heappop(ready)
            visited_sw.add(u_idx)
            c_u, cg_u, ch_u = raw_swaps[u_idx]
            ordered_swaps.append((c_u, cg_u, ch_u, False))
            for v_idx in adj_sw[u_idx]:
                indeg_sw[v_idx] -= 1
                if indeg_sw[v_idx] == 0:
                    heapq.heappush(ready, v_idx)
        for idx, (c_rem, cg_rem, ch_rem) in enumerate(raw_swaps):
            if idx not in visited_sw:
                ordered_swaps.append((c_rem, cg_rem, ch_rem, True))

    for code, cur_grp, chosen, is_cycle_swap in ordered_swaps:
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "ĐỔI NHÓM Đ1",
                "code": code,
                "name": "",  # Filled by caller with course name
                "credits": 0,
                "from_group": cur_grp,
                "to_group": chosen.label,
                "seats": _seat_fmt(chosen),
                "tight": chosen.is_tight,
                "schedule": _slot_fmt(chosen),
                "weeks": "; ".join(f"T{sl.day}: {sl.weeks_raw or '*'}" for sl in chosen.slots),
                "note": f"Đổi nhóm {cur_grp} → {chosen.label}",
                "note_detail": (
                    "Đổi chéo khung giờ với môn Đ1 khác — cần hủy tạm 1 môn trên MyBK rồi đăng ký lại"
                    if is_cycle_swap
                    else ""
                ),
            }
        )
        step_no += 1

    after_note = "Sau khi đổi/hủy Đ1" if dropped_map else "Sau khi đổi nhóm Đ1"
    for course, sec, assess in after_add:
        steps.append(
            {
                "step": f"Bước {step_no}",
                "action": "ĐĂNG KÝ MỚI Đ2",
                "code": course.code,
                "name": course.name,
                "credits": course.credits,
                "from_group": "(Chưa ĐK)",
                "to_group": sec.label,
                "seats": _seat_fmt(sec),
                "tight": sec.is_tight,
                "schedule": _slot_fmt(sec),
                "weeks": "; ".join(f"T{sl.day}: {sl.weeks_raw or '*'}" for sl in sec.slots),
                "note": after_note,
                "note_detail": assess.reason.strip(),
            }
        )
        step_no += 1

    for code, cur_grp in d1_map.items():
        chosen = d1_chosen.get(code)
        if chosen is None or not chosen.slots:
            steps.append(
                {
                    "step": "Giữ nguyên",
                    "action": "GIỮ NGUYÊN Đ1",
                    "code": code,
                    "name": "",
                    "credits": 0,
                    "from_group": cur_grp,
                    "to_group": chosen.label if chosen is not None else cur_grp,
                    "seats": _seat_fmt(chosen) if chosen is not None else "?",
                    "tight": False,
                    "schedule": "Chưa có dữ liệu lịch ĐKMH",
                    "weeks": "",
                    "note": "Giữ nguyên nhóm Đ1 (chưa có dữ liệu lịch lớp để kiểm tra trùng giờ)",
                    "note_detail": "",
                }
            )
            continue
        if chosen.group == cur_grp or chosen.label == cur_grp:
            steps.append(
                {
                    "step": "Giữ nguyên",
                    "action": "GIỮ NGUYÊN Đ1",
                    "code": code,
                    "name": "",
                    "credits": 0,
                    "from_group": cur_grp,
                    "to_group": chosen.label,
                    "seats": _seat_fmt(chosen),
                    "tight": False,
                    "schedule": _slot_fmt(chosen),
                    "weeks": "; ".join(f"T{sl.day}: {sl.weeks_raw or '*'}" for sl in chosen.slots),
                    "note": "Không cần thao tác",
                    "note_detail": "",
                }
            )
    return steps


def _lunch_break_check(
    all_chosen: list[tuple[WorkspaceCourse, WorkspaceSection]],
    usable_by_code: dict[str, list[WorkspaceSection]],
    min_gap: int,
    forbid_switch: bool,
) -> list[str]:
    """Flag days with continuous P5-6 + P7-8 (no lunch break) and suggest free alternates."""
    by_day: dict[int, set[int]] = defaultdict(set)
    courses_on_day: dict[int, list[tuple[WorkspaceCourse, WorkspaceSection]]] = defaultdict(list)
    for course, sec in all_chosen:
        days_hit: set[int] = set()
        for sl in sec.slots:
            for p in range(sl.start, sl.end + 1):
                by_day[sl.day].add(p)
            days_hit.add(sl.day)
        for d in days_hit:
            courses_on_day[d].append((course, sec))

    tips: list[str] = []
    for d in sorted(by_day):
        ps = by_day[d]
        if 6 in ps and 7 in ps:
            # Check if swapping any course on this day to another section frees P6 or P7.
            alt_tip = ""
            for course, sec in courses_on_day[d]:
                if not any(
                    sl.day == d and (sl.start <= 6 <= sl.end or sl.start <= 7 <= sl.end)
                    for sl in sec.slots
                ):
                    continue
                others = [s for c2, s in all_chosen if c2.code != course.code]
                for cand_sec in usable_by_code.get(course.code, ()):
                    if cand_sec.label == sec.label:
                        continue
                    # Must not occupy both 6 and 7 on day d and must not clash other courses.
                    cand_on_d = any(
                        sl.day == d and (sl.start <= 6 <= sl.end or sl.start <= 7 <= sl.end)
                        for sl in cand_sec.slots
                    )
                    if cand_on_d:
                        continue
                    if not any(
                        _sections_conflict(cand_sec, o, min_gap, forbid_switch) for o in others
                    ):
                        alt_slots = ", ".join(
                            f"T{sl.day} P{sl.start}-{sl.end}" for sl in cand_sec.slots
                        )
                        alt_tip = f" · gợi ý đổi {course.code} → {cand_sec.label} ({alt_slots})"
                        break
                if alt_tip:
                    break
            tips.append(f"Thứ {d} liền P6–P7 (không nghỉ trưa){alt_tip}")
    return tips


def _rubric_grade(score: float) -> str:
    if score >= 85.0:
        return "Rất đẹp"
    if score >= 74.0:
        return "Tốt"
    if score >= 62.0:
        return "Khá"
    return "Cân nhắc"


def _seat_pair_safety(registered: int, capacity: int) -> float:
    """Return 0..1 seat safety combining absolute remaining seats and remaining ratio."""
    if capacity <= 0 or registered >= capacity:
        return 0.0
    rem = capacity - registered
    rem_pct = rem / capacity
    if rem > 10 and rem_pct >= 0.20:
        return 1.0
    abs_part = min(1.0, rem / 15.0)
    pct_part = min(1.0, rem_pct / 0.25)
    return 0.72 * abs_part + 0.28 * pct_part


def score_plan_rubric(
    cluster: dict[str, Any],
    flt: InteractiveFilter,
    *,
    has_d1: bool,
    max_possible_credits: int,
    eligible_tier1_count: int = 0,
    eligible_credit_t1_count: int | None = None,
    eligible_unlock_count: int | None = None,
    has_tracks: bool = True,
    eligible_overdue_count: int = 0,
    eligible_on_term_count: int = 0,
) -> tuple[float, str, list[dict[str, Any]], str]:
    """Score one cluster on the transparent 10-criterion 100-point Plan Ranking Rubric."""
    weights = effective_plan_ranking_weights(flt.rank_mode, has_d1=has_d1)
    rubric_defs = {
        item["key"]: item
        for item in build_plan_ranking_rubric(flt.rank_mode, has_d1=has_d1, has_tracks=has_tracks)
    }

    added: list[dict[str, Any]] = list(cluster.get("added_courses", ()))
    total_credits = int(cluster.get("total_credits", 0))
    edits = int(cluster.get("d1_edits_count", 0))
    d1_edits_list: list[dict[str, Any]] = list(cluster.get("d1_edits", ()))
    avg_w = float(cluster.get("avg_workload", 1.0))
    max_w = int(cluster.get("max_workload", 1))
    term_avg_w = float(cluster.get("term_avg_workload", avg_w))
    added_heavy_cnt = sum(1 for c in added if int(c.get("workload", 1)) >= 4)
    heavy_btl_count = int(cluster.get("heavy_btl_count", added_heavy_cnt))
    focus_hits = int(cluster.get("focus_hits", 0))
    has_retake = bool(cluster.get("has_retake", False))
    gpa_lev = float(cluster.get("gpa_leverage_points", 0.0))
    kn_cnt = len(cluster.get("kn_warnings", ()))
    tight_warnings = list(cluster.get("tight_warnings", ()))
    lunch_cnt = len(cluster.get("lunch_tips", ()))
    switches = int(cluster.get("campus_switches", 0))
    idle = int(cluster.get("idle_periods", 0))
    specialty = str(cluster.get("specialty", "Không khóa CN"))
    unlocks_total = int(
        cluster.get(
            "unlocks_total",
            len({u for c in added if not c.get("is_retake") for u in c.get("unlocks_codes", ())}),
        )
    )
    unlocks_tq_total = int(
        cluster.get(
            "unlocks_tq_total",
            len({u for c in added if not c.get("is_retake") for u in c.get("unlocks_tq_codes", ())})
            if any("unlocks_tq_codes" in c for c in added)
            else unlocks_total,
        )
    )
    unlocks_kn_total = int(
        cluster.get("unlocks_kn_total", max(0, unlocks_total - unlocks_tq_total))
    )

    # 1. credits_progress (W1)
    w_credits = weights["credits_progress"]
    eff_max_tc = (
        max_possible_credits if max_possible_credits >= flt.min_credits else flt.max_credits
    )
    target_tc = max(1, min(flt.max_credits, eff_max_tc))
    credit_gap = max(0, target_tc - total_credits)
    credit_ratio = max(0.0, 1.0 - 0.18 * credit_gap)

    credit_t1_hits = sum(1 for c in added if c["tier"] == 1 and int(c.get("credits", 0)) > 0)
    zero_t1_hits = sum(
        1
        for c in added
        if (c["tier"] == 1 or c.get("is_failed_retake")) and int(c.get("credits", 0)) == 0
    )
    t1_hits = credit_t1_hits + zero_t1_hits
    if eligible_tier1_count <= 0:
        t1_ratio = 1.0
    elif eligible_credit_t1_count is not None:
        eligible_zero_t1_count = max(0, eligible_tier1_count - eligible_credit_t1_count)
        if eligible_credit_t1_count > 0 and eligible_zero_t1_count > 0:
            credit_part = min(1.0, credit_t1_hits / min(2, eligible_credit_t1_count))
            zero_part = min(1.0, zero_t1_hits / min(2, eligible_zero_t1_count))
            t1_ratio = 0.75 * credit_part + 0.25 * zero_part
        else:
            t1_ratio = min(1.0, t1_hits / min(2, eligible_tier1_count))
    else:
        t1_ratio = min(1.0, t1_hits / min(2, eligible_tier1_count))
    credits_score = round(w_credits * (0.70 * credit_ratio + 0.30 * t1_ratio), 1)
    if t1_hits > 0:
        credits_detail = f"Đạt {total_credits}/{target_tc} TC mục tiêu · gồm {t1_hits} môn Tầng 1"
    elif eligible_tier1_count > 0:
        credits_detail = f"Đạt {total_credits}/{target_tc} TC mục tiêu · chưa gồm môn Tầng 1"
    else:
        credits_detail = f"Đạt {total_credits}/{target_tc} TC mục tiêu"

    # 2. roadmap_timing (W2) — overdue & on-term KHGD prioritization
    w_roadmap = weights["roadmap_timing"]
    overdue_taken = int(cluster.get("overdue_taken_count", 0))
    on_term_taken = int(cluster.get("on_term_taken_count", 0))
    future_elective_cnt = int(cluster.get("future_elective_count", 0))
    if eligible_overdue_count > 0:
        overdue_ratio = min(1.0, overdue_taken / min(2, eligible_overdue_count))
        on_term_bonus = 0.15 * min(1.0, on_term_taken / max(1, min(2, eligible_on_term_count)))
        skip_penalty = (
            0.22 * min(2, future_elective_cnt) if overdue_taken < eligible_overdue_count else 0.0
        )
        roadmap_ratio = max(
            0.0, min(1.0, 0.25 + 0.65 * overdue_ratio + on_term_bonus - skip_penalty)
        )
        if overdue_taken > 0:
            roadmap_detail = (
                f"Ưu tiên dứt điểm {overdue_taken}/{eligible_overdue_count} môn trễ KHGD"
                + (f" · {on_term_taken} môn đúng kỳ" if on_term_taken else "")
            )
        else:
            roadmap_detail = f"Bỏ sót {eligible_overdue_count} môn bắt buộc trễ KHGD đang mở lớp"
    elif eligible_on_term_count > 0:
        on_term_ratio = min(1.0, on_term_taken / min(2, eligible_on_term_count))
        roadmap_ratio = max(
            0.0,
            min(1.0, 0.55 + 0.45 * on_term_ratio - 0.12 * min(2, future_elective_cnt)),
        )
        roadmap_detail = (
            f"Gồm {on_term_taken} môn đúng kỳ KHGD"
            if on_term_taken > 0
            else "Chưa gồm môn đúng kỳ KHGD (thiên tự chọn / cải thiện)"
        )
    else:
        roadmap_ratio = max(0.30, 0.90 - 0.10 * min(3, future_elective_cnt))
        roadmap_detail = (
            "Đúng tiến độ KHGD (không có môn bắt buộc trễ kỳ)"
            if future_elective_cnt == 0
            else f"Không có môn trễ KHGD · {future_elective_cnt} môn học vượt kỳ"
        )
    roadmap_score = round(w_roadmap * roadmap_ratio, 1)

    # 3. curriculum_unlock (W3) — TQ/HT (1.0) vs KN (0.45) + track cohesion (only if has_tracks)
    w_unlock = weights["curriculum_unlock"]
    weighted_unlocks = unlocks_tq_total * 1.0 + unlocks_kn_total * 0.45
    is_cross_spec = has_tracks and specialty == "Liên chuyên ngành"
    has_cohesive_spec = (
        has_tracks
        and not is_cross_spec
        and specialty not in {"", "Không khóa CN"}
        and (any(bool(c.get("specialty_groups")) for c in added) or "F." in specialty)
    )
    if weighted_unlocks >= 3.0:
        unlock_ratio = 1.0
    elif weighted_unlocks >= 2.0:
        unlock_ratio = 0.88
    elif weighted_unlocks >= 1.0:
        unlock_ratio = 0.72
    elif weighted_unlocks > 0.0:
        unlock_ratio = 0.58
    elif eligible_unlock_count == 0:
        unlock_ratio = 0.85
    else:
        unlock_ratio = 0.45

    if has_tracks:
        if is_cross_spec:
            unlock_ratio -= 0.35
        elif has_cohesive_spec:
            unlock_ratio += 0.15
    unlock_ratio = max(0.0, min(1.0, unlock_ratio))
    unlock_score = round(w_unlock * unlock_ratio, 1)

    if unlocks_total > 0:
        if unlocks_tq_total > 0 and unlocks_kn_total > 0:
            unlock_part = (
                f"Mở khóa {unlocks_total} môn ({unlocks_tq_total} TQ/HT · {unlocks_kn_total} KN)"
            )
        elif unlocks_tq_total > 0:
            unlock_part = f"Mở khóa {unlocks_tq_total} môn TQ/HT"
        else:
            unlock_part = f"Mở khóa {unlocks_kn_total} môn KN"
    elif eligible_unlock_count == 0:
        unlock_part = "Kỳ này không có môn mở khóa thêm"
    else:
        unlock_part = "Chưa mở khóa thêm môn kỳ sau"

    if has_tracks:
        if is_cross_spec:
            spec_part = "Phân tán Liên chuyên ngành"
        elif has_cohesive_spec:
            spec_part = f"Đồng nhất định hướng {specialty}"
        else:
            spec_part = "Chưa khóa định hướng chuyên ngành"
        unlock_detail = f"{unlock_part} · {spec_part}"
    else:
        unlock_detail = unlock_part

    # 4. block_quota_fit (W4) — fill incomplete canonical blocks, avoid over-filling satisfied electives
    w_block = weights["block_quota_fit"]
    credit_new_cnt = sum(
        1 for c in added if not c.get("is_retake") and int(c.get("credits", 0)) > 0
    )
    block_needed_hits = int(cluster.get("block_needed_hits", credit_new_cnt))
    block_overfill_cnt = int(cluster.get("block_overfill_count", 0))
    if credit_new_cnt == 0:
        block_ratio = 0.85
        block_detail = "Chủ yếu giữ Đ1 / cải thiện GPA (không phát sinh dư khối)"
    else:
        fill_frac = min(1.0, block_needed_hits / credit_new_cnt)
        block_ratio = max(0.0, min(1.0, 0.65 + 0.35 * fill_frac - 0.35 * block_overfill_cnt))
        if block_overfill_cnt > 0:
            block_detail = (
                f"Cảnh báo dư định mức {block_overfill_cnt} môn thuộc khối tự chọn đã đủ TC"
            )
        else:
            block_detail = (
                f"Bổ sung đúng {min(block_needed_hits, credit_new_cnt)}/{credit_new_cnt} "
                "môn vào khối CTĐT còn thiếu"
            )
    block_score = round(w_block * block_ratio, 1)

    # 5. d1_stability (W5) — auto-redistributed to 0 when has_d1=False; gentle safe swap vs tight swap
    w_d1 = weights["d1_stability"]
    strict_d1 = flt.rank_mode == "keep_d1"
    if not has_d1:
        d1_ratio = 0.0
        d1_score = 0.0
        d1_detail = "Chưa có lớp Đợt 1 — trọng số đã tự phân bổ sang 9 tiêu chí còn lại"
    else:
        if edits == 0:
            d1_ratio = 1.0
            d1_detail = "Giữ nguyên toàn bộ lớp Đợt 1"
        elif edits == 1:
            # Check if the swapped D1 section itself has tight seats
            swap_tight = any(
                bool(e.get("tight"))
                or (
                    isinstance(e.get("seats"), str)
                    and "/" in e["seats"]
                    and _seat_pair_safety(
                        *[int(x) for x in e["seats"].split("/", 1) if x.strip().isdigit()][:2]
                    )
                    < 0.65
                    if len([x for x in str(e.get("seats", "")).split("/") if x.strip().isdigit()])
                    == 2
                    else False
                )
                for e in d1_edits_list
            )
            if strict_d1:
                d1_ratio = 0.35 if swap_tight else 0.48
            else:
                d1_ratio = 0.55 if swap_tight else 0.78
            d1_detail = (
                "Đổi 1 nhóm Đợt 1 (lớp đích sát chỗ)"
                if swap_tight
                else "Cần đổi 1 nhóm Đợt 1 (lớp đích thoáng chỗ)"
            )
        elif edits == 2:
            d1_ratio = 0.15 if strict_d1 else 0.35
            d1_detail = "Cần đổi 2 nhóm Đợt 1"
        else:
            d1_ratio = 0.0
            d1_detail = f"Đổi quá nhiều lớp Đợt 1 ({edits} nhóm)"
        d1_score = round(w_d1 * d1_ratio, 1)

    # 6. workload_balance (W6) — whole-term survivability (D1 + added) + exam_safe anti-stacking
    tctd_needed_hits = (
        sum(
            1
            for c in added
            if c.get("outside_ctdt") and not c.get("is_retake") and int(c.get("credits", 0)) > 0
        )
        if block_overfill_cnt == 0
        else 0
    )
    w_work = weights["workload_balance"]
    if flt.rank_mode == "exam_safe":
        avg_part = 1.0 if avg_w <= 2.0 else max(0.10, 1.0 - 0.30 * (avg_w - 2.0))
        term_part = 1.0 if term_avg_w <= 2.4 else max(0.10, 1.0 - 0.28 * (term_avg_w - 2.4))
        work_ratio = 0.45 * avg_part + 0.55 * term_part
        work_ratio -= 0.16 * kn_cnt
        work_ratio -= 0.22 * added_heavy_cnt
        work_ratio -= 0.30 * max(0, heavy_btl_count - 1)
    elif flt.rank_mode == "light_load" or flt.max_workload <= 2:
        avg_part = 1.0 if avg_w <= 1.8 else max(0.15, 1.0 - 0.28 * (avg_w - 1.8))
        term_part = 1.0 if term_avg_w <= 2.3 else max(0.15, 1.0 - 0.26 * (term_avg_w - 2.3))
        work_ratio = 0.55 * avg_part + 0.45 * term_part
        work_ratio -= 0.15 * kn_cnt
        work_ratio -= 0.18 * added_heavy_cnt
        work_ratio -= 0.22 * max(0, heavy_btl_count - 2)
    else:
        work_ratio = 1.0
        if term_avg_w > 2.8:
            work_ratio -= 0.24 * (term_avg_w - 2.8)
        if avg_w > 2.6:
            work_ratio -= 0.18 * (avg_w - 2.6)
        elif (
            avg_w < 1.35
            and focus_hits == 0
            and t1_hits == 0
            and not has_retake
            and tctd_needed_hits == 0
        ):
            work_ratio -= 0.12
        if max_w > min(3, flt.max_workload):
            work_ratio -= 0.08
        work_ratio -= 0.12 * kn_cnt
        work_ratio -= 0.22 * max(0, heavy_btl_count - 2)
    work_ratio = max(0.0, min(1.0, work_ratio))
    work_score = round(w_work * work_ratio, 1)
    kn_txt = f"{kn_cnt} cảnh báo KN" if kn_cnt else "0 hổng KN"
    work_detail = f"Cả kỳ TB {term_avg_w:.1f}/5 · {heavy_btl_count} môn nặng BTL (Đ1+Đ2) · {kn_txt}"

    # 7. academic_fit (W7) — focus track (legacy or dynamic track:<id>), Tier-2 & GPA leverage
    w_fit = weights["academic_fit"]
    eff_tier2_mode: Tier2Mode = (
        "new_only"
        if (not flt.allow_retake and flt.tier2_mode in {"balanced", "prefer_new"})
        else flt.tier2_mode
    )
    max_focus = max((int(c.get("focus_score", 0)) for c in added), default=0)
    core_focus_hits = sum(1 for c in added if int(c.get("focus_score", 0)) >= 3)
    retake_only_added = bool(added) and all(bool(c.get("is_retake")) for c in added)
    if eff_tier2_mode == "new_only" or (
        eff_tier2_mode == "prefer_new" and flt.rank_mode != "gpa_boost"
    ):
        if retake_only_added:
            fit_ratio = 0.20
            fit_detail = "Chỉ gồm môn cải thiện (đang ưu tiên môn mới)"
        elif flt.focus_track not in {"all", "no_specialty"}:
            focus_bonus = (
                0.20
                if max_focus >= 3
                else (0.14 if max_focus == 2 else (0.07 if max_focus == 1 else 0.0))
            )
            fit_ratio = 0.80 + focus_bonus
            fit_detail = (
                f"Ưu tiên môn mới ({focus_hits} môn đúng hướng)"
                if focus_hits
                else "Ưu tiên môn mới đúng mục tiêu"
            )
        else:
            fit_ratio = 0.85 + 0.15 * min(1.0, focus_hits)
            fit_detail = (
                f"Ưu tiên môn mới ({focus_hits} môn đúng hướng)"
                if focus_hits
                else "Ưu tiên môn mới đúng mục tiêu"
            )
    elif flt.rank_mode == "gpa_boost" or eff_tier2_mode in {"prefer_retake", "retake_only"}:
        has_track_pref = flt.focus_track not in {"all", "no_specialty"}
        focus_tie = (
            0.12
            if max_focus >= 3
            else (0.07 if max_focus == 2 else (0.02 if max_focus == 1 else 0.0))
        )
        if gpa_lev >= 8.0:
            fit_ratio = min(1.0, 0.88 + focus_tie) if has_track_pref else 1.0
            fit_detail = f"Đòn bẩy GPA rất cao (+{gpa_lev:.1f} điểm·TC cải thiện)"
        elif gpa_lev >= 5.0:
            fit_ratio = min(0.88, 0.76 + focus_tie) if has_track_pref else 0.88
            fit_detail = f"Đòn bẩy GPA tốt (+{gpa_lev:.1f} điểm·TC cải thiện)"
        elif gpa_lev > 0.0:
            fit_ratio = min(0.72, 0.60 + focus_tie) if has_track_pref else 0.72
            fit_detail = f"Đòn bẩy GPA vừa (+{gpa_lev:.1f} điểm·TC cải thiện)"
        elif has_retake:
            fit_ratio = 0.72
            fit_detail = "Có môn học cải thiện kéo GPA"
        else:
            fit_ratio = 0.18
            fit_detail = "Chưa có môn cải thiện theo mục tiêu kéo GPA"
    elif flt.focus_track not in {"all", "no_specialty"}:
        if focus_hits >= 2 and core_focus_hits >= 1:
            fit_ratio = 1.0
            fit_detail = f"Khớp rất mạnh định hướng ({focus_hits} môn, gồm môn lõi)"
        elif core_focus_hits >= 1:
            fit_ratio = 0.96
            fit_detail = "Có môn lõi đúng định hướng chuyên ngành (3/3)"
        elif focus_hits >= 2:
            fit_ratio = 0.90
            fit_detail = f"Khớp mạnh định hướng ({focus_hits} môn đúng hướng)"
        elif max_focus == 2:
            fit_ratio = 0.76
            fit_detail = "Có môn đúng định hướng chuyên ngành (2/3)"
        elif max_focus == 1:
            fit_ratio = 0.32
            fit_detail = "Chỉ có môn liên quan nhẹ với định hướng (1/3)"
        else:
            fit_ratio = 0.18 + (0.08 if t1_hits > 0 else 0.0)
            fit_detail = "Thiên môn nền / đại cương (chưa có môn đúng hướng)"
    else:
        fit_ratio = (
            0.70
            + 0.15 * min(1, t1_hits)
            + 0.15 * min(1, int(has_retake) + focus_hits + tctd_needed_hits)
        )
        fit_detail = "Cân bằng giữa môn mới, môn nền và cải thiện"
    fit_ratio = max(0.0, min(1.0, fit_ratio))
    fit_score = round(w_fit * fit_ratio, 1)

    # 8. seat_safety (W8) — combines remaining ratio (cap-reg)/cap AND absolute remaining seats
    w_seat = weights["seat_safety"]
    seat_tight_warnings = [w for w in tight_warnings if "lệch quy tắc Tiếng Nhật" not in str(w)]
    full_cnt = sum(1 for w in seat_tight_warnings if "ĐÃ ĐẦY" in w)
    tight_cnt = len(seat_tight_warnings) - full_cnt

    seat_pairs: list[tuple[int, int]] = []
    raw_pairs = cluster.get("section_seats")
    if isinstance(raw_pairs, (list, tuple)):
        for pair in raw_pairs:
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                try:
                    seat_pairs.append((int(pair[0]), int(pair[1])))
                except (TypeError, ValueError):
                    pass
    if not seat_pairs and seat_tight_warnings:
        for w_txt in seat_tight_warnings:
            m_seat = re.search(r"\((\d+)\s*/\s*(\d+)\)", str(w_txt))
            if m_seat:
                seat_pairs.append((int(m_seat.group(1)), int(m_seat.group(2))))

    full_from_pairs = sum(1 for reg, cap in seat_pairs if cap <= 0 or reg >= cap)
    eff_full = max(full_cnt, full_from_pairs)
    if eff_full > 0:
        seat_ratio = 0.0
        seat_detail = f"Có {eff_full} lớp đã đầy sĩ số"
    elif seat_pairs:
        pair_scores = [_seat_pair_safety(reg, cap) for reg, cap in seat_pairs]
        tight_scores = [sc for sc in pair_scores if sc < 1.0]
        if not tight_scores and tight_cnt == 0:
            seat_ratio = 1.0
            seat_detail = "Tất cả nhóm lớp đều thoáng chỗ"
        else:
            eff_tight_scores = tight_scores or [0.55] * max(1, tight_cnt)
            worst_s = min(eff_tight_scores)
            extra_pen = 0.12 * max(0, len(eff_tight_scores) - 1)
            seat_ratio = max(0.05, min(0.95, 0.25 + 0.70 * worst_s - extra_pen))
            min_rem = min(max(0, cap - reg) for reg, cap in seat_pairs)
            seat_detail = (
                f"Có {len(eff_tight_scores)} lớp sát chỗ (ít nhất còn {min_rem} suất trống)"
            )
    elif tight_cnt == 0:
        seat_ratio = 1.0
        seat_detail = "Tất cả nhóm lớp đều thoáng chỗ"
    elif tight_cnt == 1:
        seat_ratio = 0.65
        seat_detail = "Có 1 lớp sát chỗ (≤ 10 suất)"
    elif tight_cnt == 2:
        seat_ratio = 0.35
        seat_detail = "Có 2 lớp sát chỗ (≤ 10 suất)"
    else:
        seat_ratio = 0.10
        seat_detail = f"Có {tight_cnt} lớp sát chỗ — rủi ro cạnh tranh cao"
    seat_score = round(w_seat * seat_ratio, 1)

    # 9. schedule_quality (W9)
    w_sched = weights["schedule_quality"]
    sched_ratio = max(0.0, 1.0 - 0.35 * switches - 0.18 * lunch_cnt - 0.025 * max(0, idle - 4))
    sched_score = round(w_sched * sched_ratio, 1)
    sched_parts = [
        f"{switches} ngày chuyển CS" if switches else "0 chuyển CS",
        f"{lunch_cnt} buổi liền trưa" if lunch_cnt else "nghỉ trưa thoáng",
        f"{idle} tiết chờ",
    ]
    sched_detail = " · ".join(sched_parts)

    # 10. weekly_rhythm (W10)
    w_rhythm = weights["weekly_rhythm"]
    study_days = int(cluster.get("study_days", 4))
    free_weekdays = int(cluster.get("free_weekdays", max(0, 5 - study_days)))
    max_daily_periods = int(cluster.get("max_daily_periods", 6))
    has_saturday = bool(cluster.get("has_saturday", False))
    early_late_count = int(cluster.get("early_late_count", 0))

    if flt.rank_mode == "free_days":
        if free_weekdays >= 2:
            rhythm_ratio = 1.0
        elif free_weekdays == 1:
            rhythm_ratio = 0.92
        else:
            rhythm_ratio = 0.35
        if has_saturday:
            rhythm_ratio -= 0.18
        rhythm_ratio -= 0.06 * max(0, max_daily_periods - 10)
    else:
        if free_weekdays >= 2:
            rhythm_ratio = 1.0
        elif free_weekdays == 1:
            rhythm_ratio = 0.86
        else:
            rhythm_ratio = 0.58
        if has_saturday:
            rhythm_ratio -= 0.16
        rhythm_ratio -= 0.12 * max(0, max_daily_periods - 7)
    rhythm_ratio -= 0.10 * early_late_count
    rhythm_ratio = max(0.0, min(1.0, rhythm_ratio))
    rhythm_score = round(w_rhythm * rhythm_ratio, 1)

    sat_txt = "có học T7" if has_saturday else "không học T7"
    rhythm_parts = [
        f"Học {study_days} ngày (trống {free_weekdays} ngày T2–T6)",
        f"max {max_daily_periods} tiết/ngày",
        sat_txt,
    ]
    if early_late_count > 0:
        rhythm_parts.append(f"{early_late_count} ca sớm/tối")
    rhythm_detail = " · ".join(rhythm_parts)

    breakdown: list[dict[str, Any]] = [
        {
            "key": "credits_progress",
            "label": rubric_defs["credits_progress"]["label"],
            "score": credits_score,
            "max_score": w_credits,
            "active": True,
            "detail": credits_detail,
        },
        {
            "key": "roadmap_timing",
            "label": rubric_defs["roadmap_timing"]["label"],
            "score": roadmap_score,
            "max_score": w_roadmap,
            "active": True,
            "detail": roadmap_detail,
        },
        {
            "key": "curriculum_unlock",
            "label": rubric_defs["curriculum_unlock"]["label"],
            "score": unlock_score,
            "max_score": w_unlock,
            "active": True,
            "detail": unlock_detail,
        },
        {
            "key": "block_quota_fit",
            "label": rubric_defs["block_quota_fit"]["label"],
            "score": block_score,
            "max_score": w_block,
            "active": True,
            "detail": block_detail,
        },
        {
            "key": "d1_stability",
            "label": rubric_defs["d1_stability"]["label"],
            "score": d1_score,
            "max_score": w_d1,
            "active": has_d1,
            "detail": d1_detail,
        },
        {
            "key": "workload_balance",
            "label": rubric_defs["workload_balance"]["label"],
            "score": work_score,
            "max_score": w_work,
            "active": True,
            "detail": work_detail,
        },
        {
            "key": "academic_fit",
            "label": rubric_defs["academic_fit"]["label"],
            "score": fit_score,
            "max_score": w_fit,
            "active": True,
            "detail": fit_detail,
        },
        {
            "key": "seat_safety",
            "label": rubric_defs["seat_safety"]["label"],
            "score": seat_score,
            "max_score": w_seat,
            "active": True,
            "detail": seat_detail,
        },
        {
            "key": "schedule_quality",
            "label": rubric_defs["schedule_quality"]["label"],
            "score": sched_score,
            "max_score": w_sched,
            "active": True,
            "detail": sched_detail,
        },
        {
            "key": "weekly_rhythm",
            "label": rubric_defs["weekly_rhythm"]["label"],
            "score": rhythm_score,
            "max_score": w_rhythm,
            "active": True,
            "detail": rhythm_detail,
        },
    ]

    rubric_score = round(min(100.0, sum(float(b["score"]) for b in breakdown)), 1)
    grade = _rubric_grade(rubric_score)

    summary_parts = [f"{total_credits} TC"]
    if flt.rank_mode == "free_days":
        summary_parts.append(f"Học {study_days} ngày (trống {free_weekdays})")
    elif flt.rank_mode == "on_track" and overdue_taken > 0:
        summary_parts.append(f"Gỡ {overdue_taken} môn trễ KHGD")
    elif flt.rank_mode == "exam_safe":
        summary_parts.append(f"{heavy_btl_count} môn nặng · Tải {term_avg_w:.1f}/5")
    elif flt.rank_mode == "gpa_boost" and gpa_lev > 0:
        summary_parts.append(f"GPA +{gpa_lev:.1f}")
    elif has_d1:
        summary_parts.append("Giữ Đ1" if edits == 0 else f"Đổi {edits} Đ1")
    else:
        summary_parts.append(f"Tải {term_avg_w:.1f}/5")
    if eff_full > 0:
        summary_parts.append("Có lớp đầy")
    elif heavy_btl_count >= 3:
        summary_parts.append(f"{heavy_btl_count} môn nặng BTL")
    elif tight_cnt > 0:
        summary_parts.append(f"{tight_cnt} lớp sát chỗ")
    elif switches > 0:
        summary_parts.append(f"Chuyển CS {switches} ngày")
    elif unlocks_total > 0 and flt.rank_mode in {"max_credits", "on_track"}:
        summary_parts.append(f"Mở khóa {unlocks_total} môn")
    elif flt.rank_mode in {"light_load", "exam_safe"} or term_avg_w <= 2.2:
        summary_parts.append("Nhẹ tải")
    else:
        summary_parts.append("Thoáng chỗ")
    summary = " · ".join(summary_parts)

    return rubric_score, grade, breakdown, summary


def _day_short_label(day: int) -> str:
    return "CN" if day == 8 else f"T{day}"


def _format_day_labels(sec: WorkspaceSection) -> str:
    days = sorted({sl.day for sl in sec.slots})
    return ", ".join(_day_short_label(d) for d in days)


def _format_periods_label(sec: WorkspaceSection) -> str:
    if not sec.slots:
        return ""
    if len(sec.slots) == 1:
        sl = sec.slots[0]
        return f"Tiết {sl.start}" if sl.start == sl.end else f"Tiết {sl.start}–{sl.end}"
    return " · ".join(
        f"{_day_short_label(sl.day)} {sl.start}"
        if sl.start == sl.end
        else f"{_day_short_label(sl.day)} {sl.start}–{sl.end}"
        for sl in sec.slots
    )


def _serialize_course_section(
    sec: WorkspaceSection,
    *,
    is_d1_original: bool,
    hits_busy: bool = False,
) -> dict[str, Any]:
    days = sorted({sl.day for sl in sec.slots})
    rooms = list(dict.fromkeys(sl.room for sl in sec.slots if sl.room))
    campuses = list(dict.fromkeys(sl.campus for sl in sec.slots if sl.campus != "UNKNOWN"))
    reg = int(sec.registered) if sec.registered is not None else 0
    cap = int(sec.capacity) if sec.capacity is not None else 0
    rem = max(0, cap - reg) if (sec.capacity is not None and sec.registered is not None) else 0
    return {
        "group": sec.label,
        "is_d1_original": is_d1_original,
        "hits_busy": bool(hits_busy),
        "days": days,
        "day_labels": _format_day_labels(sec),
        "periods_label": _format_periods_label(sec),
        "room": ", ".join(rooms),
        "campus": ", ".join(campuses),
        "registered": reg,
        "capacity": cap,
        "remaining": rem,
        "tight": bool(sec.is_tight),
        "slots": [
            {
                "day": sl.day,
                "start": sl.start,
                "end": sl.end,
                "room": sl.room,
                "campus": sl.campus,
                "weeks": list(sl.weeks or _safe_parse_week_mask(sl.weeks_raw)),
            }
            for sl in sec.slots
        ],
    }


def _enumerate_section_assignments(
    course_codes: list[str],
    candidate_sections: dict[str, list[WorkspaceSection]],
    *,
    d1_map: dict[str, str],
    locked_map: dict[str, str],
    allow_d1_edits: bool,
    max_d1_edits: int,
    min_gap_periods: int,
    forbid_same_day_switch: bool,
    uncounted_d1_codes: set[str] | frozenset[str] = frozenset(),
    max_raw: int = 240,
    max_nodes: int = 4000,
    count_only_cap: int | None = None,
) -> tuple[list[dict[str, WorkspaceSection]], int]:
    """Fast MRV-ordered pure-Python backtracking over open sections of a fixed course set."""
    if not course_codes:
        return [], 0
    ordered = sorted(
        course_codes,
        key=lambda c: (len(candidate_sections.get(c, ())), c not in d1_map, c),
    )
    for c in ordered:
        if not candidate_sections.get(c):
            return [], 0

    eff_max_edits = max_d1_edits if allow_d1_edits else 0
    eff_cap = count_only_cap if count_only_cap is not None else max_raw
    found: list[dict[str, WorkspaceSection]] = []
    count = [0]
    nodes = [0]
    chosen: dict[str, WorkspaceSection] = {}

    def _bt(idx: int, d1_edits_used: int) -> None:
        if count[0] >= eff_cap or nodes[0] >= max_nodes:
            return
        nodes[0] += 1
        if idx == len(ordered):
            count[0] += 1
            if count_only_cap is None:
                found.append(dict(chosen))
            return
        c = ordered[idx]
        cur_d1 = d1_map.get(c)
        is_locked = c in locked_map
        is_uncounted = c in uncounted_d1_codes
        for sec in candidate_sections[c]:
            # User-explicit locked D1 swaps and blocked-orig D1 backups are exempt from max_d1_edits
            is_counted_d1_edit = (
                cur_d1 is not None
                and not is_locked
                and not is_uncounted
                and sec.group != cur_d1
                and sec.label != cur_d1
            )
            next_edits = d1_edits_used + (1 if is_counted_d1_edit else 0)
            if next_edits > eff_max_edits:
                continue
            conflict = False
            for other_sec in chosen.values():
                if _sections_conflict(sec, other_sec, min_gap_periods, forbid_same_day_switch):
                    conflict = True
                    break
            if conflict:
                continue
            chosen[c] = sec
            _bt(idx + 1, next_edits)
            del chosen[c]
            if count[0] >= eff_cap or nodes[0] >= max_nodes:
                return

    _bt(0, 0)
    return found, count[0]


def _compute_variant_diff_label(
    chosen_groups: dict[str, WorkspaceSection],
    primary_groups: dict[str, str],
    d1_codes: list[str],
    added_codes: list[str],
    *,
    is_primary: bool,
    d1_edits_count: int,
) -> tuple[str, list[str]]:
    """Build concise Vietnamese diff label & swapped course codes vs primary cluster variant."""
    if is_primary:
        if d1_edits_count == 0:
            return "Phương án gốc (Giữ Đ1)", []
        return f"Phương án gốc (Đổi {d1_edits_count} Đ1)", []

    ordered = [*d1_codes, *[c for c in added_codes if c not in d1_codes]]
    diffs: list[tuple[str, WorkspaceSection]] = []
    for c in ordered:
        sec = chosen_groups.get(c)
        if sec is None:
            continue
        if sec.label.upper() != str(primary_groups.get(c, "")).upper():
            diffs.append((c, sec))
    if not diffs:
        return (
            "Phương án gốc (Giữ Đ1)"
            if d1_edits_count == 0
            else f"Phương án gốc (Đổi {d1_edits_count} Đ1)",
            [],
        )

    swapped = [c for c, _ in diffs]
    parts = [f"{c} → {sec.label} ({_format_day_labels(sec)})" for c, sec in diffs]
    if len(parts) == 1:
        return f"Đổi {parts[0]}", swapped
    if len(parts) == 2:
        return f"Đổi {parts[0]} · {parts[1]}", swapped
    return f"Đổi {parts[0]} +{len(parts) - 1} môn", swapped


def _build_cluster_from_assignment(
    *,
    rank_idx: int,
    chosen_d1: dict[str, WorkspaceSection],
    chosen_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
    flt: InteractiveFilter,
    workspace: WorkspaceData,
    d1_map: dict[str, str],
    d1_credits: int,
    d1_original_sec: dict[str, WorkspaceSection | None],
    d1_dropped_map: dict[str, str] | None = None,
    d1_dropped_original_sec: dict[str, WorkspaceSection | None] | None = None,
    courses_by_code: dict[str, WorkspaceCourse],
    assessments: dict[str, CourseAssessment],
    usable_sections: dict[str, list[WorkspaceSection]],
    track_labels: dict[str, str],
    earned_codes: set[str],
    active_set: set[str],
    grades_by_code: dict[str, Grade],
    dhnb_jp_rule: dict[str, Any] | None,
    block_quotas: dict[str, int],
    block_done_credits: dict[str, int],
    elective_block_cats: set[str],
    satisfied_elective_blocks: set[str],
    transitive_unlocks: dict[str, tuple[tuple[str, ...], int]] | None = None,
) -> dict[str, Any]:
    """Build a full cluster/variant dict from chosen D1 + added sections."""
    sorted_add = sorted(
        chosen_add,
        key=lambda x: (
            -focus_relevance(x[2], flt.focus_track),
            -int(x[2].is_retake),
            x[2].workload,
            x[0].code,
        ),
    )
    all_chosen = [(courses_by_code[c], chosen_d1[c]) for c in d1_map if c in chosen_d1] + [
        (c, s) for c, s, _ in sorted_add
    ]

    day_items: dict[int, list[dict[str, Any]]] = defaultdict(list)
    day_periods: dict[int, set[int]] = defaultdict(set)
    for course, sec in all_chosen:
        a = assessments[course.code]
        cat_short, cat_full = course_catalog_label(
            course.code,
            course.name,
            course.groups,
            course.catalog,
            canonical_category=course.canonical_category,
            track_labels=track_labels,
        )
        if course.code in d1_map:
            orig_grp = d1_map[course.code]
            role = "d1_keep" if (sec.group == orig_grp or sec.label == orig_grp) else "d1_swap"
        elif a.is_failed_retake:
            role = "focus"
        elif a.is_retake:
            role = "retake"
        elif focus_relevance(a, flt.focus_track) >= 2:
            role = "focus"
        else:
            role = "light"
        for sl in sec.slots:
            parsed_weeks = sl.weeks or _safe_parse_week_mask(sl.weeks_raw)
            start_week = min(parsed_weeks) if parsed_weeks else None
            item = {
                "code": course.code,
                "name": course.name,
                "credits": course.credits,
                "catalog": cat_short,
                "catalog_full": cat_full,
                "group": sec.label,
                "day": sl.day,
                "start": sl.start,
                "end": sl.end,
                "room": sl.room,
                "campus": sl.campus,
                "weeks": sl.weeks_raw,
                "start_week": start_week,
                "week_list": list(parsed_weeks),
                "role": role,
                "unlocks_codes": list(a.unlocks_codes),
                "registered": sec.registered,
                "capacity": sec.capacity,
                "seats_left": (
                    max(0, sec.capacity - sec.registered)
                    if sec.capacity is not None and sec.registered is not None
                    else None
                ),
            }
            day_items[sl.day].append(item)
            for p in range(sl.start, sl.end + 1):
                day_periods[sl.day].add(p)

    idle_total = 0
    for ps in day_periods.values():
        if ps:
            idle_total += (max(ps) - min(ps) + 1) - len(ps)
    switches_total = sum(
        1 for d in day_items if {"CS1", "CS2"} <= {x["campus"] for x in day_items[d]}
    )
    study_days = sum(1 for ps in day_periods.values() if ps)
    free_weekdays = sum(1 for d in range(2, 7) if not day_periods.get(d))
    max_daily_periods = max((len(ps) for ps in day_periods.values()), default=0)
    has_saturday = bool(day_periods.get(7))
    early_late_count = sum(
        1
        for items in day_items.values()
        for it in items
        if int(it["start"]) <= 1 or int(it["end"]) >= 13
    )

    d1_edits = []
    for code, cur_grp in d1_map.items():
        if code not in chosen_d1 or code not in courses_by_code:
            continue
        s = chosen_d1[code]
        if s.group != cur_grp and s.label != cur_grp:
            d1_edits.append(
                {
                    "code": code,
                    "name": courses_by_code[code].name,
                    "from": cur_grp,
                    "to": s.label,
                    "seats": f"{s.registered}/{s.capacity}" if s.capacity is not None else "?",
                    "tight": s.is_tight,
                }
            )

    steps = _compute_safe_steps(
        d1_map,
        chosen_d1,
        d1_original_sec,
        sorted_add,
        flt.min_gap_periods,
        flt.forbid_same_day_switch,
        d1_dropped_map=d1_dropped_map,
        d1_dropped_original=d1_dropped_original_sec,
    )
    for st in steps:
        if not st["name"] and st["code"] in courses_by_code:
            st["name"] = courses_by_code[st["code"]].name
            st["credits"] = courses_by_code[st["code"]].credits

    f_sets = [set(a.specialty_groups) for _, _, a in sorted_add if a.specialty_groups]
    if f_sets:
        common_f = sorted(set.intersection(*f_sets))
        spec_str = "/".join(common_f) if common_f else "Liên chuyên ngành"
    else:
        spec_str = "Không khóa CN"

    kn_warnings = []
    for c, _s, a in sorted_add:
        if a.is_retake:
            continue
        for r in c.rules:
            if r.kind == "recommended" and r.code.upper() not in earned_codes:
                tag = " (học cùng kỳ)" if r.code.upper() in (active_set | set(d1_map)) else ""
                kn_warnings.append(f"{c.name} ({c.code}): KN {r.code.upper()}{tag}")

    tight_warnings = []
    section_seats: list[list[int]] = []
    for c, s in all_chosen:
        if (
            dhnb_jp_rule is not None
            and is_japanese_language_course(c.code, c.name, c.catalog)
            and not section_matches_dhnb_japanese_rule(s.group, dhnb_jp_rule["allowed_groups"])
        ):
            tight_warnings.append(
                f"{c.code} {s.label} lệch quy tắc Tiếng Nhật ({dhnb_jp_rule['reason']})"
            )
        if c.code in d1_map and (s.group == d1_map[c.code] or s.label == d1_map[c.code]):
            continue
        if s.registered is not None and s.capacity is not None:
            section_seats.append([int(s.registered), int(s.capacity)])
        if s.is_full:
            tight_warnings.append(f"{c.code} {s.label} ĐÃ ĐẦY ({s.registered}/{s.capacity})")
        elif s.is_tight:
            tight_warnings.append(f"{c.code} {s.label} sát chỗ ({s.registered}/{s.capacity})")

    lunch_tips = _lunch_break_check(
        all_chosen, usable_sections, flt.min_gap_periods, flt.forbid_same_day_switch
    )

    zc_by_add: dict[str, ZeroCreditClassification] = {
        c.code: classify_zero_credit_course(
            c.code,
            c.name,
            credits=c.credits,
            groups=c.groups,
            canonical_category=c.canonical_category,
            raw_catalog=c.catalog,
        )
        for c, _, _ in sorted_add
    }
    tc_total = d1_credits + sum(
        0 if zc_by_add[c.code].is_zero_credit else c.credits for c, _, _ in sorted_add
    )
    max_w = max((a.workload for _, _, a in sorted_add), default=1)
    avg_w = (
        round(sum(a.workload for _, _, a in sorted_add) / len(sorted_add), 1) if sorted_add else 1.0
    )
    term_credit_assessments = [
        assessments[c.code] for c, _s in all_chosen if c.credits > 0 and c.code in assessments
    ]
    term_avg_w = (
        round(
            sum(a.workload for a in term_credit_assessments) / len(term_credit_assessments),
            1,
        )
        if term_credit_assessments
        else avg_w
    )
    heavy_btl_count = sum(1 for a in term_credit_assessments if a.workload >= 4)
    focus_hits = sum(1 for _, _, a in sorted_add if focus_relevance(a, flt.focus_track) >= 2)
    retake_hits = [c.code for c, _, a in sorted_add if a.is_retake]
    unlocks_tq_set = {u for _, _, a in sorted_add if not a.is_retake for u in a.unlocks_tq_codes}
    unlocks_all_set = {u for _, _, a in sorted_add if not a.is_retake for u in a.unlocks_codes}
    unlocks_total = len(unlocks_all_set)
    unlocks_tq_total = len(unlocks_tq_set)
    unlocks_kn_total = len(unlocks_all_set - unlocks_tq_set)

    overdue_taken_count = sum(
        1
        for c, _, a in sorted_add
        if not a.is_retake
        and a.tier == 1
        and c.credits > 0
        and c.mandatory_term is not None
        and c.mandatory_term < workspace.target_semester
    )
    on_term_taken_count = sum(
        1
        for c, _, a in sorted_add
        if not a.is_retake
        and a.tier == 1
        and c.credits > 0
        and c.mandatory_term is not None
        and c.mandatory_term == workspace.target_semester
    )
    future_elective_count = sum(
        1
        for c, _, a in sorted_add
        if not a.is_retake
        and c.credits > 0
        and c.mandatory_term is not None
        and c.mandatory_term >= workspace.target_semester + 2
    )

    block_needed_hits = 0
    block_overfill_count = 0
    running_elective_cr: dict[str, int] = dict(block_done_credits)
    for c, _, a in sorted_add:
        if a.is_retake or c.credits <= 0:
            continue
        cat_c = a.canonical_category
        if cat_c in satisfied_elective_blocks or (
            cat_c in elective_block_cats
            and block_quotas.get(cat_c, 0) > 0
            and running_elective_cr.get(cat_c, 0) >= block_quotas[cat_c]
        ):
            block_overfill_count += 1
        else:
            block_needed_hits += 1
        if cat_c:
            running_elective_cr[cat_c] = running_elective_cr.get(cat_c, 0) + c.credits

    gpa_leverage_points = round(
        sum(
            (
                c.credits * max(0.0, 4.0 - _grade_to_gpa4(grades_by_code.get(c.code)))
                for c, _s, a in sorted_add
                if a.is_retake and c.credits > 0
            ),
            0.0,
        ),
        1,
    )

    floor_info = evaluate_credit_floor_warning(plan_courses=[c for c, _ in all_chosen])

    return {
        "rank": rank_idx,
        "cluster_id": "+".join(sorted(c.code for c, _, _ in sorted_add)) or "D1_ONLY",
        "total_credits": tc_total,
        "d1_credits": d1_credits,
        "added_credits": tc_total - d1_credits,
        "credit_floor_warning": floor_info["warning"],
        "focus_hits": focus_hits,
        "has_retake": bool(retake_hits),
        "retake_codes": retake_hits,
        "max_workload": max_w,
        "avg_workload": avg_w,
        "term_avg_workload": term_avg_w,
        "heavy_btl_count": heavy_btl_count,
        "study_days": study_days,
        "free_weekdays": free_weekdays,
        "max_daily_periods": max_daily_periods,
        "has_saturday": has_saturday,
        "early_late_count": early_late_count,
        "unlocks_total": unlocks_total,
        "unlocks_tq_total": unlocks_tq_total,
        "unlocks_kn_total": unlocks_kn_total,
        "overdue_taken_count": overdue_taken_count,
        "on_term_taken_count": on_term_taken_count,
        "future_elective_count": future_elective_count,
        "block_needed_hits": block_needed_hits,
        "block_overfill_count": block_overfill_count,
        "tctd_count": sum(
            1
            for c, _s, a in sorted_add
            if c.outside_ctdt
            and c.canonical_category == "free_elective"
            and not a.is_retake
            and c.credits > 0
        ),
        "tctd_credits": sum(
            c.credits
            for c, _s, a in sorted_add
            if c.outside_ctdt
            and c.canonical_category == "free_elective"
            and not a.is_retake
            and c.credits > 0
        ),
        "section_seats": section_seats,
        "gpa_leverage_points": gpa_leverage_points,
        "specialty": spec_str,
        "d1_edits_count": len(d1_edits),
        "d1_edits": d1_edits,
        "idle_periods": idle_total,
        "campus_switches": switches_total,
        "kn_warnings": kn_warnings,
        "tight_warnings": tight_warnings,
        "lunch_tips": lunch_tips,
        "added_courses": [
            {
                "code": c.code,
                "name": c.name,
                "credits": c.credits,
                "outside_ctdt": bool(c.outside_ctdt),
                "catalog": course_catalog_label(
                    c.code,
                    c.name,
                    c.groups,
                    c.catalog,
                    canonical_category=c.canonical_category,
                    track_labels=track_labels,
                )[0],
                "catalog_full": course_catalog_label(
                    c.code,
                    c.name,
                    c.groups,
                    c.catalog,
                    canonical_category=c.canonical_category,
                    track_labels=track_labels,
                )[1],
                "group": s.label,
                "seats": f"{s.registered}/{s.capacity}" if s.capacity is not None else "?",
                "tight": s.is_tight,
                "workload": a.workload,
                "workload_label": a.workload_label,
                "workload_score": a.workload_score,
                "workload_factors": list(a.workload_factors),
                "tier": a.tier,
                "tier_label": a.tier_label,
                "is_retake": a.is_retake,
                "is_failed_retake": a.is_failed_retake,
                "focus_score": focus_relevance(a, flt.focus_track),
                "specialty_groups": list(a.specialty_groups),
                "unlocks_codes": list(a.unlocks_codes),
                "unlocks_tq_codes": list(a.unlocks_tq_codes),
                "transitive_unlocks_tq_count": len(
                    (transitive_unlocks or {}).get(c.code.upper(), ((), 0))[0]
                ),
                "transitive_unlocks_tq_codes": list(
                    (transitive_unlocks or {}).get(c.code.upper(), ((), 0))[0][:12]
                ),
                "chain_depth": int((transitive_unlocks or {}).get(c.code.upper(), ((), 0))[1]),
                "zero_credit_bucket": zc_by_add[c.code].bucket,
                "zero_credit_badge": zc_by_add[c.code].bucket_label,
                "reason": a.reason,
            }
            for c, s, a in sorted_add
        ],
        "steps": steps,
        "day_schedule": {
            str(d): sorted(day_items.get(d, []), key=lambda x: (x["start"], x["end"]))
            for d in range(2, 9)
            if day_items.get(d)
        },
    }


def _prepare_solve_context(
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    *,
    catalog_overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute course enrichment, eligibility audit, open sections, and locked-group constraints."""
    courses_by_code = {c.code.upper(): c for c in workspace.courses}
    for sec in workspace.sections:
        code = sec.code.upper()
        if code not in courses_by_code:
            fallback_tc = 0 if classify_zero_credit_course(code, credits=3).is_zero_credit else 3
            courses_by_code[code] = WorkspaceCourse(code=code, name=code, credits=fallback_tc)
    for code in workspace.registered_d1:
        upper = code.upper()
        if upper not in courses_by_code:
            courses_by_code[upper] = WorkspaceCourse(code=upper, name=upper, credits=0)

    matched_prog: dict[str, Any] | None = None
    if workspace.program_id:
        matched_prog = get_program_by_id(workspace.program_id, overlay=catalog_overlay)
    if matched_prog is None and (
        workspace.program_name
        or workspace.program_code
        or workspace.student_class
        or courses_by_code
    ):
        match_name_query = workspace.program_name
        if (
            workspace.program_code
            and workspace.program_code.upper() not in match_name_query.upper()
        ):
            match_name_query = f"{match_name_query} {workspace.program_code}".strip()
        matched_prog = match_program_for_workspace(
            match_name_query,
            list(courses_by_code) + list(workspace.registered_d1),
            preferred_cohort=workspace.cohort_year,
            student_class=workspace.student_class,
            overlay=catalog_overlay,
        )
    program_enrichment = (
        build_program_enrichment(matched_prog, overlay=catalog_overlay) if matched_prog else None
    )
    matched_applicable_label = ""
    if matched_prog is not None:
        m_pid = str(matched_prog.get("id") or "")
        idx_t0 = load_catalog_index(overlay=catalog_overlay)
        for fac in idx_t0.get("faculties", ()):
            for maj in fac.get("majors", ()):
                for coh in maj.get("cohorts", ()):
                    if coh.get("program_id") == m_pid:
                        matched_applicable_label = str(coh.get("applicable_label") or "")
                        break
                if matched_applicable_label:
                    break
            if matched_applicable_label:
                break
    enr_courses: dict[str, dict[str, Any]] = (
        program_enrichment["courses"] if program_enrichment else {}
    )
    primary_prefixes: tuple[str, ...] = (
        tuple(program_enrichment["primary_prefixes"]) if program_enrichment else ()
    )
    program_tracks: list[dict[str, Any]] = (
        list(program_enrichment["tracks"]) if program_enrichment else []
    )
    track_labels: dict[str, str] = {
        str(t["id"]): str(t["label"]) for t in program_tracks if isinstance(t, dict) and t.get("id")
    }
    track_codes_map: dict[str, set[str]] = defaultdict(set)
    for t in program_tracks:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tid = str(t["id"])
        for tcode in t.get("codes", ()):
            track_codes_map[str(tcode).upper()].add(tid)
    program_tctl_gates: dict[str, int] = (
        dict(program_enrichment["tctl_gates"]) if program_enrichment else {}
    )

    for code, c_obj in list(courses_by_code.items()):
        updates: dict[str, Any] = {}
        ec = enr_courses.get(code)
        if c_obj.outside_ctdt:
            eff_outside_cat = c_obj.canonical_category or (
                "foreign_lang" if code.startswith("LA") else "free_elective"
            )
            if not c_obj.canonical_category:
                updates["canonical_category"] = eff_outside_cat
            if c_obj.is_mandatory is None or eff_outside_cat == "free_elective":
                updates["is_mandatory"] = False
            if c_obj.mandatory_term is not None:
                updates["mandatory_term"] = None
        elif ec is not None:
            if not c_obj.canonical_category and ec.get("category"):
                updates["canonical_category"] = str(ec["category"])
            if c_obj.is_mandatory is None:
                updates["is_mandatory"] = bool(ec.get("mandatory", False))
            if c_obj.mandatory_term is None and ec.get("mandatory_term") is not None:
                updates["mandatory_term"] = int(ec["mandatory_term"])
            if not c_obj.groups and ec.get("groups"):
                updates["groups"] = tuple(ec["groups"])
            if not c_obj.rules and ec.get("rules"):
                valid_rules = tuple(
                    Rule(kind=r["kind"], code=r["code"])
                    for r in ec["rules"]
                    if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", str(r.get("code", "")))
                )
                if valid_rules:
                    updates["rules"] = valid_rules
        elif not c_obj.canonical_category and c_obj.catalog in CANONICAL_CATEGORY_LABELS:
            updates["canonical_category"] = c_obj.catalog
        if updates:
            courses_by_code[code] = c_obj.model_copy(update=updates)

    has_tracks = bool(program_tracks) or any(
        g.startswith("F.") for c in courses_by_code.values() for g in c.groups
    )

    def _is_noncredit_grad_condition(c_obj: WorkspaceCourse | None) -> bool:
        if c_obj is None:
            return False
        zc = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
        )
        return not zc.schedulable

    def _is_non_tctl_course(c_obj: WorkspaceCourse | None) -> bool:
        if c_obj is None:
            return False
        return is_non_gpa_course(
            c_obj.code,
            c_obj.name,
            c_obj.credits,
            c_obj.groups,
            canonical_category=c_obj.canonical_category,
        )

    grades_by_code = {g.code.upper(): g for g in workspace.grades}
    active_set = {c.upper() for c in workspace.active}
    raw_d1_map = {k.upper(): v for k, v in workspace.registered_d1.items()}
    blocked_keys = _build_blocked_section_keys(flt.blocked_sections)
    locked_map = {
        k.upper(): v.upper()
        for k, v in flt.locked_groups.items()
        if k and v and (k.upper(), _norm_group_key(v)) not in blocked_keys
    }
    excluded_user = {c.upper() for c in flt.excluded_codes} - set(locked_map)
    raw_anchor_map = (
        {} if flt.anchor_mode == "none" else _build_friend_target_map(flt.anchor_plan_courses)
    )
    raw_anchor_display_groups = (
        {}
        if flt.anchor_mode == "none"
        else {
            t.code.strip().upper(): t.group.strip().upper()
            for t in flt.anchor_plan_courses
            if t.code.strip() and t.group.strip()
        }
    )
    prelim_anchor_mode = _resolve_effective_anchor_mode(
        flt.anchor_mode,
        has_anchor_courses=bool(raw_anchor_map),
        has_blocked_sections=bool(blocked_keys),
    )
    if prelim_anchor_mode == "edit":
        anchor_map = {c: g for c, g in raw_anchor_map.items() if c not in excluded_user}
        anchor_display_groups = {
            c: g for c, g in raw_anchor_display_groups.items() if c not in excluded_user
        }
    else:
        anchor_map = raw_anchor_map
        anchor_display_groups = raw_anchor_display_groups
    effective_anchor_mode = _resolve_effective_anchor_mode(
        flt.anchor_mode,
        has_anchor_courses=bool(anchor_map),
        has_blocked_sections=bool(blocked_keys),
    )
    d1_dropped_map = {c: grp for c, grp in raw_d1_map.items() if c in excluded_user}
    d1_map = {c: grp for c, grp in raw_d1_map.items() if c not in excluded_user}
    pinned_set = {c.upper() for c in flt.pinned_codes} | {c for c in locked_map if c not in d1_map}
    force_include_set = {c.upper() for c in flt.force_include_codes} - excluded_user
    override_set = pinned_set | force_include_set

    eff_tier2_mode: Tier2Mode = (
        "new_only"
        if (not flt.allow_retake and flt.tier2_mode in {"balanced", "prefer_new"})
        else flt.tier2_mode
    )

    earned_codes: set[str] = set()
    improvable: dict[str, tuple[Grade, int]] = {}
    non_gpa_passed: set[str] = set()
    failed_codes: set[str] = set()
    computed_earned = 0
    for code, grade in grades_by_code.items():
        kind, bonus = _grade_kind(grade, flt.retake_min_grade)
        c_obj = courses_by_code.get(code)
        c_credits = c_obj.credits if c_obj else 0
        c_groups = c_obj.groups if c_obj else ()
        c_cat = c_obj.canonical_category if c_obj else ""
        if kind in {"passed", "exempt"}:
            earned_codes.add(code)
            if not _is_non_tctl_course(c_obj):
                computed_earned += c_credits
        elif kind == "improvable":
            earned_codes.add(code)
            if not _is_non_tctl_course(c_obj):
                computed_earned += c_credits
            c_name = c_obj.name if c_obj else code
            if is_retake_eligible_course(
                code, c_name, c_credits, c_groups, canonical_category=c_cat
            ):
                improvable[code] = (grade, bonus)
            else:
                non_gpa_passed.add(code)
        elif kind == "failed":
            failed_codes.add(code)

    computed_active = sum(
        courses_by_code[c].credits
        for c in (active_set - earned_codes)
        if c in courses_by_code and not _is_non_tctl_course(courses_by_code[c])
    )
    eff_earned, _ = reconcile_earned_credits(
        workspace.earned_credits,
        computed_earned,
        total_courses=len(workspace.courses),
    )
    standing: AcademicStanding = evaluate_standing(
        earned_credits=eff_earned if eff_earned is not None else computed_earned,
        active_credits=computed_active,
        assume_current_term_passed=flt.assume_current_term_passed,
        gpa_4=workspace.gpa_4,
        gpa_10=workspace.gpa_10,
    )

    provisional_passed = active_set - earned_codes if flt.assume_current_term_passed else set()
    effective_passed = earned_codes | provisional_passed

    b23_done = any(
        is_management_b23(
            c,
            courses_by_code[c].groups if c in courses_by_code else (),
            canonical_category=(
                courses_by_code[c].canonical_category if c in courses_by_code else ""
            ),
            primary_prefixes=primary_prefixes,
        )
        for c in (effective_passed | set(d1_map))
    )

    pe_done_parts: set[int] = set()
    for c in effective_passed | set(d1_map):
        c_obj = courses_by_code.get(c)
        part = pe_part(c, c_obj.name if c_obj else "", c_obj.groups if c_obj else ())
        if part is not None:
            pe_done_parts.add(part)

    block_quotas = compute_canonical_block_quotas(
        program_enrichment, courses_by_code, primary_prefixes=primary_prefixes
    )
    block_done_credits: dict[str, int] = defaultdict(int)
    for c_done in effective_passed | set(d1_map):
        c_obj = courses_by_code.get(c_done)
        if c_obj is None or c_obj.credits <= 0:
            continue
        cat_d = c_obj.canonical_category
        if cat_d:
            block_done_credits[cat_d] += c_obj.credits

    effective_program_id_early = workspace.program_id or (
        str(program_enrichment.get("program_id") or "") if program_enrichment else ""
    )
    shared_courses_catalog = load_shared_courses(overlay=catalog_overlay)
    tctd_audit_early = audit_tctd_progress(
        block_quotas=block_quotas,
        courses_by_code=courses_by_code,
        grades=workspace.grades,
        active_codes=active_set,
        d1_codes=set(d1_map),
        shared_courses=shared_courses_catalog,
        program_enrichment=program_enrichment,
        program_id=effective_program_id_early,
        faculty_name=workspace.faculty_name,
        primary_prefixes=primary_prefixes,
        b23_done=b23_done,
        projected_tctl=standing.projected_tctl,
        assume_current_term_passed=flt.assume_current_term_passed,
    )
    block_done_credits["free_elective"] = max(
        int(block_done_credits.get("free_elective", 0)),
        int(tctd_audit_early["done"]),
    )

    elective_block_cats = {"management", "free_elective", "major_elective"}
    satisfied_elective_blocks: set[str] = {
        cat
        for cat in elective_block_cats
        if block_quotas.get(cat, 0) > 0 and block_done_credits.get(cat, 0) >= block_quotas[cat]
    }
    if b23_done:
        satisfied_elective_blocks.add("management")

    tctd_satisfied_early = bool(
        tctd_audit_early["status"] == "satisfied" or "free_elective" in satisfied_elective_blocks
    )
    enr_map_early = program_enrichment.get("courses") if program_enrichment else None
    ctdt_codes_early = (
        {str(k).strip().upper() for k in enr_map_early if str(k).strip()}
        if isinstance(enr_map_early, dict)
        else set()
    ) | {
        code_k
        for code_k, c_item in courses_by_code.items()
        if not c_item.outside_ctdt and c_item.canonical_category != "free_elective"
    }
    fe_quota_early = int(tctd_audit_early["quota"])
    fe_rem_early: int | None = int(tctd_audit_early["remaining"]) if fe_quota_early > 0 else None
    exempt_whole_school_keys = {
        str(k).strip().upper() for k in (load_tctd_curated().get("exempt_whole_school") or {})
    }
    exempt_outside_tctd_codes: set[str] = set()
    for ex_code in exempt_whole_school_keys:
        ex_obj = courses_by_code.get(ex_code)
        if ex_obj is None or not (
            ex_obj.outside_ctdt and ex_obj.canonical_category == "free_elective"
        ):
            continue
        ex_ctx = TctdStudentContext(
            program_id=effective_program_id_early,
            faculty_name=workspace.faculty_name,
            primary_prefixes=frozenset(p.strip().upper() for p in primary_prefixes if p),
            ctdt_codes=frozenset(ctdt_codes_early),
            taken_codes=frozenset((effective_passed | set(d1_map)) - {ex_code}),
            effective_passed_codes=frozenset(effective_passed),
            b23_done=b23_done,
            projected_tctl=standing.projected_tctl,
            free_elective_quota=fe_quota_early,
            free_elective_remaining=fe_rem_early,
            free_elective_satisfied=tctd_satisfied_early,
            rank_mode=flt.rank_mode,
        )
        ex_verdict = evaluate_tctd_eligibility(
            ex_code,
            ex_obj.name,
            ex_obj.credits,
            str((shared_courses_catalog.get(ex_code) or {}).get("cat") or ""),
            ctx=ex_ctx,
            strict_b23_block=True,
        )
        if ex_verdict.eligibility_kind in {"exempt", "conflict"}:
            exempt_outside_tctd_codes.add(ex_code)

    eff_cohort_year = workspace.cohort_year or (
        int(program_enrichment["cohort_year"])
        if program_enrichment and program_enrichment.get("cohort_year")
        else None
    )
    eff_faculty_id = str(program_enrichment.get("faculty_id") or "") if program_enrichment else ""
    eff_faculty_name = workspace.faculty_name or (
        str(program_enrichment.get("faculty") or "") if program_enrichment else ""
    )

    def _effective_plan_credits(c_obj: WorkspaceCourse) -> int:
        if c_obj.credits <= 0:
            return 0
        zc_tmp = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
        )
        return 0 if zc_tmp.is_zero_credit else c_obj.credits

    d1_credits_early = sum(
        _effective_plan_credits(courses_by_code[c]) for c in d1_map if c in courses_by_code
    )
    track_profile: StudentTrackProfile = resolve_student_track_profile(
        program_name=workspace.program_name,
        program_id=effective_program_id_early,
        program_code=workspace.program_code,
        faculty_id=eff_faculty_id,
        faculty_name=eff_faculty_name,
        student_class=workspace.student_class,
        detected_prefix=workspace.detected_prefix,
        allowed_prefixes=flt.allowed_prefixes,
        cohort_year=eff_cohort_year,
        course_codes=set(courses_by_code) | earned_codes | active_set | set(d1_map),
        course_names=[c.name for c in courses_by_code.values()],
        registered_d1=d1_map,
        target_semester=workspace.target_semester,
        projected_tctl=standing.projected_tctl,
        primary_prefixes=primary_prefixes,
    )
    requirements_audit_early = audit_student_requirements(
        profile=track_profile,
        courses_by_code=courses_by_code,
        earned_codes=earned_codes,
        active_codes=active_set,
        d1_codes=set(d1_map),
        assume_current_term_passed=flt.assume_current_term_passed,
        block_quotas=block_quotas,
        block_done_credits=block_done_credits,
        d1_credits=d1_credits_early,
        min_credits=flt.min_credits,
    )
    zero_credit_classes: dict[str, ZeroCreditClassification] = {}
    zero_credit_policies: dict[str, ZeroCreditSolverPolicy] = {}

    sections_by_code: dict[str, list[WorkspaceSection]] = defaultdict(list)
    for sec in workspace.sections:
        sections_by_code[sec.code.upper()].append(sec)

    unlocks_tq_sets: dict[str, set[str]] = defaultdict(set)
    unlocks_kn_sets: dict[str, set[str]] = defaultdict(set)
    for c_code, c_obj in courses_by_code.items():
        if c_code in earned_codes:
            continue
        for rule in c_obj.rules:
            req = rule.code.upper()
            if req == c_code:
                continue
            if rule.kind in {"prerequisite", "prior"}:
                unlocks_tq_sets[req].add(c_code)
            elif rule.kind == "recommended":
                unlocks_kn_sets[req].add(c_code)
    for downstream, prereq in POLITICAL_CHAIN.items():
        if downstream not in earned_codes:
            unlocks_kn_sets[prereq].add(downstream)

    unlocks_tq_by_code: dict[str, tuple[str, ...]] = {
        c_code: tuple(sorted(targets)) for c_code, targets in unlocks_tq_sets.items()
    }
    unlocks_by_code: dict[str, tuple[str, ...]] = {
        c_code: tuple(
            sorted(unlocks_tq_sets.get(c_code, set()) | unlocks_kn_sets.get(c_code, set()))
        )
        for c_code in (set(unlocks_tq_sets) | set(unlocks_kn_sets))
    }
    transitive_unlocks: dict[str, tuple[tuple[str, ...], int]] = compute_transitive_unlocks(
        unlocks_tq_sets
    )

    def _min_weekly_periods(secs: list[WorkspaceSection]) -> int:
        totals = [sum(sl.end - sl.start + 1 for sl in s.slots) for s in secs if s.slots]
        return min(totals) if totals else 0

    def _prereq_tq_ht_count(c_obj: WorkspaceCourse) -> int:
        return sum(1 for r in c_obj.rules if r.kind in {"prerequisite", "prior"})

    prefixes_cf = tuple(p.strip().casefold() for p in flt.allowed_prefixes if p.strip())
    dhnb_jp_rule = (
        resolve_dhnb_japanese_groups(
            allowed_prefixes=flt.allowed_prefixes,
            detected_prefix=workspace.detected_prefix,
            program_name=workspace.program_name,
            program_id=(
                workspace.program_id
                or (str(program_enrichment.get("program_id") or "") if program_enrichment else "")
            ),
            major_name=(str(program_enrichment.get("major") or "") if program_enrichment else ""),
            student_class=workspace.student_class,
            primary_prefixes=primary_prefixes,
        )
        if flt.enforce_dhnb_japanese_groups
        else None
    )

    def _is_english_or_non_jp_foreign_lang(c_obj: WorkspaceCourse, eff_cat: str = "") -> bool:
        code_u = c_obj.code.strip().upper()
        if is_japanese_language_course(code_u, c_obj.name, c_obj.catalog):
            return False
        cat = eff_cat or c_obj.canonical_category
        return code_u.startswith("LA") or cat == "foreign_lang"

    def _allows_prefix_fallback(c_obj: WorkspaceCourse, eff_cat: str = "") -> bool:
        if is_japanese_language_course(c_obj.code, c_obj.name, c_obj.catalog):
            return False
        zc = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=eff_cat or c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
            profile=track_profile,
        )
        if zc.bucket in {"pe", "defense", "sk_skills", "sp_oisp", "shcd", "remedial_en"}:
            return True
        if zc.bucket == "cntn_d3" and track_profile.requires_cntn_d3:
            return True
        return bool(c_obj.outside_ctdt) or _is_english_or_non_jp_foreign_lang(c_obj, eff_cat)

    def _section_allowed_for_course(c_obj: WorkspaceCourse, sec: WorkspaceSection) -> bool:
        if prefixes_cf and not sec.group.casefold().startswith(prefixes_cf):
            return False
        if dhnb_jp_rule is not None and is_japanese_language_course(
            c_obj.code, c_obj.name, c_obj.catalog
        ):
            return section_matches_dhnb_japanese_rule(sec.group, dhnb_jp_rule["allowed_groups"])
        return True

    excluded_reasons: dict[str, str] = {}
    excluded_tags: dict[str, str] = {}
    excluded_categories: dict[str, str] = {}
    assessments: dict[str, CourseAssessment] = {}

    def _exclude(c_code: str, category: str, reason: str, tag: str = "") -> None:
        excluded_reasons[c_code] = reason
        clean_tag = (tag or reason).strip()
        if len(clean_tag) > 30:
            clean_tag = clean_tag[:29].rstrip() + "…"
        excluded_tags[c_code] = clean_tag
        excluded_categories[c_code] = category

    usable_sections: dict[str, list[WorkspaceSection]] = {}
    course_sections_out: dict[str, list[dict[str, Any]]] = {}
    eligible_new_codes: list[str] = []
    friend_map = (
        _build_friend_target_map(flt.friend_targets)
        if flt.friend_match_mode != "off" and flt.friend_targets
        else {}
    )
    d1_original_sec: dict[str, WorkspaceSection | None] = {}
    d1_dropped_original_sec: dict[str, WorkspaceSection | None] = {}
    for d_code, d_grp in d1_dropped_map.items():
        d_secs = sections_by_code.get(d_code, [])
        d1_dropped_original_sec[d_code] = next(
            (s for s in d_secs if s.group == d_grp or s.label == d_grp),
            None,
        )
    d1_credits = sum(
        _effective_plan_credits(courses_by_code[c]) for c in d1_map if c in courses_by_code
    )
    lock_errors: list[str] = []
    lock_error_codes: set[str] = set()
    busy_lock_warnings: list[dict[str, str]] = []

    def _sort_open_sections_for_ui(
        c_code: str, secs: list[WorkspaceSection]
    ) -> list[WorkspaceSection]:
        cur_d1 = d1_map.get(c_code)
        return sorted(
            secs,
            key=lambda s: (
                not (cur_d1 is not None and (s.group == cur_d1 or s.label == cur_d1)),
                _section_hits_busy_slots(s, flt.custom_busy_slots),
                min((sl.day for sl in s.slots), default=9),
                min((sl.start for sl in s.slots), default=99),
                s.label,
            ),
        )

    uncounted_d1_codes: set[str] = set()
    for code, cur_grp in d1_map.items():
        if code not in courses_by_code:
            continue
        c_obj = courses_by_code[code]
        all_secs = sections_by_code.get(code, [])
        orig = next((s for s in all_secs if s.group == cur_grp or s.label == cur_grp), None)
        d1_original_sec[code] = orig
        orig_blocked = (orig is not None and _section_is_blocked(code, orig, blocked_keys)) or (
            orig is None and (code, _norm_group_key(cur_grp)) in blocked_keys
        )
        if orig_blocked:
            uncounted_d1_codes.add(code)
        allow_fallback = _allows_prefix_fallback(c_obj)
        orig_valid_jp = (
            dhnb_jp_rule is None
            or not is_japanese_language_course(c_obj.code, c_obj.name, c_obj.catalog)
            or section_matches_dhnb_japanese_rule(
                orig.group if orig is not None else cur_grp, dhnb_jp_rule["allowed_groups"]
            )
        ) and not orig_blocked
        has_prefix_match = any(_section_allowed_for_course(c_obj, s) for s in all_secs)
        all_open_d1 = [
            s
            for s in all_secs
            if not _section_is_blocked(code, s, blocked_keys)
            and (
                (orig_valid_jp and (s.group == cur_grp or s.label == cur_grp))
                or (
                    (
                        _section_allowed_for_course(c_obj, s)
                        or (allow_fallback and not has_prefix_match)
                    )
                    and (not flt.exclude_full or not s.is_full)
                )
            )
        ]
        if not all_open_d1 and orig is not None and not orig_blocked:
            all_open_d1 = [orig]
        course_sections_out[code] = [
            _serialize_course_section(
                s,
                is_d1_original=(s.group == cur_grp or s.label == cur_grp),
                hits_busy=_section_hits_busy_slots(s, flt.custom_busy_slots),
            )
            for s in _sort_open_sections_for_ui(code, all_open_d1)
        ]

        if code in locked_map:
            want_grp = locked_map[code]
            want_norm = _norm_group_key(want_grp)
            locked_hit = next(
                (
                    s
                    for s in all_open_d1
                    if s.label.upper() == want_grp or s.group.upper() == want_grp
                ),
                None,
            ) or next(
                (
                    s
                    for s in all_secs
                    if not _section_is_blocked(code, s, blocked_keys)
                    and (
                        s.label.upper() == want_grp
                        or s.group.upper() == want_grp
                        or _norm_group_key(s.label) == want_norm
                        or _norm_group_key(s.group) == want_norm
                    )
                ),
                None,
            )
            if locked_hit is not None:
                usable_sections[code] = [locked_hit]
                if _section_hits_busy_slots(locked_hit, flt.custom_busy_slots):
                    busy_lock_warnings.append(
                        {
                            "code": code,
                            "group": locked_hit.label,
                            "reason": f"{code} ({locked_hit.label}) trùng giờ bận tự đánh dấu",
                        }
                    )
            else:
                lock_errors.append(f"{code}: không tìm thấy nhóm khóa '{want_grp}'")
                lock_error_codes.add(code)
                usable_sections[code] = [orig] if (orig is not None and not orig_blocked) else []
        elif (not flt.allow_d1_edits or flt.max_d1_edits == 0) and not orig_blocked:
            usable_sections[code] = (
                [orig]
                if orig is not None
                else [WorkspaceSection(code=code, group=cur_grp, slots=())]
            )
        else:
            d1_candidates = list(all_open_d1)
            d1_pref_grp = cur_grp if orig_valid_jp else None
            if orig is None and orig_valid_jp:
                d1_candidates.append(WorkspaceSection(code=code, group=cur_grp, slots=()))
            if flt.custom_busy_slots:
                non_busy_d1 = [
                    s
                    for s in d1_candidates
                    if not _section_hits_busy_slots(s, flt.custom_busy_slots)
                ]
                if non_busy_d1:
                    d1_candidates = non_busy_d1
                    if (
                        orig is not None
                        and orig_valid_jp
                        and orig not in d1_candidates
                        and _section_hits_busy_slots(orig, flt.custom_busy_slots)
                    ):
                        d1_candidates.append(orig)
                elif orig is not None and not orig_blocked:
                    d1_candidates = [orig]
            usable_sections[code] = _dedup_identical_sections(
                code,
                d1_candidates,
                d1_pref_grp,
                preferred_group_norm=friend_map.get(code, ""),
                anchor_group_norm=anchor_map.get(code, ""),
            )

        if not usable_sections.get(code) and code not in lock_error_codes:
            if orig_blocked:
                lock_errors.append(f"{code}: tất cả nhóm lớp Đ1 đã bị đánh dấu hết chỗ")
                lock_error_codes.add(code)
            else:
                usable_sections[code] = [WorkspaceSection(code=code, group=cur_grp, slots=())]

        d1_secs_for_periods = usable_sections.get(code, []) or all_secs
        d1_weekly_periods = _min_weekly_periods(d1_secs_for_periods) if c_obj.credits > 0 else 0
        assessments[code] = assess_course(
            code,
            c_obj.name,
            c_obj.credits,
            c_obj.groups,
            is_retake=False,
            unmet_kn_codes=(),
            active_or_d1_codes=active_set | set(d1_map),
            earned_codes=earned_codes,
            mandatory_term=c_obj.mandatory_term,
            target_semester=workspace.target_semester,
            has_lab_subgroup=any("_" in s.group for s in all_secs),
            weekly_periods=d1_weekly_periods,
            unlocks_codes=unlocks_by_code.get(code, ()),
            unlocks_tq_codes=unlocks_tq_by_code.get(code, ()),
            prereq_tq_ht_count=_prereq_tq_ht_count(c_obj),
            canonical_category=c_obj.canonical_category,
            primary_prefixes=primary_prefixes,
            track_ids=track_codes_map.get(code, ()),
            is_mandatory_flag=c_obj.is_mandatory,
        )

    for code, course in sorted(courses_by_code.items()):
        if code in d1_map:
            continue
        if code in d1_dropped_map:
            _exclude(
                code,
                "user_excluded",
                f"Đã chọn hủy môn Đ1 ({d1_dropped_map[code]}) — bấm hoàn tác để giữ lại",
                "Đã chọn hủy Đ1",
            )
            continue
        if _is_noncredit_grad_condition(course):
            _exclude(
                code,
                "grad_cond",
                "Điều kiện tốt nghiệp / hoạt động sinh viên (không tính TC)",
                "ĐK tốt nghiệp · 0 TC",
            )
            continue
        if code in active_set:
            _exclude(code, "active", "Đang học trong học kỳ hiện tại", "Đang học kỳ này")
            continue
        if code in excluded_user:
            _exclude(code, "user_hidden", "Đã loại trừ theo lựa chọn của bạn", "Bạn đã ẩn môn này")
            continue

        is_retake = code in improvable
        is_failed = code in failed_codes
        is_prior_attempted = is_retake or is_failed
        if code in earned_codes and not is_retake and code not in force_include_set:
            g = grades_by_code[code]
            grade_lbl = g.letter or g.score
            if code in non_gpa_passed:
                _exclude(
                    code,
                    "completed",
                    f"Đã đạt (điểm {grade_lbl}) — môn 0 TC không tính GPA nên không xét học cải thiện",
                    "0 TC · không tính GPA",
                )
            else:
                short_grade = f"Đã đạt ({grade_lbl})"
                _exclude(
                    code,
                    "completed",
                    f"Đã đạt (điểm {grade_lbl})",
                    short_grade if len(short_grade) <= 30 else "Đã đạt",
                )
            continue
        if is_retake and eff_tier2_mode == "new_only" and code not in force_include_set:
            g = grades_by_code[code]
            _exclude(
                code,
                "completed",
                f"Đã qua ({g.letter or g.score}) — đang chọn chỉ học môn mới",
                "Đã đạt · lọc môn mới",
            )
            continue

        if (
            not is_retake
            and b23_done
            and code not in force_include_set
            and code not in exempt_outside_tctd_codes
            and is_management_b23(
                code,
                course.groups,
                canonical_category=course.canonical_category,
                primary_prefixes=primary_prefixes,
            )
        ):
            _exclude(
                code,
                "completed",
                "Đã đủ 3 TC khối Tự chọn Quản lý (B.2.3)",
                "Đã đủ khối B.2.3",
            )
            continue

        if (
            course.outside_ctdt
            and course.canonical_category == "free_elective"
            and not is_retake
            and not is_failed
            and code not in override_set
            and tctd_satisfied_early
        ):
            fe_done_lbl = int(tctd_audit_early["done"])
            fe_quota_lbl = int(tctd_audit_early["quota"])
            _exclude(
                code,
                "completed",
                f"Đã đủ {fe_done_lbl}/{fe_quota_lbl} TC khối Tự chọn tự do (TCTD) — bấm Ép vào nghiệm nếu vẫn muốn học thay thế",
                f"Đã đủ {fe_done_lbl}/{fe_quota_lbl} TC TCTD",
            )
            continue

        zc = classify_zero_credit_course(
            code,
            course.name,
            credits=course.credits,
            groups=course.groups,
            canonical_category=course.canonical_category,
            raw_catalog=course.catalog,
            profile=track_profile,
        )
        zero_credit_classes[code] = zc
        if zc.is_zero_credit and not is_retake:
            pre_policy = solver_policy_for_course(
                zc,
                profile=track_profile,
                requirements_audit=requirements_audit_early,
                zero_credit_mode=flt.zero_credit_mode,
                zero_credit_buckets=flt.zero_credit_buckets,
                is_failed_retake=is_failed,
                is_tier1=False,
                is_pinned=(code in pinned_set),
                is_force_included=(code in force_include_set),
                is_anchored=(code in anchor_map),
            )
            if pre_policy.exclude:
                _exclude(
                    code,
                    pre_policy.exclude_category,
                    pre_policy.exclude_reason,
                    pre_policy.exclude_tag,
                )
                continue

        if flt.enforce_tctl_gate and not is_prior_attempted and code not in override_set:
            gate_hit = check_tctl_gate_with_tag(
                code,
                standing,
                program_tctl_gates=program_tctl_gates,
                canonical_category=course.canonical_category,
                name=course.name,
            )
            if gate_hit:
                gate_msg, gate_tag = gate_hit
                _exclude(code, "prereq_gate", gate_msg, gate_tag)
                continue

        tq_blockers: list[str] = []
        tq_codes: list[str] = []
        unmet_kn: list[str] = []
        for rule in course.rules:
            target = rule.code.upper()
            if rule.kind in {"prerequisite", "prior"} and target not in effective_passed:
                tq_blockers.append(f"Thiếu tiên quyết (TQ) {target}")
                tq_codes.append(target)
            elif rule.kind == "recommended" and target not in earned_codes:
                unmet_kn.append(target)
        if tq_blockers and not is_prior_attempted and code not in override_set:
            tq_tag = (
                f"Thiếu TQ: {tq_codes[0]}"
                if len(tq_codes) == 1
                else f"Thiếu TQ: {tq_codes[0]} +{len(tq_codes) - 1}"
            )
            _exclude(code, "prereq_gate", "; ".join(tq_blockers), tq_tag)
            continue

        raw_secs_for_course = sections_by_code.get(code, [])
        pref_secs_for_course = [
            s for s in raw_secs_for_course if _section_allowed_for_course(course, s)
        ]
        open_secs_for_course = [
            s for s in pref_secs_for_course if not flt.exclude_full or not s.is_full
        ]
        secs_for_periods = open_secs_for_course or pref_secs_for_course or raw_secs_for_course
        min_weekly_periods = _min_weekly_periods(secs_for_periods) if course.credits > 0 else 0
        assessment = assess_course(
            code,
            course.name,
            course.credits,
            course.groups,
            is_retake=is_retake,
            unmet_kn_codes=tuple(unmet_kn),
            active_or_d1_codes=active_set | set(d1_map),
            earned_codes=earned_codes,
            mandatory_term=course.mandatory_term,
            target_semester=workspace.target_semester,
            has_lab_subgroup=any("_" in s.group for s in raw_secs_for_course),
            is_failed_retake=is_failed,
            weekly_periods=min_weekly_periods,
            unlocks_codes=unlocks_by_code.get(code, ()),
            unlocks_tq_codes=unlocks_tq_by_code.get(code, ()),
            prereq_tq_ht_count=_prereq_tq_ht_count(course),
            canonical_category=course.canonical_category,
            primary_prefixes=primary_prefixes,
            track_ids=track_codes_map.get(code, ()),
            is_mandatory_flag=course.is_mandatory,
        )
        assessments[code] = assessment

        if (
            eff_tier2_mode == "retake_only"
            and assessment.tier == 2
            and not is_retake
            and code not in override_set
        ):
            _exclude(
                code,
                "filtered",
                "Đang chọn Tầng 2 chỉ học cải thiện",
                "Đang lọc chỉ cải thiện",
            )
            continue

        if flt.exclude_projects and assessment.is_project and code not in override_set:
            _exclude(
                code,
                "filtered",
                "Môn Đồ án 1 TC (đang bật chế độ bỏ Đồ án)",
                "Đồ án 1 TC (đang ẩn)",
            )
            continue
        if (
            flt.exclude_unmet_kn_specialty
            and assessment.is_unmet_kn_specialty
            and not is_prior_attempted
            and code not in override_set
        ):
            kn_tag = (
                f"Thiếu KN: {unmet_kn[0]}"
                if len(unmet_kn) == 1
                else (
                    f"Thiếu KN: {unmet_kn[0]} +{len(unmet_kn) - 1}"
                    if unmet_kn
                    else "Thiếu kiến nghị"
                )
            )
            _exclude(
                code,
                "filtered",
                f"Chuyên ngành hổng nền (chưa học KN {', '.join(unmet_kn)})",
                kn_tag,
            )
            continue
        if (
            flt.exclude_political_skip
            and assessment.is_political_skip
            and not is_prior_attempted
            and code not in override_set
        ):
            _exclude(
                code,
                "filtered",
                f"Nhảy cóc chuỗi Chính trị (chưa học môn trước của {code})",
                "Chưa học môn CT trước",
            )
            continue
        if assessment.workload > flt.max_workload and code not in override_set:
            _exclude(
                code,
                "filtered",
                f"Độ nặng {assessment.workload}/5 vượt ngưỡng ({flt.max_workload}/5)",
                f"Nặng {assessment.workload}/5 (> {flt.max_workload}/5)",
            )
            continue
        if (
            flt.focus_track == "no_specialty"
            and assessment.specialty_groups
            and code not in override_set
        ):
            _exclude(
                code,
                "filtered",
                "Thuộc khối chuyên ngành định hướng (đang lọc Chưa khóa chuyên ngành)",
                "Lọc chưa khóa CN",
            )
            continue

        raw_secs = sections_by_code.get(code, [])
        if not raw_secs:
            _exclude(code, "no_section", "Không mở lớp trong đợt đăng ký này", "Không mở lớp")
            continue

        prefix_secs = [
            s for s in raw_secs if not prefixes_cf or s.group.casefold().startswith(prefixes_cf)
        ]
        if not prefix_secs and _allows_prefix_fallback(course, assessment.canonical_category):
            if zc.bucket == "pe":
                pe_pref_cf = track_profile.expected_pe_prefix.casefold()
                pe_preferred = [s for s in raw_secs if s.group.casefold().startswith(pe_pref_cf)]
                prefix_secs = pe_preferred or list(raw_secs)
            else:
                prefix_secs = list(raw_secs)

        if code in locked_map:
            want_grp = locked_map[code]
            want_norm = _norm_group_key(want_grp)
            locked_hit = next(
                (
                    s
                    for s in raw_secs
                    if not _section_is_blocked(code, s, blocked_keys)
                    and (s.label.upper() == want_grp or s.group.upper() == want_grp)
                ),
                None,
            ) or next(
                (
                    s
                    for s in raw_secs
                    if not _section_is_blocked(code, s, blocked_keys)
                    and (
                        _norm_group_key(s.label) == want_norm
                        or _norm_group_key(s.group) == want_norm
                    )
                ),
                None,
            )
            if locked_hit is not None:
                if dhnb_jp_rule is not None and is_japanese_language_course(
                    course.code, course.name, course.catalog
                ):
                    pref_for_ui = [
                        s
                        for s in prefix_secs
                        if section_matches_dhnb_japanese_rule(
                            s.group, dhnb_jp_rule["allowed_groups"]
                        )
                    ]
                else:
                    pref_for_ui = prefix_secs
                ui_open = [
                    s
                    for s in pref_for_ui
                    if (not flt.exclude_full or not s.is_full)
                    and not _section_is_blocked(code, s, blocked_keys)
                ]
                if locked_hit not in ui_open:
                    ui_open = [locked_hit, *ui_open]
                course_sections_out[code] = [
                    _serialize_course_section(
                        s,
                        is_d1_original=False,
                        hits_busy=_section_hits_busy_slots(s, flt.custom_busy_slots),
                    )
                    for s in _sort_open_sections_for_ui(code, ui_open)
                ]
                usable_sections[code] = [locked_hit]
                if zc.is_zero_credit:
                    zero_credit_policies[code] = solver_policy_for_course(
                        zc,
                        profile=track_profile,
                        requirements_audit=requirements_audit_early,
                        zero_credit_mode=flt.zero_credit_mode,
                        zero_credit_buckets=flt.zero_credit_buckets,
                        is_failed_retake=is_failed,
                        is_tier1=(assessment.tier == 1),
                        is_pinned=True,
                        is_force_included=(code in force_include_set),
                        is_anchored=(code in anchor_map),
                    )
                eligible_new_codes.append(code)
                if _section_hits_busy_slots(locked_hit, flt.custom_busy_slots):
                    busy_lock_warnings.append(
                        {
                            "code": code,
                            "group": locked_hit.label,
                            "reason": f"{code} ({locked_hit.label}) trùng giờ bận tự đánh dấu",
                        }
                    )
            else:
                lock_errors.append(f"{code}: không tìm thấy nhóm khóa '{want_grp}'")
                lock_error_codes.add(code)
            continue

        if not prefix_secs:
            _exclude(
                code,
                "no_section",
                f"Không có lớp thuộc nhóm {', '.join(flt.allowed_prefixes)}",
                "Ngoài khoa / nhóm",
            )
            continue
        if dhnb_jp_rule is not None and is_japanese_language_course(
            course.code, course.name, course.catalog
        ):
            pref_secs = [
                s
                for s in prefix_secs
                if section_matches_dhnb_japanese_rule(s.group, dhnb_jp_rule["allowed_groups"])
            ]
            if not pref_secs:
                _exclude(
                    code,
                    "no_section",
                    f"Không có lớp Tiếng Nhật nhóm {', '.join(dhnb_jp_rule['allowed_groups'])} "
                    f"({dhnb_jp_rule['cohort_label']})",
                    "Ngoài nhóm TN ĐHNB",
                )
                continue
        else:
            pref_secs = prefix_secs
        open_secs_unblocked = [s for s in pref_secs if not flt.exclude_full or not s.is_full]
        open_secs = [
            s for s in open_secs_unblocked if not _section_is_blocked(code, s, blocked_keys)
        ]
        if (
            not open_secs
            and course.outside_ctdt
            and len(pref_secs) < len(raw_secs)
            and not is_japanese_language_course(course.code, course.name, course.catalog)
        ):
            fb_unblocked = [s for s in raw_secs if not flt.exclude_full or not s.is_full]
            fb_open = [s for s in fb_unblocked if not _section_is_blocked(code, s, blocked_keys)]
            if fb_open:
                open_secs_unblocked = fb_unblocked
                open_secs = fb_open
        if not open_secs:
            if open_secs_unblocked:
                _exclude(
                    code,
                    "no_section",
                    "Tất cả nhóm lớp mở đã bị đánh dấu hết chỗ",
                    "Đã đánh dấu hết chỗ",
                )
            else:
                _exclude(
                    code,
                    "no_section",
                    "Tất cả lớp phù hợp đã đủ sĩ số (full)",
                    "Hết chỗ",
                )
            continue

        course_sections_out[code] = [
            _serialize_course_section(
                s,
                is_d1_original=False,
                hits_busy=_section_hits_busy_slots(s, flt.custom_busy_slots),
            )
            for s in _sort_open_sections_for_ui(code, open_secs)
        ]
        avail_secs = (
            [s for s in open_secs if not _section_hits_busy_slots(s, flt.custom_busy_slots)]
            if flt.custom_busy_slots
            else open_secs
        )
        if (
            not avail_secs
            and flt.custom_busy_slots
            and course.outside_ctdt
            and len(pref_secs) < len(raw_secs)
            and not is_japanese_language_course(course.code, course.name, course.catalog)
        ):
            fb_open_all = [
                s
                for s in raw_secs
                if (not flt.exclude_full or not s.is_full)
                and not _section_is_blocked(code, s, blocked_keys)
            ]
            fb_avail = [
                s for s in fb_open_all if not _section_hits_busy_slots(s, flt.custom_busy_slots)
            ]
            if fb_avail:
                open_secs = fb_open_all
                avail_secs = fb_avail
                course_sections_out[code] = [
                    _serialize_course_section(
                        s,
                        is_d1_original=False,
                        hits_busy=_section_hits_busy_slots(s, flt.custom_busy_slots),
                    )
                    for s in _sort_open_sections_for_ui(code, open_secs)
                ]
        if not avail_secs:
            _exclude(code, "time_conflict", "trùng giờ bận tự đánh dấu", "Trùng giờ bận")
            continue
        usable_sections[code] = _dedup_identical_sections(
            code,
            avail_secs,
            None,
            preferred_group_norm=friend_map.get(code, ""),
            anchor_group_norm=anchor_map.get(code, ""),
        )
        if zc.is_zero_credit:
            zero_credit_policies[code] = solver_policy_for_course(
                zc,
                profile=track_profile,
                requirements_audit=requirements_audit_early,
                zero_credit_mode=flt.zero_credit_mode,
                zero_credit_buckets=flt.zero_credit_buckets,
                is_failed_retake=is_failed,
                is_tier1=(assessment.tier == 1),
                is_pinned=(code in pinned_set),
                is_force_included=(code in force_include_set),
                is_anchored=(code in anchor_map),
            )
        eligible_new_codes.append(code)

    pin_errors = [
        *lock_errors,
        *(
            f"{c}: {excluded_reasons.get(c, 'không tìm thấy')}"
            for c in sorted(pinned_set)
            if c not in usable_sections and c not in d1_map and c not in lock_error_codes
        ),
    ]

    return {
        "courses_by_code": courses_by_code,
        "program_enrichment": program_enrichment,
        "matched_applicable_label": matched_applicable_label,
        "primary_prefixes": primary_prefixes,
        "track_labels": track_labels,
        "has_tracks": has_tracks,
        "grades_by_code": grades_by_code,
        "active_set": active_set,
        "d1_map": d1_map,
        "locked_map": locked_map,
        "pinned_set": pinned_set,
        "force_include_set": force_include_set,
        "eff_tier2_mode": eff_tier2_mode,
        "earned_codes": earned_codes,
        "improvable": improvable,
        "failed_codes": failed_codes,
        "standing": standing,
        "b23_done": b23_done,
        "block_quotas": block_quotas,
        "block_done_credits": block_done_credits,
        "elective_block_cats": elective_block_cats,
        "satisfied_elective_blocks": satisfied_elective_blocks,
        "tctd_audit_early": tctd_audit_early,
        "tctd_satisfied_early": tctd_satisfied_early,
        "exempt_outside_tctd_codes": exempt_outside_tctd_codes,
        "dhnb_jp_rule": dhnb_jp_rule,
        "excluded_reasons": excluded_reasons,
        "excluded_tags": excluded_tags,
        "excluded_categories": excluded_categories,
        "assessments": assessments,
        "sections_by_code": sections_by_code,
        "usable_sections": usable_sections,
        "course_sections": course_sections_out,
        "eligible_new_codes": eligible_new_codes,
        "d1_original_sec": d1_original_sec,
        "d1_dropped_map": d1_dropped_map,
        "d1_dropped_original_sec": d1_dropped_original_sec,
        "friend_map": friend_map,
        "anchor_map": anchor_map,
        "anchor_display_groups": anchor_display_groups,
        "effective_anchor_mode": effective_anchor_mode,
        "blocked_keys": blocked_keys,
        "uncounted_d1_codes": uncounted_d1_codes,
        "unlocks_by_code": unlocks_by_code,
        "unlocks_tq_by_code": unlocks_tq_by_code,
        "transitive_unlocks": transitive_unlocks,
        "d1_credits": d1_credits,
        "pin_errors": pin_errors,
        "busy_lock_warnings": busy_lock_warnings,
        "track_profile": track_profile,
        "requirements_audit_early": requirements_audit_early,
        "zero_credit_classes": zero_credit_classes,
        "zero_credit_policies": zero_credit_policies,
    }


def enumerate_cluster_variants(
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    cluster_dict: dict[str, Any],
    *,
    max_variants: int = 24,
    catalog_overlay: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Enumerate diverse, conflict-free section variants for a single solved course cluster."""
    eff_max = max(1, min(30, int(max_variants)))
    ctx = _prepare_solve_context(workspace, flt, catalog_overlay=catalog_overlay)
    courses_by_code: dict[str, WorkspaceCourse] = ctx["courses_by_code"]
    d1_map: dict[str, str] = ctx["d1_map"]
    locked_map: dict[str, str] = ctx["locked_map"]
    usable_sections: dict[str, list[WorkspaceSection]] = ctx["usable_sections"]
    assessments: dict[str, CourseAssessment] = ctx["assessments"]
    eligible_new_codes: list[str] = ctx["eligible_new_codes"]
    friend_map: dict[str, str] = ctx["friend_map"]
    solvable_codes = set(eligible_new_codes) | set(d1_map)

    d1_codes = [c for c in d1_map if c in courses_by_code]
    added_codes = [
        str(item["code"]).upper()
        for item in cluster_dict.get("added_courses", ())
        if isinstance(item, dict) and item.get("code")
    ]
    all_codes = list(dict.fromkeys([*d1_codes, *added_codes]))
    if not all_codes:
        return []

    primary_groups: dict[str, str] = {}
    for st in cluster_dict.get("steps", ()):
        if isinstance(st, dict) and st.get("code") and st.get("to_group"):
            primary_groups[str(st["code"]).upper()] = str(st["to_group"])

    # Ensure each course in cluster_dict has usable sections (including primary section if needed)
    sec_by_code_all: dict[str, list[WorkspaceSection]] = defaultdict(list)
    for sec in workspace.sections:
        sec_by_code_all[sec.code.upper()].append(sec)

    cand_secs: dict[str, list[WorkspaceSection]] = {}
    anchor_map: dict[str, str] = ctx["anchor_map"]
    anchor_display_groups: dict[str, str] = ctx["anchor_display_groups"]
    effective_anchor_mode: EffectiveAnchorMode = ctx["effective_anchor_mode"]
    blocked_keys: set[tuple[str, str]] = ctx["blocked_keys"]
    uncounted_d1_codes: set[str] = ctx["uncounted_d1_codes"]
    pinned_set: set[str] = ctx["pinned_set"]
    force_include_set: set[str] = ctx["force_include_set"]
    requested_new_codes = (pinned_set | force_include_set | set(d1_map)) - set(anchor_map)
    for code in all_codes:
        secs = list(usable_sections.get(code, ()))
        prim_grp = primary_groups.get(code, "")
        if prim_grp and not any(
            s.label.upper() == prim_grp.upper() or s.group.upper() == prim_grp.upper() for s in secs
        ):
            prim_sec = next(
                (
                    s
                    for s in sec_by_code_all.get(code, ())
                    if s.label.upper() == prim_grp.upper() or s.group.upper() == prim_grp.upper()
                ),
                None,
            )
            if (
                prim_sec is not None
                and code not in locked_map
                and not _section_is_blocked(code, prim_sec, blocked_keys)
                and not _section_hits_busy_slots(prim_sec, flt.custom_busy_slots)
            ):
                secs.insert(0, prim_sec)
        if flt.custom_busy_slots and code in d1_map and code not in locked_map and len(secs) > 1:
            prim_hit = next(
                (
                    s
                    for s in secs
                    if prim_grp
                    and (s.label.upper() == prim_grp.upper() or s.group.upper() == prim_grp.upper())
                ),
                None,
            )
            if prim_hit is not None and not _section_hits_busy_slots(
                prim_hit, flt.custom_busy_slots
            ):
                non_busy_secs = [
                    s for s in secs if not _section_hits_busy_slots(s, flt.custom_busy_slots)
                ]
                if non_busy_secs:
                    secs = non_busy_secs
        if not secs:
            return []
        anchor_grp_norm = anchor_map.get(code, "") if effective_anchor_mode != "none" else ""
        friend_grp_norm = friend_map.get(code, "")
        if (anchor_grp_norm or friend_grp_norm) and len(secs) > 1:
            secs.sort(
                key=lambda s: (
                    not (anchor_grp_norm and _section_matches_friend_group(s, anchor_grp_norm)),
                    not (friend_grp_norm and _section_matches_friend_group(s, friend_grp_norm)),
                )
            )
        cand_secs[code] = secs

    # Ensure every course in all_codes has an assessment (in case filter changed slightly)
    for code in all_codes:
        if code not in assessments and code in courses_by_code:
            c_obj = courses_by_code[code]
            assessments[code] = assess_course(
                code,
                c_obj.name,
                c_obj.credits,
                c_obj.groups,
                is_retake=(code in ctx["improvable"]),
                unmet_kn_codes=(),
                active_or_d1_codes=ctx["active_set"] | set(d1_map),
                earned_codes=ctx["earned_codes"],
                mandatory_term=c_obj.mandatory_term,
                target_semester=workspace.target_semester,
                canonical_category=c_obj.canonical_category,
                primary_prefixes=ctx["primary_prefixes"],
                is_mandatory_flag=c_obj.is_mandatory,
            )

    raw_assignments, _ = _enumerate_section_assignments(
        all_codes,
        cand_secs,
        d1_map=d1_map,
        locked_map=locked_map,
        allow_d1_edits=flt.allow_d1_edits,
        max_d1_edits=flt.max_d1_edits,
        min_gap_periods=flt.min_gap_periods,
        forbid_same_day_switch=flt.forbid_same_day_switch,
        uncounted_d1_codes=uncounted_d1_codes,
        max_raw=240,
        max_nodes=4000,
    )

    # Construct primary assignment explicitly so Variant #1 is guaranteed present
    primary_assign: dict[str, WorkspaceSection] = {}
    for code in all_codes:
        prim_grp = primary_groups.get(code, "")
        hit = next(
            (
                s
                for s in cand_secs[code]
                if prim_grp
                and (s.label.upper() == prim_grp.upper() or s.group.upper() == prim_grp.upper())
            ),
            None,
        )
        if hit is not None:
            primary_assign[code] = hit

    def _assign_sig(assign: dict[str, WorkspaceSection]) -> tuple[tuple[str, str], ...]:
        return tuple((c, assign[c].label) for c in sorted(all_codes))

    dedup_assigns: dict[tuple[tuple[str, str], ...], dict[str, WorkspaceSection]] = {}
    primary_sig: tuple[tuple[str, str], ...] | None = None
    if len(primary_assign) == len(all_codes):
        primary_sig = _assign_sig(primary_assign)
        dedup_assigns[primary_sig] = primary_assign
    for a in raw_assignments:
        sig = _assign_sig(a)
        if sig not in dedup_assigns:
            dedup_assigns[sig] = a
    if not dedup_assigns:
        return []

    has_d1 = bool(d1_map)
    eligible_overdue_count = sum(
        1
        for c in eligible_new_codes
        if not assessments[c].is_retake
        and assessments[c].tier == 1
        and courses_by_code[c].credits > 0
        and (mt := courses_by_code[c].mandatory_term) is not None
        and mt < workspace.target_semester
    )
    eligible_on_term_count = sum(
        1
        for c in eligible_new_codes
        if not assessments[c].is_retake
        and assessments[c].tier == 1
        and courses_by_code[c].credits > 0
        and (mt := courses_by_code[c].mandatory_term) is not None
        and mt == workspace.target_semester
    )
    eligible_tier1_count = sum(
        1 for c in eligible_new_codes if assessments[c].tier == 1 or assessments[c].is_failed_retake
    )
    eligible_credit_t1_count = sum(
        1 for c in eligible_new_codes if assessments[c].tier == 1 and courses_by_code[c].credits > 0
    )
    eligible_unlock_count = sum(
        1
        for c in eligible_new_codes
        if not assessments[c].is_retake and assessments[c].unlocks_codes
    )
    max_possible_credits = max(
        int(cluster_dict.get("total_credits", flt.max_credits)),
        flt.min_credits,
    )
    rank_val = int(cluster_dict.get("rank", 1))

    scored_variants: list[
        tuple[tuple[tuple[str, str], ...], dict[str, WorkspaceSection], dict[str, Any]]
    ] = []
    transitive_unlocks: dict[str, tuple[tuple[str, ...], int]] = ctx["transitive_unlocks"]
    for sig, assign in dedup_assigns.items():
        chosen_d1 = {c: assign[c] for c in d1_codes if c in assign}
        chosen_add = [
            (courses_by_code[c], assign[c], assessments[c]) for c in added_codes if c in assign
        ]
        cl_item = _build_cluster_from_assignment(
            rank_idx=rank_val,
            chosen_d1=chosen_d1,
            chosen_add=chosen_add,
            flt=flt,
            workspace=workspace,
            d1_map=d1_map,
            d1_credits=ctx["d1_credits"],
            d1_original_sec=ctx["d1_original_sec"],
            d1_dropped_map=ctx["d1_dropped_map"],
            d1_dropped_original_sec=ctx["d1_dropped_original_sec"],
            courses_by_code=courses_by_code,
            assessments=assessments,
            usable_sections=usable_sections,
            track_labels=ctx["track_labels"],
            earned_codes=ctx["earned_codes"],
            active_set=ctx["active_set"],
            grades_by_code=ctx["grades_by_code"],
            dhnb_jp_rule=ctx["dhnb_jp_rule"],
            block_quotas=ctx["block_quotas"],
            block_done_credits=ctx["block_done_credits"],
            elective_block_cats=ctx["elective_block_cats"],
            satisfied_elective_blocks=ctx["satisfied_elective_blocks"],
            transitive_unlocks=transitive_unlocks,
        )
        r_score, r_grade, r_breakdown, r_summary = score_plan_rubric(
            cl_item,
            flt,
            has_d1=has_d1,
            max_possible_credits=max_possible_credits,
            eligible_tier1_count=eligible_tier1_count,
            eligible_credit_t1_count=eligible_credit_t1_count,
            eligible_unlock_count=eligible_unlock_count,
            has_tracks=ctx["has_tracks"],
            eligible_overdue_count=eligible_overdue_count,
            eligible_on_term_count=eligible_on_term_count,
        )
        cl_item["rubric_score"] = r_score
        cl_item["rubric_grade"] = r_grade
        cl_item["rubric_breakdown"] = r_breakdown
        cl_item["rubric_summary"] = r_summary
        plan_course_groups = (
            _extract_plan_course_groups(cl_item)
            if (friend_map or (anchor_map and effective_anchor_mode != "none"))
            else {}
        )
        if friend_map:
            cl_item["friend_match"] = _compute_friend_match_stats(
                plan_course_groups,
                friend_map,
                solvable_codes,
                flt.friend_match_mode,
            )
        if anchor_map and effective_anchor_mode != "none":
            cl_item["anchor_diff"] = _compute_anchor_diff(
                plan_course_groups,
                anchor_map,
                anchor_display_groups,
                mode=effective_anchor_mode,
                requested_new_codes=requested_new_codes,
            )
        scored_variants.append((sig, assign, cl_item))

    def _variant_sort_key(
        entry: tuple[tuple[tuple[str, str], ...], dict[str, WorkspaceSection], dict[str, Any]],
    ) -> tuple[Any, ...]:
        sig, _assign, cl_item = entry
        tail = (
            -float(cl_item["rubric_score"]),
            int(cl_item["d1_edits_count"]),
            int(cl_item["idle_periods"]),
            int(cl_item["campus_switches"]),
            sig,
        )
        fm_prefix: tuple[Any, ...] = ()
        if friend_map:
            fm = cl_item.get("friend_match") or {}
            exact = int(fm.get("matched_exact_groups", 0))
            courses = int(fm.get("matched_courses", 0))
            if flt.friend_match_mode == "max_match":
                fm_prefix = (-exact, -courses)
            else:
                adj = _friend_adjusted_rubric_score(
                    float(cl_item["rubric_score"]), fm, flt.friend_match_mode
                )
                fm_prefix = (-adj, -exact, -courses)
        if anchor_map and effective_anchor_mode == "edit":
            ad = cl_item.get("anchor_diff") or {}
            return (
                len(ad.get("dropped_courses", ())),
                len(ad.get("replaced_courses", ())),
                int(ad.get("section_diff_count", len(ad.get("swapped_groups", ())))),
                -int(ad.get("kept_exact_groups", 0)),
                *fm_prefix,
                *tail,
            )
        if anchor_map and effective_anchor_mode == "backup":
            ad = cl_item.get("anchor_diff") or {}
            return (
                int(ad.get("diff_count", 999)),
                len(ad.get("dropped_courses", ())),
                -int(ad.get("kept_courses", 0)),
                -int(ad.get("kept_exact_groups", 0)),
                *fm_prefix,
                *tail,
            )
        if friend_map:
            return (*fm_prefix, *tail)
        return tail

    # Stratified diversity selection: keep primary as #1 (or highest exact friend-match / min-diff anchor),
    # then round-robin across distinct (days_signature, d1_swap_signature) buckets.
    primary_entry = next(
        (x for x in scored_variants if primary_sig is not None and x[0] == primary_sig),
        min(scored_variants, key=_variant_sort_key),
    )
    if anchor_map and effective_anchor_mode != "none":
        primary_entry = min(scored_variants, key=_variant_sort_key)
    elif friend_map:
        best_entry = min(scored_variants, key=_variant_sort_key)
        if _variant_sort_key(best_entry) < _variant_sort_key(primary_entry):
            primary_entry = best_entry
    if primary_sig is None or primary_entry[0] != primary_sig:
        primary_groups = {c: sec.label for c, sec in primary_entry[1].items()}

    others = [x for x in scored_variants if x[0] != primary_entry[0]]
    buckets: dict[
        tuple[tuple[int, ...], tuple[tuple[str, str], ...]],
        list[tuple[tuple[tuple[str, str], ...], dict[str, WorkspaceSection], dict[str, Any]]],
    ] = defaultdict(list)
    for entry in others:
        _sig, assign, cl_item = entry
        days_sig = tuple(sorted(int(d) for d in cl_item["day_schedule"]))
        d1_swap_sig = tuple(
            sorted(
                (c, assign[c].label)
                for c in d1_codes
                if assign[c].label.upper() != str(primary_groups.get(c, "")).upper()
            )
        )
        buckets[(days_sig, d1_swap_sig)].append(entry)

    for b_list in buckets.values():
        b_list.sort(key=_variant_sort_key)
    ordered_bucket_keys = sorted(buckets, key=lambda bk: _variant_sort_key(buckets[bk][0]))

    selected: list[
        tuple[tuple[tuple[str, str], ...], dict[str, WorkspaceSection], dict[str, Any]]
    ] = [primary_entry]
    round_idx = 0
    while len(selected) < eff_max:
        progressed = False
        for bk in ordered_bucket_keys:
            b_list = buckets[bk]
            if round_idx < len(b_list):
                selected.append(b_list[round_idx])
                progressed = True
                if len(selected) >= eff_max:
                    break
        if not progressed:
            break
        round_idx += 1

    total_v = len(selected)
    out: list[dict[str, Any]] = []
    for v_idx, (_sig, assign, cl_item) in enumerate(selected, start=1):
        diff_label, swapped = _compute_variant_diff_label(
            assign,
            primary_groups,
            d1_codes,
            added_codes,
            is_primary=(v_idx == 1),
            d1_edits_count=int(cl_item["d1_edits_count"]),
        )
        cl_item["variant_index"] = v_idx
        cl_item["variant_total"] = total_v
        cl_item["variant_count"] = total_v
        cl_item["diff_label"] = diff_label
        cl_item["swapped_courses"] = swapped
        out.append(cl_item)
    return out


def solve_interactive(
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    *,
    catalog_overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full HCMUT eligibility audit + ranked multi-cluster CP-SAT optimization."""
    ctx = _prepare_solve_context(workspace, flt, catalog_overlay=catalog_overlay)
    courses_by_code: dict[str, WorkspaceCourse] = ctx["courses_by_code"]
    program_enrichment: dict[str, Any] | None = ctx["program_enrichment"]
    matched_applicable_label: str = ctx["matched_applicable_label"]
    primary_prefixes: tuple[str, ...] = ctx["primary_prefixes"]
    track_labels: dict[str, str] = ctx["track_labels"]
    has_tracks: bool = ctx["has_tracks"]
    grades_by_code: dict[str, Grade] = ctx["grades_by_code"]
    active_set: set[str] = ctx["active_set"]
    d1_map: dict[str, str] = ctx["d1_map"]
    locked_map: dict[str, str] = ctx["locked_map"]
    pinned_set: set[str] = ctx["pinned_set"]
    force_include_set: set[str] = ctx["force_include_set"]
    eff_tier2_mode: Tier2Mode = ctx["eff_tier2_mode"]
    earned_codes: set[str] = ctx["earned_codes"]
    improvable: dict[str, tuple[Grade, int]] = ctx["improvable"]
    failed_codes: set[str] = ctx["failed_codes"]
    standing: AcademicStanding = ctx["standing"]
    b23_done: bool = ctx["b23_done"]
    block_quotas: dict[str, int] = ctx["block_quotas"]
    block_done_credits: dict[str, int] = ctx["block_done_credits"]
    elective_block_cats: set[str] = ctx["elective_block_cats"]
    satisfied_elective_blocks: set[str] = ctx["satisfied_elective_blocks"]
    dhnb_jp_rule: dict[str, Any] | None = ctx["dhnb_jp_rule"]
    excluded_reasons: dict[str, str] = ctx["excluded_reasons"]
    excluded_tags: dict[str, str] = ctx["excluded_tags"]
    excluded_categories: dict[str, str] = ctx["excluded_categories"]
    assessments: dict[str, CourseAssessment] = ctx["assessments"]
    sections_by_code: dict[str, list[WorkspaceSection]] = ctx["sections_by_code"]
    usable_sections: dict[str, list[WorkspaceSection]] = ctx["usable_sections"]
    course_sections_out: dict[str, list[dict[str, Any]]] = ctx["course_sections"]
    eligible_new_codes: list[str] = ctx["eligible_new_codes"]
    d1_original_sec: dict[str, WorkspaceSection | None] = ctx["d1_original_sec"]
    d1_dropped_map: dict[str, str] = ctx["d1_dropped_map"]
    d1_dropped_original_sec: dict[str, WorkspaceSection | None] = ctx["d1_dropped_original_sec"]
    friend_map: dict[str, str] = ctx["friend_map"]
    anchor_map: dict[str, str] = ctx["anchor_map"]
    anchor_display_groups: dict[str, str] = ctx["anchor_display_groups"]
    effective_anchor_mode: EffectiveAnchorMode = ctx["effective_anchor_mode"]
    requested_new_codes = (pinned_set | force_include_set | set(d1_map)) - set(anchor_map)
    uncounted_d1_codes: set[str] = ctx["uncounted_d1_codes"]
    unlocks_by_code: dict[str, tuple[str, ...]] = ctx["unlocks_by_code"]
    unlocks_tq_by_code: dict[str, tuple[str, ...]] = ctx["unlocks_tq_by_code"]
    transitive_unlocks: dict[str, tuple[tuple[str, ...], int]] = ctx["transitive_unlocks"]
    solvable_codes = set(eligible_new_codes) | set(d1_map)
    d1_credits: int = ctx["d1_credits"]
    pin_errors: list[str] = ctx["pin_errors"]
    busy_lock_warnings: list[dict[str, str]] = ctx["busy_lock_warnings"]
    track_profile: StudentTrackProfile = ctx["track_profile"]
    zero_credit_classes: dict[str, ZeroCreditClassification] = ctx["zero_credit_classes"]
    zero_credit_policies: dict[str, ZeroCreditSolverPolicy] = ctx["zero_credit_policies"]
    tctd_satisfied_early: bool = ctx["tctd_satisfied_early"]
    exempt_outside_tctd_codes: set[str] = ctx["exempt_outside_tctd_codes"]

    # Schedule-aware auto-recommendation for eligible outside-CTĐT (TCTD) courses
    def _section_fits_fixed_schedule(sec: WorkspaceSection) -> bool:
        if (flt.exclude_full and sec.is_full) or not sec.slots:
            return False
        if _section_hits_busy_slots(sec, flt.custom_busy_slots):
            return False
        needed_swaps = 0
        for d_code, d1_sec in d1_original_sec.items():
            if d1_sec is None:
                continue
            if _sections_conflict(sec, d1_sec, flt.min_gap_periods, flt.forbid_same_day_switch):
                if not flt.allow_d1_edits or flt.max_d1_edits <= 0 or d_code in locked_map:
                    return False
                alt_secs = usable_sections.get(d_code, ())
                has_compatible_alt = any(
                    alt is not d1_sec
                    and not (flt.exclude_full and alt.is_full)
                    and not _section_hits_busy_slots(alt, flt.custom_busy_slots)
                    and not _sections_conflict(
                        sec, alt, flt.min_gap_periods, flt.forbid_same_day_switch
                    )
                    for alt in alt_secs
                )
                if not has_compatible_alt:
                    return False
                needed_swaps += 1
                if needed_swaps > flt.max_d1_edits:
                    return False
        return True

    tctd_recs_by_code: dict[str, dict[str, Any]] = {}
    has_any_outside_cand = any(
        courses_by_code[c].outside_ctdt for c in eligible_new_codes if c in courses_by_code
    )
    if has_any_outside_cand:
        shared_for_rec = load_shared_courses(overlay=catalog_overlay)
        eff_prog_id_rec = workspace.program_id or (
            str(program_enrichment.get("program_id") or "") if program_enrichment else ""
        )
        enr_map_rec = program_enrichment.get("courses") if program_enrichment else None
        ctdt_codes_rec = (set(enr_map_rec.keys()) if isinstance(enr_map_rec, dict) else set()) | {
            code_k
            for code_k, c_item in courses_by_code.items()
            if not c_item.outside_ctdt and c_item.canonical_category != "free_elective"
        }
        eff_passed_rec = earned_codes | (active_set if flt.assume_current_term_passed else set())
        taken_rec = eff_passed_rec | set(d1_map)
        fe_quota_rec = int(block_quotas.get("free_elective", 0))
        fe_done_rec = int(block_done_credits.get("free_elective", 0))
        fe_rem_rec: int | None = max(0, fe_quota_rec - fe_done_rec) if fe_quota_rec > 0 else None
        fe_sat_rec = tctd_satisfied_early

        for code in eligible_new_codes:
            c_obj = courses_by_code.get(code)
            if c_obj is None or not c_obj.outside_ctdt:
                continue
            secs_for_c = usable_sections.get(code, [])
            sched_fits = any(_section_fits_fixed_schedule(s) for s in secs_for_c)
            rec_ctx = TctdStudentContext(
                program_id=eff_prog_id_rec,
                faculty_name=workspace.faculty_name,
                ctdt_codes=frozenset(ctdt_codes_rec),
                taken_codes=frozenset(taken_rec - {code}),
                effective_passed_codes=frozenset(eff_passed_rec),
                b23_done=b23_done,
                projected_tctl=standing.projected_tctl,
                free_elective_quota=fe_quota_rec,
                free_elective_remaining=fe_rem_rec,
                free_elective_satisfied=fe_sat_rec,
                rank_mode=flt.rank_mode,
            )
            tctd_recs_by_code[code] = evaluate_tctd_solver_recommendation(
                code,
                c_obj.name,
                c_obj.credits,
                str((shared_for_rec.get(code) or {}).get("cat") or ""),
                ctx=rec_ctx,
                schedule_fits=sched_fits,
            )

    def _is_overdue_mandatory(code: str) -> bool:
        c_obj = courses_by_code[code]
        a = assessments[code]
        return (
            not a.is_retake
            and a.tier == 1
            and c_obj.credits > 0
            and c_obj.mandatory_term is not None
            and c_obj.mandatory_term < workspace.target_semester
        )

    def _is_on_term_mandatory(code: str) -> bool:
        c_obj = courses_by_code[code]
        a = assessments[code]
        return (
            not a.is_retake
            and a.tier == 1
            and c_obj.credits > 0
            and c_obj.mandatory_term is not None
            and c_obj.mandatory_term == workspace.target_semester
        )

    def _is_far_future(code: str) -> bool:
        c_obj = courses_by_code[code]
        a = assessments[code]
        return (
            not a.is_retake
            and c_obj.credits > 0
            and c_obj.mandatory_term is not None
            and c_obj.mandatory_term >= workspace.target_semester + 2
        )

    # Build base CP-SAT model helper
    def _build_cp_model(
        extra_codes: list[str],
        *,
        track_days: bool = False,
    ) -> tuple[
        cp_model.CpModel,
        dict[str, cp_model.IntVar],
        dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]],
        list[cp_model.IntVar],
        list[cp_model.IntVar],
        list[cp_model.IntVar],
        dict[int, cp_model.IntVar],
    ]:
        model = cp_model.CpModel()
        take_var: dict[str, cp_model.IntVar] = {}
        sec_vars: dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]] = {}
        all_sec_entries: list[tuple[str, int, cp_model.IntVar, WorkspaceSection]] = []
        d1_edit_flags: list[cp_model.IntVar] = []

        # D1 mandatory courses
        for code, cur_grp in d1_map.items():
            secs = usable_sections.get(code, [])
            if not secs:
                continue
            orig_d1_blocked = code in uncounted_d1_codes
            c_vars = []
            for idx, s in enumerate(secs):
                v = model.new_bool_var(f"d1_{code}_{idx}")
                sec_vars[(code, idx)] = (v, s)
                all_sec_entries.append((code, idx, v, s))
                c_vars.append(v)
                if (
                    not orig_d1_blocked
                    and code not in locked_map
                    and s.group != cur_grp
                    and s.label != cur_grp
                ):
                    d1_edit_flags.append(v)
            model.add(sum(c_vars) == 1)

        if d1_edit_flags:
            model.add(sum(d1_edit_flags) <= (flt.max_d1_edits if flt.allow_d1_edits else 0))

        # Candidate new courses
        for code in extra_codes:
            secs = usable_sections[code]
            t = model.new_bool_var(f"take_{code}")
            take_var[code] = t
            c_vars = []
            for idx, s in enumerate(secs):
                v = model.new_bool_var(f"sec_{code}_{idx}")
                sec_vars[(code, idx)] = (v, s)
                all_sec_entries.append((code, idx, v, s))
                c_vars.append(v)
            model.add(sum(c_vars) == t)
            if code in pinned_set:
                model.add(t == 1)

        # Max 1 B.2.3 general management course (protects QLCN IM2xxx-4xxx major courses and exempt TCTD like IM1021!)
        b23_vars = [
            take_var[c]
            for c in extra_codes
            if c not in exempt_outside_tctd_codes
            and is_management_b23(
                c,
                courses_by_code[c].groups,
                canonical_category=courses_by_code[c].canonical_category,
                primary_prefixes=primary_prefixes,
            )
        ]
        if len(b23_vars) > 1:
            model.add(sum(b23_vars) <= 1)

        # TCTD remaining-credit cap (+1 TC tolerance for 4-TC GE1013; protects pinned/forced courses)
        fe_quota_cp = int(block_quotas.get("free_elective", 0))
        fe_done_cp = int(block_done_credits.get("free_elective", 0))
        fe_rem_cp = max(0, fe_quota_cp - fe_done_cp) if fe_quota_cp > 0 else 0
        tctd_cp_codes = [
            c
            for c in extra_codes
            if courses_by_code[c].outside_ctdt
            and courses_by_code[c].canonical_category == "free_elective"
            and not assessments[c].is_retake
            and courses_by_code[c].credits > 0
        ]
        if fe_quota_cp > 0 and fe_rem_cp > 0 and tctd_cp_codes:
            pinned_tctd_cr = sum(
                courses_by_code[c].credits
                for c in tctd_cp_codes
                if c in pinned_set or c in force_include_set
            )
            eff_tctd_cap = max(fe_rem_cp + 1, pinned_tctd_cr)
            if sum(courses_by_code[c].credits for c in tctd_cp_codes) > eff_tctd_cap:
                model.add(
                    sum(courses_by_code[c].credits * take_var[c] for c in tctd_cp_codes)
                    <= eff_tctd_cap
                )

        # Pairwise TCTD content-conflict guard (e.g. IM1021 <-> CI3289, GE1013 <-> CI1069)
        tctd_override_set = pinned_set | force_include_set
        for ca, cb in get_tctd_conflict_pairs():
            if (
                ca in take_var
                and cb in take_var
                and not (ca in tctd_override_set and cb in tctd_override_set)
            ):
                model.add_at_most_one(take_var[ca], take_var[cb])

        # Per-group zero-credit cap constraints: <= min(remaining_quota, max_per_term)
        # (protects pinned courses in the same group from spurious INFEASIBLE)
        zc_cap_groups: dict[str, list[str]] = defaultdict(list)
        zc_cap_limits: dict[str, int] = {}
        for c in extra_codes:
            pol = zero_credit_policies.get(c)
            if pol is not None and pol.cap_group_key:
                zc_cap_groups[pol.cap_group_key].append(c)
                cur_lim = zc_cap_limits.get(pol.cap_group_key)
                zc_cap_limits[pol.cap_group_key] = (
                    pol.cap_group_limit if cur_lim is None else max(cur_lim, pol.cap_group_limit)
                )
        for grp_key, grp_codes in zc_cap_groups.items():
            pinned_in_grp = sum(1 for c in grp_codes if c in pinned_set or c in force_include_set)
            eff_lim = max(zc_cap_limits.get(grp_key, 1), pinned_in_grp)
            if len(grp_codes) > eff_lim:
                model.add(sum(take_var[c] for c in grp_codes) <= eff_lim)

        # Pairwise time & campus-travel conflicts
        cell_map: dict[tuple[int, int], list[cp_model.IntVar]] = defaultdict(list)
        day_entries: dict[int, list[tuple[str, cp_model.IntVar, WorkspaceSlot]]] = defaultdict(list)
        for code, _idx, v, s in all_sec_entries:
            seen_cells: set[tuple[int, int]] = set()
            for sl in s.slots:
                for p in range(sl.start, sl.end + 1):
                    cell = (sl.day, p)
                    if cell not in seen_cells:
                        seen_cells.add(cell)
                        cell_map[cell].append(v)
                day_entries[sl.day].append((code, v, sl))

        for vs in cell_map.values():
            if len(vs) > 1:
                model.add_at_most_one(vs)

        # Campus travel gap + same-day switch flags + idle period estimation
        switch_flags: list[cp_model.IntVar] = []
        idle_vars: list[cp_model.IntVar] = []
        for day, entries in day_entries.items():
            # Pairwise travel gap conflict
            for (c1, v1, sl1), (c2, v2, sl2) in combinations(entries, 2):
                if c1 == c2:
                    continue
                if {sl1.campus, sl2.campus} == _PHYSICAL_CAMPUSES:
                    gap = max(sl1.start, sl2.start) - min(sl1.end, sl2.end) - 1
                    if gap >= 0 and (flt.forbid_same_day_switch or gap < flt.min_gap_periods):
                        model.add_at_most_one(v1, v2)

            cs1_vs = [v for _, v, sl in entries if sl.campus == "CS1"]
            cs2_vs = [v for _, v, sl in entries if sl.campus == "CS2"]
            if cs1_vs and cs2_vs:
                at1 = model.new_bool_var(f"cs1_d{day}")
                at2 = model.new_bool_var(f"cs2_d{day}")
                model.add_max_equality(at1, cs1_vs)
                model.add_max_equality(at2, cs2_vs)
                if flt.forbid_same_day_switch:
                    model.add(at1 + at2 <= 1)
                else:
                    sw = model.new_bool_var(f"sw_d{day}")
                    model.add_min_equality(sw, [at1, at2])
                    switch_flags.append(sw)

            # Idle periods on this day
            p_map: dict[int, list[cp_model.IntVar]] = defaultdict(list)
            for _, v, sl in entries:
                for p in range(sl.start, sl.end + 1):
                    p_map[p].append(v)
            if len(p_map) >= 2:
                occ = []
                for p in sorted(p_map):
                    vs = list({id(x): x for x in p_map[p]}.values())
                    if len(vs) == 1:
                        occ.append((p, vs[0]))
                    else:
                        b = model.new_bool_var(f"occ_d{day}_p{p}")
                        model.add_max_equality(b, vs)
                        occ.append((p, b))
                mn_p, mx_p = occ[0][0], occ[-1][0]
                if mx_p - mn_p >= 2:
                    st_v = model.new_int_var(mn_p, 16, f"st_d{day}")
                    en_v = model.new_int_var(0, mx_p, f"en_d{day}")
                    model.add_min_equality(st_v, [p + (16 - p) * (1 - b) for p, b in occ])
                    model.add_max_equality(en_v, [p * b for p, b in occ])
                    gap_v = model.new_int_var(0, 14, f"idle_d{day}")
                    model.add(gap_v >= en_v - st_v + 1 - sum(b for _, b in occ))
                    idle_vars.append(gap_v)

        day_used_vars: dict[int, cp_model.IntVar] = {}
        if track_days:
            for day in range(2, 8):
                day_sec_vs = list({id(v): v for _, v, _ in day_entries.get(day, ())}.values())
                if day_sec_vs:
                    used_d = model.new_bool_var(f"used_d{day}")
                    model.add_max_equality(used_d, day_sec_vs)
                    day_used_vars[day] = used_d

        return model, take_var, sec_vars, d1_edit_flags, switch_flags, idle_vars, day_used_vars

    # Solve ranked unique clusters using per-cluster optimal cuts (fast & never redundant!)
    clusters_out: list[dict[str, Any]] = []
    seen_clusters: set[tuple[str, ...]] = set()
    status_label = "OPTIMAL"

    if not pin_errors and (
        eligible_new_codes or (flt.min_credits <= d1_credits <= flt.max_credits)
    ):
        # Unified 2-Tier Objective aligned with 8 RankModes & 10-Criterion Rubric
        credit_weight = (
            110
            if flt.rank_mode == "max_credits"
            else (
                90 if flt.rank_mode == "on_track" else (55 if flt.rank_mode == "free_days" else 75)
            )
        )
        workload_penalty = (
            66
            if flt.rank_mode == "exam_safe"
            else (
                52
                if flt.rank_mode == "light_load"
                else (40 if flt.rank_mode == "gpa_boost" else 30)
            )
        )
        tight_penalty = -42 if flt.rank_mode == "keep_d1" else -28
        d1_edit_penalty = (
            -135 if flt.rank_mode == "keep_d1" else (-45 if flt.rank_mode == "free_days" else -85)
        )
        switch_penalty = -95 if flt.rank_mode in {"light_load", "free_days", "exam_safe"} else -65
        idle_penalty = -9 if flt.rank_mode in {"light_load", "free_days", "exam_safe"} else -5
        unlock_tq_w = (
            58 if flt.rank_mode == "on_track" else (48 if flt.rank_mode == "max_credits" else 30)
        )
        unlock_kn_w = max(8, round(unlock_tq_w * 0.45))

        def _build_scored_model() -> tuple[
            cp_model.CpModel,
            dict[str, cp_model.IntVar],
            dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]],
        ]:
            (
                m_out,
                t_out,
                s_out,
                m_d1_flags,
                m_sw_flags,
                m_idle_vars,
                m_day_vars,
            ) = _build_cp_model(eligible_new_codes, track_days=(flt.rank_mode == "free_days"))
            total_tc_expr = d1_credits + sum(
                (
                    0
                    if (c in zero_credit_policies or courses_by_code[c].credits <= 0)
                    else courses_by_code[c].credits
                )
                * t_out[c]
                for c in eligible_new_codes
            )
            m_out.add(total_tc_expr >= flt.min_credits)
            m_out.add(total_tc_expr <= flt.max_credits)

            # Optional cap on maximum retake courses in one term
            if flt.max_retakes is not None:
                retake_vars = [
                    t_out[c]
                    for c in eligible_new_codes
                    if assessments[c].is_retake and c not in force_include_set
                ]
                if retake_vars:
                    m_out.add(sum(retake_vars) <= flt.max_retakes)

            course_scores: list[cp_model.LinearExprT] = []
            for code in eligible_new_codes:
                c_obj = courses_by_code[code]
                a = assessments[code]
                pol = zero_credit_policies.get(code)
                if c_obj.credits == 0 or pol is not None:
                    if code in force_include_set:
                        course_scores.append(500 * t_out[code])
                    elif pol is not None:
                        if pol.allow_in_cp_sat:
                            course_scores.append(pol.cp_sat_bonus * t_out[code])
                        else:
                            m_out.add(t_out[code] == 0)
                    elif code in failed_codes or a.tier == 1:
                        course_scores.append(380 * t_out[code])
                    elif code not in pinned_set and code not in anchor_map:
                        m_out.add(t_out[code] == 0)
                    else:
                        course_scores.append(90 * t_out[code])
                    continue

                rel = focus_relevance(a, flt.focus_track)
                score = c_obj.credits * credit_weight
                score += rel * 75
                if not a.is_retake:
                    tq_u = len(a.unlocks_tq_codes)
                    kn_u = max(0, len(a.unlocks_codes) - tq_u)
                    score += unlock_tq_w * min(3, tq_u) + unlock_kn_w * min(3, kn_u)

                if a.tier == 1:
                    score += 480
                    if _is_overdue_mandatory(code):
                        score += 220 if flt.rank_mode == "on_track" else 110
                    elif _is_on_term_mandatory(code):
                        score += 110 if flt.rank_mode == "on_track" else 45
                else:
                    score += 90
                    if a.is_retake:
                        _, grade_bonus = improvable[code]
                        if flt.rank_mode == "gpa_boost":
                            score += 160 + int(c_obj.credits * grade_bonus * 0.65)
                        elif eff_tier2_mode == "prefer_retake":
                            score += 120 + grade_bonus
                        elif eff_tier2_mode == "prefer_new":
                            score += 0
                        elif eff_tier2_mode == "balanced":
                            score += grade_bonus + (
                                25 if flt.prefer_retake_over_hard_specialty else 0
                            )
                        else:
                            score += grade_bonus
                    elif eff_tier2_mode == "prefer_new" and flt.rank_mode != "gpa_boost":
                        score += 120
                    if (
                        not a.is_retake
                        and a.canonical_category in satisfied_elective_blocks
                        and code not in force_include_set
                    ):
                        score -= 110 if flt.rank_mode == "on_track" else 55
                    elif (
                        not a.is_retake
                        and code in tctd_recs_by_code
                        and code not in force_include_set
                    ):
                        score += int(tctd_recs_by_code[code].get("solver_bonus", 0))
                    if _is_far_future(code):
                        score -= 60 if flt.rank_mode == "on_track" else 20

                # Workload preference (rubric level 1..5) + anti-stacking in exam_safe
                score -= (a.workload - 1) * workload_penalty
                if flt.rank_mode == "exam_safe" and a.workload >= 4:
                    score -= 140
                # Soft KN penalty
                if a.is_unmet_kn_specialty:
                    score -= 180
                elif a.is_political_skip:
                    score -= 70
                elif not a.is_retake and any(
                    r.kind == "recommended" and r.code.upper() not in earned_codes
                    for r in c_obj.rules
                ):
                    score -= 20
                if code in force_include_set:
                    score += _FORCE_INCLUDE_BONUS
                course_scores.append(score * t_out[code])

            # Section-level tie-breakers (avoid tight seats / full seats) + soft friend/anchor bonuses
            terms: list[cp_model.LinearExprT] = list(course_scores)
            if friend_map:
                course_bonus, exact_group_bonus = _FRIEND_MATCH_WEIGHTS[flt.friend_match_mode]
                for code in eligible_new_codes:
                    if code in friend_map:
                        terms.append(course_bonus * t_out[code])
                for (code, _idx), (v, s) in s_out.items():
                    target_grp = friend_map.get(code, "")
                    if target_grp and _section_matches_friend_group(s, target_grp):
                        terms.append(exact_group_bonus * v)
            if anchor_map and effective_anchor_mode != "none":
                if effective_anchor_mode == "edit":
                    keep_course_bonus = _ANCHOR_EDIT_KEEP_COURSE_BONUS
                    extra_course_penalty = _ANCHOR_EDIT_EXTRA_COURSE_PENALTY
                    keep_section_bonus = _ANCHOR_EDIT_KEEP_SECTION_BONUS
                else:
                    keep_course_bonus = _ANCHOR_BACKUP_KEEP_COURSE_BONUS
                    extra_course_penalty = _ANCHOR_BACKUP_EXTRA_COURSE_PENALTY
                    keep_section_bonus = _ANCHOR_BACKUP_KEEP_SECTION_BONUS
                for code in eligible_new_codes:
                    if code in anchor_map:
                        terms.append(keep_course_bonus * t_out[code])
                    elif code not in pinned_set and code not in force_include_set:
                        terms.append(extra_course_penalty * t_out[code])
                for (code, _idx), (v, s) in s_out.items():
                    anchor_grp = anchor_map.get(code, "")
                    if anchor_grp and _section_matches_friend_group(s, anchor_grp):
                        terms.append(keep_section_bonus * v)
            for (code, _idx), (v, s) in s_out.items():
                if (
                    flt.custom_busy_slots
                    and code in d1_map
                    and code not in locked_map
                    and _section_hits_busy_slots(s, flt.custom_busy_slots)
                ):
                    terms.append(-50_000 * v)
                if s.is_full:
                    terms.append(-200 * v)
                elif s.is_tight:
                    terms.append(tight_penalty * v)
            for v in m_d1_flags:
                terms.append(d1_edit_penalty * v)
            for v in m_sw_flags:
                terms.append(switch_penalty * v)
            for gv in m_idle_vars:
                terms.append(idle_penalty * gv)
            if flt.rank_mode == "free_days":
                for day, used_d in m_day_vars.items():
                    terms.append((-460 if day == 7 else -380) * used_d)

            m_out.maximize(cp_model.LinearExpr.sum(terms))
            return m_out, t_out, s_out

        def _extract_solution(
            rank_idx: int,
            solver_obj: cp_model.CpSolver,
            sec_vars_map: dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]],
        ) -> dict[str, Any]:
            chosen_d1: dict[str, WorkspaceSection] = {}
            chosen_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
            for (code, _idx), (v, s) in sec_vars_map.items():
                if solver_obj.boolean_value(v):
                    if code in d1_map:
                        chosen_d1[code] = s
                    else:
                        chosen_add.append((courses_by_code[code], s, assessments[code]))
            return _build_cluster_from_assignment(
                rank_idx=rank_idx,
                chosen_d1=chosen_d1,
                chosen_add=chosen_add,
                flt=flt,
                workspace=workspace,
                d1_map=d1_map,
                d1_credits=d1_credits,
                d1_original_sec=d1_original_sec,
                d1_dropped_map=d1_dropped_map,
                d1_dropped_original_sec=d1_dropped_original_sec,
                courses_by_code=courses_by_code,
                assessments=assessments,
                usable_sections=usable_sections,
                track_labels=track_labels,
                earned_codes=earned_codes,
                active_set=active_set,
                grades_by_code=grades_by_code,
                dhnb_jp_rule=dhnb_jp_rule,
                block_quotas=block_quotas,
                block_done_credits=block_done_credits,
                elective_block_cats=elective_block_cats,
                satisfied_elective_blocks=satisfied_elective_blocks,
                transitive_unlocks=transitive_unlocks,
            )

        eligible_safe_tctd = [
            c
            for c in eligible_new_codes
            if c in tctd_recs_by_code and tctd_recs_by_code[c].get("eligible_for_auto")
        ]
        want_tctd_seed = bool(
            eligible_safe_tctd
            and not tctd_satisfied_early
            and effective_anchor_mode == "none"
            and eff_tier2_mode != "retake_only"
            and flt.max_clusters >= 8
        )
        fe_quota_seed = int(block_quotas.get("free_elective", 0))
        fe_rem_seed = (
            max(0, fe_quota_seed - int(block_done_credits.get("free_elective", 0)))
            if fe_quota_seed > 0
            else 9
        )
        tctd_reserve = min(14, max(6, flt.max_clusters // 4)) if want_tctd_seed else 0
        primary_limit = flt.max_clusters - tctd_reserve

        model, take_var, sec_vars = _build_scored_model()
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        deadline = monotonic() + flt.time_limit_seconds

        # Guaranteed diverse top clusters across target credit levels + global ranked top
        primary_exhausted = False
        for _ in range(primary_limit):
            rem = deadline - monotonic()
            if rem <= 0.05:
                status_label = "TIME_LIMIT"
                primary_exhausted = True
                break
            solver.parameters.max_time_in_seconds = rem
            st = solver.solve(model)
            if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                if not clusters_out:
                    status_label = "INFEASIBLE"
                primary_exhausted = True
                break
            chosen_codes = tuple(
                sorted(c for c in eligible_new_codes if solver.boolean_value(take_var[c]))
            )
            if chosen_codes not in seen_clusters:
                seen_clusters.add(chosen_codes)
                clusters_out.append(_extract_solution(len(clusters_out) + 1, solver, sec_vars))
            # Exact course-set no-good cut: force a distinct course cluster next iteration!
            if eligible_new_codes:
                model.add_bool_or(
                    [~take_var[c] if c in chosen_codes else take_var[c] for c in eligible_new_codes]
                )
            else:
                primary_exhausted = True
                break

        if want_tctd_seed and clusters_out and (deadline - monotonic()) > 0.15:
            safe_tctd_set = set(eligible_safe_tctd)
            have_1 = sum(
                1
                for cl_codes in seen_clusters
                if sum(1 for c in cl_codes if c in safe_tctd_set) == 1
            )
            have_2 = sum(
                1
                for cl_codes in seen_clusters
                if sum(1 for c in cl_codes if c in safe_tctd_set) >= 2
            )
            need_1 = max(0, 6 - have_1)
            need_2 = (
                max(0, 6 - have_2) if (len(eligible_safe_tctd) >= 2 and fe_rem_seed >= 6) else 0
            )
            cap_1 = (
                min(need_1, max(1, tctd_reserve - min(need_2, tctd_reserve // 2)))
                if need_2 > 0
                else need_1
            )
            seed_end = min(deadline - 0.1, monotonic() + 1.5)
            seeded_codes_new: list[tuple[str, ...]] = []

            def _seed_tctd_tier(
                target_cnt: int,
                *,
                exact: bool,
                target_new: int,
                tier_deadline: float,
            ) -> None:
                if target_new <= 0 or (tier_deadline - monotonic()) <= 0.05:
                    return
                t_model, t_take, t_secs = _build_scored_model()
                tctd_sum = cp_model.LinearExpr.sum([t_take[c] for c in eligible_safe_tctd])
                if exact:
                    t_model.add(tctd_sum == target_cnt)
                else:
                    t_model.add(tctd_sum >= target_cnt)
                for prev_codes in seen_clusters:
                    t_model.add_bool_or(
                        [~t_take[c] if c in prev_codes else t_take[c] for c in eligible_new_codes]
                    )
                t_solver = cp_model.CpSolver()
                t_solver.parameters.num_search_workers = 1
                added_here = 0
                while added_here < target_new and len(clusters_out) < flt.max_clusters:
                    t_rem = tier_deadline - monotonic()
                    if t_rem <= 0.04:
                        break
                    t_solver.parameters.max_time_in_seconds = t_rem
                    t_st = t_solver.solve(t_model)
                    if t_st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                        break
                    chosen_c = tuple(
                        sorted(c for c in eligible_new_codes if t_solver.boolean_value(t_take[c]))
                    )
                    if chosen_c not in seen_clusters:
                        seen_clusters.add(chosen_c)
                        seeded_codes_new.append(chosen_c)
                        clusters_out.append(
                            _extract_solution(len(clusters_out) + 1, t_solver, t_secs)
                        )
                        added_here += 1
                    t_model.add_bool_or(
                        [~t_take[c] if c in chosen_c else t_take[c] for c in eligible_new_codes]
                    )

            if cap_1 > 0:
                _seed_tctd_tier(
                    1,
                    exact=True,
                    target_new=cap_1,
                    tier_deadline=min(seed_end, monotonic() + 0.75),
                )
            if need_2 > 0 and (seed_end - monotonic()) > 0.08:
                _seed_tctd_tier(
                    2,
                    exact=False,
                    target_new=need_2,
                    tier_deadline=seed_end,
                )

            if (
                not primary_exhausted
                and len(clusters_out) < flt.max_clusters
                and eligible_new_codes
                and (deadline - monotonic()) > 0.1
            ):
                for s_codes in seeded_codes_new:
                    model.add_bool_or(
                        [~take_var[c] if c in s_codes else take_var[c] for c in eligible_new_codes]
                    )
                while len(clusters_out) < flt.max_clusters:
                    rem = deadline - monotonic()
                    if rem <= 0.05:
                        status_label = "TIME_LIMIT"
                        break
                    solver.parameters.max_time_in_seconds = rem
                    st = solver.solve(model)
                    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                        break
                    chosen_codes = tuple(
                        sorted(c for c in eligible_new_codes if solver.boolean_value(take_var[c]))
                    )
                    if chosen_codes not in seen_clusters:
                        seen_clusters.add(chosen_codes)
                        clusters_out.append(
                            _extract_solution(len(clusters_out) + 1, solver, sec_vars)
                        )
                    model.add_bool_or(
                        [
                            ~take_var[c] if c in chosen_codes else take_var[c]
                            for c in eligible_new_codes
                        ]
                    )
    else:
        status_label = "INFEASIBLE"

    has_d1 = bool(d1_map)
    eligible_overdue_count = sum(1 for c in eligible_new_codes if _is_overdue_mandatory(c))
    eligible_on_term_count = sum(1 for c in eligible_new_codes if _is_on_term_mandatory(c))

    if clusters_out:
        max_possible_credits = max(
            (int(cl["total_credits"]) for cl in clusters_out),
            default=flt.max_credits,
        )
        eligible_tier1_count = sum(
            1
            for c in eligible_new_codes
            if assessments[c].tier == 1 or assessments[c].is_failed_retake
        )
        eligible_credit_t1_count = sum(
            1
            for c in eligible_new_codes
            if assessments[c].tier == 1 and courses_by_code[c].credits > 0
        )
        eligible_unlock_count = sum(
            1
            for c in eligible_new_codes
            if not assessments[c].is_retake and assessments[c].unlocks_codes
        )
        for cl in clusters_out:
            r_score, r_grade, r_breakdown, r_summary = score_plan_rubric(
                cl,
                flt,
                has_d1=has_d1,
                max_possible_credits=max_possible_credits,
                eligible_tier1_count=eligible_tier1_count,
                eligible_credit_t1_count=eligible_credit_t1_count,
                eligible_unlock_count=eligible_unlock_count,
                has_tracks=has_tracks,
                eligible_overdue_count=eligible_overdue_count,
                eligible_on_term_count=eligible_on_term_count,
            )
            cl["rubric_score"] = r_score
            cl["rubric_grade"] = r_grade
            cl["rubric_breakdown"] = r_breakdown
            cl["rubric_summary"] = r_summary
            plan_cg = (
                _extract_plan_course_groups(cl)
                if (friend_map or (anchor_map and effective_anchor_mode != "none"))
                else {}
            )
            if friend_map:
                cl["friend_match"] = _compute_friend_match_stats(
                    plan_cg,
                    friend_map,
                    solvable_codes,
                    flt.friend_match_mode,
                )
            if anchor_map and effective_anchor_mode != "none":
                cl["anchor_diff"] = _compute_anchor_diff(
                    plan_cg,
                    anchor_map,
                    anchor_display_groups,
                    mode=effective_anchor_mode,
                    requested_new_codes=requested_new_codes,
                )

        def _friend_sort_prefix(c: dict[str, Any]) -> tuple[Any, ...]:
            if not friend_map:
                return ()
            fm = c.get("friend_match") or {}
            exact = int(fm.get("matched_exact_groups", 0))
            courses = int(fm.get("matched_courses", 0))
            if flt.friend_match_mode == "max_match":
                return (-exact, -courses)
            adj = _friend_adjusted_rubric_score(float(c["rubric_score"]), fm, flt.friend_match_mode)
            return (-adj, -exact, -courses)

        zc_boost_mode = flt.zero_credit_mode == "include" or (
            flt.zero_credit_mode == "auto" and bool(flt.zero_credit_buckets)
        )
        zc_target_buckets = set(flt.zero_credit_buckets)

        def _requested_zc_count(c: dict[str, Any]) -> int:
            if not zc_boost_mode:
                return 0
            cnt = 0
            for item in c["added_courses"]:
                b_id = str(item.get("zero_credit_bucket") or "").strip().lower()
                if not b_id:
                    continue
                if zc_target_buckets:
                    if b_id in zc_target_buckets:
                        cnt += 1
                else:
                    cnt += 1
            return cnt

        def _is_zero_credit_item(item: dict[str, Any]) -> bool:
            return int(item.get("credits", 0)) <= 0 or bool(
                str(item.get("zero_credit_bucket") or "").strip()
            )

        def _credit_t1_count(c: dict[str, Any]) -> int:
            return sum(
                1
                for item in c["added_courses"]
                if not _is_zero_credit_item(item)
                and (item.get("tier") == 1 or item.get("is_failed_retake"))
            )

        def _failed_zc_retake_count(c: dict[str, Any]) -> int:
            if flt.zero_credit_mode not in {"auto", "include"}:
                return 0
            return sum(
                1
                for item in c["added_courses"]
                if item.get("is_failed_retake") and _is_zero_credit_item(item)
            )

        cluster_dominating_failed_zc: dict[int, int] = {}
        if flt.zero_credit_mode in {"auto", "include"}:
            cl_metrics = [
                (
                    id(cl),
                    int(cl["total_credits"]),
                    _credit_t1_count(cl),
                    int(cl.get("overdue_taken_count", 0)),
                    _failed_zc_retake_count(cl),
                )
                for cl in clusters_out
            ]
            if any(f_cnt > 0 for _, _, _, _, f_cnt in cl_metrics):
                for cid, tc, ct1, ov, f_cnt in cl_metrics:
                    dom_max = f_cnt
                    for _, o_tc, o_ct1, o_ov, o_f in cl_metrics:
                        if o_f > dom_max and o_tc >= tc and o_ct1 >= ct1 and o_ov >= ov:
                            dom_max = o_f
                    cluster_dominating_failed_zc[cid] = dom_max

        def _cluster_sort_key(c: dict[str, Any]) -> tuple[Any, ...]:
            t1_cnt = sum(
                1 for x in c["added_courses"] if x["tier"] == 1 or x.get("is_failed_retake")
            )
            zc_cnt = _requested_zc_count(c)
            failed_zc_cnt = _failed_zc_retake_count(c)
            dropped_failed_zc = max(
                0,
                cluster_dominating_failed_zc.get(id(c), 0) - failed_zc_cnt,
            )
            eff_score = float(c["rubric_score"]) + (4.0 * min(3, zc_cnt) if zc_boost_mode else 0.0)
            base_tail = (
                -failed_zc_cnt,
                -zc_cnt,
                -t1_cnt,
                -c["total_credits"],
                c["d1_edits_count"],
                len(c["tight_warnings"]),
                c["idle_periods"],
                c["term_avg_workload"],
                c["cluster_id"],
            )
            if anchor_map and effective_anchor_mode == "edit":
                ad = c.get("anchor_diff") or {}
                return (
                    len(ad.get("dropped_courses", ())),
                    len(ad.get("replaced_courses", ())),
                    int(ad.get("section_diff_count", len(ad.get("swapped_groups", ())))),
                    -int(ad.get("kept_exact_groups", 0)),
                    *_friend_sort_prefix(c),
                    dropped_failed_zc,
                    -eff_score,
                    *base_tail,
                )
            if anchor_map and effective_anchor_mode == "backup":
                ad = c.get("anchor_diff") or {}
                return (
                    int(ad.get("diff_count", 999)),
                    len(ad.get("dropped_courses", ())),
                    -int(ad.get("kept_courses", 0)),
                    -int(ad.get("kept_exact_groups", 0)),
                    *_friend_sort_prefix(c),
                    dropped_failed_zc,
                    -eff_score,
                    *base_tail,
                )
            if friend_map:
                return (*_friend_sort_prefix(c), dropped_failed_zc, -eff_score, *base_tail)
            return (dropped_failed_zc, -eff_score, *base_tail)

        clusters_out.sort(key=_cluster_sort_key)
        d1_codes_list = [c for c in d1_map if c in courses_by_code]
        for idx, cl in enumerate(clusters_out, start=1):
            cl["rank"] = idx
            cl_codes = list(
                dict.fromkeys(
                    [*d1_codes_list, *(str(x["code"]).upper() for x in cl["added_courses"])]
                )
            )
            _, v_cnt = _enumerate_section_assignments(
                cl_codes,
                usable_sections,
                d1_map=d1_map,
                locked_map=locked_map,
                allow_d1_edits=flt.allow_d1_edits,
                max_d1_edits=flt.max_d1_edits,
                min_gap_periods=flt.min_gap_periods,
                forbid_same_day_switch=flt.forbid_same_day_switch,
                uncounted_d1_codes=uncounted_d1_codes,
                max_nodes=1200,
                count_only_cap=24,
            )
            cl["variant_count"] = max(1, v_cnt)

    # Pairwise conflict diagnostics among top relevant / pinned courses (genuine schedule clashes)
    diag_pool = sorted(
        [
            c
            for c in eligible_new_codes
            if not is_management_b23(
                c,
                courses_by_code[c].groups,
                canonical_category=courses_by_code[c].canonical_category,
                primary_prefixes=primary_prefixes,
            )
            and pe_part(c, courses_by_code[c].name, courses_by_code[c].groups) is None
            and courses_by_code[c].canonical_category != "pe"
        ],
        key=lambda c: (
            c not in pinned_set,
            -focus_relevance(assessments[c], flt.focus_track),
            -int(assessments[c].is_retake),
            assessments[c].workload,
            c,
        ),
    )[:8]

    def _diagnose_pair_conflict(c1: str, c2: str) -> tuple[str, str]:
        secs1 = usable_sections.get(c1, ())
        secs2 = usable_sections.get(c2, ())
        if not secs1 or not secs2:
            return "schedule_conflict", "Trùng khung giờ / đổi Đ1"

        has_compatible_pair = False
        overlap_slots: list[tuple[int, int, int]] = []
        has_campus_only = False
        for s1 in secs1:
            for s2 in secs2:
                pair_overlap: tuple[int, int, int] | None = None
                pair_campus = False
                for sl1 in s1.slots:
                    for sl2 in s2.slots:
                        if sl1.day != sl2.day:
                            continue
                        ov_s = max(sl1.start, sl2.start)
                        ov_e = min(sl1.end, sl2.end)
                        if ov_s <= ov_e:
                            pair_overlap = (sl1.day, ov_s, ov_e)
                            break
                        gap = ov_s - ov_e - 1
                        if {sl1.campus, sl2.campus} == _PHYSICAL_CAMPUSES and (
                            flt.forbid_same_day_switch or gap < flt.min_gap_periods
                        ):
                            pair_campus = True
                    if pair_overlap is not None:
                        break
                if pair_overlap is not None:
                    overlap_slots.append(pair_overlap)
                elif pair_campus:
                    has_campus_only = True
                else:
                    has_compatible_pair = True
                    break
            if has_compatible_pair:
                break

        if not has_compatible_pair:
            if overlap_slots:
                d_ov, s_ov, e_ov = overlap_slots[0]
                day_lbl = "CN" if d_ov == 8 else f"T{d_ov}"
                p_lbl = f"tiết {s_ov}" if s_ov == e_ov else f"tiết {s_ov}–{e_ov}"
                return "direct_overlap", f"Trùng tiết {day_lbl} ({p_lbl})"
            if has_campus_only:
                return "campus_gap", "Xung đột chuyển CS1–CS2"
            return "schedule_conflict", "Trùng khung giờ / đổi Đ1"

        if d1_map:
            if not flt.allow_d1_edits or flt.max_d1_edits == 0:
                return "d1_limit", "Trùng lịch lớp Đợt 1"
            return "d1_limit", "Vượt giới hạn đổi Đ1"
        return "schedule_conflict", "Trùng khung giờ / đổi Đ1"

    pairwise_conflicts: list[dict[str, Any]] = []
    if len(diag_pool) >= 2:
        for c1, c2 in combinations(diag_pool, 2):
            m_pair, tv_pair, _, _, _, _, _ = _build_cp_model([c1, c2])
            m_pair.add(tv_pair[c1] == 1)
            m_pair.add(tv_pair[c2] == 1)
            p_solver = cp_model.CpSolver()
            p_solver.parameters.num_search_workers = 1
            p_solver.parameters.max_time_in_seconds = 0.5
            pst = p_solver.solve(m_pair)
            if pst == cp_model.INFEASIBLE:
                cf_kind, cf_detail = _diagnose_pair_conflict(c1, c2)
                pairwise_conflicts.append(
                    {
                        "code_a": c1,
                        "name_a": courses_by_code[c1].name,
                        "code_b": c2,
                        "name_b": courses_by_code[c2].name,
                        "kind": cf_kind,
                        "detail": cf_detail,
                        "reason": (
                            f"Trùng khung tiết hoặc vượt giới hạn đổi Đ1 trong nhóm {', '.join(flt.allowed_prefixes)}"
                        ),
                    }
                )

    effective_program_id = workspace.program_id or (
        str(program_enrichment.get("program_id") or "") if program_enrichment else ""
    )
    shared_courses_catalog = load_shared_courses(overlay=catalog_overlay)
    has_open_major_electives = any(
        courses_by_code[c].canonical_category == "major_elective"
        and not courses_by_code[c].outside_ctdt
        for c in eligible_new_codes
        if c in courses_by_code
    )
    planned_extra_for_tctd = (
        tuple(c["code"] for c in clusters_out[0].get("added_courses", ())) if clusters_out else ()
    )
    tctd_audit_final = audit_tctd_progress(
        block_quotas=block_quotas,
        courses_by_code=courses_by_code,
        grades=workspace.grades,
        active_codes=active_set,
        d1_codes=set(d1_map),
        shared_courses=shared_courses_catalog,
        program_enrichment=program_enrichment,
        program_id=effective_program_id,
        faculty_name=workspace.faculty_name,
        primary_prefixes=primary_prefixes,
        b23_done=b23_done,
        projected_tctl=standing.projected_tctl,
        assume_current_term_passed=flt.assume_current_term_passed,
        has_open_major_electives=has_open_major_electives,
        planned_extra_codes=planned_extra_for_tctd,
    )
    free_elective_satisfied = (
        tctd_audit_final["status"] == "satisfied" or "free_elective" in satisfied_elective_blocks
    )
    taken_codes_for_tctd = (
        earned_codes | (active_set if flt.assume_current_term_passed else set()) | set(d1_map)
    )
    enr_course_map = program_enrichment.get("courses") if program_enrichment else None
    ctdt_codes_for_tctd = (
        set(enr_course_map.keys()) if isinstance(enr_course_map, dict) else set()
    ) | {
        code
        for code, c_item in courses_by_code.items()
        if not c_item.outside_ctdt and c_item.canonical_category != "free_elective"
    }

    def _tctd_warning_for(c_code: str, c_obj: WorkspaceCourse | None) -> dict[str, str] | None:
        if c_obj is None or not c_obj.outside_ctdt:
            return None
        return assess_tctd_warning(
            c_code,
            c_obj.name,
            outside_ctdt=True,
            canonical_category=c_obj.canonical_category,
            program_id=effective_program_id,
            b23_done=b23_done,
            free_elective_satisfied=free_elective_satisfied,
            home_category=str((shared_courses_catalog.get(c_code) or {}).get("cat") or ""),
            credits=c_obj.credits,
            taken_codes=taken_codes_for_tctd,
            ctdt_codes=ctdt_codes_for_tctd,
            faculty_name=workspace.faculty_name,
        )

    # Candidate assessment summary table for UI picker (Tier 1 Mandatory first, then Tier 2 unified)
    candidate_table = []
    for code in sorted(
        eligible_new_codes,
        key=lambda c: (
            assessments[c].tier,
            0 if (tctd_recs_by_code.get(c) or {}).get("recommended") else 1,
            -focus_relevance(assessments[c], flt.focus_track),
            assessments[c].workload,
            c,
        ),
    ):
        c_obj = courses_by_code[code]
        a = assessments[code]
        secs = usable_sections[code]
        tctd_rec = tctd_recs_by_code.get(code) or {}
        zc_cand = zero_credit_classes.get(code) or classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
            profile=track_profile,
        )
        cand_cat_short, cand_cat_full = course_catalog_label(
            c_obj.code,
            c_obj.name,
            c_obj.groups,
            c_obj.catalog,
            canonical_category=c_obj.canonical_category,
            track_labels=track_labels,
        )
        candidate_table.append(
            {
                "code": code,
                "name": c_obj.name,
                "credits": c_obj.credits,
                "catalog": cand_cat_short,
                "catalog_full": cand_cat_full,
                "tier": a.tier,
                "tier_label": a.tier_label,
                "workload": a.workload,
                "workload_label": a.workload_label,
                "workload_score": a.workload_score,
                "workload_factors": list(a.workload_factors),
                "reason": a.reason,
                "is_retake": a.is_retake,
                "is_failed_retake": a.is_failed_retake,
                "retake_grade": (
                    improvable[code][0].letter or str(improvable[code][0].score)
                    if code in improvable
                    else None
                ),
                "focus_score": focus_relevance(a, flt.focus_track),
                "specialty_groups": list(a.specialty_groups),
                "unlocks_codes": list(a.unlocks_codes),
                "unlocks_tq_codes": list(a.unlocks_tq_codes),
                "transitive_unlocks_tq_count": len(
                    transitive_unlocks.get(code.upper(), ((), 0))[0]
                ),
                "transitive_unlocks_tq_codes": list(
                    transitive_unlocks.get(code.upper(), ((), 0))[0][:12]
                ),
                "chain_depth": int(transitive_unlocks.get(code.upper(), ((), 0))[1]),
                "pinned": code in pinned_set,
                "force_included": code in force_include_set,
                "outside_ctdt": bool(c_obj.outside_ctdt),
                "tctd_warning": _tctd_warning_for(code, c_obj),
                "tctd_recommended": bool(tctd_rec.get("recommended", False)),
                "tctd_schedule_fits": bool(tctd_rec.get("schedule_fits", False)),
                "tctd_fit_score": int(tctd_rec.get("fit_score", 0)),
                "tctd_fit_tags": list(tctd_rec.get("fit_tags", ())),
                "zero_credit_bucket": zc_cand.bucket,
                "zero_credit_badge": zc_cand.bucket_label,
                "zero_credit_mandatory": bool(zc_cand.mandatory_for_profile),
                "open_sections": [
                    {
                        "group": s.label,
                        "seats": f"{s.registered}/{s.capacity}" if s.capacity is not None else "?",
                        "tight": s.is_tight,
                        "slots": ", ".join(
                            f"T{sl.day} P{sl.start}-{sl.end} ({sl.room or sl.campus})"
                            for sl in s.slots
                        ),
                    }
                    for s in secs[:5]
                ],
            }
        )

    excluded_list = []
    for code, reason in sorted(excluded_reasons.items()):
        ex_obj = courses_by_code.get(code)
        excluded_list.append(
            {
                "code": code,
                "name": ex_obj.name if ex_obj is not None else code,
                "credits": ex_obj.credits if ex_obj is not None else 0,
                "reason": reason,
                "reason_tag": excluded_tags.get(code, reason[:30]),
                "category": excluded_categories.get(code, "filtered"),
                "has_sections": bool(sections_by_code.get(code)),
                "outside_ctdt": bool(ex_obj.outside_ctdt) if ex_obj is not None else False,
                "tctd_warning": _tctd_warning_for(code, ex_obj),
            }
        )

    credit_counts: dict[str, int] = defaultdict(int)
    for cl in clusters_out:
        credit_counts[str(cl["total_credits"])] += 1

    planned_codes_for_health: set[str] = set(d1_map)
    if clusters_out:
        planned_codes_for_health.update(c["code"] for c in clusters_out[0]["added_courses"])

    curriculum_health = evaluate_curriculum_health(
        program_enrichment,
        courses_by_code,
        earned_codes=earned_codes,
        active_codes=active_set,
        planned_codes=planned_codes_for_health,
        standing=standing,
        target_semester=workspace.target_semester,
        program_name=workspace.program_name,
        faculty_name=workspace.faculty_name,
        cohort_year=workspace.cohort_year,
        primary_prefixes=primary_prefixes,
        eligible_codes=set(eligible_new_codes),
        d1_codes=set(d1_map),
        workspace_total_credits=workspace.total_credits_required,
    )
    focus_tracks = build_program_focus_tracks(
        program_enrichment,
        courses_by_code=courses_by_code,
    )
    student_profile = infer_student_registration_profile(
        program=program_enrichment,
        applicable_label=matched_applicable_label,
        courses_by_code=courses_by_code,
        assessments=assessments,
        standing=standing,
        curriculum_health=curriculum_health,
        earned_codes=earned_codes,
        active_codes=active_set,
        failed_codes=failed_codes,
        improvable=improvable,
        registered_d1=d1_map,
        section_groups=[s.group for s in workspace.sections],
        term=workspace.term,
        active_term=workspace.active_term,
        target_semester=workspace.target_semester,
        program_name=workspace.program_name,
        student_class=workspace.student_class,
        detected_prefix=workspace.detected_prefix,
        focus_tracks=focus_tracks,
    )

    d1_courses_out: list[dict[str, Any]] = []
    for code, grp in d1_map.items():
        d1_sec = d1_original_sec.get(code)
        trans_codes, chain_d = transitive_unlocks.get(code.upper(), ((), 0))
        d1_rem = (
            max(0, d1_sec.capacity - d1_sec.registered)
            if (
                d1_sec is not None and d1_sec.capacity is not None and d1_sec.registered is not None
            )
            else None
        )
        d1_courses_out.append(
            {
                "code": code,
                "name": courses_by_code[code].name,
                "credits": courses_by_code[code].credits,
                "group": grp,
                "alternatives": sum(1 for s in usable_sections.get(code, []) if s.slots),
                "unlocks_codes": list(unlocks_by_code.get(code, ())),
                "unlocks_tq_codes": list(unlocks_tq_by_code.get(code, ())),
                "transitive_unlocks_tq_count": len(trans_codes),
                "transitive_unlocks_tq_codes": list(trans_codes[:12]),
                "chain_depth": int(chain_d),
                "remaining": d1_rem,
                "capacity": d1_sec.capacity if d1_sec is not None else None,
                "tight": d1_sec.is_tight if d1_sec is not None else False,
            }
        )

    planned_courses_for_gpa: list[dict[str, Any]] = [
        {
            "code": item["code"],
            "name": item["name"],
            "credits": item["credits"],
            "source": "d1",
        }
        for item in d1_courses_out
    ]
    if clusters_out:
        for added_item in clusters_out[0].get("added_courses", ()):
            planned_courses_for_gpa.append(
                {
                    "code": added_item["code"],
                    "name": added_item["name"],
                    "credits": added_item["credits"],
                    "is_retake": bool(added_item.get("is_retake", False)),
                    "source": "plan",
                }
            )

    top_plan_courses: list[dict[str, Any]] = [
        {"code": item["code"], "credits": item["credits"]} for item in d1_courses_out
    ]
    top_plan_added_codes: set[str] = set()
    if clusters_out:
        for added_item in clusters_out[0].get("added_courses", ()):
            top_plan_courses.append({"code": added_item["code"], "credits": added_item["credits"]})
            top_plan_added_codes.add(str(added_item["code"]).upper())

    requirements_audit_final = audit_student_requirements(
        profile=track_profile,
        courses_by_code=courses_by_code,
        earned_codes=earned_codes,
        active_codes=active_set,
        d1_codes=set(d1_map),
        planned_codes=top_plan_added_codes,
        assume_current_term_passed=flt.assume_current_term_passed,
        block_quotas=block_quotas,
        block_done_credits=block_done_credits,
        plan_credits=int(clusters_out[0]["total_credits"]) if clusters_out else None,
        plan_courses=top_plan_courses if clusters_out else (),
        d1_credits=d1_credits,
        min_credits=flt.min_credits,
    )

    return {
        "status": status_label,
        "pin_errors": pin_errors,
        "busy_lock_warnings": busy_lock_warnings,
        "rank_mode": flt.rank_mode,
        "anchor_mode": effective_anchor_mode,
        "focus_tracks": focus_tracks,
        "plan_ranking_rubric": build_plan_ranking_rubric(
            flt.rank_mode, has_d1=has_d1, has_tracks=has_tracks
        ),
        "plan_ranking_modes": [{"id": k, "label": v} for k, v in PLAN_RANKING_LABELS.items()],
        "workload_rubric": list(WORKLOAD_RUBRIC),
        "workload_scale": list(WORKLOAD_SCALE),
        "curriculum_health": curriculum_health,
        "requirements_audit": requirements_audit_final,
        "student_profile": student_profile,
        "standing": {
            "earned_credits": standing.earned_credits,
            "active_credits": standing.active_credits,
            "projected_tctl": standing.projected_tctl,
            "year_level": standing.year_level,
            "unlocks_3xxx": standing.unlocks_3xxx,
            "unlocks_4xxx": standing.unlocks_4xxx,
            "gpa_4": standing.gpa_4,
            "gpa_10": standing.gpa_10,
        },
        "summary": {
            "term": workspace.term,
            "dot_dk_name": workspace.dot_dk_name,
            "program_name": workspace.program_name,
            "program_id": effective_program_id,
            "program_code": (
                workspace.program_code
                or (str(program_enrichment.get("program_code") or "") if program_enrichment else "")
            ),
            "total_credits_required": int(curriculum_health["total_credits_required"]),
            "faculty_name": (
                workspace.faculty_name
                or (program_enrichment["faculty"] if program_enrichment else "")
            ),
            "cohort_year": (
                workspace.cohort_year
                or (program_enrichment["cohort_year"] if program_enrichment else None)
            ),
            "d1_count": len(d1_map),
            "d1_credits": d1_credits,
            "eligible_count": len(eligible_new_codes),
            "excluded_count": len(excluded_list),
            "clusters_count": len(clusters_out),
            "credit_counts": dict(sorted(credit_counts.items(), key=lambda kv: -int(kv[0]))),
            "dhnb_japanese_rule": (
                {**dhnb_jp_rule, "allowed_groups": list(dhnb_jp_rule["allowed_groups"])}
                if dhnb_jp_rule
                else None
            ),
        },
        "d1_courses": d1_courses_out,
        "d1_dropped": [
            {
                "code": code,
                "name": courses_by_code[code].name if code in courses_by_code else code,
                "credits": courses_by_code[code].credits if code in courses_by_code else 0,
                "group": grp,
            }
            for code, grp in d1_dropped_map.items()
        ],
        "clusters": clusters_out,
        "total_variants_estimate": sum(int(cl.get("variant_count", 1)) for cl in clusters_out),
        "course_sections": course_sections_out,
        "candidates": candidate_table,
        "excluded": excluded_list,
        "free_elective_summary": tctd_audit_final,
        "pairwise_conflicts": pairwise_conflicts,
        "gpa_summary": build_gpa_workspace_summary(
            workspace,
            courses_by_code=courses_by_code,
            program_enrichment=program_enrichment,
            curriculum_health=curriculum_health,
            student_profile=student_profile,
            planned_courses=planned_courses_for_gpa,
        ),
    }


def _csv_safe(value: Any) -> str:
    text = str(value)
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def export_plan_detail_csv(plan: dict[str, Any], term: str) -> bytes:
    """Export one chosen plan as UTF-8 BOM Excel CSV: D2 Action Checklist + Mon-Sat Grid."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            f"KẾ HOẠCH ĐĂNG KÝ {term}",
            f"Tổng TC: {plan['total_credits']}",
            f"Đổi Đ1: {plan['d1_edits_count']}",
            f"Tiết chờ: {plan['idle_periods']}",
            f"Chuyển cơ sở: {plan['campus_switches']}",
            f"Chuyên ngành: {plan['specialty']}",
        ]
    )
    w.writerow([])
    w.writerow(["=== PHẦN 1: DANH SÁCH THAO TÁC ĐĂNG KÝ / ĐỔI NHÓM ĐỢT 2 ==="])
    w.writerow(
        [
            "Thứ tự bấm",
            "Thao tác",
            "Mã môn",
            "Tên môn học",
            "Số TC",
            "Nhóm Đ1",
            "Nhóm Đ2 đích",
            "Sĩ số",
            "Lịch học",
            "Tuần học",
            "Ghi chú",
        ]
    )
    for st in plan["steps"]:
        w.writerow(
            [
                st["step"],
                st["action"],
                st["code"],
                _csv_safe(st["name"]),
                st["credits"],
                _csv_safe(st["from_group"]),
                _csv_safe(st["to_group"]),
                _csv_safe(st["seats"]),
                _csv_safe(st["schedule"]),
                _csv_safe(st["weeks"]),
                _csv_safe(st["note"]),
            ]
        )

    w.writerow([])
    w.writerow(["=== PHẦN 2: THỜI KHÓA BIỂU LƯỚI 1 TUẦN ==="])
    has_sat = "7" in plan["day_schedule"]
    has_sun = "8" in plan["day_schedule"]
    days = list(range(2, 7)) + ([7] if has_sat else []) + ([8] if has_sun else [])
    day_headers = ["Chủ nhật" if d == 8 else f"Thứ {d}" for d in days]
    w.writerow(["Tiết", "Khung giờ", *day_headers])

    cell_text: dict[tuple[int, int], list[str]] = defaultdict(list)
    max_p = 12
    for d_str, items in plan["day_schedule"].items():
        d = int(d_str)
        for it in items:
            label = f"{it['name']} ({it['code']} - {it['group']}) | {it['room'] or it['campus']}"
            end_p = int(it["end"])
            max_p = max(max_p, end_p)
            for p in range(it["start"], end_p + 1):
                cell_text[(d, p)].append(label)

    for p in range(1, max(12, max_p) + 1):
        row_cells = [_csv_safe("\n".join(cell_text.get((d, p), ()))) for d in days]
        if p == 1 and not any(row_cells):
            continue
        w.writerow([f"Tiết {p}", PERIOD_TIMES.get(p, ""), *row_cells])

    return buf.getvalue().encode("utf-8-sig")


def export_clusters_csv(result: dict[str, Any]) -> bytes:
    """Export all ranked unique clusters with full Vietnamese course names as UTF-8 BOM CSV."""
    buf = io.StringIO()
    w = csv.writer(buf)
    clusters = result["clusters"]
    has_sat = any("7" in cl.get("day_schedule", {}) for cl in clusters)
    has_sun = any("8" in cl.get("day_schedule", {}) for cl in clusters)
    days = list(range(2, 7)) + ([7] if has_sat else []) + ([8] if has_sun else [])
    day_headers = ["Chủ nhật" if d == 8 else f"Thứ {d}" for d in days]
    w.writerow(
        [
            "Hạng",
            "Tổng TC",
            "Chuyên ngành",
            "Có cải thiện",
            "Độ nặng max",
            "Số đổi Đ1",
            "Chi tiết đổi Đ1",
            "Tiết chờ",
            "Cảnh báo KN",
            "Cảnh báo sĩ số",
            "Cụm môn thêm Đợt 2 (Tên đầy đủ)",
            *day_headers,
        ]
    )
    for cl in clusters:
        added_str = " + ".join(
            f"{c['name']} ({c['code']}, {c['credits']}TC, {c['group']})"
            for c in cl["added_courses"]
        )
        edits_str = (
            "; ".join(f"{e['name']} ({e['code']}): {e['from']}->{e['to']}" for e in cl["d1_edits"])
            if cl["d1_edits"]
            else "Giữ nguyên Đ1"
        )
        days_cols = []
        for d in days:
            items = cl["day_schedule"].get(str(d), [])
            days_cols.append(
                _csv_safe(
                    " | ".join(
                        f"P{it['start']}-{it['end']}: {it['name']} ({it['code']} {it['group']}) {it['room']}"
                        for it in items
                    )
                )
            )
        w.writerow(
            [
                cl["rank"],
                cl["total_credits"],
                cl["specialty"],
                "Có" if cl["has_retake"] else "Không",
                cl["max_workload"],
                cl["d1_edits_count"],
                _csv_safe(edits_str),
                cl["idle_periods"],
                _csv_safe("; ".join(cl["kn_warnings"]) or "Không (0 KN)"),
                _csv_safe("; ".join(cl["tight_warnings"]) or "Thoáng"),
                _csv_safe(added_str),
                *days_cols,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


def build_workspace_from_d2_capture(
    d2_parsed: dict[str, Any],
    *,
    catalog_enrichment: dict[str, dict[str, Any]],
    grades: list[Grade],
    active: list[str],
    registered_d1: dict[str, str],
    earned_credits: int,
    gpa_4: float | None = None,
    gpa_10: float | None = None,
    term: str = "HK262",
    dot_dk_name: str = "HK262_D2",
    active_term: str = "HK261",
    program_name: str = "Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
    detected_prefix: str = "A",
) -> WorkspaceData:
    """Build a sanitized WorkspaceData from a captured DKMH JSON + CTĐT enrichment."""
    courses: dict[str, WorkspaceCourse] = {}
    for code, meta in catalog_enrichment.items():
        courses[code] = WorkspaceCourse(
            code=code,
            name=str(meta["name"]),
            credits=int(meta["credits"]),
            mandatory_term=meta.get("mandatory_term"),
            groups=tuple(meta.get("groups", ())),
            rules=tuple(Rule.model_validate(r) for r in meta.get("rules", ())),
        )

    sections: list[WorkspaceSection] = []
    for raw_code, payload in d2_parsed.items():
        code = raw_code.upper()
        if code not in courses:
            raw_tc = payload.get("credits")
            tc_val = 3 if raw_tc is None or str(raw_tc).strip() == "" else int(float(raw_tc))
            courses[code] = WorkspaceCourse(
                code=code,
                name=str(payload.get("name") or code),
                credits=tc_val,
            )
        for sec in payload.get("sections", []):
            slots = []
            for sl in sec.get("slots", []):
                if sl.get("day") is None or sl.get("start") is None or sl.get("end") is None:
                    continue
                rm = str(sl.get("room") or "")
                cs_raw = str(sl.get("cs") or sl.get("campus") or "")
                wk_raw = str(sl.get("weeks") or "")
                wk_tuple = _safe_parse_week_mask(wk_raw)
                camp = detect_campus(cs_raw, rm)
                slots.append(
                    WorkspaceSlot(
                        day=int(sl["day"]),
                        start=int(sl["start"]),
                        end=int(sl["end"]),
                        room=rm,
                        campus=camp,
                        weeks=wk_tuple,
                        weeks_raw=wk_raw,
                    )
                )
            if slots:
                sections.append(
                    WorkspaceSection(
                        code=code,
                        group=str(sec["group"]),
                        subgroup=str(sec.get("subgroup") or ""),
                        registered=sec.get("registered"),
                        capacity=sec.get("capacity"),
                        action=str(sec.get("action") or ""),
                        slots=tuple(slots),
                    )
                )

    return WorkspaceData(
        term=term,
        dot_dk_name=dot_dk_name,
        active_term=active_term,
        program_name=program_name,
        detected_prefix=detected_prefix,
        target_semester=4,
        earned_credits=earned_credits,
        gpa_4=gpa_4,
        gpa_10=gpa_10,
        courses=tuple(courses.values()),
        grades=tuple(grades),
        active=tuple(active),
        registered_d1=registered_d1,
        sections=tuple(sections),
        scan_audit=ScanAudit(
            source_mode="cached_d2",
            read_only_verified=True,
            notes=("Nạp từ dữ liệu HK262_D2 đã quét chỉ đọc trước đó.",),
        ),
    )

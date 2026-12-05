"""Interactive multi-cluster CP-SAT solver, conflict analyzer, and Excel CSV exporters."""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from itertools import combinations
from time import monotonic
from typing import Any, Self

from ortools.sat.python import cp_model
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .gpa_engine import build_gpa_workspace_summary
from .hcmut_rules import (
    HCMUT_CLASS_PREFIXES,
    PLAN_RANKING_LABELS,
    PLAN_RANKING_WEIGHTS,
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
    build_plan_ranking_rubric,
    check_tctl_gate,
    course_catalog_label,
    evaluate_standing,
    focus_relevance,
    is_management_b23,
    is_retake_eligible_course,
    pe_part,
    reconcile_earned_credits,
)
from .models import Campus, Grade, Rule, Snapshot
from .tables import campus as detect_campus
from .tables import parse_week_mask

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
_PASS_LETTERS = {"A+", "A", "B+", "B"}
_EXEMPT_LETTERS = {"MT", "DT"}
_IMPROVABLE_LETTERS = {"C+", "C", "D+", "D"}
_FAIL_LETTERS = {"F", "KD", "KĐ", "RT", "CT", "V", "VT"}
_IMPROVE_WEIGHT = {"D": 40, "D+": 32, "C": 24, "C+": 14}
_RETAKE_THRESHOLDS: dict[str, set[str]] = {
    "C+": {"C+", "C", "D+", "D"},
    "C": {"C", "D+", "D"},
    "D+": {"D+", "D"},
    "D": {"D"},
}
_RETAKE_SCORE_CEILING: dict[str, float] = {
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
    scan_audit: ScanAudit = Field(default_factory=ScanAudit)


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
    tier2_mode: Tier2Mode = "balanced"
    retake_min_grade: RetakeThreshold = "C+"
    max_retakes: int | None = Field(default=None, ge=0, le=6)
    allow_retake: bool = True
    prefer_retake_over_hard_specialty: bool = False
    exclude_unmet_kn_specialty: bool = True
    exclude_political_skip: bool = True
    focus_track: FocusTrack = "data"
    max_workload: int = Field(default=3, ge=1, le=5)
    min_gap_periods: int = Field(default=2, ge=0, le=12)
    forbid_same_day_switch: bool = False
    pinned_codes: tuple[str, ...] = ()
    excluded_codes: tuple[str, ...] = ()
    rank_mode: RankMode = "balanced"
    max_clusters: int = Field(default=60, ge=5, le=200)
    time_limit_seconds: float = Field(default=8.0, gt=0.5, le=60.0)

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
    allowed_letters = _RETAKE_THRESHOLDS.get(retake_min_grade, _IMPROVABLE_LETTERS)
    score_ceil = _RETAKE_SCORE_CEILING.get(retake_min_grade, 7.0)
    if grade.letter:
        lt = grade.letter.upper()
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
    if grade.score >= 7.0:
        return "passed", 0
    if grade.score >= 4.0:
        if grade.score < score_ceil:
            return "improvable", max(10, round(40 * (7.0 - grade.score) / 3.0))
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


def _dedup_identical_sections(
    code: str, secs: list[WorkspaceSection], current_d1_group: str | None
) -> list[WorkspaceSection]:
    """Collapse exact time-duplicate sections (e.g. LA2025 A01 == A02), keeping current D1."""
    by_sig: dict[tuple[tuple[int, int, int, str], ...], list[WorkspaceSection]] = defaultdict(list)
    for s in secs:
        sig = tuple(sorted((sl.day, sl.start, sl.end, sl.campus) for sl in s.slots))
        by_sig[sig].append(s)
    kept: list[WorkspaceSection] = []
    for group_secs in by_sig.values():
        if current_d1_group:
            cur = [
                s for s in group_secs if s.group == current_d1_group or s.label == current_d1_group
            ]
            if cur:
                kept.append(cur[0])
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
) -> list[dict[str, Any]]:
    """Order D2 actions safely: non-clashing adds -> D1 swaps -> unlocked adds -> unchanged D1."""
    before_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    after_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    orig_secs = [s for s in d1_original.values() if s is not None]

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
                "note": f"Bấm giữ chỗ trước (không đụng lịch Đ1). {assess.reason}",
            }
        )
        step_no += 1

    for code, cur_grp in d1_map.items():
        chosen = d1_chosen[code]
        if chosen.group != cur_grp and chosen.label != cur_grp:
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
                    "note": f"Dùng chức năng Đổi nhóm ({cur_grp} → {chosen.label}) để mở khung giờ.",
                }
            )
            step_no += 1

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
                "note": f"Bấm ngay sau khi đổi nhóm Đ1. {assess.reason}",
            }
        )
        step_no += 1

    for code, cur_grp in d1_map.items():
        chosen = d1_chosen[code]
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
                    "note": "Không cần thao tác.",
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
                        alt_tip = f" (Gợi ý: có thể chuyển {course.name} ({course.code}) sang {cand_sec.label} [{alt_slots}] để có giờ ăn trưa.)"
                        break
                if alt_tip:
                    break
            tips.append(f"Thứ {d} học liền qua trưa (Tiết 6 → Tiết 7).{alt_tip}")
    return tips


def _rubric_grade(score: float) -> str:
    if score >= 85.0:
        return "Rất đẹp"
    if score >= 74.0:
        return "Tốt"
    if score >= 62.0:
        return "Khá"
    return "Cân nhắc"


def score_plan_rubric(
    cluster: dict[str, Any],
    flt: InteractiveFilter,
    *,
    has_d1: bool,
    max_possible_credits: int,
    eligible_tier1_count: int = 0,
    eligible_credit_t1_count: int | None = None,
    eligible_unlock_count: int | None = None,
) -> tuple[float, str, list[dict[str, Any]], str]:
    """Score one cluster on the transparent 8-criterion 100-point Plan Ranking Rubric."""
    weights = PLAN_RANKING_WEIGHTS.get(flt.rank_mode, PLAN_RANKING_WEIGHTS["balanced"])
    rubric_defs = {item["key"]: item for item in build_plan_ranking_rubric(flt.rank_mode)}

    added: list[dict[str, Any]] = list(cluster.get("added_courses", ()))
    total_credits = int(cluster.get("total_credits", 0))
    edits = int(cluster.get("d1_edits_count", 0))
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

    # 2. curriculum_unlock (W2)
    w_unlock = weights["curriculum_unlock"]
    is_cross_spec = specialty == "Liên chuyên ngành"
    has_cohesive_spec = (
        not is_cross_spec
        and specialty not in {"", "Không khóa CN"}
        and (any(bool(c.get("specialty_groups")) for c in added) or "F." in specialty)
    )
    if unlocks_total >= 3:
        unlock_ratio = 1.0
    elif unlocks_total == 2:
        unlock_ratio = 0.88
    elif unlocks_total == 1:
        unlock_ratio = 0.72
    elif eligible_unlock_count == 0:
        unlock_ratio = 0.85
    else:
        unlock_ratio = 0.45

    if is_cross_spec:
        unlock_ratio -= 0.35
    elif has_cohesive_spec:
        unlock_ratio += 0.15
    unlock_ratio = max(0.0, min(1.0, unlock_ratio))
    unlock_score = round(w_unlock * unlock_ratio, 1)

    unlock_part = (
        f"Mở khóa {unlocks_total} môn kỳ sau"
        if unlocks_total > 0
        else (
            "Kỳ này không có môn mở khóa thêm"
            if eligible_unlock_count == 0
            else "Chưa mở khóa thêm môn kỳ sau"
        )
    )
    if is_cross_spec:
        spec_part = "Phân tán Liên chuyên ngành"
    elif has_cohesive_spec:
        spec_part = f"Đồng nhất chuyên ngành {specialty}"
    else:
        spec_part = "Chưa khóa chuyên ngành F"
    unlock_detail = f"{unlock_part} · {spec_part}"

    # 3. d1_stability (W3) — strict in keep_d1; gentler for 1 safe swap in other modes
    w_d1 = weights["d1_stability"]
    strict_d1 = flt.rank_mode == "keep_d1"
    if not has_d1:
        d1_ratio = 1.0
        d1_detail = "Không có lớp Đợt 1 cần đổi"
    elif edits == 0:
        d1_ratio = 1.0
        d1_detail = "Giữ nguyên toàn bộ lớp Đợt 1"
    elif edits == 1:
        d1_ratio = 0.45 if strict_d1 else 0.72
        d1_detail = "Cần đổi 1 nhóm Đợt 1"
    elif edits == 2:
        d1_ratio = 0.15 if strict_d1 else 0.35
        d1_detail = "Cần đổi 2 nhóm Đợt 1"
    else:
        d1_ratio = 0.0
        d1_detail = f"Đổi quá nhiều lớp Đợt 1 ({edits} nhóm)"
    d1_score = round(w_d1 * d1_ratio, 1)

    # 4. workload_balance (W4) — whole-term survivability (D1 + added)
    w_work = weights["workload_balance"]
    if flt.rank_mode == "light_load" or flt.max_workload <= 2:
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
        elif avg_w < 1.35 and focus_hits == 0 and t1_hits == 0 and not has_retake:
            work_ratio -= 0.12
        if max_w > min(3, flt.max_workload):
            work_ratio -= 0.08
        work_ratio -= 0.12 * kn_cnt
        work_ratio -= 0.22 * max(0, heavy_btl_count - 2)
    work_ratio = max(0.0, min(1.0, work_ratio))
    work_score = round(w_work * work_ratio, 1)
    kn_txt = f"{kn_cnt} cảnh báo KN" if kn_cnt else "0 hổng KN"
    work_detail = f"Cả kỳ TB {term_avg_w:.1f}/5 · {heavy_btl_count} môn nặng BTL (Đ1+Đ2) · {kn_txt}"

    # 5. academic_fit (W5) — focus track, Tier-2 preference & GPA leverage
    w_fit = weights["academic_fit"]
    eff_tier2_mode: Tier2Mode = (
        "new_only" if (not flt.allow_retake and flt.tier2_mode == "balanced") else flt.tier2_mode
    )
    max_focus = max((int(c.get("focus_score", 0)) for c in added), default=0)
    core_focus_hits = sum(1 for c in added if int(c.get("focus_score", 0)) >= 3)
    retake_only_added = bool(added) and all(bool(c.get("is_retake")) for c in added)
    if eff_tier2_mode in {"prefer_new", "new_only"}:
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
        fit_ratio = 0.70 + 0.15 * min(1, t1_hits) + 0.15 * min(1, int(has_retake) + focus_hits)
        fit_detail = "Cân bằng giữa môn mới, môn nền và cải thiện"
    fit_ratio = max(0.0, min(1.0, fit_ratio))
    fit_score = round(w_fit * fit_ratio, 1)

    # 6. seat_safety (W6)
    w_seat = weights["seat_safety"]
    full_cnt = sum(1 for w in tight_warnings if "ĐÃ ĐẦY" in w)
    tight_cnt = len(tight_warnings) - full_cnt
    if full_cnt > 0:
        seat_ratio = 0.0
        seat_detail = f"Có {full_cnt} lớp đã đầy sĩ số"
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

    # 7. schedule_quality (W7)
    w_sched = weights["schedule_quality"]
    sched_ratio = max(0.0, 1.0 - 0.35 * switches - 0.18 * lunch_cnt - 0.025 * max(0, idle - 4))
    sched_score = round(w_sched * sched_ratio, 1)
    sched_parts = [
        f"{switches} ngày chuyển CS" if switches else "0 chuyển CS",
        f"{lunch_cnt} buổi liền trưa" if lunch_cnt else "nghỉ trưa thoáng",
        f"{idle} tiết chờ",
    ]
    sched_detail = " · ".join(sched_parts)

    # 8. weekly_rhythm (W8)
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
            "detail": credits_detail,
        },
        {
            "key": "curriculum_unlock",
            "label": rubric_defs["curriculum_unlock"]["label"],
            "score": unlock_score,
            "max_score": w_unlock,
            "detail": unlock_detail,
        },
        {
            "key": "d1_stability",
            "label": rubric_defs["d1_stability"]["label"],
            "score": d1_score,
            "max_score": w_d1,
            "detail": d1_detail,
        },
        {
            "key": "workload_balance",
            "label": rubric_defs["workload_balance"]["label"],
            "score": work_score,
            "max_score": w_work,
            "detail": work_detail,
        },
        {
            "key": "academic_fit",
            "label": rubric_defs["academic_fit"]["label"],
            "score": fit_score,
            "max_score": w_fit,
            "detail": fit_detail,
        },
        {
            "key": "seat_safety",
            "label": rubric_defs["seat_safety"]["label"],
            "score": seat_score,
            "max_score": w_seat,
            "detail": seat_detail,
        },
        {
            "key": "schedule_quality",
            "label": rubric_defs["schedule_quality"]["label"],
            "score": sched_score,
            "max_score": w_sched,
            "detail": sched_detail,
        },
        {
            "key": "weekly_rhythm",
            "label": rubric_defs["weekly_rhythm"]["label"],
            "score": rhythm_score,
            "max_score": w_rhythm,
            "detail": rhythm_detail,
        },
    ]

    rubric_score = round(min(100.0, sum(float(b["score"]) for b in breakdown)), 1)
    grade = _rubric_grade(rubric_score)

    summary_parts = [f"{total_credits} TC"]
    if flt.rank_mode == "free_days":
        summary_parts.append(f"Học {study_days} ngày (trống {free_weekdays})")
    elif flt.rank_mode == "gpa_boost" and gpa_lev > 0:
        summary_parts.append(f"GPA +{gpa_lev:.1f}")
    elif has_d1:
        summary_parts.append("Giữ Đ1" if edits == 0 else f"Đổi {edits} Đ1")
    else:
        summary_parts.append(f"Tải {term_avg_w:.1f}/5")
    if full_cnt > 0:
        summary_parts.append("Có lớp đầy")
    elif heavy_btl_count >= 3:
        summary_parts.append(f"{heavy_btl_count} môn nặng BTL")
    elif tight_cnt > 0:
        summary_parts.append(f"{tight_cnt} lớp sát chỗ")
    elif switches > 0:
        summary_parts.append(f"Chuyển CS {switches} ngày")
    elif unlocks_total > 0 and flt.rank_mode == "max_credits":
        summary_parts.append(f"Mở khóa {unlocks_total} môn")
    elif flt.rank_mode == "light_load" or term_avg_w <= 2.2:
        summary_parts.append("Nhẹ tải")
    else:
        summary_parts.append("Thoáng chỗ")
    summary = " · ".join(summary_parts)

    return rubric_score, grade, breakdown, summary


def solve_interactive(workspace: WorkspaceData, flt: InteractiveFilter) -> dict[str, Any]:
    """Run full HCMUT eligibility audit + ranked multi-cluster CP-SAT optimization."""
    courses_by_code = {c.code.upper(): c for c in workspace.courses}
    # Ensure any section or D1 course missing from catalog gets a fallback Course record.
    for sec in workspace.sections:
        code = sec.code.upper()
        if code not in courses_by_code:
            fallback_tc = 0 if code.startswith(("PE", "MI", "SA")) else 3
            courses_by_code[code] = WorkspaceCourse(code=code, name=code, credits=fallback_tc)
    for code in workspace.registered_d1:
        upper = code.upper()
        if upper not in courses_by_code:
            courses_by_code[upper] = WorkspaceCourse(code=upper, name=upper, credits=0)

    grades_by_code = {g.code.upper(): g for g in workspace.grades}
    active_set = {c.upper() for c in workspace.active}
    d1_map = {k.upper(): v for k, v in workspace.registered_d1.items()}
    pinned_set = {c.upper() for c in flt.pinned_codes}
    excluded_user = {c.upper() for c in flt.excluded_codes}

    eff_tier2_mode: Tier2Mode = (
        "new_only" if (not flt.allow_retake and flt.tier2_mode == "balanced") else flt.tier2_mode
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
        if kind in {"passed", "exempt"}:
            earned_codes.add(code)
            if "K" not in c_groups:
                computed_earned += c_credits
        elif kind == "improvable":
            earned_codes.add(code)
            if "K" not in c_groups:
                computed_earned += c_credits
            c_name = c_obj.name if c_obj else code
            if is_retake_eligible_course(code, c_name, c_credits, c_groups):
                improvable[code] = (grade, bonus)
            else:
                non_gpa_passed.add(code)
        elif kind == "failed":
            failed_codes.add(code)

    computed_active = sum(
        courses_by_code[c].credits
        for c in (active_set - earned_codes)
        if c in courses_by_code and "K" not in courses_by_code[c].groups
    )
    eff_earned, _ = reconcile_earned_credits(
        workspace.earned_credits, computed_earned, total_courses=0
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

    # Check whether B.2.3 (3 TC management) is already satisfied.
    b23_done = any(
        is_management_b23(c, courses_by_code[c].groups if c in courses_by_code else ())
        for c in (effective_passed | set(d1_map))
    )

    # Check which Physical Education parts (J.1 / J.2 / J.3) are already completed or registered.
    pe_done_parts: set[int] = set()
    for c in effective_passed | set(d1_map):
        c_obj = courses_by_code.get(c)
        part = pe_part(c, c_obj.name if c_obj else "", c_obj.groups if c_obj else ())
        if part is not None:
            pe_done_parts.add(part)

    sections_by_code: dict[str, list[WorkspaceSection]] = defaultdict(list)
    for sec in workspace.sections:
        sections_by_code[sec.code.upper()].append(sec)

    # Precompute downstream prerequisite/recommended unlock map (targets not yet earned)
    unlocks_sets: dict[str, set[str]] = defaultdict(set)
    for c_code, c_obj in courses_by_code.items():
        if c_code in earned_codes:
            continue
        for rule in c_obj.rules:
            if rule.kind in {"prerequisite", "prior", "recommended"}:
                req = rule.code.upper()
                if req != c_code:
                    unlocks_sets[req].add(c_code)
    for downstream, prereq in POLITICAL_CHAIN.items():
        if downstream not in earned_codes:
            unlocks_sets[prereq].add(downstream)
    unlocks_by_code: dict[str, tuple[str, ...]] = {
        c_code: tuple(sorted(targets)) for c_code, targets in unlocks_sets.items()
    }

    def _min_weekly_periods(secs: list[WorkspaceSection]) -> int:
        totals = [sum(sl.end - sl.start + 1 for sl in s.slots) for s in secs if s.slots]
        return min(totals) if totals else 0

    prefixes_cf = tuple(p.strip().casefold() for p in flt.allowed_prefixes if p.strip())

    # Audit every course
    excluded_reasons: dict[str, str] = {}
    assessments: dict[str, CourseAssessment] = {}
    usable_sections: dict[str, list[WorkspaceSection]] = {}
    eligible_new_codes: list[str] = []
    d1_original_sec: dict[str, WorkspaceSection | None] = {}
    d1_credits = sum(courses_by_code[c].credits for c in d1_map if c in courses_by_code)

    for code, cur_grp in d1_map.items():
        if code not in courses_by_code:
            continue
        all_secs = sections_by_code.get(code, [])
        orig = next((s for s in all_secs if s.group == cur_grp or s.label == cur_grp), None)
        d1_original_sec[code] = orig
        if not flt.allow_d1_edits and orig is not None:
            usable_sections[code] = [orig]
        else:
            matched = [
                s
                for s in all_secs
                if (s.group == cur_grp or s.label == cur_grp)
                or (
                    (not prefixes_cf or s.group.casefold().startswith(prefixes_cf))
                    and (not flt.exclude_full or not s.is_full)
                )
            ]
            if not matched and orig is not None:
                matched = [orig]
            usable_sections[code] = _dedup_identical_sections(code, matched, cur_grp)
        c_obj = courses_by_code[code]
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
        )

    for code, course in sorted(courses_by_code.items()):
        if code in d1_map:
            continue
        if "K" in course.groups:
            excluded_reasons[code] = "Khối K (kỹ năng/hoạt động không tính TC tốt nghiệp)"
            continue
        if code in active_set:
            excluded_reasons[code] = "Đang học trong học kỳ hiện tại"
            continue
        if code in excluded_user:
            excluded_reasons[code] = "Đã loại trừ theo lựa chọn của bạn"
            continue

        is_retake = code in improvable
        if code in earned_codes and not is_retake:
            g = grades_by_code[code]
            if code in non_gpa_passed:
                excluded_reasons[code] = (
                    f"Đã đạt (điểm {g.letter or g.score}) — môn 0 TC không tính GPA nên không xét học cải thiện"
                )
            else:
                excluded_reasons[code] = f"Đã đạt (điểm {g.letter or g.score})"
            continue
        if is_retake and eff_tier2_mode == "new_only":
            g = grades_by_code[code]
            excluded_reasons[code] = f"Đã qua ({g.letter or g.score}) — đang chọn chỉ học môn mới"
            continue

        # Check B.2.3 already satisfied
        if not is_retake and b23_done and is_management_b23(code, course.groups):
            excluded_reasons[code] = "Đã đủ 3 TC khối Tự chọn Quản lý (B.2.3)"
            continue

        # Check PE part (J.1 / J.2 / J.3) already completed (any 1 sport satisfies the whole part)
        course_pe_part = pe_part(code, course.name, course.groups)
        if (
            not is_retake
            and course_pe_part is not None
            and course_pe_part in pe_done_parts
            and code not in pinned_set
        ):
            excluded_reasons[code] = f"Đã hoàn thành Giáo dục Thể chất (Học phần {course_pe_part})"
            continue

        # Check HCMUT TCTL gate (skip for retakes or pinned)
        if flt.enforce_tctl_gate and not is_retake and code not in pinned_set:
            gate_msg = check_tctl_gate(code, standing)
            if gate_msg:
                excluded_reasons[code] = gate_msg
                continue

        # Check strict prerequisites (TQ) & recommended (KN)
        tq_blockers: list[str] = []
        unmet_kn: list[str] = []
        for rule in course.rules:
            target = rule.code.upper()
            if rule.kind in {"prerequisite", "prior"} and target not in effective_passed:
                tq_blockers.append(f"Thiếu tiên quyết (TQ) {target}")
            elif rule.kind == "recommended" and target not in earned_codes:
                unmet_kn.append(target)
        if tq_blockers and code not in pinned_set:
            excluded_reasons[code] = "; ".join(tq_blockers)
            continue

        raw_secs_for_course = sections_by_code.get(code, [])
        pref_secs_for_course = [
            s
            for s in raw_secs_for_course
            if not prefixes_cf or s.group.casefold().startswith(prefixes_cf)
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
            is_failed_retake=(code in failed_codes),
            weekly_periods=min_weekly_periods,
            unlocks_codes=unlocks_by_code.get(code, ()),
        )
        assessments[code] = assessment

        if (
            eff_tier2_mode == "retake_only"
            and assessment.tier == 2
            and not is_retake
            and code not in pinned_set
        ):
            excluded_reasons[code] = "Đang chọn Tầng 2 chỉ học cải thiện"
            continue

        if flt.exclude_projects and assessment.is_project and code not in pinned_set:
            excluded_reasons[code] = "Môn Đồ án 1 TC (đang bật chế độ bỏ Đồ án)"
            continue
        if (
            flt.exclude_unmet_kn_specialty
            and assessment.is_unmet_kn_specialty
            and code not in pinned_set
        ):
            excluded_reasons[code] = f"Chuyên ngành hổng nền (chưa học KN {', '.join(unmet_kn)})"
            continue
        if flt.exclude_political_skip and assessment.is_political_skip and code not in pinned_set:
            excluded_reasons[code] = f"Nhảy cóc chuỗi Chính trị (chưa học môn trước của {code})"
            continue
        if not is_retake and assessment.workload > flt.max_workload and code not in pinned_set:
            excluded_reasons[code] = (
                f"Độ nặng {assessment.workload}/5 vượt ngưỡng ({flt.max_workload}/5)"
            )
            continue
        if (
            flt.focus_track == "no_specialty"
            and assessment.specialty_groups
            and code not in pinned_set
        ):
            excluded_reasons[code] = "Thuộc khối chuyên ngành F (đang lọc Chưa khóa chuyên ngành)"
            continue

        # Filter live sections by prefix & capacity
        raw_secs = sections_by_code.get(code, [])
        if not raw_secs:
            excluded_reasons[code] = "Không mở lớp trong đợt đăng ký này"
            continue
        pref_secs = [
            s for s in raw_secs if not prefixes_cf or s.group.casefold().startswith(prefixes_cf)
        ]
        if not pref_secs:
            excluded_reasons[code] = f"Không có lớp thuộc nhóm {', '.join(flt.allowed_prefixes)}"
            continue
        open_secs = [s for s in pref_secs if not flt.exclude_full or not s.is_full]
        if not open_secs:
            excluded_reasons[code] = "Tất cả lớp phù hợp đã đủ sĩ số (full)"
            continue
        usable_sections[code] = _dedup_identical_sections(code, open_secs, None)
        eligible_new_codes.append(code)

    # Check if any pinned course is ineligible
    pin_errors = [
        f"{c}: {excluded_reasons.get(c, 'không tìm thấy')}"
        for c in sorted(pinned_set)
        if c not in usable_sections and c not in d1_map
    ]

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
            c_vars = []
            for idx, s in enumerate(secs):
                v = model.new_bool_var(f"d1_{code}_{idx}")
                sec_vars[(code, idx)] = (v, s)
                all_sec_entries.append((code, idx, v, s))
                c_vars.append(v)
                if s.group != cur_grp and s.label != cur_grp:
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

        # Max 1 B.2.3 management course
        b23_vars = [
            take_var[c] for c in extra_codes if is_management_b23(c, courses_by_code[c].groups)
        ]
        if len(b23_vars) > 1:
            model.add(sum(b23_vars) <= 1)

        # Max 1 Physical Education sport per part (J.1 / J.2 / J.3)
        for part in (1, 2, 3):
            pe_vars = [
                take_var[c]
                for c in extra_codes
                if pe_part(c, courses_by_code[c].name, courses_by_code[c].groups) == part
            ]
            if len(pe_vars) > 1:
                model.add(sum(pe_vars) <= 1)

        # Pairwise time & campus-travel conflicts
        cell_map: dict[tuple[int, int], list[cp_model.IntVar]] = defaultdict(list)
        day_entries: dict[int, list[tuple[str, cp_model.IntVar, WorkspaceSlot]]] = defaultdict(list)
        for code, _idx, v, s in all_sec_entries:
            for sl in s.slots:
                for p in range(sl.start, sl.end + 1):
                    cell_map[(sl.day, p)].append(v)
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
                    vs = p_map[p]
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
        (
            model,
            take_var,
            sec_vars,
            d1_edit_flags,
            switch_flags,
            idle_vars,
            day_used_vars,
        ) = _build_cp_model(eligible_new_codes, track_days=(flt.rank_mode == "free_days"))
        total_tc_expr = d1_credits + sum(
            courses_by_code[c].credits * take_var[c] for c in eligible_new_codes
        )
        model.add(total_tc_expr >= flt.min_credits)
        model.add(total_tc_expr <= flt.max_credits)

        # Optional cap on maximum retake courses in one term
        if flt.max_retakes is not None:
            retake_vars = [take_var[c] for c in eligible_new_codes if assessments[c].is_retake]
            if retake_vars:
                model.add(sum(retake_vars) <= flt.max_retakes)

        # Unified 2-Tier Objective:
        # Tier 1 Mandatory (credits > 0) > Unpassed/Failed 0-credit courses > Tier 2 (Elective & Retake).
        credit_weight = (
            110 if flt.rank_mode == "max_credits" else (55 if flt.rank_mode == "free_days" else 75)
        )
        workload_penalty = (
            52 if flt.rank_mode == "light_load" else (40 if flt.rank_mode == "gpa_boost" else 30)
        )
        tight_penalty = -42 if flt.rank_mode == "keep_d1" else -28
        d1_edit_penalty = (
            -135 if flt.rank_mode == "keep_d1" else (-45 if flt.rank_mode == "free_days" else -85)
        )
        switch_penalty = -95 if flt.rank_mode in {"light_load", "free_days"} else -65
        idle_penalty = -9 if flt.rank_mode in {"light_load", "free_days"} else -5
        unlock_w = 45 if flt.rank_mode == "max_credits" else 26

        course_scores: list[cp_model.LinearExprT] = []
        for code in eligible_new_codes:
            c_obj = courses_by_code[code]
            a = assessments[code]
            if c_obj.credits == 0:
                if code in failed_codes or a.tier == 1:
                    # Failed or mandatory 0-credit course (e.g. failed LA/PE or unpassed MI1003):
                    # prioritize right behind credit-bearing Tier-1 mandatory courses!
                    course_scores.append(380 * take_var[code])
                elif pe_part(code, c_obj.name, c_obj.groups) is not None:
                    # Uncompleted PE graduation part (already capped <= 1 per part)
                    course_scores.append(220 * take_var[code])
                elif code not in pinned_set:
                    # Unfailed 0-credit optional course: selectable via Pin, never auto-stuffed
                    model.add(take_var[code] == 0)
                else:
                    course_scores.append(90 * take_var[code])
                continue

            rel = focus_relevance(a, flt.focus_track)
            score = c_obj.credits * credit_weight  # Credit-weighted base (beats trivial 1-TC spam!)
            score += rel * 75
            if not a.is_retake and a.unlocks_codes:
                score += unlock_w * min(3, len(a.unlocks_codes))

            if a.tier == 1:
                score += 480  # Tier 1: Credit-bearing mandatory courses always lead (~600-720+ pts)
            else:
                # Tier 2: Non-mandatory electives and retakes share the exact same tier!
                score += 90
                if a.is_retake:
                    _, grade_bonus = improvable[code]
                    if flt.rank_mode == "gpa_boost" and eff_tier2_mode != "prefer_new":
                        score += 160 + int(c_obj.credits * grade_bonus * 0.65)
                    elif eff_tier2_mode == "prefer_retake":
                        score += 120 + grade_bonus
                    elif eff_tier2_mode == "prefer_new":
                        score += 0
                    elif eff_tier2_mode == "balanced":
                        # Equal tier: gentle bonus only for lower grades (or legacy prefer flag)
                        score += grade_bonus + (25 if flt.prefer_retake_over_hard_specialty else 0)
                    else:
                        score += grade_bonus
                elif eff_tier2_mode == "prefer_new":
                    score += 120

            # Light workload preference (rubric level 1..5)
            score -= (a.workload - 1) * workload_penalty
            # Soft KN penalty
            if a.is_unmet_kn_specialty:
                score -= 180
            elif a.is_political_skip:
                score -= 70
            elif any(
                r.kind == "recommended" and r.code.upper() not in earned_codes for r in c_obj.rules
            ):
                score -= 20
            course_scores.append(score * take_var[code])

        # Section-level tie-breakers (avoid tight seats / full seats)
        terms: list[cp_model.LinearExprT] = list(course_scores)
        for v, s in sec_vars.values():
            if s.is_full:
                terms.append(-200 * v)
            elif s.is_tight:
                terms.append(tight_penalty * v)
        for v in d1_edit_flags:
            terms.append(d1_edit_penalty * v)
        for v in switch_flags:
            terms.append(switch_penalty * v)
        for gv in idle_vars:
            terms.append(idle_penalty * gv)
        if flt.rank_mode == "free_days":
            for day, used_d in day_used_vars.items():
                terms.append((-460 if day == 7 else -380) * used_d)

        model.maximize(cp_model.LinearExpr.sum(terms))

        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        deadline = monotonic() + flt.time_limit_seconds

        def _extract_solution(rank_idx: int) -> dict[str, Any]:
            chosen_d1: dict[str, WorkspaceSection] = {}
            chosen_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
            for (code, _idx), (v, s) in sec_vars.items():
                if solver.boolean_value(v):
                    if code in d1_map:
                        chosen_d1[code] = s
                    else:
                        chosen_add.append((courses_by_code[code], s, assessments[code]))

            chosen_add.sort(
                key=lambda x: (
                    -focus_relevance(x[2], flt.focus_track),
                    -int(x[2].is_retake),
                    x[2].workload,
                    x[0].code,
                )
            )
            all_chosen = [(courses_by_code[c], chosen_d1[c]) for c in d1_map if c in chosen_d1] + [
                (c, s) for c, s, _ in chosen_add
            ]

            # Build Mon-Sun timetable & exact idle periods
            day_items: dict[int, list[dict[str, Any]]] = defaultdict(list)
            day_periods: dict[int, set[int]] = defaultdict(set)
            grid_rows: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
            for course, sec in all_chosen:
                a = assessments[course.code]
                cat_short, cat_full = course_catalog_label(
                    course.code, course.name, course.groups, course.catalog
                )
                if course.code in d1_map:
                    orig_grp = d1_map[course.code]
                    role = (
                        "d1_keep" if (sec.group == orig_grp or sec.label == orig_grp) else "d1_swap"
                    )
                elif a.is_failed_retake:
                    role = "focus"
                elif a.is_retake:
                    role = "retake"
                elif focus_relevance(a, flt.focus_track) >= 2:
                    role = "focus"
                else:
                    role = "light"
                for sl in sec.slots:
                    parsed_weeks = sl.weeks or (
                        parse_week_mask(sl.weeks_raw) if sl.weeks_raw else ()
                    )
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
                    }
                    day_items[sl.day].append(item)
                    for p in range(sl.start, sl.end + 1):
                        day_periods[sl.day].add(p)
                        grid_rows[(sl.day, p)].append(item)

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
                            "seats": f"{s.registered}/{s.capacity}"
                            if s.capacity is not None
                            else "?",
                        }
                    )

            steps = _compute_safe_steps(
                d1_map,
                chosen_d1,
                d1_original_sec,
                chosen_add,
                flt.min_gap_periods,
                flt.forbid_same_day_switch,
            )
            for st in steps:
                if not st["name"]:
                    st["name"] = courses_by_code[st["code"]].name
                    st["credits"] = courses_by_code[st["code"]].credits

            # Specialty compatibility
            f_sets = [set(a.specialty_groups) for _, _, a in chosen_add if a.specialty_groups]
            if f_sets:
                common_f = sorted(set.intersection(*f_sets))
                spec_str = "/".join(common_f) if common_f else "Liên chuyên ngành"
            else:
                spec_str = "Không khóa CN"

            kn_warnings = []
            for c, _s, _a in chosen_add:
                for r in c.rules:
                    if r.kind == "recommended" and r.code.upper() not in earned_codes:
                        tag = (
                            " (học cùng kỳ)" if r.code.upper() in (active_set | set(d1_map)) else ""
                        )
                        kn_warnings.append(f"{c.name} ({c.code}): KN {r.code.upper()}{tag}")

            tight_warnings = []
            for c, s in all_chosen:
                if c.code in d1_map and (s.group == d1_map[c.code] or s.label == d1_map[c.code]):
                    continue
                if s.is_full:
                    tight_warnings.append(
                        f"{c.code} {s.label} ĐÃ ĐẦY ({s.registered}/{s.capacity})"
                    )
                elif s.is_tight:
                    tight_warnings.append(
                        f"{c.code} {s.label} sát chỗ ({s.registered}/{s.capacity})"
                    )

            lunch_tips = _lunch_break_check(
                all_chosen, usable_sections, flt.min_gap_periods, flt.forbid_same_day_switch
            )

            tc_total = d1_credits + sum(c.credits for c, _, _ in chosen_add)
            max_w = max((a.workload for _, _, a in chosen_add), default=1)
            avg_w = (
                round(sum(a.workload for _, _, a in chosen_add) / len(chosen_add), 1)
                if chosen_add
                else 1.0
            )
            term_credit_assessments = [
                assessments[c.code]
                for c, _s in all_chosen
                if c.credits > 0 and c.code in assessments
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
            focus_hits = sum(
                1 for _, _, a in chosen_add if focus_relevance(a, flt.focus_track) >= 2
            )
            retake_hits = [c.code for c, _, a in chosen_add if a.is_retake]
            unlocks_total = len(
                {u for _, _, a in chosen_add if not a.is_retake for u in a.unlocks_codes}
            )
            gpa_leverage_points = round(
                sum(
                    (
                        c.credits * max(0.0, 4.0 - _grade_to_gpa4(grades_by_code.get(c.code)))
                        for c, _s, a in chosen_add
                        if a.is_retake and c.credits > 0
                    ),
                    0.0,
                ),
                1,
            )

            return {
                "rank": rank_idx,
                "cluster_id": "+".join(sorted(c.code for c, _, _ in chosen_add)) or "D1_ONLY",
                "total_credits": tc_total,
                "d1_credits": d1_credits,
                "added_credits": tc_total - d1_credits,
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
                        "catalog": course_catalog_label(c.code, c.name, c.groups, c.catalog)[0],
                        "catalog_full": course_catalog_label(c.code, c.name, c.groups, c.catalog)[
                            1
                        ],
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
                        "reason": a.reason,
                    }
                    for c, s, a in chosen_add
                ],
                "steps": steps,
                "day_schedule": {
                    str(d): sorted(day_items.get(d, []), key=lambda x: (x["start"], x["end"]))
                    for d in range(2, 9)
                    if day_items.get(d)
                },
            }

        # Guaranteed diverse top clusters across target credit levels + global ranked top
        for _ in range(flt.max_clusters):
            rem = deadline - monotonic()
            if rem <= 0.05:
                status_label = "TIME_LIMIT"
                break
            solver.parameters.max_time_in_seconds = rem
            st = solver.solve(model)
            if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                if not clusters_out:
                    status_label = "INFEASIBLE"
                break
            chosen_codes = tuple(
                sorted(c for c in eligible_new_codes if solver.boolean_value(take_var[c]))
            )
            if chosen_codes not in seen_clusters:
                seen_clusters.add(chosen_codes)
                clusters_out.append(_extract_solution(len(clusters_out) + 1))
            # Exact course-set no-good cut: force a distinct course cluster next iteration!
            if eligible_new_codes:
                model.add_bool_or(
                    [~take_var[c] if c in chosen_codes else take_var[c] for c in eligible_new_codes]
                )
            else:
                break
    elif pin_errors:
        status_label = "INFEASIBLE"

    if clusters_out:
        has_d1 = bool(d1_map)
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
            )
            cl["rubric_score"] = r_score
            cl["rubric_grade"] = r_grade
            cl["rubric_breakdown"] = r_breakdown
            cl["rubric_summary"] = r_summary

        clusters_out.sort(
            key=lambda c: (
                -c["rubric_score"],
                -sum(1 for x in c["added_courses"] if x["tier"] == 1 or x.get("is_failed_retake")),
                -c["total_credits"],
                c["d1_edits_count"],
                len(c["tight_warnings"]),
                c["idle_periods"],
                c["term_avg_workload"],
                c["cluster_id"],
            )
        )
        for idx, cl in enumerate(clusters_out, start=1):
            cl["rank"] = idx

    # Pairwise conflict diagnostics among top relevant / pinned courses (genuine schedule clashes)
    diag_pool = sorted(
        [c for c in eligible_new_codes if not is_management_b23(c, courses_by_code[c].groups)],
        key=lambda c: (
            c not in pinned_set,
            -focus_relevance(assessments[c], flt.focus_track),
            -int(assessments[c].is_retake),
            assessments[c].workload,
            c,
        ),
    )[:8]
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
                pairwise_conflicts.append(
                    {
                        "code_a": c1,
                        "name_a": courses_by_code[c1].name,
                        "code_b": c2,
                        "name_b": courses_by_code[c2].name,
                        "reason": (
                            f"Trùng khung tiết hoặc vượt giới hạn đổi Đ1 trong nhóm {', '.join(flt.allowed_prefixes)}"
                        ),
                    }
                )

    # Candidate assessment summary table for UI picker (Tier 1 Mandatory first, then Tier 2 unified)
    candidate_table = []
    for code in sorted(
        eligible_new_codes,
        key=lambda c: (
            assessments[c].tier,
            -focus_relevance(assessments[c], flt.focus_track),
            assessments[c].workload,
            c,
        ),
    ):
        c_obj = courses_by_code[code]
        a = assessments[code]
        secs = usable_sections[code]
        cand_cat_short, cand_cat_full = course_catalog_label(
            c_obj.code, c_obj.name, c_obj.groups, c_obj.catalog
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
                "pinned": code in pinned_set,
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

    excluded_list = [
        {
            "code": code,
            "name": courses_by_code[code].name if code in courses_by_code else code,
            "credits": courses_by_code[code].credits if code in courses_by_code else 0,
            "reason": reason,
        }
        for code, reason in sorted(excluded_reasons.items())
    ]

    credit_counts: dict[str, int] = defaultdict(int)
    for cl in clusters_out:
        credit_counts[str(cl["total_credits"])] += 1

    return {
        "status": status_label,
        "pin_errors": pin_errors,
        "rank_mode": flt.rank_mode,
        "plan_ranking_rubric": build_plan_ranking_rubric(flt.rank_mode),
        "plan_ranking_modes": [{"id": k, "label": v} for k, v in PLAN_RANKING_LABELS.items()],
        "workload_rubric": list(WORKLOAD_RUBRIC),
        "workload_scale": list(WORKLOAD_SCALE),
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
            "d1_count": len(d1_map),
            "d1_credits": d1_credits,
            "eligible_count": len(eligible_new_codes),
            "excluded_count": len(excluded_list),
            "clusters_count": len(clusters_out),
            "credit_counts": dict(sorted(credit_counts.items(), key=lambda kv: -int(kv[0]))),
        },
        "d1_courses": [
            {
                "code": code,
                "name": courses_by_code[code].name,
                "credits": courses_by_code[code].credits,
                "group": grp,
                "alternatives": len(usable_sections.get(code, [])),
            }
            for code, grp in d1_map.items()
        ],
        "clusters": clusters_out,
        "candidates": candidate_table,
        "excluded": excluded_list,
        "pairwise_conflicts": pairwise_conflicts,
        "gpa_summary": build_gpa_workspace_summary(workspace),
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
    for d_str, items in plan["day_schedule"].items():
        d = int(d_str)
        for it in items:
            label = f"{it['name']} ({it['code']} - {it['group']}) | {it['room'] or it['campus']}"
            for p in range(it["start"], it["end"] + 1):
                cell_text[(d, p)].append(label)

    for p in range(1, 13):
        row_cells = [_csv_safe("\n".join(cell_text.get((d, p), ()))) for d in days]
        if p == 1 and not any(row_cells):
            continue
        w.writerow([f"Tiết {p}", PERIOD_TIMES.get(p, ""), *row_cells])

    return buf.getvalue().encode("utf-8-sig")


def export_clusters_csv(result: dict[str, Any]) -> bytes:
    """Export all ranked unique clusters with full Vietnamese course names as UTF-8 BOM CSV."""
    buf = io.StringIO()
    w = csv.writer(buf)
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
            "Thứ 2",
            "Thứ 3",
            "Thứ 4",
            "Thứ 5",
            "Thứ 6",
        ]
    )
    for cl in result["clusters"]:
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
        for d in range(2, 7):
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
                wk_tuple = parse_week_mask(wk_raw) if wk_raw else ()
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

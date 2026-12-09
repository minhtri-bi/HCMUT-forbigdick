"""Rubric 100-point plan scoring, conflict analysis, friend/anchor diff, and safe steps (Layer 3)."""

from __future__ import annotations

import heapq
import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Any
from unicodedata import normalize

from ..domain.models import (
    AnchorMode,
    BlockedSection,
    CustomBusySlot,
    EffectiveAnchorMode,
    FriendTargetCourse,
    Grade,
    InteractiveFilter,
    RetakeThreshold,
    Tier2Mode,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.schedule import (
    day_has_campus_switch,
    day_has_lunch_clash,
    day_week_period_patterns,
    section_schedule_signature,
    sections_conflict,
    slot_week_set,
    slots_conflict,
    slots_share_week,
)
from ..domain.text import norm_group_key as _norm_group_key
from ..rules.academic import (
    CourseAssessment,
    build_plan_ranking_rubric,
    course_catalog_label,
    effective_plan_ranking_weights,
    focus_relevance,
)
from ..rules.config import is_japanese_language_course
from ..rules.tracks import section_matches_dhnb_japanese_rule
from ..rules.zero_credit import (
    ZeroCreditClassification,
    classify_zero_credit_course,
    evaluate_credit_floor_warning,
)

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
    return slots_conflict(left, right, min_gap, forbid_switch)


def _sections_conflict(
    a: WorkspaceSection, b: WorkspaceSection, min_gap: int, forbid_switch: bool
) -> bool:
    return sections_conflict(a, b, min_gap, forbid_switch)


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
    """Collapse exact week-and-time duplicate sections, keeping D1, friend, and anchor matches."""
    by_sig: dict[tuple[tuple[int, int, int, str, tuple[int, ...]], ...], list[WorkspaceSection]] = (
        defaultdict(list)
    )
    for s in secs:
        by_sig[section_schedule_signature(s)].append(s)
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
    """Flag days with continuous P6+P7 in at least one shared week and suggest free alternates."""
    day_slots: dict[int, list[WorkspaceSlot]] = defaultdict(list)
    courses_on_day: dict[int, list[tuple[WorkspaceCourse, WorkspaceSection]]] = defaultdict(list)
    for course, sec in all_chosen:
        days_hit: set[int] = set()
        for sl in sec.slots:
            day_slots[sl.day].append(sl)
            days_hit.add(sl.day)
        for d in days_hit:
            courses_on_day[d].append((course, sec))

    tips: list[str] = []
    for d in sorted(day_slots):
        slots_d = day_slots[d]
        if not day_has_lunch_clash(slots_d):
            continue
        p6_slots = [sl for sl in slots_d if sl.start <= 6 <= sl.end]
        p7_slots = [sl for sl in slots_d if sl.start <= 7 <= sl.end]
        alt_tip = ""
        for course, sec in courses_on_day[d]:
            sec_d_slots = [sl for sl in sec.slots if sl.day == d]
            touches_clash = any(
                (sl.start <= 6 <= sl.end and any(slots_share_week(sl, p7) for p7 in p7_slots))
                or (sl.start <= 7 <= sl.end and any(slots_share_week(sl, p6) for p6 in p6_slots))
                for sl in sec_d_slots
            )
            if not touches_clash:
                continue
            others = [s for c2, s in all_chosen if c2.code != course.code]
            for cand_sec in usable_by_code.get(course.code, ()):
                if cand_sec.label == sec.label:
                    continue
                if any(_sections_conflict(cand_sec, o, min_gap, forbid_switch) for o in others):
                    continue
                new_day_slots = [sl for o in (*others, cand_sec) for sl in o.slots if sl.day == d]
                if day_has_lunch_clash(new_day_slots):
                    continue
                creates_new_clash = any(
                    not day_has_lunch_clash(day_slots.get(d2, ()))
                    and day_has_lunch_clash(
                        [sl for o in (*others, cand_sec) for sl in o.slots if sl.day == d2]
                    )
                    for d2 in {sl.day for sl in cand_sec.slots}
                    if d2 != d
                )
                if creates_new_clash:
                    continue
                alt_slots = ", ".join(f"T{sl.day} P{sl.start}-{sl.end}" for sl in cand_sec.slots)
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
        "restriction_note": sec.restriction_note,
        "slots": [
            {
                "day": sl.day,
                "start": sl.start,
                "end": sl.end,
                "room": sl.room,
                "campus": sl.campus,
                "weeks": sorted(slot_week_set(sl)),
            }
            for sl in sec.slots
        ],
    }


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
    day_slots_by_day: dict[int, list[WorkspaceSlot]] = defaultdict(list)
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
            parsed_weeks = tuple(sorted(slot_week_set(sl)))
            start_week = parsed_weeks[0] if parsed_weeks else None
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
            day_slots_by_day[sl.day].append(sl)

    idle_total = 0
    max_daily_periods = 0
    for slots_d in day_slots_by_day.values():
        patterns = day_week_period_patterns(slots_d)
        if patterns:
            idle_total += max((max(ps) - min(ps) + 1) - len(ps) for ps in patterns)
            max_daily_periods = max(max_daily_periods, max(len(ps) for ps in patterns))
    switches_total = sum(
        1 for slots_d in day_slots_by_day.values() if day_has_campus_switch(slots_d)
    )
    study_days = sum(1 for slots_d in day_slots_by_day.values() if slots_d)
    free_weekdays = sum(1 for d in range(2, 7) if not day_slots_by_day.get(d))
    has_saturday = bool(day_slots_by_day.get(7))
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

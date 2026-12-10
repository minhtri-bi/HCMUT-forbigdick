"""Rubric 100-point plan scoring, conflict analysis, friend/anchor diff, and safe steps (Layer 3)."""

from __future__ import annotations

import heapq
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from ..domain.grade import (
    EXEMPT_PASS_LETTERS,
    FAIL_GRADE_LETTERS,
    WITHDRAWN_GRADE_LETTERS,
    extract_grade_letter_and_score,
)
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
    compute_weekday_free_metrics,
    day_has_lunch_clash,
    section_matches_group,
    section_schedule_signature,
    sections_conflict,
    slot_week_set,
    slots_conflict,
    slots_share_week,
)
from ..domain.text import (
    format_weekday_short_vi,
    format_weekday_vi,
)
from ..domain.text import (
    norm_group_key as _norm_group_key,
)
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
_FAIL_LETTERS = set(FAIL_GRADE_LETTERS)
_WITHDRAWN_LETTERS = set(WITHDRAWN_GRADE_LETTERS)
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
    """Classify grade into ('passed'|'exempt'|'improvable'|'failed'|'withdrawn'|'ungraded', bonus)."""
    allowed_letters = _RETAKE_THRESHOLDS.get(retake_min_grade, _RETAKE_THRESHOLDS["C+"])
    score_ceil = _RETAKE_SCORE_CEILING.get(retake_min_grade, 7.0)
    lt, norm_score, raw_num = extract_grade_letter_and_score(grade)
    if lt:
        if lt in _PASS_LETTERS:
            return "passed", 0
        if lt in EXEMPT_PASS_LETTERS or lt in _EXEMPT_LETTERS:
            return "exempt", 0
        if lt in _IMPROVABLE_LETTERS:
            if lt in allowed_letters:
                return "improvable", _IMPROVE_WEIGHT[lt]
            return "passed", 0
        if lt in _WITHDRAWN_LETTERS:
            return "withdrawn", 0
        if lt in _FAIL_LETTERS:
            return "failed", 0
        return "ungraded", 0
    if raw_num == 17.0:
        return "withdrawn", 0
    if norm_score is None:
        return "ungraded", 0
    if norm_score >= 8.5:
        return "passed", 0
    if norm_score >= 4.0:
        if norm_score < score_ceil:
            return "improvable", max(4, round(40 * (8.5 - norm_score) / 4.5))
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
    """Collapse exact week-and-time duplicate sections, keeping D1, friend, anchor, and unrestricted open options."""

    def _is_restricted(sec: WorkspaceSection) -> bool:
        return bool((sec.restriction_note or "").strip())

    def _seat_sort_key(sec: WorkspaceSection) -> tuple[bool, bool, int, str]:
        return (
            sec.is_full,
            _is_restricted(sec),
            -(
                (sec.capacity - sec.registered)
                if sec.capacity is not None and sec.registered is not None
                else 0
            ),
            sec.label,
        )

    by_sig: dict[tuple[tuple[int, int, int, str, tuple[int, ...]], ...], list[WorkspaceSection]] = (
        defaultdict(list)
    )
    for s in secs:
        by_sig[section_schedule_signature(s)].append(s)
    kept: list[WorkspaceSection] = []
    for group_secs in by_sig.values():
        chosen_special: list[WorkspaceSection] = []
        if current_d1_group:
            cur = [s for s in group_secs if section_matches_group(s, current_d1_group)]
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
            if all(s.is_full or s.is_tight or _is_restricted(s) for s in chosen_special):
                open_cands = [s for s in group_secs if s not in chosen_special and not s.is_full]
                if open_cands:
                    open_cands.sort(
                        key=lambda s: (
                            _is_restricted(s),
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
        # Prefer unrestricted open sections with most remaining seats (never drop open general section for a restricted one).
        group_secs.sort(key=_seat_sort_key)
        kept.append(group_secs[0])
    return kept


def _topo_order_added_by_coreqs(
    items: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
) -> list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]]:
    """Order added courses so any SH corequisite partner appears before its dependent course."""
    if len(items) <= 1:
        return list(items)
    idx_by_code = {c.code.upper(): i for i, (c, _, _) in enumerate(items)}
    n = len(items)
    adj: list[list[int]] = [[] for _ in range(n)]
    indeg = [0] * n
    for i, (course, _, _) in enumerate(items):
        for r in course.rules:
            if r.kind != "corequisite":
                continue
            dep_code = r.code.upper()
            j = idx_by_code.get(dep_code)
            if j is not None and j != i:
                # Register partner j before dependent i
                adj[j].append(i)
                indeg[i] += 1
    ready = [i for i in range(n) if indeg[i] == 0]
    heapq.heapify(ready)
    out: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    visited: set[int] = set()
    while ready:
        u = heapq.heappop(ready)
        visited.add(u)
        out.append(items[u])
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                heapq.heappush(ready, v)
    for i in range(n):
        if i not in visited:
            out.append(items[i])
    return out


def _topo_order_dropped_by_coreqs(
    dropped_items: list[tuple[str, str]],
    courses_by_code: Mapping[str, WorkspaceCourse] | None,
) -> list[tuple[str, str]]:
    """Order dropped D1 courses so any SH dependent is dropped BEFORE its SH corequisite partner."""
    if len(dropped_items) <= 1 or not courses_by_code:
        return list(dropped_items)
    idx_by_code = {code.upper(): i for i, (code, _) in enumerate(dropped_items)}
    n = len(dropped_items)
    adj: list[list[int]] = [[] for _ in range(n)]
    indeg = [0] * n
    for i, (code, _) in enumerate(dropped_items):
        c_obj = courses_by_code.get(code.upper()) or courses_by_code.get(code)
        if c_obj is None:
            continue
        for r in c_obj.rules:
            if r.kind != "corequisite":
                continue
            j = idx_by_code.get(r.code.upper())
            if j is not None and j != i:
                # Drop dependent i BEFORE its SH coreq partner j
                adj[i].append(j)
                indeg[j] += 1
    ready = [i for i in range(n) if indeg[i] == 0]
    heapq.heapify(ready)
    out: list[tuple[str, str]] = []
    visited: set[int] = set()
    while ready:
        u = heapq.heappop(ready)
        visited.add(u)
        out.append(dropped_items[u])
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                heapq.heappush(ready, v)
    for i in range(n):
        if i not in visited:
            out.append(dropped_items[i])
    return out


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
    max_credits: int | None = None,
    d1_credits_before: int | None = None,
    courses_by_code: Mapping[str, WorkspaceCourse] | None = None,
) -> list[dict[str, Any]]:
    """Order D2 actions safely: non-clashing/credit-safe adds -> D1 drops/swaps -> unlocked adds -> unchanged D1."""
    before_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    after_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    dropped_map = d1_dropped_map or {}
    dropped_orig = d1_dropped_original or {}
    orig_secs = [s for s in (*d1_original.values(), *dropped_orig.values()) if s is not None]

    # MyBK enforces actual period overlap (not campus travel preferences) when checking
    # whether an added course can safely be registered before D1 drops/swaps.
    for course, sec, assess in added:
        if any(_sections_conflict(sec, orig, 0, False) for orig in orig_secs):
            after_add.append((course, sec, assess))
        else:
            before_add.append((course, sec, assess))

    def _propagate_coreqs_to_after() -> None:
        nonlocal before_add
        moved = True
        while moved and before_add and after_add:
            moved = False
            after_codes = {c.code.upper() for c, _, _ in after_add}
            next_before: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
            for entry in before_add:
                c_obj = entry[0]
                if any(
                    r.kind == "corequisite" and r.code.upper() in after_codes for r in c_obj.rules
                ):
                    after_add.append(entry)
                    moved = True
                else:
                    next_before.append(entry)
            before_add = next_before

    # First propagate SH dependents whose partner already clashes with D1 so they do not
    # consume pre-drop credit headroom before being deferred.
    _propagate_coreqs_to_after()

    # Credit-cap safety when dropping D1 courses: never add a new course BEFORE dropping D1
    # if doing so would temporarily exceed max_credits on MyBK!
    if dropped_map and max_credits is not None and max_credits > 0:
        if d1_credits_before is not None:
            live_tc = int(d1_credits_before)
        elif courses_by_code is not None:
            live_tc = sum(
                max(0, courses_by_code[c].credits)
                for c in (*d1_map, *dropped_map)
                if c in courses_by_code
            )
        else:
            live_tc = 0
        kept_before: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
        deferred_for_cap: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
        for entry in before_add:
            c_cr = max(0, int(entry[0].credits))
            if c_cr > 0 and live_tc + c_cr > max_credits:
                deferred_for_cap.append(entry)
            else:
                live_tc += c_cr
                kept_before.append(entry)
        before_add = kept_before
        after_add = [*deferred_for_cap, *after_add]

    # Re-propagate SH phase safety after credit-cap deferrals so dependent A never precedes partner B.
    _propagate_coreqs_to_after()

    before_add = _topo_order_added_by_coreqs(before_add)
    after_add = _topo_order_added_by_coreqs(after_add)
    ordered_drops = _topo_order_dropped_by_coreqs(list(dropped_map.items()), courses_by_code)

    steps: list[dict[str, Any]] = []
    step_no = 1

    def _slot_fmt(sec: WorkspaceSection) -> str:
        return "; ".join(
            f"{format_weekday_vi(sl.day)} P{sl.start}-{sl.end} ({sl.room or sl.campus})"
            for sl in sec.slots
        )

    def _weeks_fmt(sec: WorkspaceSection) -> str:
        return "; ".join(
            f"{format_weekday_short_vi(sl.day)}: {sl.weeks_raw or '*'}" for sl in sec.slots
        )

    def _seat_fmt(sec: WorkspaceSection) -> str:
        if sec.registered is None or sec.capacity is None:
            return "?"
        return f"{sec.registered}/{sec.capacity}"

    def _coreq_deps(c_obj: WorkspaceCourse, pool_codes: set[str]) -> list[str]:
        return sorted(
            {
                r.code.upper()
                for r in c_obj.rules
                if r.kind == "corequisite" and r.code.upper() in pool_codes
            }
        )

    all_added_codes = {c.code.upper() for c, _, _ in added}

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
                "weeks": _weeks_fmt(sec),
                "note": "Giữ chỗ trước · không đụng Đ1",
                "note_detail": assess.reason.strip(),
                "dep_tier": 0,
                "coreq_deps": _coreq_deps(course, all_added_codes),
            }
        )
        step_no += 1

    for code, cur_grp in ordered_drops:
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
                "weeks": _weeks_fmt(orig_sec) if orig_sec is not None else "",
                "note": "Hủy trước khi đăng ký môn thay thế",
                "note_detail": "",
                "dep_tier": 1,
                "coreq_deps": [],
            }
        )
        step_no += 1

    raw_swaps: list[tuple[str, str, WorkspaceSection]] = []
    for code, cur_grp in d1_map.items():
        chosen = d1_chosen.get(code)
        if chosen is None:
            continue
        if not section_matches_group(chosen, cur_grp):
            raw_swaps.append((code, cur_grp, chosen))

    # Topologically sort dependent D1 swaps using pure period overlap (min_gap=0, forbid_switch=False)
    # because MyBK only rejects real slot overlap, never cross-campus travel preferences.
    ordered_swaps: list[tuple[str, str, WorkspaceSection, bool, int]] = []
    if len(raw_swaps) <= 1:
        ordered_swaps = [(c, cg, ch, False, 0) for c, cg, ch in raw_swaps]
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
                if _sections_conflict(chosen_v, orig_u, 0, False):
                    adj_sw[i].append(j)
                    indeg_sw[j] += 1
        level_sw: list[int] = [0] * n_sw
        ready: list[int] = [idx for idx in range(n_sw) if indeg_sw[idx] == 0]
        heapq.heapify(ready)
        visited_sw: set[int] = set()
        while ready:
            u_idx = heapq.heappop(ready)
            visited_sw.add(u_idx)
            c_u, cg_u, ch_u = raw_swaps[u_idx]
            ordered_swaps.append((c_u, cg_u, ch_u, False, level_sw[u_idx]))
            for v_idx in adj_sw[u_idx]:
                level_sw[v_idx] = max(level_sw[v_idx], level_sw[u_idx] + 1)
                indeg_sw[v_idx] -= 1
                if indeg_sw[v_idx] == 0:
                    heapq.heappush(ready, v_idx)
        max_lvl = max((lvl for _, _, _, _, lvl in ordered_swaps), default=0)
        for idx, (c_rem, cg_rem, ch_rem) in enumerate(raw_swaps):
            if idx not in visited_sw:
                ordered_swaps.append((c_rem, cg_rem, ch_rem, True, max_lvl + 1))

    for code, cur_grp, chosen, is_cycle_swap, sw_level in ordered_swaps:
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
                "weeks": _weeks_fmt(chosen),
                "note": f"Đổi nhóm {cur_grp} → {chosen.label}",
                "note_detail": (
                    "Đổi chéo khung giờ với môn Đ1 khác — cần hủy tạm 1 môn trên MyBK rồi đăng ký lại"
                    if is_cycle_swap
                    else ""
                ),
                "dep_tier": 2,
                "swap_order": sw_level,
                "coreq_deps": [],
            }
        )
        step_no += 1

    if dropped_map and ordered_swaps:
        after_note = "Sau khi đổi/hủy Đ1"
    elif dropped_map:
        after_note = "Sau khi hủy Đ1"
    else:
        after_note = "Sau khi đổi nhóm Đ1"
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
                "weeks": _weeks_fmt(sec),
                "note": after_note,
                "note_detail": assess.reason.strip(),
                "dep_tier": 3,
                "coreq_deps": _coreq_deps(course, all_added_codes),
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
                    "dep_tier": 4,
                    "coreq_deps": [],
                }
            )
            continue
        if section_matches_group(chosen, cur_grp):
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
                    "weeks": _weeks_fmt(chosen),
                    "note": "Không cần thao tác",
                    "note_detail": "",
                    "dep_tier": 4,
                    "coreq_deps": [],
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
                alt_slots = ", ".join(
                    f"{format_weekday_short_vi(sl.day)} P{sl.start}-{sl.end}"
                    for sl in cand_sec.slots
                )
                alt_tip = f" · gợi ý đổi {course.code} → {cand_sec.label} ({alt_slots})"
                break
            if alt_tip:
                break
        tips.append(f"{format_weekday_vi(d)} liền P6–P7 (không nghỉ trưa){alt_tip}")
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


_FRONTLOAD_CLEAR_CATEGORIES: frozenset[str] = frozenset(
    {
        "math_science",
        "political_law",
        "foreign_lang",
        "management",
        "soft_skills_env",
        "free_elective",
        "major_foundation",
    }
)

_ZC_BUCKET_SHORT_NAMES: dict[str, str] = {
    "pe": "GDTC",
    "defense": "GDQP",
    "cntn_d3": "CNTN D.3",
    "jp_lang": "Tiếng Nhật",
    "jp_culture": "VH Nhật",
    "sk_skills": "KN bổ trợ",
    "sp_oisp": "KN OISP",
    "shcd": "SHCD",
    "remedial_en": "AV cơ bản",
}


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
    has_zero_credit_pending: bool | None = None,
    rubric_context: dict[str, Any] | None = None,
) -> tuple[float, str, list[dict[str, Any]], str]:
    """Score one cluster on the transparent 4-pillar 12-criterion 100-point Plan Ranking Rubric."""
    rc = rubric_context or {}
    eff_has_zc = (
        bool(has_zero_credit_pending)
        if has_zero_credit_pending is not None
        else bool(rc.get("has_zero_credit_pending", True))
    )
    weights = effective_plan_ranking_weights(
        flt.rank_mode,
        has_d1=has_d1,
        has_zero_credit_pending=eff_has_zc,
    )
    rubric_defs = {
        item["key"]: item
        for item in build_plan_ranking_rubric(
            flt.rank_mode,
            has_d1=has_d1,
            has_tracks=has_tracks,
            has_zero_credit_pending=eff_has_zc,
        )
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

    total_terms = max(8, int(rc.get("total_terms", cluster.get("total_terms", 8)) or 8))
    target_semester = max(1, int(rc.get("target_semester", cluster.get("target_semester", 4)) or 4))
    total_credits_required = max(
        60,
        int(rc.get("total_credits_required", cluster.get("total_credits_required", 128)) or 128),
    )
    has_tctl_ctx = (
        "projected_tctl" in rc or "projected_tctl" in cluster or "projected_late_load" in cluster
    )
    projected_tctl = int(rc.get("projected_tctl", cluster.get("projected_tctl", 0)) or 0)
    term_new_credits = int(
        cluster.get(
            "term_new_credits",
            sum(
                int(c.get("credits", 0))
                for c in added
                if not c.get("is_retake") and int(c.get("credits", 0)) > 0
            )
            + int(cluster.get("d1_credits", 0)),
        )
    )
    if term_new_credits == 0 and total_credits > 0 and not has_retake and not added:
        term_new_credits = total_credits

    # =========================================================================
    # PILLAR 1: Tiến độ & Điều kiện TN (progress)
    # =========================================================================

    # 1. credits_progress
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
        if eligible_credit_t1_count > 0:
            base_ct1 = min(1.0, credit_t1_hits / min(2, eligible_credit_t1_count))
            if eligible_credit_t1_count > 2:
                full_ct1 = min(1.0, credit_t1_hits / min(5, eligible_credit_t1_count))
                credit_part = 0.50 * base_ct1 + 0.50 * full_ct1
            else:
                credit_part = base_ct1
            if not eff_has_zc and eligible_zero_t1_count > 0:
                zero_part = min(1.0, zero_t1_hits / min(2, eligible_zero_t1_count))
                t1_ratio = 0.75 * credit_part + 0.25 * zero_part
            else:
                # Dedicated zero_credit_compliance owns 0-TC scoring; avoid double-counting here.
                t1_ratio = credit_part
        else:
            t1_ratio = min(1.0, t1_hits / min(2, eligible_tier1_count))
    else:
        t1_ratio = min(1.0, t1_hits / min(2, eligible_tier1_count))
    credits_base_ratio = 0.70 * credit_ratio + 0.30 * t1_ratio
    below_floor_guard = total_credits < 11 and max_possible_credits >= 11 and flt.min_credits >= 11
    if below_floor_guard:
        credits_base_ratio = max(0.0, credits_base_ratio - 0.15)
    credits_score = round(w_credits * credits_base_ratio, 1)
    if t1_hits > 0:
        credits_detail = f"Đạt {total_credits}/{target_tc} TC mục tiêu · gồm {t1_hits} môn Tầng 1"
    elif eligible_tier1_count > 0:
        credits_detail = f"Đạt {total_credits}/{target_tc} TC mục tiêu · chưa gồm môn Tầng 1"
    else:
        credits_detail = f"Đạt {total_credits}/{target_tc} TC mục tiêu"
    if below_floor_guard:
        credits_detail += " · dưới sàn 11 TC/kỳ chính"

    # 2. roadmap_timing — overdue/on-term KHGD (85%) + TCTL cumulative pace (15%)
    w_roadmap = weights["roadmap_timing"]
    overdue_taken = int(cluster.get("overdue_taken_count", 0))
    on_term_taken = int(cluster.get("on_term_taken_count", 0))
    future_elective_cnt = int(cluster.get("future_elective_count", 0))
    tier2_elective_cnt = sum(
        1
        for c in added
        if not c.get("is_retake") and int(c.get("credits", 0)) > 0 and int(c.get("tier", 1)) >= 2
    )
    if eligible_overdue_count > 0:
        if eligible_overdue_count > 2:
            overdue_ratio = 0.55 * min(1.0, overdue_taken / 2) + 0.45 * min(
                1.0, overdue_taken / eligible_overdue_count
            )
        else:
            overdue_ratio = min(1.0, overdue_taken / min(2, eligible_overdue_count))
        on_term_bonus = 0.15 * min(1.0, on_term_taken / max(1, min(2, eligible_on_term_count)))
        skip_penalty = (
            min(0.44, 0.22 * min(2, future_elective_cnt) + 0.14 * min(2, tier2_elective_cnt))
            if overdue_taken < eligible_overdue_count
            else 0.0
        )
        khgd_ratio = max(0.0, min(1.0, 0.25 + 0.65 * overdue_ratio + on_term_bonus - skip_penalty))
        if overdue_taken > 0:
            roadmap_detail = (
                f"Ưu tiên dứt điểm {overdue_taken}/{eligible_overdue_count} môn trễ KHGD"
                + (f" · {on_term_taken} môn đúng kỳ" if on_term_taken else "")
            )
        else:
            roadmap_detail = f"Bỏ sót {eligible_overdue_count} môn bắt buộc trễ KHGD đang mở lớp"
    elif eligible_on_term_count > 0:
        if eligible_on_term_count > 2:
            on_term_ratio = 0.55 * min(1.0, on_term_taken / 2) + 0.45 * min(
                1.0, on_term_taken / eligible_on_term_count
            )
        else:
            on_term_ratio = min(1.0, on_term_taken / min(2, eligible_on_term_count))
        khgd_ratio = max(
            0.0,
            min(1.0, 0.55 + 0.45 * on_term_ratio - 0.12 * min(2, future_elective_cnt)),
        )
        roadmap_detail = (
            f"Gồm {on_term_taken} môn đúng kỳ KHGD"
            if on_term_taken > 0
            else "Chưa gồm môn đúng kỳ KHGD (thiên tự chọn / cải thiện)"
        )
    else:
        khgd_ratio = max(0.30, 0.90 - 0.10 * min(3, future_elective_cnt))
        roadmap_detail = (
            "Đúng tiến độ KHGD (không có môn bắt buộc trễ kỳ)"
            if future_elective_cnt == 0
            else f"Không có môn trễ KHGD · {future_elective_cnt} môn học vượt kỳ"
        )

    post_tctl = projected_tctl + term_new_credits
    if has_tctl_ctx:
        expected_tctl = total_credits_required * min(1.0, target_semester / max(1, total_terms))
        tctl_deficit = expected_tctl - post_tctl
        if tctl_deficit <= 0:
            pace_ratio = 1.0
        elif tctl_deficit < 10.0:
            pace_ratio = max(0.55, 1.0 - 0.045 * tctl_deficit)
        else:
            pace_ratio = max(0.15, 0.55 - 0.03 * (tctl_deficit - 10.0))
            if term_new_credits < 12:
                pace_ratio = max(0.10, pace_ratio - 0.10)
        roadmap_ratio = max(0.0, min(1.0, 0.85 * khgd_ratio + 0.15 * pace_ratio))
        if tctl_deficit >= 10.0:
            roadmap_detail += f" · TCTL sau kỳ {post_tctl}/{round(expected_tctl)} TC"
    else:
        roadmap_ratio = khgd_ratio
    roadmap_score = round(w_roadmap * roadmap_ratio, 1)

    # 3. zero_credit_compliance (NEW)
    w_zc = weights["zero_credit_compliance"]
    if not eff_has_zc:
        zc_ratio = 0.0
        zc_score = 0.0
        zc_detail = "Không còn mốc 0 TC cần xếp kỳ này — trọng số tự phân bổ"
    else:
        has_failed_zc = bool(rc.get("has_failed_zc_retake", False))
        is_senior_phase_zc = target_semester >= total_terms - 2
        if flt.rank_mode == "capstone_prep" or is_senior_phase_zc:
            zc_urgency = 1.0
        elif has_failed_zc:
            zc_urgency = 0.85
        elif target_semester >= max(4, total_terms - 4):
            zc_urgency = 0.70
        else:
            zc_urgency = 0.55

        if "zero_credit_pending_taken" in cluster:
            zc_taken_w = float(cluster.get("zero_credit_pending_taken", 0.0))
            zc_taken_cnt = int(cluster.get("zero_credit_pending_count", 0))
            zc_buckets_hit = list(cluster.get("zero_credit_pending_buckets_hit", ()))
        else:
            zc_taken_w = sum(
                1.5 if c.get("is_failed_retake") else 1.0
                for c in added
                if int(c.get("credits", 0)) == 0 or bool(c.get("zero_credit_bucket"))
            )
            zc_taken_cnt = sum(
                1
                for c in added
                if int(c.get("credits", 0)) == 0 or bool(c.get("zero_credit_bucket"))
            )
            zc_buckets_hit = [
                _ZC_BUCKET_SHORT_NAMES.get(str(c.get("zero_credit_bucket") or ""), "0 TC")
                for c in added
                if int(c.get("credits", 0)) == 0 or bool(c.get("zero_credit_bucket"))
            ]
        zc_target = max(1, min(2, int(rc.get("eligible_pending_zc_count", 1) or 1)))
        if zc_taken_w > 0.0:
            zc_ratio = min(1.0, 0.85 + 0.15 * min(1.0, zc_taken_w / zc_target))
            b_lbl = "/".join(dict.fromkeys(zc_buckets_hit)) if zc_buckets_hit else "0 TC"
            zc_detail = (
                f"Xử lý {max(1, zc_taken_cnt)}/{zc_target} mốc 0 TC còn thiếu ({b_lbl}) "
                "· tránh dồn nợ năm cuối"
            )
        else:
            if flt.rank_mode == "capstone_prep" or is_senior_phase_zc:
                zc_ratio = max(0.25, 0.70 - 0.40 * zc_urgency)
            else:
                # Reward compatible 0-TC clearance cleanly while keeping credit-bearing Tier-1 dominant on direct slot clashes.
                zc_ratio = max(0.35, 0.54 - 0.20 * zc_urgency)
            zc_detail = "Chưa chọn mốc 0 TC đang mở · nên rải sớm tránh kẹt điều kiện TN"
        zc_score = round(w_zc * zc_ratio, 1)

    # =========================================================================
    # PILLAR 2: Đường băng Đồ án & CTĐT (capstone)
    # =========================================================================

    # 4. capstone_runway (NEW — phase-adaptive for 4-year & 5-year curricula)
    w_capstone = weights["capstone_runway"]
    remaining_terms_after = max(1, total_terms - target_semester)
    remaining_credits_after = max(0, total_credits_required - post_tctl)
    projected_late_load = float(
        cluster.get(
            "projected_late_load",
            round(remaining_credits_after / remaining_terms_after, 1)
            if has_tctl_ctx
            else round(
                max(0, total_credits_required - total_credits * target_semester)
                / remaining_terms_after,
                1,
            ),
        )
    )
    is_senior_phase = target_semester >= total_terms - 2
    block_overfill_cnt = int(cluster.get("block_overfill_count", 0))

    if not is_senior_phase:
        if projected_late_load <= 13.0:
            load_relief = 1.0
        elif projected_late_load >= 19.0:
            load_relief = 0.20
        else:
            load_relief = 1.0 - 0.80 * ((projected_late_load - 13.0) / 6.0)

        frontload_cnt = int(
            cluster.get(
                "frontload_clear_count",
                sum(
                    1
                    for c in added
                    if not c.get("is_retake")
                    and int(c.get("credits", 0)) > 0
                    and not bool(c.get("zero_credit_bucket"))
                    and (
                        str(c.get("canonical_category") or "") in _FRONTLOAD_CLEAR_CATEGORIES
                        or bool(c.get("outside_ctdt"))
                    )
                ),
            )
        )
        new_course_denom = max(
            1,
            int(
                cluster.get(
                    "new_course_count",
                    sum(
                        1
                        for c in added
                        if not c.get("is_retake")
                        and int(c.get("credits", 0)) > 0
                        and not bool(c.get("zero_credit_bucket"))
                    )
                    or len(added)
                    or 1,
                )
            ),
        )
        front_ratio = min(1.0, 0.35 + 0.65 * min(1.0, frontload_cnt / new_course_denom))

        grad_gate = round(0.72 * total_credits_required)
        if target_semester <= 4:
            target_gate = 60
            gate_lbl = "cổng 3xxx (60 TC)"
        elif target_semester <= total_terms - 3:
            target_gate = 90 if total_terms <= 8 else max(90, round(0.62 * total_credits_required))
            gate_lbl = f"cổng 4xxx ({target_gate} TC)"
        else:
            target_gate = grad_gate
            gate_lbl = f"cổng Đồ án ({grad_gate} TC)"

        if has_tctl_ctx:
            if post_tctl >= target_gate:
                gate_ratio = 1.0
                gate_txt = f"vượt {gate_lbl}"
            else:
                gate_ratio = max(0.50, min(0.95, 0.50 + 0.45 * (post_tctl / max(1, target_gate))))
                gate_txt = f"tiến tới {gate_lbl}"
        else:
            gate_ratio = 0.78
            gate_txt = f"mục tiêu {gate_lbl}"

        capstone_ratio = max(
            0.0, min(1.0, 0.45 * load_relief + 0.35 * front_ratio + 0.20 * gate_ratio)
        )
        capstone_detail = (
            f"Dự kiến giai đoạn Đồ án ~{projected_late_load:.1f} TC/kỳ · "
            f"dọn {frontload_cnt} môn nền/tự chọn · {gate_txt}"
        )
    else:
        elig_grad_cnt = int(rc.get("eligible_graduation_course_count", 0))
        grad_taken = int(cluster.get("graduation_block_taken_count", 0))
        grad_comp = 1.0 if (grad_taken > 0 or elig_grad_cnt == 0) else 0.25

        ideal_cap = 10 if target_semester >= total_terms else 14
        tc_light = (
            1.0
            if total_credits <= ideal_cap
            else max(0.25, 1.0 - 0.12 * (total_credits - ideal_cap))
        )
        course_cnt = int(cluster.get("total_courses_count", len(added) + (1 if has_d1 else 0)))
        cnt_light = 1.0 if course_cnt <= 5 else max(0.40, 1.0 - 0.15 * (course_cnt - 5))
        lightness = 0.65 * tc_light + 0.35 * cnt_light

        support_ratio = (
            1.0 if block_overfill_cnt == 0 else max(0.20, 1.0 - 0.40 * block_overfill_cnt)
        )
        capstone_ratio = max(
            0.0, min(1.0, 0.45 * grad_comp + 0.35 * lightness + 0.20 * support_ratio)
        )
        grad_note = (
            " · ưu tiên hoàn tất khối Tốt nghiệp"
            if grad_taken > 0
            else (" · bỏ sót môn Tốt nghiệp đang mở" if elig_grad_cnt > 0 else "")
        )
        capstone_detail = (
            f"Giai đoạn Đồ án/Thực tập (HK {target_semester}/{total_terms}): "
            f"gọn {total_credits} TC ({course_cnt} môn){grad_note}"
        )
    capstone_score = round(w_capstone * capstone_ratio, 1)

    # 5. curriculum_unlock — direct + transitive depth + graduation critical path + track cohesion
    w_unlock = weights["curriculum_unlock"]
    transitive_extra_tq = int(cluster.get("transitive_extra_tq", 0))
    max_chain_depth = int(
        cluster.get(
            "max_chain_depth",
            max((int(c.get("chain_depth", 0)) for c in added if not c.get("is_retake")), default=0),
        )
    )
    grad_path_hits = int(cluster.get("graduation_path_hits", 0))
    elig_grad_path = int(rc.get("eligible_graduation_path_count", 0))

    weighted_unlocks = (
        unlocks_tq_total * 1.0
        + unlocks_kn_total * 0.45
        + 0.30 * min(6, transitive_extra_tq)
        + 0.35 * max(0, max_chain_depth - 1)
    )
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

    if grad_path_hits > 0:
        unlock_ratio += 0.20
    elif elig_grad_path > 0 and flt.rank_mode in {"capstone_prep", "on_track"}:
        unlock_ratio -= 0.12

    if has_tracks:
        if is_cross_spec:
            unlock_ratio -= 0.35
        elif has_cohesive_spec:
            unlock_ratio += 0.15
    unlock_ratio = max(0.0, min(1.0, unlock_ratio))
    unlock_score = round(w_unlock * unlock_ratio, 1)

    extra_unlock_notes: list[str] = []
    if max_chain_depth >= 2:
        extra_unlock_notes.append(f"chuỗi sâu {max_chain_depth}")
    if grad_path_hits > 0:
        extra_unlock_notes.append("chạm đường găng ĐATN")
    extra_unlock_suffix = f" ({' · '.join(extra_unlock_notes)})" if extra_unlock_notes else ""

    if unlocks_total > 0:
        if unlocks_tq_total > 0 and unlocks_kn_total > 0:
            unlock_part = (
                f"Mở khóa {unlocks_total} môn ({unlocks_tq_total} TQ/HT · {unlocks_kn_total} KN)"
                f"{extra_unlock_suffix}"
            )
        elif unlocks_tq_total > 0:
            unlock_part = f"Mở khóa {unlocks_tq_total} môn TQ/HT{extra_unlock_suffix}"
        else:
            unlock_part = f"Mở khóa {unlocks_kn_total} môn KN{extra_unlock_suffix}"
    elif grad_path_hits > 0:
        unlock_part = "Chạm đường găng Đồ án / Thực tập"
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

    # 6. block_quota_fit — canonical block fill + overfill guard + TCTD QĐ 2928 warning check
    w_block = weights["block_quota_fit"]
    credit_new_cnt = sum(
        1 for c in added if not c.get("is_retake") and int(c.get("credits", 0)) > 0
    )
    block_needed_hits = int(cluster.get("block_needed_hits", credit_new_cnt))
    tctd_warning_cnt = int(cluster.get("tctd_warning_count", 0))
    if credit_new_cnt == 0:
        block_ratio = 0.85
        block_detail = "Chủ yếu giữ Đ1 / cải thiện GPA (không phát sinh dư khối)"
    else:
        fill_frac = min(1.0, block_needed_hits / credit_new_cnt)
        block_ratio = max(
            0.0,
            min(
                1.0,
                0.65
                + 0.35 * fill_frac
                - 0.35 * block_overfill_cnt
                - 0.15 * min(2, tctd_warning_cnt),
            ),
        )
        if block_overfill_cnt > 0:
            block_detail = (
                f"Cảnh báo dư định mức {block_overfill_cnt} môn thuộc khối tự chọn đã đủ TC"
            )
        else:
            block_detail = (
                f"Bổ sung đúng {min(block_needed_hits, credit_new_cnt)}/{credit_new_cnt} "
                "môn vào khối CTĐT còn thiếu"
            )
        if tctd_warning_cnt > 0:
            block_detail += f" · {tctd_warning_cnt} cảnh báo TCTD (QĐ 2928)"
    block_score = round(w_block * block_ratio, 1)

    # =========================================================================
    # PILLAR 3: Quỹ trống tuần & Nhịp học (schedule)
    # =========================================================================

    # 7. weekly_rhythm — 3-Layer Weekday Free-Time + Consecutive Bonus + Ergonomic Guards
    w_rhythm = weights["weekly_rhythm"]
    study_days = int(cluster.get("study_days", 4))
    free_weekdays = int(cluster.get("free_weekdays", max(0, 5 - study_days)))
    consec_free_pairs = int(
        cluster.get(
            "consecutive_free_weekday_pairs",
            max(0, free_weekdays - 1) if free_weekdays >= 2 else 0,
        )
    )
    free_half_days = int(
        cluster.get(
            "free_half_days",
            min(10, free_weekdays * 2 + max(0, 5 - free_weekdays)),
        )
    )
    eff_avg_free_wd = float(cluster.get("effective_avg_free_weekdays", float(free_weekdays)))
    eff_avg_free_hd = float(cluster.get("effective_avg_free_half_days", float(free_half_days)))
    max_daily_periods = int(cluster.get("max_daily_periods", 6))
    has_saturday = bool(cluster.get("has_saturday", False))
    has_sunday = bool(cluster.get("has_sunday", False))
    weekend_days = int(has_saturday) + int(has_sunday)
    has_weekend = weekend_days > 0
    early_late_count = int(cluster.get("early_late_count", 0))

    eff_wd = 0.65 * free_weekdays + 0.35 * eff_avg_free_wd
    eff_half = 0.60 * free_half_days + 0.40 * eff_avg_free_hd
    wd_part = min(1.0, eff_wd / 2.0)
    half_part = min(1.0, eff_half / 6.0)
    consec_bonus = 0.08 if (consec_free_pairs >= 1 and not has_weekend) else 0.0

    if flt.rank_mode == "free_days":
        rhythm_ratio = 0.12 + 0.48 * wd_part + 0.32 * half_part + consec_bonus
        if weekend_days > 0:
            rhythm_ratio -= 0.32 * weekend_days
        rhythm_ratio -= 0.06 * max(0, max_daily_periods - 10)
    else:
        rhythm_ratio = 0.34 + 0.32 * wd_part + 0.26 * half_part + consec_bonus
        if weekend_days > 0:
            rhythm_ratio -= 0.25 * weekend_days
        rhythm_ratio -= 0.12 * max(0, max_daily_periods - 7)
    rhythm_ratio -= min(0.24, 0.08 * early_late_count)
    rhythm_ratio = max(0.0, min(1.0, rhythm_ratio))
    rhythm_score = round(w_rhythm * rhythm_ratio, 1)

    if has_saturday and has_sunday:
        sat_txt = "có học T7 & CN"
    elif has_saturday:
        sat_txt = "có học T7"
    elif has_sunday:
        sat_txt = "có học CN"
    else:
        sat_txt = "không học T7/CN"
    eff_wd_str = (
        str(round(eff_avg_free_wd))
        if abs(eff_avg_free_wd - round(eff_avg_free_wd)) < 0.05
        else f"{eff_avg_free_wd:.1f}"
    )
    consec_txt = ", liền ngày" if consec_free_pairs >= 1 else ""
    rhythm_parts = [
        f"Trống {eff_wd_str} ngày T2–T6 ({free_weekdays} trọn, {free_half_days} buổi liền mạch{consec_txt})",
        f"max {max_daily_periods} tiết/ngày",
        sat_txt,
    ]
    if early_late_count > 0:
        rhythm_parts.append(f"{early_late_count} ca sớm/tối")
    rhythm_detail = " · ".join(rhythm_parts)

    # 8. schedule_quality — switches, lunch breaks, idle periods + disjoint week-packing bonus
    w_sched = weights["schedule_quality"]
    week_packed_pairs = int(cluster.get("week_packed_pairs", 0))
    sched_ratio = (
        1.0
        - 0.35 * switches
        - 0.18 * lunch_cnt
        - 0.025 * max(0, idle - 4)
        + min(0.15, 0.08 * week_packed_pairs)
    )
    sched_ratio = max(0.0, min(1.0, sched_ratio))
    sched_score = round(w_sched * sched_ratio, 1)
    sched_parts = [
        f"{switches} ngày chuyển CS" if switches else "0 chuyển CS",
        f"{lunch_cnt} buổi liền trưa" if lunch_cnt else "nghỉ trưa thoáng",
        f"{idle} tiết chờ",
    ]
    if week_packed_pairs > 0:
        sched_parts.append(f"ghép lệch tuần {week_packed_pairs} cặp")
    sched_detail = " · ".join(sched_parts)

    # 9. workload_balance — whole-term survivability + peak-vs-avg crunch check + staggered Lab relief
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

    peak_weekly_periods = int(cluster.get("peak_weekly_periods", 0))
    avg_weekly_periods = float(cluster.get("avg_weekly_periods", 0.0))
    peak_spike = peak_weekly_periods - avg_weekly_periods
    has_peak_crunch = peak_weekly_periods >= 26 and peak_spike >= 6.0
    if has_peak_crunch:
        work_ratio -= min(0.14, 0.08 + 0.01 * (peak_spike - 6.0))
    if week_packed_pairs >= 1 and heavy_btl_count >= 2:
        work_ratio += 0.05
    work_ratio = max(0.0, min(1.0, work_ratio))
    work_score = round(w_work * work_ratio, 1)
    kn_txt = f"{kn_cnt} cảnh báo KN" if kn_cnt else "0 hổng KN"
    work_detail = f"Cả kỳ TB {term_avg_w:.1f}/5 · {heavy_btl_count} môn nặng BTL (Đ1+Đ2) · {kn_txt}"
    if has_peak_crunch:
        work_detail += f" · đỉnh {peak_weekly_periods} tiết/tuần"

    # =========================================================================
    # PILLAR 4: Học thuật & An toàn ĐKMH (safety)
    # =========================================================================

    # 10. academic_fit — focus track, Tier-2 & GPA leverage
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

    # 11. d1_stability — auto-redistributed to 0 when has_d1=False
    w_d1 = weights["d1_stability"]
    strict_d1 = flt.rank_mode == "keep_d1"
    if not has_d1:
        d1_ratio = 0.0
        d1_score = 0.0
        d1_detail = "Chưa có lớp Đợt 1 — trọng số đã tự phân bổ sang các tiêu chí hoạt động"
    else:
        if edits == 0:
            d1_ratio = 1.0
            d1_detail = "Giữ nguyên toàn bộ lớp Đợt 1"
        elif edits == 1:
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

    # 12. seat_safety — remaining ratio + absolute remaining seats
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

    def _bd_item(
        key: str, score_val: float, max_val: int, active_flag: bool, detail_txt: str
    ) -> dict[str, Any]:
        meta = rubric_defs[key]
        return {
            "key": key,
            "pillar": meta["pillar"],
            "pillar_label": meta["pillar_label"],
            "label": meta["label"],
            "score": score_val,
            "max_score": max_val,
            "active": active_flag,
            "detail": detail_txt,
        }

    breakdown: list[dict[str, Any]] = [
        _bd_item("credits_progress", credits_score, w_credits, True, credits_detail),
        _bd_item("roadmap_timing", roadmap_score, w_roadmap, True, roadmap_detail),
        _bd_item("zero_credit_compliance", zc_score, w_zc, eff_has_zc, zc_detail),
        _bd_item("capstone_runway", capstone_score, w_capstone, True, capstone_detail),
        _bd_item("curriculum_unlock", unlock_score, w_unlock, True, unlock_detail),
        _bd_item("block_quota_fit", block_score, w_block, True, block_detail),
        _bd_item("weekly_rhythm", rhythm_score, w_rhythm, True, rhythm_detail),
        _bd_item("schedule_quality", sched_score, w_sched, True, sched_detail),
        _bd_item("workload_balance", work_score, w_work, True, work_detail),
        _bd_item("academic_fit", fit_score, w_fit, True, fit_detail),
        _bd_item("d1_stability", d1_score, w_d1, has_d1, d1_detail),
        _bd_item("seat_safety", seat_score, w_seat, True, seat_detail),
    ]

    rubric_score = round(min(100.0, sum(float(b["score"]) for b in breakdown)), 1)
    grade = _rubric_grade(rubric_score)

    summary_parts = [f"{total_credits} TC"]
    if flt.rank_mode == "free_days":
        summary_parts.append(f"Trống {eff_wd_str} ngày · {free_half_days} buổi")
    elif flt.rank_mode == "capstone_prep":
        summary_parts.append(
            "Gọn kỳ Đồ án" if is_senior_phase else f"Kỳ cuối ~{projected_late_load:.1f} TC/kỳ"
        )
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
    elif unlocks_total > 0 and flt.rank_mode in {"max_credits", "on_track", "capstone_prep"}:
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
    rubric_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a full cluster/variant dict from chosen D1 + added sections."""
    rc = rubric_context or {}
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
    day_slot_codes_by_day: dict[int, list[str]] = defaultdict(list)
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
            day_slot_codes_by_day[sl.day].append(course.code.upper())

    wf_metrics = compute_weekday_free_metrics(
        day_slots_by_day,
        course_codes_by_day=day_slot_codes_by_day,
    )
    idle_total = wf_metrics.idle_periods
    max_daily_periods = wf_metrics.max_daily_periods
    switches_total = wf_metrics.campus_switches
    study_days = wf_metrics.study_days
    free_weekdays = wf_metrics.free_weekdays
    has_saturday = wf_metrics.has_saturday
    has_sunday = wf_metrics.has_sunday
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
        if not section_matches_group(s, cur_grp):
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

    dropped_d1_cr = sum(
        max(0, courses_by_code[c].credits) for c in (d1_dropped_map or {}) if c in courses_by_code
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
        max_credits=flt.max_credits,
        d1_credits_before=d1_credits + dropped_d1_cr,
        courses_by_code=courses_by_code,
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
        if c.code in d1_map and section_matches_group(s, d1_map[c.code]):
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

    floor_info = evaluate_credit_floor_warning(
        plan_courses=[c for c, _ in all_chosen],
        term=workspace.term,
    )

    # Rubric v2 telemetry: Capstone runway, transitive unlock depth, graduation path, 0-TC, TCTD warnings
    zc_by_all: dict[str, ZeroCreditClassification] = dict(zc_by_add)
    for c, _ in all_chosen:
        if c.code not in zc_by_all:
            zc_by_all[c.code] = classify_zero_credit_course(
                c.code,
                c.name,
                credits=c.credits,
                groups=c.groups,
                canonical_category=c.canonical_category,
                raw_catalog=c.catalog,
            )

    pending_zc_buckets: frozenset[str] = frozenset(rc.get("pending_zero_credit_buckets", ()))
    grad_path_codes: frozenset[str] = frozenset(rc.get("graduation_path_codes", ()))
    tctd_warn_codes: frozenset[str] = frozenset(rc.get("tctd_warning_codes", ()))
    total_terms = max(8, int(rc.get("total_terms", 8) or 8))
    target_sem = max(1, int(rc.get("target_semester", workspace.target_semester) or 4))
    total_credits_req = max(60, int(rc.get("total_credits_required", 128) or 128))
    projected_tctl = int(rc.get("projected_tctl", 0) or 0)

    d1_new_credits = sum(
        0 if zc_by_all[c.code].is_zero_credit else c.credits
        for c, _ in ((courses_by_code[dc], chosen_d1[dc]) for dc in d1_map if dc in chosen_d1)
        if c.code not in earned_codes
    )
    add_new_credits = sum(
        0 if zc_by_add[c.code].is_zero_credit else c.credits
        for c, _, a in sorted_add
        if not a.is_retake
    )
    term_new_credits = d1_new_credits + add_new_credits
    rem_terms_after = max(1, total_terms - target_sem)
    rem_credits_after = max(0, total_credits_req - (projected_tctl + term_new_credits))
    projected_late_load = round(rem_credits_after / rem_terms_after, 1)

    frontload_clear_count = sum(
        1
        for c, _ in all_chosen
        if not (c.code in assessments and assessments[c.code].is_retake)
        and c.credits > 0
        and not zc_by_all[c.code].is_zero_credit
        and (c.canonical_category in _FRONTLOAD_CLEAR_CATEGORIES or bool(c.outside_ctdt))
    )
    new_course_count = sum(
        1
        for c, _ in all_chosen
        if not (c.code in assessments and assessments[c.code].is_retake)
        and c.credits > 0
        and not zc_by_all[c.code].is_zero_credit
    )
    graduation_block_taken_count = sum(
        1 for c, _ in all_chosen if c.canonical_category == "graduation"
    )
    graduation_path_hits = sum(
        1 for c, _, a in sorted_add if not a.is_retake and c.code.upper() in grad_path_codes
    )
    transitive_all_tq = {
        u
        for c, _, a in sorted_add
        if not a.is_retake
        for u in (transitive_unlocks or {}).get(c.code.upper(), ((), 0))[0]
    }
    transitive_extra_tq = len(transitive_all_tq - unlocks_tq_set)
    max_chain_depth = max(
        (
            int((transitive_unlocks or {}).get(c.code.upper(), ((), 0))[1])
            for c, _, a in sorted_add
            if not a.is_retake
        ),
        default=0,
    )

    zero_credit_pending_taken = 0.0
    zero_credit_pending_count = 0
    zero_credit_pending_buckets_hit: list[str] = []
    for c, _ in all_chosen:
        zc_c = zc_by_all[c.code]
        a_c = assessments.get(c.code)
        is_fail_retake_c = bool(a_c and a_c.is_failed_retake)
        if (
            zc_c.is_zero_credit
            and zc_c.schedulable
            and (is_fail_retake_c or zc_c.bucket in pending_zc_buckets)
        ):
            zero_credit_pending_taken += 1.5 if is_fail_retake_c else 1.0
            zero_credit_pending_count += 1
            zero_credit_pending_buckets_hit.append(
                _ZC_BUCKET_SHORT_NAMES.get(zc_c.bucket, zc_c.bucket_label or "0 TC")
            )

    tctd_warning_count = sum(1 for c, _, _ in sorted_add if c.code in tctd_warn_codes)

    return {
        "rank": rank_idx,
        "cluster_id": "+".join(sorted(c.code for c, _, _ in sorted_add)) or "D1_ONLY",
        "total_credits": tc_total,
        "d1_credits": d1_credits,
        "added_credits": tc_total - d1_credits,
        "term_new_credits": term_new_credits,
        "total_courses_count": len(all_chosen),
        "new_course_count": new_course_count,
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
        "consecutive_free_weekday_pairs": wf_metrics.consecutive_free_weekday_pairs,
        "free_half_days": wf_metrics.free_half_days,
        "effective_avg_free_weekdays": wf_metrics.effective_avg_free_weekdays,
        "effective_avg_free_half_days": wf_metrics.effective_avg_free_half_days,
        "avg_weekly_periods": wf_metrics.avg_weekly_periods,
        "peak_weekly_periods": wf_metrics.peak_weekly_periods,
        "week_packed_pairs": wf_metrics.week_packed_pairs,
        "max_daily_periods": max_daily_periods,
        "has_saturday": has_saturday,
        "has_sunday": has_sunday,
        "early_late_count": early_late_count,
        "unlocks_total": unlocks_total,
        "unlocks_tq_total": unlocks_tq_total,
        "unlocks_kn_total": unlocks_kn_total,
        "transitive_extra_tq": transitive_extra_tq,
        "max_chain_depth": max_chain_depth,
        "graduation_path_hits": graduation_path_hits,
        "graduation_block_taken_count": graduation_block_taken_count,
        "frontload_clear_count": frontload_clear_count,
        "projected_late_load": projected_late_load,
        "total_terms": total_terms,
        "target_semester": target_sem,
        "total_credits_required": total_credits_req,
        "projected_tctl": projected_tctl,
        "zero_credit_pending_taken": zero_credit_pending_taken,
        "zero_credit_pending_count": zero_credit_pending_count,
        "zero_credit_pending_buckets_hit": zero_credit_pending_buckets_hit,
        "tctd_warning_count": tctd_warning_count,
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
                "canonical_category": c.canonical_category,
                "on_graduation_path": c.code.upper() in grad_path_codes,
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

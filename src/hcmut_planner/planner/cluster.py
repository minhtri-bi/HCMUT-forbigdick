"""Cluster assembly, section deduplication, lunch-break analysis, and section serialization (Layer 3)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from ..domain.models import (
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.schedule import (
    compute_weekday_free_metrics,
    day_has_lunch_clash,
    day_week_period_patterns,
    find_matching_section_for_group,
    section_matches_group,
    section_schedule_signature,
    slot_week_set,
    slots_share_week,
)
from ..domain.text import format_weekday_short_vi, format_weekday_vi
from ..rules.academic import (
    CourseAssessment,
    course_catalog_label,
    focus_relevance,
)
from ..rules.config import is_japanese_language_course
from ..rules.tracks import section_matches_dhnb_japanese_rule
from ..rules.tuition import FeeItem, quote_tuition, section_fee
from ..rules.zero_credit import (
    ZeroCreditClassification,
    classify_zero_credit_course,
    evaluate_credit_floor_warning,
)
from .context import SolveContext
from .rubric import (
    _FRONTLOAD_CLEAR_CATEGORIES,
    _ZC_BUCKET_SHORT_NAMES,
    _grade_to_gpa4,
    _section_matches_friend_group,
    _sections_conflict,
)
from .steps import _compute_safe_steps


def tuition_sort_key(plan: dict[str, Any]) -> int | float:
    upper = plan.get("tuition", {}).get("upper_bound")
    return upper if upper is not None else float("inf")


def _dedup_identical_sections(
    code: str,
    secs: list[WorkspaceSection],
    current_d1_group: str | None,
    preferred_group_norm: str = "",
    anchor_group_norm: str = "",
    fees: Mapping[WorkspaceSection, FeeItem] | None = None,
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

    by_sig: dict[tuple[Any, ...], list[WorkspaceSection]] = defaultdict(list)
    for s in secs:
        signature = section_schedule_signature(s)
        fee = fees.get(s) if fees else None
        key = (
            (signature, fee.lower_bound, fee.upper_bound, fee.billable_credits)
            if fee
            else signature
        )
        by_sig[key].append(s)
    kept: list[WorkspaceSection] = []
    for group_secs in by_sig.values():
        chosen_special: list[WorkspaceSection] = []
        if current_d1_group:
            cur = find_matching_section_for_group(group_secs, current_d1_group)
            if cur is not None:
                chosen_special.append(cur)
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
            role = "d1_keep" if section_matches_group(sec, orig_grp) else "d1_swap"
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
        if not a.is_retake and c.code not in earned_codes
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


def _summer_load(
    selected: dict[str, WorkspaceSection], assessments: Mapping[str, CourseAssessment]
) -> tuple[int, int]:
    by_day: dict[int, list[WorkspaceSlot]] = defaultdict(list)
    heavy_by_week: dict[int, set[str]] = defaultdict(set)
    undated: set[str] = set()
    for code, section in selected.items():
        for slot in section.slots:
            by_day[slot.day].append(slot)
            if assessments[code].workload >= 4:
                weeks = slot_week_set(slot)
                if not weeks:
                    undated.add(code)
                for week in weeks:
                    heavy_by_week[week].add(code)
    peak_heavy = max(
        (len(codes | undated) for codes in heavy_by_week.values()), default=len(undated)
    )
    longest = 0
    for slots in by_day.values():
        for periods in day_week_period_patterns(slots):
            run = 0
            for period in sorted(periods):
                run = run + 1 if period - 1 in periods else 1
                longest = max(longest, run)
    return longest, peak_heavy


def build_cluster_from_context(
    *,
    rank_idx: int,
    chosen_d1: dict[str, WorkspaceSection],
    chosen_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
    flt: InteractiveFilter,
    workspace: WorkspaceData,
    ctx: SolveContext,
    assessments_override: Mapping[str, CourseAssessment] | None = None,
) -> dict[str, Any]:
    """Assemble a full cluster dict directly from a typed ``SolveContext``."""
    plan = _build_cluster_from_assignment(
        rank_idx=rank_idx,
        chosen_d1=chosen_d1,
        chosen_add=chosen_add,
        flt=flt,
        workspace=workspace,
        d1_map=ctx.d1_map,
        d1_credits=ctx.d1_credits,
        d1_original_sec=ctx.d1_original_sec,
        d1_dropped_map=ctx.d1_dropped_map,
        d1_dropped_original_sec=ctx.d1_dropped_original_sec,
        courses_by_code=ctx.courses_by_code,
        assessments=dict(assessments_override)
        if assessments_override is not None
        else ctx.assessments,
        usable_sections=ctx.usable_sections,
        track_labels=ctx.track_labels,
        earned_codes=ctx.effective_passed(flt.assume_current_term_passed)
        if ctx.policy.is_summer
        else ctx.earned_codes,
        active_set=ctx.active_set,
        grades_by_code=ctx.grades_by_code,
        dhnb_jp_rule=ctx.dhnb_jp_rule,
        block_quotas=ctx.block_quotas,
        block_done_credits=ctx.block_done_credits,
        elective_block_cats=ctx.elective_block_cats,
        satisfied_elective_blocks=ctx.satisfied_elective_blocks,
        transitive_unlocks=ctx.transitive_unlocks,
        rubric_context=ctx.rubric_context,
    )
    if ctx.policy.is_summer:
        selected = {**chosen_d1, **{c.code: sec for c, sec, _ in chosen_add}}
        plan["longest_period_run"], plan["peak_heavy_courses"] = _summer_load(
            selected, assessments_override or ctx.assessments
        )
        items = (
            ctx.section_fees.get(sec) or section_fee(workspace, ctx.courses_by_code[code], sec)
            for code, sec in selected.items()
        )
        plan["is_summer"] = True
        plan["tuition"] = quote_tuition(workspace, items)
        unlocked = ctx.new_unlocks(set(selected), plan["term_new_credits"])
        plan.update(
            unlocked_codes=unlocked,
            unlocks_total=len(unlocked),
            unlocks_tq_total=len(unlocked),
            unlocks_kn_total=0,
        )
    return plan

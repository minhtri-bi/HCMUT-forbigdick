"""Section-assignment variant enumerator & stratified diversity selector (Layer 3)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..domain.models import (
    EffectiveAnchorMode,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
)
from ..domain.schedule import section_has_campus_switch
from ..rules.academic import CourseAssessment, assess_course
from .eligibility import _prepare_solve_context
from .scoring import (
    _build_cluster_from_assignment,
    _compute_anchor_diff,
    _compute_friend_match_stats,
    _extract_plan_course_groups,
    _format_day_labels,
    _friend_adjusted_rubric_score,
    _section_hits_busy_slots,
    _section_is_blocked,
    _section_matches_friend_group,
    _sections_conflict,
    score_plan_rubric,
)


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
            if forbid_same_day_switch and section_has_campus_switch(sec):
                continue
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
    rubric_context: dict[str, Any] = ctx["rubric_context"]
    has_zc_pending = bool(rubric_context.get("has_zero_credit_pending", False))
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
            rubric_context=rubric_context,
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
            has_zero_credit_pending=has_zc_pending,
            rubric_context=rubric_context,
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

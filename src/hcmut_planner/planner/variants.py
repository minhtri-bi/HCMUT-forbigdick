"""Section-assignment variant enumerator & stratified diversity selector (Layer 3)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..domain.models import (
    InteractiveFilter,
    WorkspaceData,
    WorkspaceSection,
)
from ..domain.schedule import (
    find_matching_section_for_group,
    section_has_internal_campus_violation,
    section_matches_group,
)
from ..rules.academic import assess_course
from .cluster import _format_day_labels, build_cluster_from_context
from .constraints import CourseConstraintSpec
from .eligibility import _prepare_solve_context
from .rubric import (
    _compute_anchor_diff,
    _compute_friend_match_stats,
    _extract_plan_course_groups,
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
    d1_map: dict[str, str] | None = None,
    locked_map: dict[str, str] | None = None,
    allow_d1_edits: bool = True,
    max_d1_edits: int = 0,
    min_gap_periods: int = 0,
    forbid_same_day_switch: bool = False,
    uncounted_d1_codes: set[str] | frozenset[str] = frozenset(),
    constraint_spec: CourseConstraintSpec | None = None,
    max_raw: int = 240,
    max_nodes: int = 4000,
    count_only_cap: int | None = None,
) -> tuple[list[dict[str, WorkspaceSection]], int]:
    """Fast MRV-ordered pure-Python backtracking over open sections of a fixed course set."""
    if not course_codes:
        return [], 0

    eff_d1_map = constraint_spec.d1_map if constraint_spec is not None else (d1_map or {})
    eff_locked_map = (
        constraint_spec.locked_map if constraint_spec is not None else (locked_map or {})
    )
    eff_uncounted = (
        constraint_spec.uncounted_d1_codes if constraint_spec is not None else uncounted_d1_codes
    )
    eff_max_edits = (
        constraint_spec.max_d1_edits_allowed
        if constraint_spec is not None
        else (max_d1_edits if allow_d1_edits else 0)
    )
    eff_min_gap = (
        constraint_spec.min_gap_periods if constraint_spec is not None else min_gap_periods
    )
    eff_forbid_switch = (
        constraint_spec.forbid_same_day_switch
        if constraint_spec is not None
        else forbid_same_day_switch
    )

    ordered = sorted(
        course_codes,
        key=lambda c: (len(candidate_sections.get(c, ())), c not in eff_d1_map, c),
    )
    for c in ordered:
        if not candidate_sections.get(c):
            return [], 0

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
        cur_d1 = eff_d1_map.get(c)
        is_locked = c in eff_locked_map
        is_uncounted = c in eff_uncounted
        for sec in candidate_sections[c]:
            if constraint_spec is not None:
                if not constraint_spec.is_section_internally_allowed(c, sec):
                    continue
                is_counted_d1_edit = constraint_spec.is_counted_d1_edit(c, sec)
            else:
                if (
                    not is_locked
                    and not (
                        cur_d1 is not None
                        and eff_max_edits == 0
                        and section_matches_group(sec, cur_d1)
                    )
                    and section_has_internal_campus_violation(sec, eff_min_gap, eff_forbid_switch)
                ):
                    continue
                # User-explicit locked D1 swaps and blocked-orig D1 backups are exempt from max_d1_edits
                is_counted_d1_edit = (
                    cur_d1 is not None
                    and not is_locked
                    and not is_uncounted
                    and not section_matches_group(sec, cur_d1)
                )
            next_edits = d1_edits_used + (1 if is_counted_d1_edit else 0)
            if next_edits > eff_max_edits:
                continue
            conflict = False
            for other_sec in chosen.values():
                if _sections_conflict(sec, other_sec, eff_min_gap, eff_forbid_switch):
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
    constraint_spec = CourseConstraintSpec.from_context(ctx, flt)
    courses_by_code = ctx.courses_by_code
    d1_map = ctx.d1_map
    locked_map = ctx.locked_map
    usable_sections = ctx.usable_sections
    assessments = dict(ctx.assessments)
    friend_map = ctx.friend_map
    solvable_codes = ctx.solvable_codes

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
    anchor_map = ctx.anchor_map
    anchor_display_groups = ctx.anchor_display_groups
    effective_anchor_mode = ctx.effective_anchor_mode
    blocked_keys = ctx.blocked_keys
    requested_new_codes = ctx.requested_new_codes
    for code in all_codes:
        secs = list(usable_sections.get(code, ()))
        prim_grp = primary_groups.get(code, "")
        if prim_grp and not any(section_matches_group(s, prim_grp) for s in secs):
            prim_sec = find_matching_section_for_group(sec_by_code_all.get(code, ()), prim_grp)
            if (
                prim_sec is not None
                and code not in locked_map
                and not _section_is_blocked(code, prim_sec, blocked_keys)
                and not _section_hits_busy_slots(prim_sec, flt.custom_busy_slots)
            ):
                secs.insert(0, prim_sec)
        if flt.custom_busy_slots and code in d1_map and code not in locked_map and len(secs) > 1:
            prim_hit = find_matching_section_for_group(secs, prim_grp) if prim_grp else None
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
                is_retake=(code in ctx.improvable),
                unmet_kn_codes=(),
                active_or_d1_codes=ctx.active_set | set(d1_map),
                earned_codes=ctx.earned_codes,
                mandatory_term=c_obj.mandatory_term,
                target_semester=workspace.target_semester,
                canonical_category=c_obj.canonical_category,
                primary_prefixes=ctx.primary_prefixes,
                is_mandatory_flag=c_obj.is_mandatory,
            )

    raw_assignments, _ = _enumerate_section_assignments(
        all_codes,
        cand_secs,
        constraint_spec=constraint_spec,
        max_raw=240,
        max_nodes=4000,
    )

    # Construct primary assignment explicitly so Variant #1 is guaranteed present
    primary_assign: dict[str, WorkspaceSection] = {}
    for code in all_codes:
        prim_grp = primary_groups.get(code, "")
        hit = find_matching_section_for_group(cand_secs[code], prim_grp) if prim_grp else None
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

    counts = ctx.scoring_counts(workspace.target_semester)
    max_possible_credits = max(
        int(cluster_dict.get("rubric_max_credits") or 0),
        int(cluster_dict.get("total_credits", flt.max_credits)),
        flt.min_credits,
    )
    rank_val = int(cluster_dict.get("rank", 1))

    scored_variants: list[
        tuple[tuple[tuple[str, str], ...], dict[str, WorkspaceSection], dict[str, Any]]
    ] = []
    for sig, assign in dedup_assigns.items():
        chosen_d1 = {c: assign[c] for c in d1_codes if c in assign}
        chosen_add = [
            (courses_by_code[c], assign[c], assessments[c]) for c in added_codes if c in assign
        ]
        cl_item = build_cluster_from_context(
            rank_idx=rank_val,
            chosen_d1=chosen_d1,
            chosen_add=chosen_add,
            flt=flt,
            workspace=workspace,
            ctx=ctx,
            assessments_override=assessments,
        )
        r_score, r_grade, r_breakdown, r_summary = score_plan_rubric(
            cl_item,
            flt,
            has_d1=ctx.has_d1,
            max_possible_credits=max_possible_credits,
            eligible_tier1_count=counts.eligible_tier1_count,
            eligible_credit_t1_count=counts.eligible_credit_t1_count,
            eligible_unlock_count=counts.eligible_unlock_count,
            has_tracks=ctx.has_tracks,
            eligible_overdue_count=counts.eligible_overdue_count,
            eligible_on_term_count=counts.eligible_on_term_count,
            has_zero_credit_pending=ctx.has_zero_credit_pending,
            rubric_context=ctx.rubric_context,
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

"""OR-Tools CP-SAT multi-cluster timetable solver & response builder (Layer 3)."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from time import monotonic
from typing import Any

from ortools.sat.python import cp_model

from ..catalog.store import load_shared_courses
from ..domain.models import (
    EffectiveAnchorMode,
    Grade,
    InteractiveFilter,
    Tier2Mode,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.schedule import (
    PHYSICAL_CAMPUSES as _PHYSICAL_CAMPUSES,
)
from ..domain.schedule import (
    section_has_internal_campus_violation,
    section_matches_group,
    slot_week_set,
    slots_share_week,
)
from ..domain.text import format_weekday_short_vi
from ..rules.academic import (
    PLAN_RANKING_LABELS,
    PLAN_RANKING_PILLARS,
    WORKLOAD_RUBRIC,
    WORKLOAD_SCALE,
    AcademicStanding,
    CourseAssessment,
    assess_tctd_warning,
    build_plan_ranking_rubric,
    build_program_focus_tracks,
    course_catalog_label,
    evaluate_curriculum_health,
    focus_relevance,
    infer_student_registration_profile,
    is_management_b23,
)
from ..rules.config import JP_DHNB_K25_PAIRS, pe_part
from ..rules.gpa import build_gpa_workspace_summary
from ..rules.tctd import (
    TctdStudentContext,
    audit_tctd_progress,
    evaluate_tctd_solver_recommendation,
    get_tctd_conflict_pairs,
)
from ..rules.tracks import StudentTrackProfile
from ..rules.zero_credit import (
    ZeroCreditClassification,
    ZeroCreditSolverPolicy,
    audit_student_requirements,
    classify_zero_credit_course,
)
from .eligibility import _prepare_solve_context
from .scoring import (
    _ANCHOR_BACKUP_EXTRA_COURSE_PENALTY,
    _ANCHOR_BACKUP_KEEP_COURSE_BONUS,
    _ANCHOR_BACKUP_KEEP_SECTION_BONUS,
    _ANCHOR_EDIT_EXTRA_COURSE_PENALTY,
    _ANCHOR_EDIT_KEEP_COURSE_BONUS,
    _ANCHOR_EDIT_KEEP_SECTION_BONUS,
    _FORCE_INCLUDE_BONUS,
    _FRIEND_MATCH_WEIGHTS,
    _FRONTLOAD_CLEAR_CATEGORIES,
    _build_cluster_from_assignment,
    _compute_anchor_diff,
    _compute_friend_match_stats,
    _extract_plan_course_groups,
    _friend_adjusted_rubric_score,
    _section_hits_busy_slots,
    _section_matches_friend_group,
    _sections_conflict,
    score_plan_rubric,
)
from .variants import _enumerate_section_assignments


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
    effective_passed: set[str] = (
        earned_codes | active_set if flt.assume_current_term_passed else set(earned_codes)
    )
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
    corequisite_pairs: dict[str, tuple[str, ...]] = ctx["corequisite_pairs"]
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
    rubric_context: dict[str, Any] = ctx["rubric_context"]
    has_zc_pending: bool = bool(rubric_context.get("has_zero_credit_pending", False))
    grad_path_codes: frozenset[str] = frozenset(rubric_context.get("graduation_path_codes", ()))
    pending_zc_buckets: frozenset[str] = frozenset(
        rubric_context.get("pending_zero_credit_buckets", ())
    )
    total_terms_horizon: int = max(8, int(rubric_context.get("total_terms", 8) or 8))
    is_senior_phase: bool = workspace.target_semester >= total_terms_horizon - 2

    # Schedule-aware auto-recommendation for eligible outside-CTĐT (TCTD) courses
    def _section_fits_fixed_schedule(sec: WorkspaceSection) -> bool:
        if (flt.exclude_full and sec.is_full) or not sec.slots:
            return False
        if section_has_internal_campus_violation(
            sec, flt.min_gap_periods, flt.forbid_same_day_switch
        ):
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
        dict[tuple[int, str], cp_model.IntVar],
        list[cp_model.IntVar],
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
                    and not section_matches_group(s, cur_grp)
                ):
                    d1_edit_flags.append(v)
                if (
                    code not in locked_map
                    and not (
                        (not flt.allow_d1_edits or flt.max_d1_edits == 0)
                        and section_matches_group(s, cur_grp)
                    )
                    and section_has_internal_campus_violation(
                        s, flt.min_gap_periods, flt.forbid_same_day_switch
                    )
                ):
                    model.add(v == 0)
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
                if code not in locked_map and section_has_internal_campus_violation(
                    s, flt.min_gap_periods, flt.forbid_same_day_switch
                ):
                    model.add(v == 0)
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

        # TCTD & Major Elective remaining-credit caps (also enforced at remaining == 0 so
        # already-satisfied elective blocks are not over-stuffed; always keeps pinned/forced
        # courses and guards joint min_credits reachability to avoid spurious INFEASIBLE).
        max_avail_tc = d1_credits + sum(
            courses_by_code[c].credits
            for c in extra_codes
            if c not in zero_credit_policies and courses_by_code[c].credits > 0
        )

        fe_quota_cp = int(block_quotas.get("free_elective", 0))
        fe_done_cp = int(block_done_credits.get("free_elective", 0))
        fe_rem_cp = max(0, fe_quota_cp - fe_done_cp) if fe_quota_cp > 0 else 0
        tctd_cp_codes = [
            c
            for c in extra_codes
            if courses_by_code[c].canonical_category == "free_elective"
            and not assessments[c].is_retake
            and courses_by_code[c].credits > 0
        ]
        if fe_quota_cp > 0 and tctd_cp_codes:
            pinned_tctd_cr = sum(
                courses_by_code[c].credits
                for c in tctd_cp_codes
                if c in pinned_set or c in force_include_set
            )
            eff_tctd_cap = max(fe_rem_cp + 1, pinned_tctd_cr) if fe_rem_cp > 0 else pinned_tctd_cr
            tctd_total_cr = sum(courses_by_code[c].credits for c in tctd_cp_codes)
            if (
                tctd_total_cr > eff_tctd_cap
                and (max_avail_tc - (tctd_total_cr - eff_tctd_cap)) >= flt.min_credits
            ):
                model.add(
                    sum(courses_by_code[c].credits * take_var[c] for c in tctd_cp_codes)
                    <= eff_tctd_cap
                )
                max_avail_tc -= tctd_total_cr - eff_tctd_cap

        me_quota_cp = int(block_quotas.get("major_elective", 0))
        me_done_cp = int(block_done_credits.get("major_elective", 0))
        me_rem_cp = max(0, me_quota_cp - me_done_cp) if me_quota_cp > 0 else 0
        me_cp_codes = [
            c
            for c in extra_codes
            if courses_by_code[c].canonical_category == "major_elective"
            and not assessments[c].is_retake
            and courses_by_code[c].credits > 0
        ]
        if me_quota_cp > 0 and me_cp_codes:
            pinned_me_cr = sum(
                courses_by_code[c].credits
                for c in me_cp_codes
                if c in pinned_set or c in force_include_set
            )
            eff_me_cap = max(me_rem_cp + 2, pinned_me_cr) if me_rem_cp > 0 else pinned_me_cr
            me_total_cr = sum(courses_by_code[c].credits for c in me_cp_codes)
            if (
                me_total_cr > eff_me_cap
                and (max_avail_tc - (me_total_cr - eff_me_cap)) >= flt.min_credits
            ):
                model.add(
                    sum(courses_by_code[c].credits * take_var[c] for c in me_cp_codes) <= eff_me_cap
                )
                max_avail_tc -= me_total_cr - eff_me_cap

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

        # Corequisite (SH) hard coupling: taking A requires taking every unmet corequisite B together
        for c_code, reqs in corequisite_pairs.items():
            if c_code not in take_var:
                continue
            for req in reqs:
                if req in take_var:
                    model.add(take_var[c_code] <= take_var[req])

        # ĐHNB K25+ Japanese KT + KN pairing: take same-level KT & KN together when both are
        # schedulable in CP-SAT (never kill a standalone failed retake or explicit single-pin).
        def _is_cp_schedulable_jp(jp_code: str) -> bool:
            if jp_code in force_include_set or jp_code in pinned_set or jp_code in anchor_map:
                return True
            pol = zero_credit_policies.get(jp_code)
            if pol is not None:
                return bool(pol.allow_in_cp_sat)
            if courses_by_code[jp_code].credits == 0:
                return jp_code in failed_codes or assessments[jp_code].tier == 1
            return True

        if track_profile.jp_curriculum_variant == "dhnb_k25":
            for kt_code, kn_code in JP_DHNB_K25_PAIRS:
                if kt_code in take_var and kn_code in take_var:
                    kt_ov = kt_code in pinned_set or kt_code in force_include_set
                    kn_ov = kn_code in pinned_set or kn_code in force_include_set
                    one_failed_only = (kt_code in failed_codes) ^ (kn_code in failed_codes)
                    if (
                        not (kt_ov ^ kn_ov)
                        and not one_failed_only
                        and _is_cp_schedulable_jp(kt_code)
                        and _is_cp_schedulable_jp(kn_code)
                    ):
                        model.add(take_var[kt_code] == take_var[kn_code])

        # Pairwise week-aware time & campus-travel conflicts
        cell_known: dict[tuple[int, int], dict[int, dict[int, cp_model.IntVar]]] = defaultdict(
            lambda: defaultdict(dict)
        )
        cell_wild: dict[tuple[int, int], dict[int, cp_model.IntVar]] = defaultdict(dict)
        day_entries: dict[int, list[tuple[str, cp_model.IntVar, WorkspaceSlot, frozenset[int]]]] = (
            defaultdict(list)
        )
        for code, _idx, v, s in all_sec_entries:
            vid = id(v)
            for sl in s.slots:
                w_set = slot_week_set(sl)
                for p in range(sl.start, sl.end + 1):
                    cell = (sl.day, p)
                    if w_set:
                        by_wk = cell_known[cell]
                        for w in w_set:
                            by_wk[w][vid] = v
                    else:
                        cell_wild[cell][vid] = v
                day_entries[sl.day].append((code, v, sl, w_set))

        emitted_cell_cliques: set[frozenset[int]] = set()
        for cell in set(cell_known) | set(cell_wild):
            wild_map = cell_wild.get(cell, {})
            by_wk = cell_known.get(cell)
            if not by_wk:
                if len(wild_map) > 1:
                    ckey = frozenset(wild_map)
                    if ckey not in emitted_cell_cliques:
                        emitted_cell_cliques.add(ckey)
                        model.add_at_most_one(wild_map.values())
                continue
            for wk_map in by_wk.values():
                if wild_map:
                    merged_ids = frozenset(wk_map) | frozenset(wild_map)
                    if len(merged_ids) > 1 and merged_ids not in emitted_cell_cliques:
                        emitted_cell_cliques.add(merged_ids)
                        merged_vars = {**wild_map, **wk_map}
                        model.add_at_most_one(merged_vars.values())
                elif len(wk_map) > 1:
                    ckey = frozenset(wk_map)
                    if ckey not in emitted_cell_cliques:
                        emitted_cell_cliques.add(ckey)
                        model.add_at_most_one(wk_map.values())

        # Week-aware campus travel gap + same-day switch flags + per-week worst idle estimation
        switch_flags: list[cp_model.IntVar] = []
        idle_vars: list[cp_model.IntVar] = []
        for day, entries in day_entries.items():
            # Pairwise travel gap conflict (only when slots share at least one week)
            travel_seen: set[tuple[int, int]] = set()
            for (c1, v1, sl1, w1), (c2, v2, sl2, w2) in combinations(entries, 2):
                if c1 == c2:
                    continue
                if w1 and w2 and w1.isdisjoint(w2):
                    continue
                if {sl1.campus, sl2.campus} == _PHYSICAL_CAMPUSES:
                    gap = max(sl1.start, sl2.start) - min(sl1.end, sl2.end) - 1
                    if gap >= 0 and (flt.forbid_same_day_switch or gap < flt.min_gap_periods):
                        pair_key = (min(id(v1), id(v2)), max(id(v1), id(v2)))
                        if pair_key not in travel_seen:
                            travel_seen.add(pair_key)
                            model.add_at_most_one(v1, v2)

            known_day_weeks = sorted({w for _, _, _, ws in entries for w in ws})
            week_keys = known_day_weeks if known_day_weeks else [0]

            # Group CS1/CS2 co-occurrence and idle occupancy by active week patterns
            campus_patterns: dict[
                tuple[tuple[int, ...], tuple[int, ...]],
                tuple[list[cp_model.IntVar], list[cp_model.IntVar]],
            ] = {}
            idle_patterns: dict[
                tuple[tuple[int, tuple[int, ...]], ...],
                list[tuple[int, list[cp_model.IntVar]]],
            ] = {}

            for wk in week_keys:
                cs1_map: dict[int, cp_model.IntVar] = {}
                cs2_map: dict[int, cp_model.IntVar] = {}
                p_map: dict[int, dict[int, cp_model.IntVar]] = defaultdict(dict)
                for _, v, sl, ws in entries:
                    if wk != 0 and ws and wk not in ws:
                        continue
                    vid = id(v)
                    if sl.campus == "CS1":
                        cs1_map[vid] = v
                    elif sl.campus == "CS2":
                        cs2_map[vid] = v
                    for p in range(sl.start, sl.end + 1):
                        p_map[p][vid] = v
                if cs1_map and cs2_map:
                    cp_key = (tuple(sorted(cs1_map)), tuple(sorted(cs2_map)))
                    if cp_key not in campus_patterns:
                        campus_patterns[cp_key] = (
                            [cs1_map[k] for k in cp_key[0]],
                            [cs2_map[k] for k in cp_key[1]],
                        )
                if len(p_map) >= 2:
                    occ_key = tuple((p, tuple(sorted(p_map[p]))) for p in sorted(p_map))
                    if occ_key not in idle_patterns:
                        idle_patterns[occ_key] = [
                            (p, [p_map[p][k] for k in vids]) for p, vids in occ_key
                        ]

            day_sw_vars: list[cp_model.IntVar] = []
            for p_idx, (cs1_vs, cs2_vs) in enumerate(campus_patterns.values()):
                if len(cs1_vs) == 1:
                    at1 = cs1_vs[0]
                else:
                    at1 = model.new_bool_var(f"cs1_d{day}_{p_idx}")
                    model.add_max_equality(at1, cs1_vs)
                if len(cs2_vs) == 1:
                    at2 = cs2_vs[0]
                else:
                    at2 = model.new_bool_var(f"cs2_d{day}_{p_idx}")
                    model.add_max_equality(at2, cs2_vs)
                if flt.forbid_same_day_switch:
                    model.add(at1 + at2 <= 1)
                else:
                    sw_p = model.new_bool_var(f"sw_d{day}_{p_idx}")
                    model.add_min_equality(sw_p, [at1, at2])
                    day_sw_vars.append(sw_p)
            if len(day_sw_vars) == 1:
                switch_flags.append(day_sw_vars[0])
            elif day_sw_vars:
                sw_day = model.new_bool_var(f"sw_d{day}")
                model.add_max_equality(sw_day, day_sw_vars)
                switch_flags.append(sw_day)

            # Worst single-week idle periods on this weekday
            day_gap_var: cp_model.IntVar | None = None
            occ_bool_cache: dict[tuple[int, ...], cp_model.IntVar] = {}
            for ip_idx, occ_spec in enumerate(idle_patterns.values()):
                mn_p, mx_p = occ_spec[0][0], occ_spec[-1][0]
                if mx_p - mn_p < 2:
                    continue
                occ: list[tuple[int, cp_model.IntVar]] = []
                for p, vs in occ_spec:
                    if len(vs) == 1:
                        occ.append((p, vs[0]))
                    else:
                        vkey = tuple(id(x) for x in vs)
                        b = occ_bool_cache.get(vkey)
                        if b is None:
                            b = model.new_bool_var(f"occ_d{day}_p{p}_{ip_idx}")
                            model.add_max_equality(b, vs)
                            occ_bool_cache[vkey] = b
                        occ.append((p, b))
                st_v = model.new_int_var(mn_p, 16, f"st_d{day}_{ip_idx}")
                en_v = model.new_int_var(0, mx_p, f"en_d{day}_{ip_idx}")
                model.add_min_equality(st_v, [p + (16 - p) * (1 - b) for p, b in occ])
                model.add_max_equality(en_v, [p * b for p, b in occ])
                if day_gap_var is None:
                    day_gap_var = model.new_int_var(0, 14, f"idle_d{day}")
                model.add(day_gap_var >= en_v - st_v + 1 - sum(b for _, b in occ))
            if day_gap_var is not None:
                idle_vars.append(day_gap_var)

        day_used_vars: dict[int, cp_model.IntVar] = {}
        half_day_used_vars: dict[tuple[int, str], cp_model.IntVar] = {}
        consec_free_vars: list[cp_model.IntVar] = []
        if track_days:
            for day in range(2, 9):
                entries_d = day_entries.get(day, ())
                day_sec_vs = list({id(v): v for _, v, _, _ in entries_d}.values())
                if day_sec_vs:
                    used_d = model.new_bool_var(f"used_d{day}")
                    model.add_max_equality(used_d, day_sec_vs)
                    day_used_vars[day] = used_d
                if 2 <= day <= 6 and entries_d:
                    am_vs = list(
                        {
                            id(v): v for _, v, sl, _ in entries_d if sl.start <= 6 and sl.end >= 1
                        }.values()
                    )
                    if am_vs:
                        used_am = model.new_bool_var(f"used_am_d{day}")
                        model.add_max_equality(used_am, am_vs)
                        half_day_used_vars[(day, "am")] = used_am
                    pm_vs = list(
                        {
                            id(v): v for _, v, sl, _ in entries_d if sl.start <= 12 and sl.end >= 7
                        }.values()
                    )
                    if pm_vs:
                        used_pm = model.new_bool_var(f"used_pm_d{day}")
                        model.add_max_equality(used_pm, pm_vs)
                        half_day_used_vars[(day, "pm")] = used_pm
            for day in range(2, 6):
                u_cur = day_used_vars.get(day)
                u_nxt = day_used_vars.get(day + 1)
                if u_cur is None and u_nxt is None:
                    continue
                cf = model.new_bool_var(f"consec_free_{day}_{day + 1}")
                if u_cur is not None:
                    model.add(cf <= 1 - u_cur)
                if u_nxt is not None:
                    model.add(cf <= 1 - u_nxt)
                consec_free_vars.append(cf)

        return (
            model,
            take_var,
            sec_vars,
            d1_edit_flags,
            switch_flags,
            idle_vars,
            day_used_vars,
            half_day_used_vars,
            consec_free_vars,
        )

    # Solve ranked unique clusters using per-cluster optimal cuts (fast & never redundant!)
    clusters_out: list[dict[str, Any]] = []
    seen_clusters: set[tuple[str, ...]] = set()
    status_label = "OPTIMAL"

    if not pin_errors and (
        eligible_new_codes or (flt.min_credits <= d1_credits <= flt.max_credits)
    ):
        # Unified 2-Tier Objective aligned with 9 RankModes & 4-Pillar 12-Criterion Rubric v2
        credit_weight = (
            110
            if flt.rank_mode == "max_credits"
            else (
                90
                if flt.rank_mode == "on_track"
                else (
                    (65 if is_senior_phase else 85)
                    if flt.rank_mode == "capstone_prep"
                    else (55 if flt.rank_mode == "free_days" else 75)
                )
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
            62
            if flt.rank_mode == "capstone_prep"
            else (
                58
                if flt.rank_mode == "on_track"
                else (48 if flt.rank_mode == "max_credits" else 30)
            )
        )
        unlock_kn_w = max(8, round(unlock_tq_w * 0.45))
        use_day_tracking = True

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
                m_half_day_vars,
                m_consec_free_vars,
            ) = _build_cp_model(eligible_new_codes, track_days=use_day_tracking)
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
                    zc_cls = zero_credit_classes.get(code)
                    is_pending_zc = bool(
                        zc_cls is not None
                        and zc_cls.schedulable
                        and (code in failed_codes or zc_cls.bucket in pending_zc_buckets)
                    )
                    if code in force_include_set:
                        course_scores.append(500 * t_out[code])
                    elif pol is not None:
                        if pol.allow_in_cp_sat:
                            zc_bonus = pol.cp_sat_bonus
                            if is_pending_zc:
                                if flt.rank_mode == "capstone_prep":
                                    zc_bonus += 140
                                elif flt.rank_mode == "on_track":
                                    zc_bonus += 60
                            course_scores.append(zc_bonus * t_out[code])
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
                    chain_d = int(transitive_unlocks.get(code.upper(), ((), 0))[1])
                    if flt.rank_mode == "capstone_prep":
                        if code.upper() in grad_path_codes:
                            score += 180
                        if chain_d >= 2:
                            score += 55 * min(3, chain_d - 1)
                        if not is_senior_phase:
                            if (
                                c_obj.canonical_category in _FRONTLOAD_CLEAR_CATEGORIES
                                or c_obj.outside_ctdt
                            ):
                                score += 95
                        elif c_obj.canonical_category == "graduation":
                            score += 260
                    elif flt.rank_mode == "on_track":
                        if code.upper() in grad_path_codes:
                            score += 90
                        if chain_d >= 2:
                            score += 25 * min(3, chain_d - 1)

                if a.tier == 1:
                    score += 480
                    if _is_overdue_mandatory(code):
                        score += 220 if flt.rank_mode in {"on_track", "capstone_prep"} else 110
                    elif _is_on_term_mandatory(code):
                        score += 110 if flt.rank_mode in {"on_track", "capstone_prep"} else 45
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
                        score -= 110 if flt.rank_mode in {"on_track", "capstone_prep"} else 55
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
                    r.kind == "recommended" and r.code.upper() not in effective_passed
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
                    terms.append((-460 if day in {7, 8} else -360) * used_d)
                for hd_v in m_half_day_vars.values():
                    terms.append(-120 * hd_v)
                for cf_v in m_consec_free_vars:
                    terms.append(110 * cf_v)
            elif use_day_tracking:
                w_weekend = -160 if flt.rank_mode in {"light_load", "capstone_prep"} else -95
                w_day = -70 if flt.rank_mode in {"light_load", "capstone_prep"} else -35
                w_half = -35 if flt.rank_mode in {"light_load", "capstone_prep"} else -16
                w_consec = 35 if flt.rank_mode in {"light_load", "capstone_prep"} else 15
                for day, used_d in m_day_vars.items():
                    terms.append((w_weekend if day in {7, 8} else w_day) * used_d)
                for hd_v in m_half_day_vars.values():
                    terms.append(w_half * hd_v)
                for cf_v in m_consec_free_vars:
                    terms.append(w_consec * cf_v)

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
                rubric_context=rubric_context,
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
        if len(model.proto.variables) <= 250:
            solver.parameters.linearization_level = 0
            solver.parameters.cp_model_probing_level = 0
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
                    status_label = "TIME_LIMIT" if st == cp_model.UNKNOWN else "INFEASIBLE"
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
                has_zero_credit_pending=has_zc_pending,
                rubric_context=rubric_context,
            )
            cl["rubric_score"] = r_score
            cl["rubric_grade"] = r_grade
            cl["rubric_breakdown"] = r_breakdown
            cl["rubric_summary"] = r_summary
            cl["rubric_max_credits"] = max_possible_credits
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
                        if sl1.day != sl2.day or not slots_share_week(sl1, sl2):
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
            m_pair, tv_pair, _, _, _, _, _, _, _ = _build_cp_model([c1, c2])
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
                "on_graduation_path": code.upper() in grad_path_codes,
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
                        "restriction_note": s.restriction_note,
                        "slots": ", ".join(
                            f"{format_weekday_short_vi(sl.day)} P{sl.start}-{sl.end} ({sl.room or sl.campus})"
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
        term=workspace.term,
    )

    return {
        "status": status_label,
        "pin_errors": pin_errors,
        "busy_lock_warnings": busy_lock_warnings,
        "rank_mode": flt.rank_mode,
        "anchor_mode": effective_anchor_mode,
        "focus_tracks": focus_tracks,
        "plan_ranking_rubric": build_plan_ranking_rubric(
            flt.rank_mode,
            has_d1=has_d1,
            has_tracks=has_tracks,
            has_zero_credit_pending=has_zc_pending,
        ),
        "plan_ranking_pillars": list(PLAN_RANKING_PILLARS),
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

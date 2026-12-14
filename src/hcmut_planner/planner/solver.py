"""OR-Tools CP-SAT multi-cluster timetable solver & response builder (Layer 3)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations
from math import gcd
from time import monotonic
from typing import Any

from ortools.sat.python import cp_model

from ..catalog.store import load_shared_courses
from ..domain.models import (
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.schedule import section_has_internal_campus_violation, travel_gap_blocks
from ..domain.text import format_weekday_short_vi
from ..rules.academic import (
    PLAN_RANKING_LABELS,
    PLAN_RANKING_PILLARS,
    WORKLOAD_RUBRIC,
    WORKLOAD_SCALE,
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
from ..rules.config import pe_part
from ..rules.gpa import build_gpa_workspace_summary
from ..rules.tctd import (
    TctdStudentContext,
    audit_tctd_progress,
    evaluate_tctd_solver_recommendation,
)
from ..rules.term_policy import effective_filter
from ..rules.zero_credit import (
    audit_student_requirements,
    classify_zero_credit_course,
)
from .cluster import build_cluster_from_context, tuition_sort_key
from .conflicts import SectionConflictIndex, representative_week_bits
from .constraints import CourseConstraintSpec
from .context import SolveContext
from .demand import demand_fees, recommend_demand
from .eligibility import _prepare_solve_context
from .rubric import (
    _ANCHOR_BACKUP_EXTRA_COURSE_PENALTY,
    _ANCHOR_BACKUP_KEEP_COURSE_BONUS,
    _ANCHOR_BACKUP_KEEP_SECTION_BONUS,
    _ANCHOR_EDIT_EXTRA_COURSE_PENALTY,
    _ANCHOR_EDIT_KEEP_COURSE_BONUS,
    _ANCHOR_EDIT_KEEP_SECTION_BONUS,
    _FORCE_INCLUDE_BONUS,
    _FRIEND_MATCH_WEIGHTS,
    _FRONTLOAD_CLEAR_CATEGORIES,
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


@dataclass(frozen=True, slots=True)
class BuiltCpModel:
    """Structured output of ``CpSatModelBuilder.build_base_model``."""

    model: cp_model.CpModel
    take_var: dict[str, cp_model.IntVar]
    sec_vars: dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]]
    d1_edit_flags: list[cp_model.IntVar]
    switch_flags: list[cp_model.IntVar]
    idle_vars: list[cp_model.IntVar]
    day_used_vars: dict[int, cp_model.IntVar]
    half_day_used_vars: dict[tuple[int, str], cp_model.IntVar]
    consec_free_vars: list[cp_model.IntVar]


class CpSatModelBuilder:
    """Builds week-aware CP-SAT timetable models & extracts cluster solutions from ``SolveContext``."""

    def __init__(
        self,
        workspace: WorkspaceData,
        flt: InteractiveFilter,
        ctx: SolveContext,
        constraint_spec: CourseConstraintSpec,
        *,
        tctd_recs_by_code: Mapping[str, dict[str, Any]] | None = None,
    ) -> None:
        self.workspace = workspace
        self.flt = flt
        self.ctx = ctx
        self.constraint_spec = constraint_spec
        self.tctd_recs_by_code = tctd_recs_by_code or {}
        self.demand_fees = demand_fees(workspace, ctx)
        self.conflicts = SectionConflictIndex(
            ctx.usable_sections, flt.min_gap_periods, flt.forbid_same_day_switch
        )

    def budget_issue(self) -> str:
        """Report only provable overruns; missing prices never certify an affordable plan."""
        limit = self.flt.budget_vnd
        ctx = self.ctx
        if limit is None or ctx.pin_errors or not ctx.solvable_codes:
            return ""
        required = ctx.pinned_set | set(ctx.d1_map)
        lower = []
        upper = []
        for code in required or ctx.solvable_codes:
            options = (
                [self.demand_fees[code]]
                if code in self.demand_fees
                else [ctx.section_fees[s] for s in ctx.usable_sections.get(code, ())]
            )
            if not options:
                return ""
            lower.append(min(f.lower_bound or 0 for f in options))
            upper.append(
                min((f.upper_bound for f in options if f.upper_bound is not None), default=None)
            )
        if (sum(lower) if required else min(lower)) > limit:
            return "over"
        if None in upper:
            return "unknown"
        return "unverified"

    def build_base_model(
        self,
        extra_codes: list[str],
        *,
        track_days: bool = False,
        include_credit_bounds: bool = False,
        include_max_retakes: bool = False,
        include_disallowed_zc: bool = False,
    ) -> BuiltCpModel:
        """Build the hard-constrained CP-SAT model (variables, schedule cliques, travel, and specs)."""
        return self._build_model(
            extra_codes,
            track_days=track_days,
            include_credit_bounds=include_credit_bounds,
            include_max_retakes=include_max_retakes,
            include_disallowed_zc=include_disallowed_zc,
        )

    def build_pair_feasibility_model(self, left: str, right: str) -> cp_model.CpModel:
        """Check this course pair and its D1 obligations without scored schedule variables."""
        built = self._build_model([left, right], feasibility_only=True)
        built.model.add(built.take_var[left] == 1)
        built.model.add(built.take_var[right] == 1)
        return built.model

    def _build_model(
        self,
        extra_codes: list[str],
        *,
        track_days: bool = False,
        include_credit_bounds: bool = False,
        include_max_retakes: bool = False,
        include_disallowed_zc: bool = False,
        feasibility_only: bool = False,
    ) -> BuiltCpModel:
        ctx = self.ctx
        flt = self.flt
        if tuple(extra_codes) == self.constraint_spec.candidate_codes:
            spec = self.constraint_spec
        else:
            spec = CourseConstraintSpec.from_context(ctx, flt, extra_codes=extra_codes)

        model = cp_model.CpModel()
        take_var: dict[str, cp_model.IntVar] = {}
        sec_vars: dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]] = {}
        d1_edit_flags: list[cp_model.IntVar] = []
        if ctx.planning_state == "demand":
            take_var = {code: model.new_bool_var(f"take_{code}") for code in extra_codes}
            spec.apply_to_cp_model(model, take_var)
            if not ctx.d1_map:
                model.add_bool_or(list(take_var.values()))
            if spec.budget_vnd is not None:
                fixed = model.new_constant(1)
                spec.apply_budget(
                    model, ((take_var.get(c, fixed), item) for c, item in self.demand_fees.items())
                )
            return BuiltCpModel(model, take_var, {}, [], [], [], {}, {}, [])

        # D1 mandatory courses
        for code in ctx.d1_map:
            secs = ctx.usable_sections.get(code, [])
            if not secs:
                continue
            c_vars: list[cp_model.IntVar] = []
            for idx, s in enumerate(secs):
                v = model.new_bool_var(f"d1_{code}_{idx}")
                sec_vars[(code, idx)] = (v, s)
                c_vars.append(v)
                if spec.is_counted_d1_edit(code, s):
                    d1_edit_flags.append(v)
                if not spec.is_section_internally_allowed(code, s):
                    model.add(v == 0)
            model.add(sum(c_vars) == 1)

        if d1_edit_flags:
            model.add(sum(d1_edit_flags) <= spec.max_d1_edits_allowed)

        # Candidate new courses
        for code in extra_codes:
            secs = ctx.usable_sections[code]
            t = model.new_bool_var(f"take_{code}")
            take_var[code] = t
            c_vars = []
            for idx, s in enumerate(secs):
                v = model.new_bool_var(f"sec_{code}_{idx}")
                sec_vars[(code, idx)] = (v, s)
                c_vars.append(v)
                if not spec.is_section_internally_allowed(code, s):
                    model.add(v == 0)
            model.add(sum(c_vars) == t)

        # Shared hard course-set constraints (pins, B.2.3, elective caps, TCTD conflicts, 0-TC, SH, K25 JP)
        spec.apply_to_cp_model(
            model,
            take_var,
            include_credit_bounds=include_credit_bounds,
            include_max_retakes=include_max_retakes,
            include_disallowed_zc=include_disallowed_zc,
        )
        if ctx.policy.is_summer and not feasibility_only:
            if not ctx.d1_map:
                model.add_bool_or(list(take_var.values()))
            spec.apply_budget(model, ((v, ctx.section_fees[s]) for v, s in sec_vars.values()))

        if feasibility_only:
            # Each target course already has at most one chosen section. Combine its
            # conflicting alternatives into one clique with the other section.
            by_code: dict[str, list[cp_model.IntVar]] = {}
            for (code, _idx), (v, sec) in sec_vars.items():
                for other_code, others in by_code.items():
                    if other_code == code:
                        continue
                    blocked = self.conflicts.blocked_sections(other_code, sec)
                    if blocked:
                        clique = [v]
                        while blocked:
                            bit = blocked & -blocked
                            clique.append(others[bit.bit_length() - 1])
                            blocked ^= bit
                        model.add_at_most_one(clique)
                by_code.setdefault(code, []).append(v)
            return BuiltCpModel(model, take_var, sec_vars, d1_edit_flags, [], [], {}, {}, [])

        day_entries: dict[int, list[tuple[cp_model.IntVar, WorkspaceSlot, int]]] = defaultdict(list)
        for v, sec in sec_vars.values():
            for slot, weeks in self.conflicts.meetings(sec):
                day_entries[slot.day].append((v, slot, weeks))
        emitted_cliques: set[tuple[int, ...]] = set()

        def exclude_together(members: dict[int, cp_model.IntVar]) -> None:
            if len(members) > 1:
                key = tuple(sorted(members))
                if key not in emitted_cliques:
                    emitted_cliques.add(key)
                    model.add_at_most_one(members.values())

        # Week-aware campus travel gap + same-day switch flags + per-week worst idle estimation
        switch_flags: list[cp_model.IntVar] = []
        idle_vars: list[cp_model.IntVar] = []
        for day, entries in day_entries.items():
            # Group CS1/CS2 co-occurrence and idle occupancy by active week patterns
            campus_patterns: dict[
                tuple[tuple[int, ...], tuple[int, ...]],
                tuple[list[cp_model.IntVar], list[cp_model.IntVar]],
            ] = {}
            idle_patterns: dict[
                tuple[tuple[int, tuple[int, ...]], ...],
                list[tuple[int, list[cp_model.IntVar]]],
            ] = {}

            for wk in representative_week_bits(ws for _, _, ws in entries):
                cs1_map: dict[int, cp_model.IntVar] = {}
                cs2_map: dict[int, cp_model.IntVar] = {}
                cs1_cells: dict[int, dict[int, cp_model.IntVar]] = defaultdict(dict)
                cs2_cells: dict[int, dict[int, cp_model.IntVar]] = defaultdict(dict)
                p_map: dict[int, dict[int, cp_model.IntVar]] = defaultdict(dict)
                for v, sl, ws in entries:
                    if ws and not ws & wk:
                        continue
                    vid = v.index
                    physical_cells = None
                    if sl.campus == "CS1":
                        cs1_map[vid] = v
                        physical_cells = cs1_cells
                    elif sl.campus == "CS2":
                        cs2_map[vid] = v
                        physical_cells = cs2_cells
                    for p in range(sl.start, sl.end + 1):
                        p_map[p][vid] = v
                        if physical_cells is not None and (
                            flt.forbid_same_day_switch or flt.min_gap_periods
                        ):
                            physical_cells[p][vid] = v
                for occupied in p_map.values():
                    exclude_together(occupied)
                # Each campus/period cell is already a clique in this active week.
                # For a forbidden trip, its union with the opposite cell is another
                # clique. A locked section appearing on both sides is counted once.
                for p, left in cs1_cells.items():
                    for q, right in cs2_cells.items():
                        gap = abs(p - q) - 1
                        if gap >= 0 and travel_gap_blocks(
                            gap, flt.min_gap_periods, flt.forbid_same_day_switch
                        ):
                            exclude_together(left | right)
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
            if not flt.forbid_same_day_switch:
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
                day_sec_vs = list({v.index: v for v, _, _ in entries_d}.values())
                if day_sec_vs:
                    used_d = model.new_bool_var(f"used_d{day}")
                    model.add_max_equality(used_d, day_sec_vs)
                    day_used_vars[day] = used_d
                if 2 <= day <= 6 and entries_d:
                    am_vs = list(
                        {
                            v.index: v for v, sl, _ in entries_d if sl.start <= 6 and sl.end >= 1
                        }.values()
                    )
                    if am_vs:
                        used_am = model.new_bool_var(f"used_am_d{day}")
                        model.add_max_equality(used_am, am_vs)
                        half_day_used_vars[(day, "am")] = used_am
                    pm_vs = list(
                        {
                            v.index: v for v, sl, _ in entries_d if sl.start <= 12 and sl.end >= 7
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

        return BuiltCpModel(
            model=model,
            take_var=take_var,
            sec_vars=sec_vars,
            d1_edit_flags=d1_edit_flags,
            switch_flags=switch_flags,
            idle_vars=idle_vars,
            day_used_vars=day_used_vars,
            half_day_used_vars=half_day_used_vars,
            consec_free_vars=consec_free_vars,
        )

    def build_scored_model(
        self,
    ) -> tuple[
        cp_model.CpModel,
        dict[str, cp_model.IntVar],
        dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]],
    ]:
        """Build the full CP-SAT model with unified 2-tier objective aligned with 9 RankModes & Rubric v2."""
        ctx = self.ctx
        flt = self.flt
        ws = self.workspace
        effective_passed = ctx.effective_passed(flt.assume_current_term_passed)
        grad_path_codes = ctx.graduation_path_codes
        pending_zc_buckets = ctx.pending_zero_credit_buckets
        is_senior_phase = ws.target_semester >= ctx.total_terms_horizon - 2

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

        built = self.build_base_model(
            ctx.eligible_new_codes,
            track_days=True,
            include_credit_bounds=True,
            include_max_retakes=True,
            include_disallowed_zc=True,
        )
        m_out = built.model
        t_out = built.take_var
        s_out = built.sec_vars

        course_scores: list[cp_model.LinearExprT] = []
        for code in ctx.eligible_new_codes:
            c_obj = ctx.courses_by_code[code]
            a = ctx.assessments[code]
            pol = ctx.zero_credit_policies.get(code)
            if c_obj.credits == 0 or pol is not None:
                if code in self.constraint_spec.disallowed_zero_credit_codes:
                    continue
                zc_cls = ctx.zero_credit_classes.get(code)
                is_pending_zc = bool(
                    zc_cls is not None
                    and zc_cls.schedulable
                    and (code in ctx.failed_codes or zc_cls.bucket in pending_zc_buckets)
                )
                if code in ctx.force_include_set:
                    course_scores.append(500 * t_out[code])
                elif pol is not None and pol.allow_in_cp_sat:
                    zc_bonus = pol.cp_sat_bonus
                    if is_pending_zc:
                        if flt.rank_mode == "capstone_prep":
                            zc_bonus += 140
                        elif flt.rank_mode == "on_track":
                            zc_bonus += 60
                    course_scores.append(zc_bonus * t_out[code])
                elif code in ctx.failed_codes or a.tier == 1:
                    course_scores.append(380 * t_out[code])
                else:
                    course_scores.append(90 * t_out[code])
                continue

            rel = focus_relevance(a, flt.focus_track)
            score = c_obj.credits * credit_weight
            score += rel * 75
            if not a.is_retake:
                tq_u = len(a.unlocks_tq_codes)
                kn_u = max(0, len(a.unlocks_codes) - tq_u)
                if not ctx.policy.is_summer:
                    score += unlock_tq_w * min(3, tq_u) + unlock_kn_w * min(3, kn_u)
                elif code in grad_path_codes:
                    score += 300 if a.is_failed_retake else 150
                chain_d = int(ctx.transitive_unlocks.get(code.upper(), ((), 0))[1])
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
                if ctx.is_overdue_mandatory(code, ws.target_semester):
                    score += 220 if flt.rank_mode in {"on_track", "capstone_prep"} else 110
                elif ctx.is_on_term_mandatory(code, ws.target_semester):
                    score += 110 if flt.rank_mode in {"on_track", "capstone_prep"} else 45
            else:
                score += 90
                if a.is_retake:
                    _, grade_bonus = ctx.improvable[code]
                    if flt.rank_mode == "gpa_boost":
                        score += 160 + int(c_obj.credits * grade_bonus * 0.65)
                    elif ctx.eff_tier2_mode == "prefer_retake":
                        score += 120 + grade_bonus
                    elif ctx.eff_tier2_mode == "prefer_new":
                        score += 0
                    elif ctx.eff_tier2_mode == "balanced":
                        score += grade_bonus + (25 if flt.prefer_retake_over_hard_specialty else 0)
                    else:
                        score += grade_bonus
                elif ctx.eff_tier2_mode == "prefer_new" and flt.rank_mode != "gpa_boost":
                    score += 120
                if (
                    not a.is_retake
                    and a.canonical_category in ctx.satisfied_elective_blocks
                    and code not in ctx.force_include_set
                ):
                    score -= 110 if flt.rank_mode in {"on_track", "capstone_prep"} else 55
                elif (
                    not a.is_retake
                    and code in self.tctd_recs_by_code
                    and code not in ctx.force_include_set
                ):
                    score += int(self.tctd_recs_by_code[code].get("solver_bonus", 0))
                if ctx.is_far_future(code, ws.target_semester):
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
            if code in ctx.force_include_set:
                score += _FORCE_INCLUDE_BONUS
            course_scores.append(score * t_out[code])

        # Section-level tie-breakers (avoid tight seats / full seats) + soft friend/anchor bonuses
        terms: list[cp_model.LinearExprT] = list(course_scores)
        if ctx.policy.is_summer:
            # One bonus per newly satisfiable chain, even when two courses unlock it together.
            credit = self.constraint_spec.credit_value
            new_credits = sum(credit(c) for c in ctx.d1_map if c not in effective_passed) + sum(
                credit(c) * var for c, var in t_out.items() if c not in effective_passed
            )
            for target, (missing, required) in ctx.unlock_requirements.items():
                needed = missing.difference(ctx.d1_map)
                if (
                    target in ctx.d1_map
                    or (not needed and not required)
                    or not needed.issubset(t_out)
                ):
                    continue
                complete = m_out.new_bool_var(f"unlock_{target}")
                if needed:
                    m_out.add_bool_and([t_out[c] for c in needed]).only_enforce_if(complete)
                if required:
                    m_out.add(new_credits >= required).only_enforce_if(complete)
                if target in t_out:
                    m_out.add_implication(complete, ~t_out[target])
                terms.append((150 if target in grad_path_codes else 75) * complete)
        if ctx.friend_map:
            course_bonus, exact_group_bonus = _FRIEND_MATCH_WEIGHTS[flt.friend_match_mode]
            for code in ctx.eligible_new_codes:
                if code in ctx.friend_map:
                    terms.append(course_bonus * t_out[code])
            for (code, _idx), (v, s) in s_out.items():
                target_grp = ctx.friend_map.get(code, "")
                if target_grp and _section_matches_friend_group(s, target_grp):
                    terms.append(exact_group_bonus * v)
        if ctx.anchor_map and ctx.effective_anchor_mode != "none":
            if ctx.effective_anchor_mode == "edit":
                keep_course_bonus = _ANCHOR_EDIT_KEEP_COURSE_BONUS
                extra_course_penalty = _ANCHOR_EDIT_EXTRA_COURSE_PENALTY
                keep_section_bonus = _ANCHOR_EDIT_KEEP_SECTION_BONUS
            else:
                keep_course_bonus = _ANCHOR_BACKUP_KEEP_COURSE_BONUS
                extra_course_penalty = _ANCHOR_BACKUP_EXTRA_COURSE_PENALTY
                keep_section_bonus = _ANCHOR_BACKUP_KEEP_SECTION_BONUS
            for code in ctx.eligible_new_codes:
                if code in ctx.anchor_map:
                    terms.append(keep_course_bonus * t_out[code])
                elif code not in ctx.pinned_set and code not in ctx.force_include_set:
                    terms.append(extra_course_penalty * t_out[code])
            for (code, _idx), (v, s) in s_out.items():
                anchor_grp = ctx.anchor_map.get(code, "")
                if anchor_grp and _section_matches_friend_group(s, anchor_grp):
                    terms.append(keep_section_bonus * v)
        for (code, _idx), (v, s) in s_out.items():
            if (
                flt.custom_busy_slots
                and code in ctx.d1_map
                and code not in ctx.locked_map
                and _section_hits_busy_slots(s, flt.custom_busy_slots)
            ):
                terms.append(-50_000 * v)
            if s.is_full:
                terms.append(-200 * v)
            elif s.is_tight:
                terms.append(tight_penalty * v)
        for v in built.d1_edit_flags:
            terms.append(d1_edit_penalty * v)
        for v in built.switch_flags:
            terms.append(switch_penalty * v)
        for gv in built.idle_vars:
            terms.append(idle_penalty * gv)
        if flt.rank_mode == "free_days":
            for day, used_d in built.day_used_vars.items():
                terms.append((-460 if day in {7, 8} else -360) * used_d)
            for hd_v in built.half_day_used_vars.values():
                terms.append(-120 * hd_v)
            for cf_v in built.consec_free_vars:
                terms.append(110 * cf_v)
        else:
            w_weekend = -160 if flt.rank_mode in {"light_load", "capstone_prep"} else -95
            w_day = -70 if flt.rank_mode in {"light_load", "capstone_prep"} else -35
            w_half = -35 if flt.rank_mode in {"light_load", "capstone_prep"} else -16
            w_consec = 35 if flt.rank_mode in {"light_load", "capstone_prep"} else 15
            for day, used_d in built.day_used_vars.items():
                terms.append((w_weekend if day in {7, 8} else w_day) * used_d)
            for hd_v in built.half_day_used_vars.values():
                terms.append(w_half * hd_v)
            for cf_v in built.consec_free_vars:
                terms.append(w_consec * cf_v)

        quality = cp_model.LinearExpr.sum(terms)
        if ctx.policy.is_summer:
            # Break equal scores by total cost, not a sum of per-group price ranks.
            # Divide by the common VND unit to keep CP-SAT coefficients small.
            prices = (
                [(v, self.demand_fees[c].upper_bound) for c, v in t_out.items()]
                if ctx.planning_state == "demand"
                else [(v, ctx.section_fees[s].upper_bound) for v, s in s_out.values()]
            )
            known = [price for _, price in prices if price is not None]
            if known:
                unit = gcd(*known) or 1
                bound = (max(known) // unit) * len(ctx.solvable_codes)
                costs = [v * (price // unit) for v, price in prices if price is not None]
                unknown = [v for v, price in prices if price is None]
                if unknown:
                    unpriced = m_out.new_bool_var("unpriced")
                    m_out.add_max_equality(unpriced, unknown)
                    costs.append(unpriced * (bound + 1))
                    bound = 2 * bound + 1
                quality = quality * (bound + 1) - cp_model.LinearExpr.sum(costs)
        m_out.maximize(quality)
        return m_out, t_out, s_out

    def extract_solution(
        self,
        rank_idx: int,
        solver_obj: cp_model.CpSolver,
        sec_vars_map: dict[tuple[str, int], tuple[cp_model.IntVar, WorkspaceSection]],
    ) -> dict[str, Any]:
        """Extract one solved CP-SAT assignment into a full cluster dictionary."""
        ctx = self.ctx
        chosen_d1: dict[str, WorkspaceSection] = {}
        chosen_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
        for (code, _idx), (v, s) in sec_vars_map.items():
            if solver_obj.boolean_value(v):
                if code in ctx.d1_map:
                    chosen_d1[code] = s
                else:
                    chosen_add.append((ctx.courses_by_code[code], s, ctx.assessments[code]))
        return build_cluster_from_context(
            rank_idx=rank_idx,
            chosen_d1=chosen_d1,
            chosen_add=chosen_add,
            flt=self.flt,
            workspace=self.workspace,
            ctx=ctx,
        )


class ClusterSearchRunner:
    """Runs iterative no-good-cut cluster search, TCTD seeding, rubric ranking, & pairwise diagnostics."""

    def __init__(
        self,
        workspace: WorkspaceData,
        flt: InteractiveFilter,
        ctx: SolveContext,
        constraint_spec: CourseConstraintSpec,
        model_builder: CpSatModelBuilder,
        *,
        tctd_recs_by_code: Mapping[str, dict[str, Any]] | None = None,
    ) -> None:
        self.workspace = workspace
        self.flt = flt
        self.ctx = ctx
        self.constraint_spec = constraint_spec
        self.model_builder = model_builder
        self.tctd_recs_by_code = tctd_recs_by_code or {}

    def run_search(self) -> tuple[list[dict[str, Any]], str]:
        """Enumerate ranked unique course clusters with optional TCTD diversity seeding."""
        ctx = self.ctx
        flt = self.flt
        clusters_out: list[dict[str, Any]] = []
        seen_clusters: set[tuple[str, ...]] = set()
        status_label = "OPTIMAL"

        if ctx.pin_errors or not (
            ctx.eligible_new_codes or (flt.min_credits <= ctx.d1_credits <= flt.max_credits)
        ):
            return clusters_out, "INFEASIBLE"

        eligible_new_codes = ctx.eligible_new_codes
        eligible_safe_tctd = [
            c
            for c in eligible_new_codes
            if c in self.tctd_recs_by_code and self.tctd_recs_by_code[c].get("eligible_for_auto")
        ]
        want_tctd_seed = bool(
            eligible_safe_tctd
            and not ctx.tctd_satisfied_early
            and ctx.effective_anchor_mode == "none"
            and ctx.eff_tier2_mode != "retake_only"
            and flt.max_clusters >= 8
        )
        fe_quota_seed = int(ctx.block_quotas.get("free_elective", 0))
        fe_rem_seed = (
            max(0, fe_quota_seed - int(ctx.block_done_credits.get("free_elective", 0)))
            if fe_quota_seed > 0
            else 9
        )
        tctd_reserve = min(14, max(6, flt.max_clusters // 4)) if want_tctd_seed else 0
        primary_limit = flt.max_clusters - tctd_reserve

        model, take_var, sec_vars = self.model_builder.build_scored_model()
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        if len(model.proto.variables) <= 250:
            solver.parameters.linearization_level = 0
            solver.parameters.cp_model_probing_level = 0
        deadline = monotonic() + flt.time_limit_seconds

        # Primary diverse top clusters via exact course-set no-good cuts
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
            # D1 variables survive the next course-set exclusion. Hint the first
            # feasible assignment, never fix sections or reuse an excluded take vector.
            if not clusters_out and ctx.d1_map and primary_limit > 1:
                for (code, _idx), (var, _section) in sec_vars.items():
                    if (
                        code in ctx.d1_map
                        and len(ctx.usable_sections[code]) > 1
                        and solver.boolean_value(var)
                    ):
                        model.add_hint(var, 1)
            chosen_codes = tuple(
                sorted(c for c in eligible_new_codes if solver.boolean_value(take_var[c]))
            )
            if chosen_codes not in seen_clusters:
                seen_clusters.add(chosen_codes)
                clusters_out.append(
                    self.model_builder.extract_solution(len(clusters_out) + 1, solver, sec_vars)
                )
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

            if cap_1 > 0:
                self._seed_tctd_tier(
                    1,
                    exact=True,
                    target_new=cap_1,
                    tier_deadline=min(seed_end, monotonic() + 0.75),
                    eligible_safe_tctd=eligible_safe_tctd,
                    seen_clusters=seen_clusters,
                    seeded_codes_new=seeded_codes_new,
                    clusters_out=clusters_out,
                )
            if need_2 > 0 and (seed_end - monotonic()) > 0.08:
                self._seed_tctd_tier(
                    2,
                    exact=False,
                    target_new=need_2,
                    tier_deadline=seed_end,
                    eligible_safe_tctd=eligible_safe_tctd,
                    seen_clusters=seen_clusters,
                    seeded_codes_new=seeded_codes_new,
                    clusters_out=clusters_out,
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
                            self.model_builder.extract_solution(
                                len(clusters_out) + 1, solver, sec_vars
                            )
                        )
                    model.add_bool_or(
                        [
                            ~take_var[c] if c in chosen_codes else take_var[c]
                            for c in eligible_new_codes
                        ]
                    )

        return clusters_out, status_label

    def _seed_tctd_tier(
        self,
        target_cnt: int,
        *,
        exact: bool,
        target_new: int,
        tier_deadline: float,
        eligible_safe_tctd: list[str],
        seen_clusters: set[tuple[str, ...]],
        seeded_codes_new: list[tuple[str, ...]],
        clusters_out: list[dict[str, Any]],
    ) -> None:
        if target_new <= 0 or (tier_deadline - monotonic()) <= 0.05:
            return
        eligible_new_codes = self.ctx.eligible_new_codes
        t_model, t_take, t_secs = self.model_builder.build_scored_model()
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
        while added_here < target_new and len(clusters_out) < self.flt.max_clusters:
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
                    self.model_builder.extract_solution(len(clusters_out) + 1, t_solver, t_secs)
                )
                added_here += 1
            t_model.add_bool_or(
                [~t_take[c] if c in chosen_c else t_take[c] for c in eligible_new_codes]
            )

    def score_and_rank_clusters(self, clusters_out: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Apply Rubric v2 scoring, friend/anchor diffs, dominance-preserving ranking, and variant estimates."""
        if not clusters_out:
            return clusters_out
        ctx = self.ctx
        flt = self.flt
        counts = ctx.scoring_counts(self.workspace.target_semester)
        max_possible_credits = max(
            (int(cl["total_credits"]) for cl in clusters_out),
            default=flt.max_credits,
        )
        solvable_codes = ctx.solvable_codes
        requested_new_codes = ctx.requested_new_codes

        for cl in clusters_out:
            r_score, r_grade, r_breakdown, r_summary = score_plan_rubric(
                cl,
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
            cl["rubric_score"] = r_score
            cl["rubric_grade"] = r_grade
            cl["rubric_breakdown"] = r_breakdown
            cl["rubric_summary"] = r_summary
            cl["rubric_max_credits"] = max_possible_credits
            plan_cg = (
                _extract_plan_course_groups(cl)
                if (ctx.friend_map or (ctx.anchor_map and ctx.effective_anchor_mode != "none"))
                else {}
            )
            if ctx.friend_map:
                cl["friend_match"] = _compute_friend_match_stats(
                    plan_cg,
                    ctx.friend_map,
                    solvable_codes,
                    flt.friend_match_mode,
                )
            if ctx.anchor_map and ctx.effective_anchor_mode != "none":
                cl["anchor_diff"] = _compute_anchor_diff(
                    plan_cg,
                    ctx.anchor_map,
                    ctx.anchor_display_groups,
                    mode=ctx.effective_anchor_mode,
                    requested_new_codes=requested_new_codes,
                )

        def _friend_sort_prefix(c: dict[str, Any]) -> tuple[Any, ...]:
            if not ctx.friend_map:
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
                if not zc_target_buckets or b_id in zc_target_buckets:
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
                tuition_sort_key(c),
                c["cluster_id"],
            )
            if ctx.anchor_map and ctx.effective_anchor_mode == "edit":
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
            if ctx.anchor_map and ctx.effective_anchor_mode == "backup":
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
            if ctx.friend_map:
                return (*_friend_sort_prefix(c), dropped_failed_zc, -eff_score, *base_tail)
            return (dropped_failed_zc, -eff_score, *base_tail)

        clusters_out.sort(key=_cluster_sort_key)
        d1_codes_list = [c for c in ctx.d1_map if c in ctx.courses_by_code]
        for idx, cl in enumerate(clusters_out, start=1):
            cl["rank"] = idx
            cl_codes = list(
                dict.fromkeys(
                    [*d1_codes_list, *(str(x["code"]).upper() for x in cl["added_courses"])]
                )
            )
            _, v_cnt = _enumerate_section_assignments(
                cl_codes,
                ctx.usable_sections,
                constraint_spec=self.constraint_spec,
                conflict_index=self.model_builder.conflicts,
                max_nodes=1200,
                count_only_cap=24,
            )
            cl["variant_count"] = max(1, v_cnt)
        return clusters_out

    def _diagnose_pair_conflict(self, c1: str, c2: str) -> tuple[str, str]:
        ctx = self.ctx
        secs1 = ctx.usable_sections.get(c1, ())
        secs2 = ctx.usable_sections.get(c2, ())
        if not secs1 or not secs2:
            return "schedule_conflict", "Trùng khung giờ / đổi Đ1"

        index = self.model_builder.conflicts
        all_second = (1 << len(secs2)) - 1
        if all(index.blocked_sections(c2, first) == all_second for first in secs1):
            # Every pairing clashes. Prefer the first concrete period intersection
            # over a travel explanation, in the same order as the section lists.
            for first in secs1:
                for second in secs2:
                    for a, wa in index.meetings(first):
                        for b, wb in index.meetings(second):
                            if a.day != b.day or (wa and wb and not wa & wb):
                                continue
                            start, end = max(a.start, b.start), min(a.end, b.end)
                            if start <= end:
                                day_lbl = "CN" if a.day == 8 else f"T{a.day}"
                                p_lbl = f"tiết {start}" if start == end else f"tiết {start}–{end}"
                                return "direct_overlap", f"Trùng tiết {day_lbl} ({p_lbl})"
            return "campus_gap", "Xung đột chuyển CS1–CS2"

        if ctx.d1_map:
            if self.constraint_spec.max_d1_edits_allowed == 0:
                return "d1_limit", "Trùng lịch lớp Đợt 1"
            return "d1_limit", "Vượt giới hạn đổi Đ1"
        return "schedule_conflict", "Trùng khung giờ / đổi Đ1"

    def diagnose_pairwise_conflicts(self) -> list[dict[str, Any]]:
        """Check genuine pairwise schedule clashes among top relevant / pinned courses."""
        ctx = self.ctx
        flt = self.flt
        diag_pool = sorted(
            [
                c
                for c in ctx.eligible_new_codes
                if not is_management_b23(
                    c,
                    ctx.courses_by_code[c].groups,
                    canonical_category=ctx.courses_by_code[c].canonical_category,
                    primary_prefixes=ctx.primary_prefixes,
                )
                and pe_part(c, ctx.courses_by_code[c].name, ctx.courses_by_code[c].groups) is None
                and ctx.courses_by_code[c].canonical_category != "pe"
            ],
            key=lambda c: (
                c not in ctx.pinned_set,
                -focus_relevance(ctx.assessments[c], flt.focus_track),
                -int(ctx.assessments[c].is_retake),
                ctx.assessments[c].workload,
                c,
            ),
        )[:8]

        pairwise_conflicts: list[dict[str, Any]] = []
        if len(diag_pool) < 2:
            return pairwise_conflicts
        for c1, c2 in combinations(diag_pool, 2):
            model = self.model_builder.build_pair_feasibility_model(c1, c2)
            p_solver = cp_model.CpSolver()
            p_solver.parameters.num_search_workers = 1
            p_solver.parameters.max_time_in_seconds = 0.5
            if p_solver.solve(model) == cp_model.INFEASIBLE:
                cf_kind, cf_detail = self._diagnose_pair_conflict(c1, c2)
                pref_note = (
                    f" trong nhóm {', '.join(flt.allowed_prefixes)}" if flt.allowed_prefixes else ""
                )
                pairwise_conflicts.append(
                    {
                        "code_a": c1,
                        "name_a": ctx.courses_by_code[c1].name,
                        "code_b": c2,
                        "name_b": ctx.courses_by_code[c2].name,
                        "kind": cf_kind,
                        "detail": cf_detail,
                        "reason": f"Trùng khung tiết hoặc vượt giới hạn đổi Đ1{pref_note}",
                    }
                )
        return pairwise_conflicts


class SolveResponseAssembler:
    """Assembles TCTD recommendations, candidate/excluded tables, audits, and full API response."""

    def __init__(
        self,
        workspace: WorkspaceData,
        flt: InteractiveFilter,
        ctx: SolveContext,
        *,
        constraint_spec: CourseConstraintSpec | None = None,
        catalog_overlay: dict[str, Any] | None = None,
    ) -> None:
        self.workspace = workspace
        self.flt = flt
        self.ctx = ctx
        self.constraint_spec = (
            constraint_spec
            if constraint_spec is not None
            else CourseConstraintSpec.from_context(ctx, flt)
        )
        self.catalog_overlay = catalog_overlay

    def _section_fits_fixed_schedule(self, sec: WorkspaceSection) -> bool:
        flt = self.flt
        ctx = self.ctx
        spec = self.constraint_spec
        if (flt.exclude_full and sec.is_full) or not sec.slots:
            return False
        if section_has_internal_campus_violation(
            sec, spec.min_gap_periods, spec.forbid_same_day_switch
        ):
            return False
        if _section_hits_busy_slots(sec, spec.custom_busy_slots):
            return False
        needed_swaps = 0
        for d_code in ctx.d1_map:
            alt_secs = ctx.usable_sections.get(d_code, ())
            d1_sec = ctx.d1_original_sec.get(d_code)
            if d_code in spec.uncounted_d1_codes:
                has_uncounted_alt = any(
                    not (flt.exclude_full and alt.is_full)
                    and spec.is_section_internally_allowed(d_code, alt)
                    and not _section_hits_busy_slots(alt, spec.custom_busy_slots)
                    and not _sections_conflict(
                        sec, alt, spec.min_gap_periods, spec.forbid_same_day_switch
                    )
                    for alt in alt_secs
                )
                if not has_uncounted_alt:
                    return False
                continue
            if d1_sec is None:
                continue
            d1_ok = spec.is_section_internally_allowed(d_code, d1_sec) and not _sections_conflict(
                sec, d1_sec, spec.min_gap_periods, spec.forbid_same_day_switch
            )
            if not d1_ok:
                if d_code in spec.locked_map or spec.max_d1_edits_allowed <= 0:
                    return False
                has_compatible_alt = any(
                    alt is not d1_sec
                    and not (flt.exclude_full and alt.is_full)
                    and spec.is_section_internally_allowed(d_code, alt)
                    and not _section_hits_busy_slots(alt, spec.custom_busy_slots)
                    and not _sections_conflict(
                        sec, alt, spec.min_gap_periods, spec.forbid_same_day_switch
                    )
                    for alt in alt_secs
                )
                if not has_compatible_alt:
                    return False
                needed_swaps += 1
                if needed_swaps > spec.max_d1_edits_allowed:
                    return False
        return True

    def compute_tctd_recommendations(self) -> dict[str, dict[str, Any]]:
        """Evaluate schedule-aware auto-recommendations for eligible outside-CTĐT (TCTD) courses."""
        ctx = self.ctx
        flt = self.flt
        ws = self.workspace
        tctd_recs_by_code: dict[str, dict[str, Any]] = {}
        has_any_outside_cand = any(
            ctx.courses_by_code[c].outside_ctdt
            for c in ctx.eligible_new_codes
            if c in ctx.courses_by_code
        )
        if not has_any_outside_cand:
            return tctd_recs_by_code

        shared_for_rec = load_shared_courses(overlay=self.catalog_overlay)
        enr = ctx.program_enrichment
        eff_prog_id_rec = ws.program_id or (str(enr.get("program_id") or "") if enr else "")
        enr_map_rec = enr.get("courses") if enr else None
        ctdt_codes_rec = (set(enr_map_rec.keys()) if isinstance(enr_map_rec, dict) else set()) | {
            code_k
            for code_k, c_item in ctx.courses_by_code.items()
            if not c_item.outside_ctdt and c_item.canonical_category != "free_elective"
        }
        eff_passed_rec = ctx.effective_passed(flt.assume_current_term_passed)
        taken_rec = eff_passed_rec | set(ctx.d1_map)
        fe_quota_rec = int(ctx.block_quotas.get("free_elective", 0))
        fe_done_rec = int(ctx.block_done_credits.get("free_elective", 0))
        fe_rem_rec: int | None = max(0, fe_quota_rec - fe_done_rec) if fe_quota_rec > 0 else None

        for code in ctx.eligible_new_codes:
            c_obj = ctx.courses_by_code.get(code)
            if c_obj is None or not c_obj.outside_ctdt:
                continue
            secs_for_c = ctx.usable_sections.get(code, [])
            sched_fits = any(self._section_fits_fixed_schedule(s) for s in secs_for_c)
            rec_ctx = TctdStudentContext(
                program_id=eff_prog_id_rec,
                faculty_name=ws.faculty_name,
                ctdt_codes=frozenset(ctdt_codes_rec),
                taken_codes=frozenset(taken_rec - {code}),
                effective_passed_codes=frozenset(eff_passed_rec),
                b23_done=ctx.b23_done,
                projected_tctl=ctx.standing.projected_tctl,
                free_elective_quota=fe_quota_rec,
                free_elective_remaining=fe_rem_rec,
                free_elective_satisfied=ctx.tctd_satisfied_early,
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
        return tctd_recs_by_code

    def assemble(
        self,
        *,
        clusters_out: list[dict[str, Any]],
        status_label: str,
        pairwise_conflicts: list[dict[str, Any]],
        tctd_recs_by_code: Mapping[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Assemble the full ``solve_interactive`` response payload."""
        ctx = self.ctx
        flt = self.flt
        ws = self.workspace
        enr = ctx.program_enrichment
        grad_path_codes = ctx.graduation_path_codes

        effective_program_id = ws.program_id or (str(enr.get("program_id") or "") if enr else "")
        shared_courses_catalog = load_shared_courses(overlay=self.catalog_overlay)
        has_open_major_electives = any(
            ctx.courses_by_code[c].canonical_category == "major_elective"
            and not ctx.courses_by_code[c].outside_ctdt
            for c in ctx.eligible_new_codes
            if c in ctx.courses_by_code
        )
        planned_extra_for_tctd = (
            tuple(c["code"] for c in clusters_out[0].get("added_courses", ()))
            if clusters_out
            else ()
        )
        tctd_audit_final = audit_tctd_progress(
            block_quotas=ctx.block_quotas,
            courses_by_code=ctx.courses_by_code,
            grades=ws.grades,
            active_codes=ctx.active_set,
            d1_codes=set(ctx.d1_map),
            shared_courses=shared_courses_catalog,
            program_enrichment=enr,
            program_id=effective_program_id,
            faculty_name=ws.faculty_name,
            primary_prefixes=ctx.primary_prefixes,
            b23_done=ctx.b23_done,
            projected_tctl=ctx.standing.projected_tctl,
            assume_current_term_passed=flt.assume_current_term_passed,
            has_open_major_electives=has_open_major_electives,
            planned_extra_codes=planned_extra_for_tctd,
        )
        free_elective_satisfied = (
            tctd_audit_final["status"] == "satisfied"
            or "free_elective" in ctx.satisfied_elective_blocks
        )
        taken_codes_for_tctd = ctx.effective_passed(flt.assume_current_term_passed) | set(
            ctx.d1_map
        )
        enr_course_map = enr.get("courses") if enr else None
        ctdt_codes_for_tctd = (
            set(enr_course_map.keys()) if isinstance(enr_course_map, dict) else set()
        ) | {
            code
            for code, c_item in ctx.courses_by_code.items()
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
                b23_done=ctx.b23_done,
                free_elective_satisfied=free_elective_satisfied,
                home_category=str((shared_courses_catalog.get(c_code) or {}).get("cat") or ""),
                credits=c_obj.credits,
                taken_codes=taken_codes_for_tctd,
                ctdt_codes=ctdt_codes_for_tctd,
                faculty_name=ws.faculty_name,
            )

        candidate_table = []
        for code in sorted(
            ctx.eligible_new_codes,
            key=lambda c: (
                ctx.assessments[c].tier,
                0 if (tctd_recs_by_code.get(c) or {}).get("recommended") else 1,
                -focus_relevance(ctx.assessments[c], flt.focus_track),
                ctx.assessments[c].workload,
                c,
            ),
        ):
            c_obj = ctx.courses_by_code[code]
            a = ctx.assessments[code]
            secs = ctx.usable_sections[code]
            tctd_rec = tctd_recs_by_code.get(code) or {}
            zc_cand = ctx.zero_credit_classes.get(code) or classify_zero_credit_course(
                c_obj.code,
                c_obj.name,
                credits=c_obj.credits,
                groups=c_obj.groups,
                canonical_category=c_obj.canonical_category,
                raw_catalog=c_obj.catalog,
                profile=ctx.track_profile,
            )
            cand_cat_short, cand_cat_full = course_catalog_label(
                c_obj.code,
                c_obj.name,
                c_obj.groups,
                c_obj.catalog,
                canonical_category=c_obj.canonical_category,
                track_labels=ctx.track_labels,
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
                        ctx.improvable[code][0].letter or str(ctx.improvable[code][0].score)
                        if code in ctx.improvable
                        else None
                    ),
                    "focus_score": focus_relevance(a, flt.focus_track),
                    "specialty_groups": list(a.specialty_groups),
                    "unlocks_codes": list(a.unlocks_codes),
                    "unlocks_tq_codes": list(a.unlocks_tq_codes),
                    "transitive_unlocks_tq_count": len(
                        ctx.transitive_unlocks.get(code.upper(), ((), 0))[0]
                    ),
                    "transitive_unlocks_tq_codes": list(
                        ctx.transitive_unlocks.get(code.upper(), ((), 0))[0][:12]
                    ),
                    "chain_depth": int(ctx.transitive_unlocks.get(code.upper(), ((), 0))[1]),
                    "on_graduation_path": code.upper() in grad_path_codes,
                    "pinned": code in ctx.pinned_set,
                    "force_included": code in ctx.force_include_set,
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
                            "seats": (
                                f"{s.registered}/{s.capacity}" if s.capacity is not None else "?"
                            ),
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
        for code, reason in sorted(ctx.excluded_reasons.items()):
            ex_obj = ctx.courses_by_code.get(code)
            excluded_list.append(
                {
                    "code": code,
                    "name": ex_obj.name if ex_obj is not None else code,
                    "credits": ex_obj.credits if ex_obj is not None else 0,
                    "reason": reason,
                    "reason_tag": ctx.excluded_tags.get(code, reason[:30]),
                    "category": ctx.excluded_categories.get(code, "filtered"),
                    "has_sections": bool(ctx.sections_by_code.get(code)),
                    "outside_ctdt": bool(ex_obj.outside_ctdt) if ex_obj is not None else False,
                    "tctd_warning": _tctd_warning_for(code, ex_obj),
                }
            )

        credit_counts: dict[str, int] = defaultdict(int)
        for cl in clusters_out:
            credit_counts[str(cl["total_credits"])] += 1

        planned_codes_for_health: set[str] = set(ctx.d1_map)
        if clusters_out:
            planned_codes_for_health.update(c["code"] for c in clusters_out[0]["added_courses"])

        curriculum_health = evaluate_curriculum_health(
            enr,
            ctx.courses_by_code,
            earned_codes=ctx.earned_codes,
            active_codes=ctx.active_set,
            planned_codes=planned_codes_for_health,
            standing=ctx.standing,
            target_semester=ws.target_semester,
            program_name=ws.program_name,
            faculty_name=ws.faculty_name,
            cohort_year=ws.cohort_year,
            primary_prefixes=ctx.primary_prefixes,
            eligible_codes=set(ctx.eligible_new_codes),
            d1_codes=set(ctx.d1_map),
            workspace_total_credits=ws.total_credits_required,
        )
        focus_tracks = build_program_focus_tracks(
            enr,
            courses_by_code=ctx.courses_by_code,
        )
        student_profile = infer_student_registration_profile(
            program=enr,
            applicable_label=ctx.matched_applicable_label,
            courses_by_code=ctx.courses_by_code,
            assessments=ctx.assessments,
            standing=ctx.standing,
            curriculum_health=curriculum_health,
            earned_codes=ctx.earned_codes,
            active_codes=ctx.active_set,
            failed_codes=ctx.failed_codes,
            improvable=ctx.improvable,
            registered_d1=ctx.d1_map,
            section_groups=[s.group for s in ws.sections],
            term=ws.term,
            active_term=ws.active_term,
            target_semester=ws.target_semester,
            program_name=ws.program_name,
            student_class=ws.student_class,
            detected_prefix=ws.detected_prefix,
            focus_tracks=focus_tracks,
        )

        d1_courses_out: list[dict[str, Any]] = []
        for code, grp in ctx.d1_map.items():
            d1_sec = ctx.d1_original_sec.get(code)
            trans_codes, chain_d = ctx.transitive_unlocks.get(code.upper(), ((), 0))
            d1_rem = (
                max(0, d1_sec.capacity - d1_sec.registered)
                if (
                    d1_sec is not None
                    and d1_sec.capacity is not None
                    and d1_sec.registered is not None
                )
                else None
            )
            d1_courses_out.append(
                {
                    "code": code,
                    "name": ctx.courses_by_code[code].name,
                    "credits": ctx.courses_by_code[code].credits,
                    "group": grp,
                    "alternatives": sum(1 for s in ctx.usable_sections.get(code, []) if s.slots),
                    "unlocks_codes": list(ctx.unlocks_by_code.get(code, ())),
                    "unlocks_tq_codes": list(ctx.unlocks_tq_by_code.get(code, ())),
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
            if ctx.planning_state not in {"demand", "unavailable"}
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
                top_plan_courses.append(
                    {"code": added_item["code"], "credits": added_item["credits"]}
                )
                top_plan_added_codes.add(str(added_item["code"]).upper())

        requirements_audit_final = audit_student_requirements(
            profile=ctx.track_profile,
            courses_by_code=ctx.courses_by_code,
            earned_codes=ctx.earned_codes,
            active_codes=ctx.active_set,
            d1_codes=set(ctx.d1_map),
            planned_codes=top_plan_added_codes,
            assume_current_term_passed=flt.assume_current_term_passed,
            block_quotas=ctx.block_quotas,
            block_done_credits=ctx.block_done_credits,
            plan_credits=int(clusters_out[0]["total_credits"]) if clusters_out else None,
            plan_courses=top_plan_courses if clusters_out else (),
            d1_credits=ctx.d1_credits,
            min_credits=flt.min_credits,
            term=ws.term,
        )

        return {
            "status": status_label,
            "term_policy": ctx.policy.to_dict(),
            "planning_state": ctx.planning_state,
            "offering_states": ws.offering_states,
            "pin_errors": ctx.pin_errors,
            "busy_lock_warnings": ctx.busy_lock_warnings,
            "rank_mode": flt.rank_mode,
            "anchor_mode": ctx.effective_anchor_mode,
            "focus_tracks": focus_tracks,
            "plan_ranking_rubric": build_plan_ranking_rubric(
                flt.rank_mode,
                has_d1=ctx.has_d1,
                has_tracks=ctx.has_tracks,
                has_zero_credit_pending=ctx.has_zero_credit_pending,
                is_summer=ctx.policy.is_summer,
            ),
            "plan_ranking_pillars": list(PLAN_RANKING_PILLARS),
            "plan_ranking_modes": [{"id": k, "label": v} for k, v in PLAN_RANKING_LABELS.items()],
            "workload_rubric": list(WORKLOAD_RUBRIC),
            "workload_scale": list(WORKLOAD_SCALE),
            "curriculum_health": curriculum_health,
            "requirements_audit": requirements_audit_final,
            "student_profile": student_profile,
            "standing": {
                "earned_credits": ctx.standing.earned_credits,
                "active_credits": ctx.standing.active_credits,
                "projected_tctl": ctx.standing.projected_tctl,
                "year_level": ctx.standing.year_level,
                "unlocks_3xxx": ctx.standing.unlocks_3xxx,
                "unlocks_4xxx": ctx.standing.unlocks_4xxx,
                "gpa_4": ctx.standing.gpa_4,
                "gpa_10": ctx.standing.gpa_10,
            },
            "summary": {
                "term": ws.term,
                "dot_dk_name": ws.dot_dk_name,
                "program_name": ws.program_name,
                "program_id": effective_program_id,
                "program_code": (
                    ws.program_code or (str(enr.get("program_code") or "") if enr else "")
                ),
                "total_credits_required": int(curriculum_health["total_credits_required"]),
                "faculty_name": (ws.faculty_name or (enr["faculty"] if enr else "")),
                "cohort_year": (ws.cohort_year or (enr["cohort_year"] if enr else None)),
                "d1_count": len(ctx.d1_map),
                "d1_credits": ctx.d1_credits,
                "eligible_count": len(ctx.eligible_new_codes),
                "excluded_count": len(excluded_list),
                "clusters_count": len(clusters_out),
                "credit_counts": dict(sorted(credit_counts.items(), key=lambda kv: -int(kv[0]))),
                "dhnb_japanese_rule": (
                    {**ctx.dhnb_jp_rule, "allowed_groups": list(ctx.dhnb_jp_rule["allowed_groups"])}
                    if ctx.dhnb_jp_rule
                    else None
                ),
            },
            "d1_courses": d1_courses_out,
            "d1_dropped": [
                {
                    "code": code,
                    "name": ctx.courses_by_code[code].name if code in ctx.courses_by_code else code,
                    "credits": ctx.courses_by_code[code].credits
                    if code in ctx.courses_by_code
                    else 0,
                    "group": grp,
                }
                for code, grp in ctx.d1_dropped_map.items()
            ],
            "clusters": clusters_out,
            "total_variants_estimate": sum(int(cl.get("variant_count", 1)) for cl in clusters_out),
            "course_sections": ctx.course_sections,
            "candidates": candidate_table,
            "excluded": excluded_list,
            "free_elective_summary": tctd_audit_final,
            "pairwise_conflicts": pairwise_conflicts,
            "gpa_summary": build_gpa_workspace_summary(
                ws,
                courses_by_code=ctx.courses_by_code,
                program_enrichment=enr,
                curriculum_health=curriculum_health,
                student_profile=student_profile,
                planned_courses=planned_courses_for_gpa,
            ),
        }


def solve_interactive(
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    *,
    catalog_overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full HCMUT eligibility audit + ranked multi-cluster CP-SAT optimization."""
    flt = effective_filter(workspace, flt)
    ctx = _prepare_solve_context(workspace, flt, catalog_overlay=catalog_overlay)
    constraint_spec = CourseConstraintSpec.from_context(ctx, flt)
    assembler = SolveResponseAssembler(
        workspace,
        flt,
        ctx,
        constraint_spec=constraint_spec,
        catalog_overlay=catalog_overlay,
    )
    tctd_recs = assembler.compute_tctd_recommendations()
    model_builder = CpSatModelBuilder(
        workspace,
        flt,
        ctx,
        constraint_spec,
        tctd_recs_by_code=tctd_recs,
    )
    clusters_out: list[dict[str, Any]] = []
    demand_plans: list[dict[str, Any]] = []
    pairwise_conflicts: list[dict[str, Any]] = []
    if ctx.planning_state == "unavailable":
        status_label = "NO_TIMETABLE"
    elif ctx.planning_state == "demand":
        status_label = "INFEASIBLE"
        if not ctx.pin_errors and ctx.solvable_codes:
            model, take, _ = model_builder.build_scored_model()
            demand_plans, status_label = recommend_demand(
                workspace, flt, ctx, constraint_spec, model, take, model_builder.demand_fees
            )
    else:
        runner = ClusterSearchRunner(
            workspace,
            flt,
            ctx,
            constraint_spec,
            model_builder,
            tctd_recs_by_code=tctd_recs,
        )
        clusters_out, status_label = runner.run_search()
        if clusters_out:
            runner.score_and_rank_clusters(clusters_out)
        pairwise_conflicts = runner.diagnose_pairwise_conflicts()
    result = assembler.assemble(
        clusters_out=clusters_out,
        status_label=status_label,
        pairwise_conflicts=pairwise_conflicts,
        tctd_recs_by_code=tctd_recs,
    )
    result["demand_plans"] = demand_plans
    result["budget_issue"] = model_builder.budget_issue() if status_label == "INFEASIBLE" else ""
    return result

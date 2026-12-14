"""Shared hard-constraint specification SSOT for Layer 3 solver, variants, and upgrade radar."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ortools.sat.python import cp_model

from ..domain.models import (
    CustomBusySlot,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceSection,
)
from ..domain.schedule import section_has_internal_campus_violation, section_matches_group
from ..rules.academic import CourseAssessment, is_management_b23
from ..rules.config import JP_DHNB_K25_PAIRS
from ..rules.tctd import get_tctd_conflict_pairs
from ..rules.tuition import FeeItem
from ..rules.zero_credit import ZeroCreditSolverPolicy
from .context import SolveContext
from .rubric import _section_hits_busy_slots, _sections_conflict


@dataclass(frozen=True, slots=True)
class ElectiveCreditCap:
    """Remaining-credit cap applied to a non-retake elective block when min_credits stays reachable."""

    category: str
    codes: tuple[str, ...]
    effective_cap: int


@dataclass(frozen=True, slots=True)
class ZeroCreditGroupCap:
    """Per-bucket zero-credit cap (<= max(cap_group_limit, pinned_or_forced_in_group))."""

    group_key: str
    codes: tuple[str, ...]
    effective_limit: int


@dataclass(frozen=True)
class CourseConstraintSpec:
    """Single Source of Truth for hard academic and section-level constraints across Layer 3.

    Shared by:
    - ``planner.solver.CpSatModelBuilder`` (CP-SAT variable/constraint emission)
    - ``planner.variants`` (section-assignment backtracking & D1-edit counting)
    - ``planner.upgrade_radar`` (What-If opportunity validation & D1-edit limits)
    """

    candidate_codes: tuple[str, ...]
    d1_map: Mapping[str, str]
    locked_map: Mapping[str, str]
    uncounted_d1_codes: frozenset[str]
    pinned_codes: frozenset[str]
    force_include_codes: frozenset[str]
    anchor_codes: frozenset[str]
    allow_d1_edits: bool
    max_d1_edits_allowed: int
    min_credits: int
    max_credits: int
    d1_credits: int
    min_gap_periods: int
    forbid_same_day_switch: bool
    custom_busy_slots: tuple[CustomBusySlot, ...]
    credit_by_code: Mapping[str, int]
    b23_all_codes: frozenset[str]
    b23_candidate_codes: tuple[str, ...]
    b23_d1_count: int
    elective_credit_caps: tuple[ElectiveCreditCap, ...]
    tctd_conflict_pairs: tuple[tuple[str, str], ...]
    zero_credit_group_caps: tuple[ZeroCreditGroupCap, ...]
    disallowed_zero_credit_codes: frozenset[str]
    corequisite_implications: tuple[tuple[str, str], ...]
    dhnb_k25_jp_pairs: tuple[tuple[str, str], ...]
    max_retakes: int | None
    capped_retake_codes: frozenset[str]
    budget_vnd: int | None
    section_fees: Mapping[WorkspaceSection, FeeItem]

    @classmethod
    def from_context(
        cls,
        ctx: SolveContext,
        flt: InteractiveFilter,
        *,
        extra_codes: Sequence[str] | None = None,
    ) -> CourseConstraintSpec:
        """Build a canonical hard-constraint spec from a typed ``SolveContext`` & filter."""
        return cls._build(
            courses_by_code=ctx.courses_by_code,
            assessments=ctx.assessments,
            d1_map=ctx.d1_map,
            locked_map=ctx.locked_map,
            uncounted_d1_codes=ctx.uncounted_d1_codes,
            pinned_set=ctx.pinned_set,
            force_include_set=ctx.force_include_set,
            anchor_map=ctx.anchor_map,
            failed_codes=ctx.failed_codes,
            primary_prefixes=ctx.primary_prefixes,
            exempt_outside_tctd_codes=ctx.exempt_outside_tctd_codes,
            block_quotas=ctx.block_quotas,
            block_done_credits=ctx.block_done_credits,
            corequisite_pairs=ctx.corequisite_pairs,
            zero_credit_policies=ctx.zero_credit_policies,
            track_profile=ctx.track_profile,
            d1_credits=ctx.d1_credits,
            eligible_new_codes=ctx.eligible_new_codes,
            section_fees=ctx.section_fees,
            flt=flt,
            extra_codes=extra_codes,
        )

    @classmethod
    def from_mapping(
        cls,
        ctx: Mapping[str, Any],
        flt: InteractiveFilter | None = None,
        *,
        extra_codes: Sequence[str] | None = None,
    ) -> CourseConstraintSpec:
        """Build a hard-constraint spec from either ``SolveContext`` or a legacy context dict."""
        if isinstance(ctx, SolveContext) and flt is not None:
            return cls.from_context(ctx, flt, extra_codes=extra_codes)
        eff_flt = flt if flt is not None else InteractiveFilter()
        return cls._build(
            courses_by_code=ctx.get("courses_by_code") or {},
            assessments=ctx.get("assessments") or {},
            d1_map=ctx.get("d1_map") or {},
            locked_map=ctx.get("locked_map") or {},
            uncounted_d1_codes=ctx.get("uncounted_d1_codes") or (),
            pinned_set=ctx.get("pinned_set") or (),
            force_include_set=ctx.get("force_include_set") or (),
            anchor_map=ctx.get("anchor_map") or {},
            failed_codes=ctx.get("failed_codes") or (),
            primary_prefixes=tuple(ctx.get("primary_prefixes") or ()),
            exempt_outside_tctd_codes=ctx.get("exempt_outside_tctd_codes") or (),
            block_quotas=ctx.get("block_quotas") or {},
            block_done_credits=ctx.get("block_done_credits") or {},
            corequisite_pairs=ctx.get("corequisite_pairs") or {},
            zero_credit_policies=ctx.get("zero_credit_policies") or {},
            track_profile=ctx.get("track_profile"),
            d1_credits=int(ctx.get("d1_credits") or 0),
            eligible_new_codes=tuple(ctx.get("eligible_new_codes") or ()),
            section_fees=ctx.get("section_fees") or {},
            flt=eff_flt,
            extra_codes=extra_codes,
        )

    @classmethod
    def _build(
        cls,
        *,
        courses_by_code: Mapping[str, WorkspaceCourse],
        assessments: Mapping[str, CourseAssessment],
        d1_map: Mapping[str, str],
        locked_map: Mapping[str, str],
        uncounted_d1_codes: Iterable[str],
        pinned_set: Iterable[str],
        force_include_set: Iterable[str],
        anchor_map: Mapping[str, str],
        failed_codes: Iterable[str],
        primary_prefixes: tuple[str, ...],
        exempt_outside_tctd_codes: Iterable[str],
        block_quotas: Mapping[str, int],
        block_done_credits: Mapping[str, int],
        corequisite_pairs: Mapping[str, tuple[str, ...]],
        zero_credit_policies: Mapping[str, ZeroCreditSolverPolicy],
        track_profile: Any,
        d1_credits: int,
        eligible_new_codes: Sequence[str],
        section_fees: Mapping[WorkspaceSection, FeeItem],
        flt: InteractiveFilter,
        extra_codes: Sequence[str] | None,
    ) -> CourseConstraintSpec:
        if extra_codes is not None:
            cand_codes = tuple(extra_codes)
        elif eligible_new_codes:
            cand_codes = tuple(eligible_new_codes)
        else:
            cand_codes = tuple(c for c in courses_by_code if c not in d1_map)
        cand_set = set(cand_codes)
        d1_set = set(d1_map)
        all_pool = cand_set | d1_set

        pinned = frozenset(pinned_set)
        force_inc = frozenset(force_include_set)
        anchors = frozenset(anchor_map)
        failed = frozenset(failed_codes)
        exempt_tctd = frozenset(exempt_outside_tctd_codes)
        uncounted_d1 = frozenset(uncounted_d1_codes)
        override_set = pinned | force_inc

        # Effective credit map (0 for zero-credit policies or non-positive credit courses)
        credit_by_code: dict[str, int] = {}
        for code, c_obj in courses_by_code.items():
            if code in zero_credit_policies or c_obj.credits <= 0:
                credit_by_code[code] = 0
            else:
                credit_by_code[code] = int(c_obj.credits)

        # B.2.3 general management courses (excluding exempt outside-CTDT like IM1021)
        def _is_counted_b23(c: str) -> bool:
            if c in exempt_tctd:
                return False
            c_obj = courses_by_code.get(c)
            if c_obj is None:
                return False
            return is_management_b23(
                c,
                c_obj.groups,
                canonical_category=c_obj.canonical_category,
                primary_prefixes=primary_prefixes,
            )

        b23_all = frozenset(c for c in courses_by_code if _is_counted_b23(c))
        b23_candidates = tuple(c for c in cand_codes if c in b23_all)
        b23_d1_count = sum(1 for c in d1_set if c in b23_all)

        # Remaining-credit caps for TCTD (free_elective, +1 tolerance) and major_elective (+2 tolerance)
        # guarding joint min_credits reachability to avoid spurious INFEASIBLE.
        max_avail_tc = d1_credits + sum(credit_by_code.get(c, 0) for c in cand_codes)
        elective_caps: list[ElectiveCreditCap] = []
        for cat_key, tolerance in (("free_elective", 1), ("major_elective", 2)):
            quota_cp = int(block_quotas.get(cat_key, 0))
            if quota_cp <= 0:
                continue
            done_cp = int(block_done_credits.get(cat_key, 0))
            rem_cp = max(0, quota_cp - done_cp)
            cat_codes = tuple(
                c
                for c in cand_codes
                if c in courses_by_code
                and c in assessments
                and courses_by_code[c].canonical_category == cat_key
                and not assessments[c].is_retake
                and courses_by_code[c].credits > 0
            )
            if not cat_codes:
                continue
            pinned_cat_cr = sum(
                courses_by_code[c].credits for c in cat_codes if c in pinned or c in force_inc
            )
            eff_cap = max(rem_cp + tolerance, pinned_cat_cr) if rem_cp > 0 else pinned_cat_cr
            total_cat_cr = sum(courses_by_code[c].credits for c in cat_codes)
            if (
                total_cat_cr > eff_cap
                and (max_avail_tc - (total_cat_cr - eff_cap)) >= flt.min_credits
            ):
                elective_caps.append(
                    ElectiveCreditCap(category=cat_key, codes=cat_codes, effective_cap=eff_cap)
                )
                max_avail_tc -= total_cat_cr - eff_cap

        # Pairwise TCTD content-conflict pairs (exempt when both overridden, or one in D1 & partner overridden)
        conflict_pairs: list[tuple[str, str]] = []
        for ca, cb in get_tctd_conflict_pairs():
            if (
                (ca in override_set and cb in override_set)
                or (ca in d1_set and cb in override_set)
                or (cb in d1_set and ca in override_set)
            ):
                continue
            conflict_pairs.append((ca, cb))

        # Per-group zero-credit caps & disallowed non-CP-SAT 0-TC courses
        zc_cap_groups: dict[str, list[str]] = defaultdict(list)
        zc_cap_limits: dict[str, int] = {}
        disallowed_zc: set[str] = set()
        for c in cand_codes:
            pol = zero_credit_policies.get(c)
            is_ov = c in pinned or c in force_inc or c in anchors
            if pol is not None:
                if not pol.allow_in_cp_sat and not is_ov:
                    disallowed_zc.add(c)
                if pol.cap_group_key:
                    zc_cap_groups[pol.cap_group_key].append(c)
                    cur_lim = zc_cap_limits.get(pol.cap_group_key)
                    zc_cap_limits[pol.cap_group_key] = (
                        pol.cap_group_limit
                        if cur_lim is None
                        else max(cur_lim, pol.cap_group_limit)
                    )
            else:
                c_obj = courses_by_code.get(c)
                assess = assessments.get(c)
                if c_obj is not None and c_obj.credits == 0:
                    tier1_or_fail = c in failed or (assess is not None and assess.tier == 1)
                    if not tier1_or_fail and not is_ov:
                        disallowed_zc.add(c)

        zc_group_caps: list[ZeroCreditGroupCap] = []
        for grp_key, grp_codes in zc_cap_groups.items():
            pinned_in_grp = sum(1 for c in grp_codes if c in pinned or c in force_inc)
            eff_lim = max(zc_cap_limits.get(grp_key, 1), pinned_in_grp)
            zc_group_caps.append(
                ZeroCreditGroupCap(
                    group_key=grp_key,
                    codes=tuple(grp_codes),
                    effective_limit=eff_lim,
                )
            )

        # Corequisite (SH) hard implications
        coreq_implications: list[tuple[str, str]] = []
        for c_code, reqs in corequisite_pairs.items():
            for req in reqs:
                coreq_implications.append((c_code, req))

        # ĐHNB K25+ Japanese KT + KN pairing
        def _is_cp_schedulable_jp(jp_code: str) -> bool:
            if jp_code in d1_set or jp_code in force_inc or jp_code in pinned or jp_code in anchors:
                return True
            pol = zero_credit_policies.get(jp_code)
            if pol is not None:
                return bool(pol.allow_in_cp_sat)
            c_obj = courses_by_code.get(jp_code)
            if c_obj is not None and c_obj.credits == 0:
                assess = assessments.get(jp_code)
                return jp_code in failed or (assess is not None and assess.tier == 1)
            return True

        jp_pairs: list[tuple[str, str]] = []
        if (
            track_profile is not None
            and getattr(track_profile, "jp_curriculum_variant", "") == "dhnb_k25"
        ):
            for kt_code, kn_code in JP_DHNB_K25_PAIRS:
                if kt_code in all_pool and kn_code in all_pool:
                    kt_ov = kt_code in pinned or kt_code in force_inc
                    kn_ov = kn_code in pinned or kn_code in force_inc
                    one_failed_only = (kt_code in failed) ^ (kn_code in failed)
                    if (
                        not (kt_ov ^ kn_ov)
                        and not one_failed_only
                        and _is_cp_schedulable_jp(kt_code)
                        and _is_cp_schedulable_jp(kn_code)
                    ):
                        jp_pairs.append((kt_code, kn_code))

        # Retake cap (non-failed, non-forced improvement retakes)
        eff_max_retakes = flt.max_retakes
        capped_retakes = frozenset(
            c
            for c in cand_codes
            if c in assessments
            and assessments[c].is_retake
            and not assessments[c].is_failed_retake
            and c not in force_inc
        )

        return cls(
            budget_vnd=flt.budget_vnd,
            section_fees=section_fees,
            candidate_codes=cand_codes,
            d1_map=dict(d1_map),
            locked_map=dict(locked_map),
            uncounted_d1_codes=uncounted_d1,
            pinned_codes=pinned,
            force_include_codes=force_inc,
            anchor_codes=anchors,
            allow_d1_edits=bool(flt.allow_d1_edits),
            max_d1_edits_allowed=flt.max_d1_edits if flt.allow_d1_edits else 0,
            min_credits=int(flt.min_credits),
            max_credits=int(flt.max_credits),
            d1_credits=int(d1_credits),
            min_gap_periods=int(flt.min_gap_periods),
            forbid_same_day_switch=bool(flt.forbid_same_day_switch),
            custom_busy_slots=tuple(flt.custom_busy_slots),
            credit_by_code=credit_by_code,
            b23_all_codes=b23_all,
            b23_candidate_codes=b23_candidates,
            b23_d1_count=b23_d1_count,
            elective_credit_caps=tuple(elective_caps),
            tctd_conflict_pairs=tuple(conflict_pairs),
            zero_credit_group_caps=tuple(zc_group_caps),
            disallowed_zero_credit_codes=frozenset(disallowed_zc),
            corequisite_implications=tuple(coreq_implications),
            dhnb_k25_jp_pairs=tuple(jp_pairs),
            max_retakes=eff_max_retakes,
            capped_retake_codes=capped_retakes,
        )

    # ---- Shared section & D1-edit helpers (solver + variants + upgrade_radar) ----

    def remaining_budget(self, remaining: int, sec: WorkspaceSection) -> int:
        """Negative excludes both unbounded fees and costs above the remaining limit."""
        fee = self.section_fees.get(sec)
        if fee is None or fee.upper_bound is None:
            return -1
        return remaining - fee.upper_bound

    def apply_budget(
        self, model: cp_model.CpModel, choices: Iterable[tuple[cp_model.IntVar, FeeItem]]
    ) -> None:
        """One choice per enrolled course, including held D1, never one per slot."""
        if self.budget_vnd is None:
            return
        costs: list[cp_model.LinearExprT] = []
        for var, item in choices:
            if item.upper_bound is None or item.upper_bound > self.budget_vnd:
                model.add(var == 0)
            else:
                costs.append(var * item.upper_bound)
        if costs:
            model.add(cp_model.LinearExpr.sum(costs) <= self.budget_vnd)

    def credit_value(self, code: str) -> int:
        """Effective academic credits counted toward term min/max credit bounds."""
        return int(self.credit_by_code.get(code, 0))

    def is_section_internally_allowed(self, code: str, sec: WorkspaceSection) -> bool:
        """Return False if ``sec`` violates internal same-day campus rules (respecting locks & fixed D1)."""
        if code in self.locked_map:
            return True
        cur_d1 = self.d1_map.get(code)
        if (
            cur_d1 is not None
            and self.max_d1_edits_allowed == 0
            and section_matches_group(sec, cur_d1)
        ):
            return True
        return not section_has_internal_campus_violation(
            sec, self.min_gap_periods, self.forbid_same_day_switch
        )

    def is_counted_d1_edit(self, code: str, sec: WorkspaceSection) -> bool:
        """Return True if choosing ``sec`` for D1 course ``code`` consumes a ``max_d1_edits`` slot."""
        cur_d1 = self.d1_map.get(code)
        if cur_d1 is None:
            return False
        if code in self.locked_map or code in self.uncounted_d1_codes:
            return False
        return not section_matches_group(sec, cur_d1)

    def count_d1_edits(self, chosen_d1: Mapping[str, WorkspaceSection]) -> int:
        """Count effective D1 edits across ``chosen_d1`` respecting locked/uncounted exemptions."""
        return sum(1 for code, sec in chosen_d1.items() if self.is_counted_d1_edit(code, sec))

    def section_conflicts_with_others(
        self,
        candidate: WorkspaceSection,
        other_sections: Iterable[WorkspaceSection],
        *,
        code: str = "",
        check_busy: bool = True,
    ) -> bool:
        """Return True if ``candidate`` lacks slots, violates internal/busy rules, or clashes with ``other_sections``."""
        if not candidate.slots:
            return True
        if code:
            if not self.is_section_internally_allowed(code, candidate):
                return True
        elif section_has_internal_campus_violation(
            candidate, self.min_gap_periods, self.forbid_same_day_switch
        ):
            return True
        if check_busy and _section_hits_busy_slots(candidate, self.custom_busy_slots):
            return True
        remaining = self.budget_vnd
        if remaining is not None:
            remaining = self.remaining_budget(remaining, candidate)
            if remaining < 0:
                return True
        for other in other_sections:
            if remaining is not None:
                remaining = self.remaining_budget(remaining, other)
                if remaining < 0:
                    return True
            if _sections_conflict(
                candidate, other, self.min_gap_periods, self.forbid_same_day_switch
            ):
                return True
        return False

    # ---- Shared course-set hard constraint enforcement (CP-SAT + pure-Python validator) ----

    def validate_course_set(
        self,
        added_codes: Iterable[str],
        d1_codes: Iterable[str],
        *,
        check_credit_bounds: bool = False,
        check_elective_caps: bool = False,
        check_pins: bool = False,
    ) -> tuple[bool, str]:
        """Validate a concrete course set against all shared hard constraints.

        Returns ``(True, "")`` when valid, or ``(False, reason_code)`` on the first violation.
        """
        added_set = set(added_codes)
        d1_set = set(d1_codes)
        added_only = added_set - d1_set
        all_taken = added_set | d1_set
        override_set = self.pinned_codes | self.force_include_codes

        if check_pins:
            for p_code in self.pinned_codes:
                if p_code in self.candidate_codes and p_code not in all_taken:
                    return False, f"missing_pinned:{p_code}"

        if check_credit_bounds:
            d1_tc = (
                self.d1_credits
                if d1_set == set(self.d1_map)
                else sum(self.credit_value(c) for c in d1_set)
            )
            total_tc = d1_tc + sum(self.credit_value(c) for c in added_only)
            if total_tc < self.min_credits:
                return False, "below_min_credits"
            if total_tc > self.max_credits:
                return False, "above_max_credits"

        for c_code, req in self.corequisite_implications:
            if c_code in all_taken and req not in all_taken:
                return False, f"missing_corequisite:{c_code}->{req}"

        # Non-overridden B.2.3 candidates may not push total B.2.3 count above 1
        non_ov_b23_added = [
            c for c in added_only if c in self.b23_all_codes and c not in override_set
        ]
        b23_cnt = sum(1 for c in all_taken if c in self.b23_all_codes)
        if non_ov_b23_added and b23_cnt > 1:
            return False, "b23_limit_exceeded"

        for ca, cb in self.tctd_conflict_pairs:
            if ca in all_taken and cb in all_taken:
                return False, f"tctd_conflict:{ca}<->{cb}"

        if self.max_retakes is not None:
            retake_cnt = sum(1 for c in added_only if c in self.capped_retake_codes)
            if retake_cnt > self.max_retakes:
                return False, "max_retakes_exceeded"

        for c in added_only:
            if c in self.disallowed_zero_credit_codes:
                return False, f"disallowed_zero_credit:{c}"

        for zc_cap in self.zero_credit_group_caps:
            cnt = sum(1 for c in zc_cap.codes if c in added_only)
            if cnt > zc_cap.effective_limit:
                return False, f"zero_credit_group_cap:{zc_cap.group_key}"

        for kt_code, kn_code in self.dhnb_k25_jp_pairs:
            if (kt_code in all_taken) != (kn_code in all_taken):
                return False, f"dhnb_k25_jp_pair:{kt_code}<->{kn_code}"

        if check_elective_caps:
            for cap in self.elective_credit_caps:
                used_cr = sum(self.credit_value(c) for c in cap.codes if c in added_only)
                if used_cr > cap.effective_cap:
                    return False, f"elective_cap:{cap.category}"

        return True, ""

    def course_set_is_valid(
        self,
        added_codes: Iterable[str],
        d1_codes: Iterable[str],
        *,
        check_credit_bounds: bool = False,
        check_elective_caps: bool = False,
        check_pins: bool = False,
    ) -> bool:
        """Boolean convenience wrapper around ``validate_course_set``."""
        ok, _ = self.validate_course_set(
            added_codes,
            d1_codes,
            check_credit_bounds=check_credit_bounds,
            check_elective_caps=check_elective_caps,
            check_pins=check_pins,
        )
        return ok

    def apply_to_cp_model(
        self,
        model: cp_model.CpModel,
        take_var: Mapping[str, cp_model.IntVar],
        *,
        include_credit_bounds: bool = True,
        include_max_retakes: bool = True,
        include_disallowed_zc: bool = True,
    ) -> None:
        """Emit the exact same hard course-set constraints into an OR-Tools CP-SAT model."""
        for code in self.pinned_codes:
            if code in take_var:
                model.add(take_var[code] == 1)

        # Max 1 B.2.3 general management course via non-overridden picks
        # (protects QLCN IM2xxx-4xxx, exempt TCTD like IM1021, and explicit user pins/force-includes)
        override_set = self.pinned_codes | self.force_include_codes
        non_ov_b23 = [
            take_var[c] for c in self.b23_candidate_codes if c in take_var and c not in override_set
        ]
        ov_b23 = [
            take_var[c] for c in self.b23_candidate_codes if c in take_var and c in override_set
        ]
        if non_ov_b23:
            if self.b23_d1_count >= 1:
                model.add(sum(non_ov_b23) == 0)
            else:
                if len(non_ov_b23) > 1:
                    model.add(sum(non_ov_b23) <= 1)
                for ov_v in ov_b23:
                    model.add(sum(non_ov_b23) + ov_v <= 1)

        # TCTD & Major Elective remaining-credit caps
        for cap in self.elective_credit_caps:
            cap_terms = [self.credit_value(c) * take_var[c] for c in cap.codes if c in take_var]
            if cap_terms:
                model.add(sum(cap_terms) <= cap.effective_cap)

        # Pairwise TCTD content-conflict guards (including conflicts against already-registered D1)
        for ca, cb in self.tctd_conflict_pairs:
            if ca in take_var and cb in take_var:
                model.add_at_most_one(take_var[ca], take_var[cb])
            elif ca in self.d1_map and cb in take_var:
                model.add(take_var[cb] == 0)
            elif cb in self.d1_map and ca in take_var:
                model.add(take_var[ca] == 0)

        # Per-group zero-credit caps
        for zc_cap in self.zero_credit_group_caps:
            grp_vars = [take_var[c] for c in zc_cap.codes if c in take_var]
            if len(grp_vars) > zc_cap.effective_limit:
                model.add(sum(grp_vars) <= zc_cap.effective_limit)

        # Corequisite (SH) hard coupling (including D1 & missing candidate-pool partners)
        cand_set = set(self.candidate_codes)
        for c_code, req in self.corequisite_implications:
            if c_code in take_var:
                if req in take_var:
                    model.add(take_var[c_code] <= take_var[req])
                elif req not in self.d1_map and req in cand_set:
                    model.add(take_var[c_code] == 0)
            elif c_code in self.d1_map and req in take_var:
                model.add(take_var[req] == 1)

        # ĐHNB K25+ Japanese KT + KN pairing (including when one half is already registered in D1)
        for kt_code, kn_code in self.dhnb_k25_jp_pairs:
            kt_in_tv = kt_code in take_var
            kn_in_tv = kn_code in take_var
            kt_in_d1 = kt_code in self.d1_map
            kn_in_d1 = kn_code in self.d1_map
            if kt_in_tv and kn_in_tv:
                model.add(take_var[kt_code] == take_var[kn_code])
            elif kt_in_d1 and kn_in_tv:
                model.add(take_var[kn_code] == 1)
            elif kn_in_d1 and kt_in_tv:
                model.add(take_var[kt_code] == 1)
            elif kt_in_tv and not kn_in_d1:
                model.add(take_var[kt_code] == 0)
            elif kn_in_tv and not kt_in_d1:
                model.add(take_var[kn_code] == 0)

        if include_credit_bounds:
            total_tc_expr = self.d1_credits + sum(
                self.credit_value(c) * take_var[c] for c in self.candidate_codes if c in take_var
            )
            model.add(total_tc_expr >= self.min_credits)
            model.add(total_tc_expr <= self.max_credits)

        if include_max_retakes and self.max_retakes is not None:
            retake_vars = [
                take_var[c]
                for c in self.candidate_codes
                if c in take_var and c in self.capped_retake_codes
            ]
            if retake_vars:
                model.add(sum(retake_vars) <= self.max_retakes)

        if include_disallowed_zc:
            for c in self.disallowed_zero_credit_codes:
                if c in take_var:
                    model.add(take_var[c] == 0)

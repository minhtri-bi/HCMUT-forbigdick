"""Smart Rubric-Upgrade Opportunity Discovery & Live Seat-Event Evaluator (Layer 3).

Pure in-RAM planner engine with zero network I/O and zero upward layer imports:
- Discovers Top-N What-If upgrades over currently-FULL eligible sections across 3 shapes:
  1. ``swap_section``: switch section of an already-planned course (free half-days, week-pack, no CS switch).
  2. ``add_course``: add an eligible currently-FULL course within remaining credit headroom.
  3. ``swap_course``: replace a non-pinned added course with a higher-value currently-FULL course.
- Evaluates incoming ``SeatSnapshotEvent``s in <10ms for both Mode A (Explicit Watchlist) and
  Mode B (Smart Rubric-Upgrade Radar), reusing week-aware ``domain/schedule.py`` & Rubric v2.
"""

from __future__ import annotations

import secrets
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import timedelta, timezone
from typing import Any

from ..domain.models import (
    InteractiveFilter,
    PublicSectionSeat,
    RadarFocusPillar,
    RubricUpgradeOpportunity,
    SeatAlertEvent,
    SeatSnapshotEvent,
    SeatWatchRule,
    SmartRubricWatchConfig,
    UpgradeShape,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.schedule import (
    compute_weekday_free_metrics,
    find_matching_section_for_group,
    section_has_internal_campus_violation,
    section_matches_group,
)
from ..rules.academic import (
    PLAN_RANKING_PILLARS,
    CourseAssessment,
    assess_course,
    is_management_b23,
)
from ..rules.config import JP_DHNB_K25_PAIRS, is_japanese_language_course
from ..rules.tctd import get_tctd_conflict_pairs
from ..rules.tracks import (
    group_matches_prefixes,
    resolve_dhnb_japanese_groups,
    section_matches_dhnb_japanese_rule,
)
from .eligibility import _prepare_solve_context
from .scoring import (
    _build_cluster_from_assignment,
    _section_hits_busy_slots,
    _sections_conflict,
    score_plan_rubric,
)

VN_TZ = timezone(timedelta(hours=7))
_PILLAR_SHORT_LABELS: dict[str, str] = {p["id"]: p["short_label"] for p in PLAN_RANKING_PILLARS}
_CONFLICT_PAIRS_CACHE: tuple[tuple[str, str], ...] | None = None


def _conflict_pairs() -> tuple[tuple[str, str], ...]:
    global _CONFLICT_PAIRS_CACHE
    if _CONFLICT_PAIRS_CACHE is None:
        _CONFLICT_PAIRS_CACHE = tuple(get_tctd_conflict_pairs())
    return _CONFLICT_PAIRS_CACHE


def _now_vn_iso() -> str:
    from datetime import datetime

    return datetime.now(VN_TZ).isoformat(timespec="seconds")


def _extract_baseline_groups(baseline_cluster: dict[str, Any]) -> dict[str, str]:
    groups: dict[str, str] = {}
    for st in baseline_cluster.get("steps", ()):
        if isinstance(st, dict) and st.get("code") and st.get("to_group"):
            groups[str(st["code"]).strip().upper()] = str(st["to_group"]).strip()
    for item in baseline_cluster.get("added_courses", ()):
        if isinstance(item, dict) and item.get("code") and item.get("group"):
            groups.setdefault(str(item["code"]).strip().upper(), str(item["group"]).strip())
    for day_slots in (baseline_cluster.get("day_schedule") or {}).values():
        if not isinstance(day_slots, list):
            continue
        for sl in day_slots:
            if isinstance(sl, dict) and sl.get("code") and sl.get("group"):
                groups.setdefault(str(sl["code"]).strip().upper(), str(sl["group"]).strip())
    return groups


def _find_matching_section(
    code: str,
    target_group: str,
    sections_by_code: dict[str, list[WorkspaceSection]],
    *,
    allow_fallback: bool = True,
) -> WorkspaceSection | None:
    secs = sections_by_code.get(code, ())
    if not secs:
        return None
    if target_group:
        matched = find_matching_section_for_group(secs, target_group)
        if matched is not None:
            return matched
        if not allow_fallback:
            return None
    return secs[0]


def _pillar_scores_from_breakdown(breakdown: Sequence[dict[str, Any]]) -> dict[str, float]:
    totals: dict[str, float] = {p["id"]: 0.0 for p in PLAN_RANKING_PILLARS}
    for row in breakdown:
        if row.get("active") is False:
            continue
        pid = str(row.get("pillar") or "")
        if pid in totals:
            totals[pid] += float(row.get("score") or 0.0)
    return {k: round(v, 2) for k, v in totals.items()}


def _neutralize_target_seat_for_eval(
    sec: WorkspaceSection,
    *,
    reference_sec: WorkspaceSection | None = None,
) -> WorkspaceSection:
    """Evaluate a target upgrade section's post-registration schedule/academic quality neutrally.

    When discovering What-If upgrades over FULL sections or evaluating a newly-opened ``49/50``
    seat drop, penalizing the target solely for having ``1`` remaining seat would cancel out
    real academic/schedule gains; conversely, giving a tight section full seat safety over an
    already-tight baseline would fabricate fake delta. Neutralizing to comfortable seats when
    the replaced section was comfortable (or matching the replaced section's tightness) keeps
    ``seat_safety`` delta strictly zero for the sniped section while keeping real ``registered``/
    ``capacity``/``remaining`` intact on the opportunity/alert DTO.
    """
    cap = int(sec.capacity) if (sec.capacity is not None and sec.capacity > 0) else 50
    if (
        reference_sec is not None
        and reference_sec.capacity
        and reference_sec.registered is not None
    ):
        ref_rem = max(0, int(reference_sec.capacity) - int(reference_sec.registered))
        # Match WorkspaceSection.is_tight (remaining <= 10) and is_full (remaining == 0) so
        # swapping a tight/full baseline section never fabricates artificial seat_safety gain.
        if reference_sec.is_tight or reference_sec.is_full:
            return sec.model_copy(update={"registered": max(0, cap - ref_rem), "capacity": cap})
    return sec.model_copy(update={"registered": max(0, cap // 2), "capacity": cap})


def _assignment_has_conflict(
    candidate: WorkspaceSection,
    other_sections: Iterable[WorkspaceSection],
    flt: InteractiveFilter,
) -> bool:
    if not candidate.slots:
        return True
    if section_has_internal_campus_violation(
        candidate, flt.min_gap_periods, flt.forbid_same_day_switch
    ):
        return True
    if _section_hits_busy_slots(candidate, flt.custom_busy_slots):
        return True
    for other in other_sections:
        if _sections_conflict(candidate, other, flt.min_gap_periods, flt.forbid_same_day_switch):
            return True
    return False


def _ensure_assessment(
    code: str,
    ctx: dict[str, Any],
    workspace: WorkspaceData,
) -> CourseAssessment | None:
    assessments: dict[str, CourseAssessment] = ctx["assessments"]
    if code in assessments:
        return assessments[code]
    courses_by_code: dict[str, WorkspaceCourse] = ctx["courses_by_code"]
    c_obj = courses_by_code.get(code)
    if c_obj is None:
        return None
    d1_map: dict[str, str] = ctx["d1_map"]
    a = assess_course(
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
    assessments[code] = a
    return a


def _reconstruct_baseline_assignment(
    baseline_cluster: dict[str, Any],
    ctx: dict[str, Any],
    workspace: WorkspaceData,
) -> tuple[
    dict[str, WorkspaceSection],
    list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
]:
    courses_by_code: dict[str, WorkspaceCourse] = ctx["courses_by_code"]
    sections_by_code: dict[str, list[WorkspaceSection]] = ctx["sections_by_code"]
    d1_map: dict[str, str] = ctx["d1_map"]
    base_groups = _extract_baseline_groups(baseline_cluster)

    chosen_d1: dict[str, WorkspaceSection] = {}
    for code, orig_grp in d1_map.items():
        if code not in courses_by_code:
            continue
        pref_grp = base_groups.get(code, orig_grp)
        sec = _find_matching_section(
            code, pref_grp, sections_by_code, allow_fallback=not bool(pref_grp)
        )
        if sec is None and pref_grp != orig_grp:
            sec = _find_matching_section(
                code, orig_grp, sections_by_code, allow_fallback=not bool(orig_grp)
            )
        if sec is not None:
            chosen_d1[code] = sec

    chosen_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]] = []
    seen_add: set[str] = set()
    for item in baseline_cluster.get("added_courses", ()):
        if not isinstance(item, dict) or not item.get("code"):
            continue
        code = str(item["code"]).strip().upper()
        if code in d1_map or code in seen_add or code not in courses_by_code:
            continue
        grp_str = str(item.get("group") or base_groups.get(code, "")).strip()
        sec = _find_matching_section(
            code, grp_str, sections_by_code, allow_fallback=not bool(grp_str)
        )
        assess = _ensure_assessment(code, ctx, workspace)
        if sec is not None and assess is not None:
            seen_add.add(code)
            chosen_add.append((courses_by_code[code], sec, assess))

    return chosen_d1, chosen_add


def _build_and_score_candidate(
    *,
    chosen_d1: dict[str, WorkspaceSection],
    chosen_add: list[tuple[WorkspaceCourse, WorkspaceSection, CourseAssessment]],
    flt: InteractiveFilter,
    workspace: WorkspaceData,
    ctx: dict[str, Any],
    max_possible_credits: int,
    scoring_counts: dict[str, int],
) -> dict[str, Any]:
    rubric_context: dict[str, Any] = ctx["rubric_context"]
    cl = _build_cluster_from_assignment(
        rank_idx=1,
        chosen_d1=chosen_d1,
        chosen_add=chosen_add,
        flt=flt,
        workspace=workspace,
        d1_map=ctx["d1_map"],
        d1_credits=ctx["d1_credits"],
        d1_original_sec=ctx["d1_original_sec"],
        d1_dropped_map=ctx["d1_dropped_map"],
        d1_dropped_original_sec=ctx["d1_dropped_original_sec"],
        courses_by_code=ctx["courses_by_code"],
        assessments=ctx["assessments"],
        usable_sections=ctx["usable_sections"],
        track_labels=ctx["track_labels"],
        earned_codes=ctx["earned_codes"],
        active_set=ctx["active_set"],
        grades_by_code=ctx["grades_by_code"],
        dhnb_jp_rule=ctx["dhnb_jp_rule"],
        block_quotas=ctx["block_quotas"],
        block_done_credits=ctx["block_done_credits"],
        elective_block_cats=ctx["elective_block_cats"],
        satisfied_elective_blocks=ctx["satisfied_elective_blocks"],
        transitive_unlocks=ctx["transitive_unlocks"],
        rubric_context=rubric_context,
    )
    r_score, r_grade, r_breakdown, r_summary = score_plan_rubric(
        cl,
        flt,
        has_d1=bool(ctx["d1_map"]),
        max_possible_credits=max_possible_credits,
        eligible_tier1_count=scoring_counts["eligible_tier1_count"],
        eligible_credit_t1_count=scoring_counts["eligible_credit_t1_count"],
        eligible_unlock_count=scoring_counts["eligible_unlock_count"],
        has_tracks=ctx["has_tracks"],
        eligible_overdue_count=scoring_counts["eligible_overdue_count"],
        eligible_on_term_count=scoring_counts["eligible_on_term_count"],
        has_zero_credit_pending=bool(rubric_context.get("has_zero_credit_pending", False)),
        rubric_context=rubric_context,
    )
    cl["rubric_score"] = r_score
    cl["rubric_grade"] = r_grade
    cl["rubric_breakdown"] = r_breakdown
    cl["rubric_summary"] = r_summary
    return cl


def _compute_scoring_counts(ctx: dict[str, Any], workspace: WorkspaceData) -> dict[str, int]:
    courses_by_code: dict[str, WorkspaceCourse] = ctx["courses_by_code"]
    assessments: dict[str, CourseAssessment] = ctx["assessments"]
    eligible: list[str] = ctx["eligible_new_codes"]
    return {
        "eligible_tier1_count": sum(
            1 for c in eligible if assessments[c].tier == 1 or assessments[c].is_failed_retake
        ),
        "eligible_credit_t1_count": sum(
            1 for c in eligible if assessments[c].tier == 1 and courses_by_code[c].credits > 0
        ),
        "eligible_unlock_count": sum(
            1 for c in eligible if not assessments[c].is_retake and assessments[c].unlocks_codes
        ),
        "eligible_overdue_count": sum(
            1
            for c in eligible
            if not assessments[c].is_retake
            and assessments[c].tier == 1
            and courses_by_code[c].credits > 0
            and (mt := courses_by_code[c].mandatory_term) is not None
            and mt < workspace.target_semester
        ),
        "eligible_on_term_count": sum(
            1
            for c in eligible
            if not assessments[c].is_retake
            and assessments[c].tier == 1
            and courses_by_code[c].credits > 0
            and (mt := courses_by_code[c].mandatory_term) is not None
            and mt == workspace.target_semester
        ),
    }


def _describe_upgrade_summary(
    *,
    shape: str,
    target_code: str,
    target_group: str,
    replaced_code: str,
    replaced_group: str,
    base_cl: dict[str, Any],
    cand_cl: dict[str, Any],
    top_pillar_label: str,
    top_pillar_delta: float,
) -> str:
    notes: list[str] = []
    if shape == "swap_section":
        notes.append(f"Đổi nhóm {target_code} ({replaced_group} → {target_group})")
    elif shape == "add_course":
        notes.append(f"Thêm {target_code} {target_group}")
    else:
        notes.append(f"Thay {replaced_code} bằng {target_code} {target_group}")

    wp_gain = int(cand_cl.get("week_packed_pairs", 0)) - int(base_cl.get("week_packed_pairs", 0))
    if wp_gain > 0:
        notes.append(f"ghép lệch tuần +{wp_gain}")
    sw_saved = int(base_cl.get("campus_switches", 0)) - int(cand_cl.get("campus_switches", 0))
    if sw_saved > 0:
        notes.append(f"bỏ {sw_saved} ngày chuyển CS")
    wd_gain = int(cand_cl.get("free_weekdays", 0)) - int(base_cl.get("free_weekdays", 0))
    hd_gain = int(cand_cl.get("free_half_days", 0)) - int(base_cl.get("free_half_days", 0))
    if wd_gain > 0:
        notes.append(f"trống thêm {wd_gain} ngày T2–T6")
    elif hd_gain > 0:
        notes.append(f"trống thêm {hd_gain} buổi")
    if top_pillar_label and top_pillar_delta > 0.0:
        notes.append(f"+{top_pillar_delta:.1f}đ {top_pillar_label}")
    return " · ".join(notes)


def _check_course_set_constraints(
    added_codes_after: set[str],
    d1_codes: set[str],
    ctx: dict[str, Any],
    *,
    flt: InteractiveFilter | None = None,
) -> bool:
    """Validate SH corequisites, B.2.3 cap, TCTD conflicts, max_retakes, 0-TC caps, & K25 JP pairs."""
    all_taken = added_codes_after | d1_codes
    coreq_pairs: dict[str, tuple[str, ...]] = ctx["corequisite_pairs"]
    for c in all_taken:
        for req in coreq_pairs.get(c, ()):
            if req not in all_taken:
                return False

    courses_by_code: dict[str, WorkspaceCourse] = ctx["courses_by_code"]
    exempt_tctd: set[str] = ctx["exempt_outside_tctd_codes"]
    primary_prefixes: tuple[str, ...] = ctx["primary_prefixes"]
    b23_cnt = sum(
        1
        for c in all_taken
        if c not in exempt_tctd
        and c in courses_by_code
        and is_management_b23(
            c,
            courses_by_code[c].groups,
            canonical_category=courses_by_code[c].canonical_category,
            primary_prefixes=primary_prefixes,
        )
    )
    if b23_cnt > 1:
        return False

    for ca, cb in _conflict_pairs():
        if ca in all_taken and cb in all_taken:
            return False

    # Enforce max_retakes (non-failed improvement retakes) matching CP-SAT solver
    if flt is not None and flt.max_retakes is not None:
        assessments: dict[str, CourseAssessment] = ctx["assessments"]
        retake_cnt = sum(
            1
            for c in added_codes_after
            if c in assessments and assessments[c].is_retake and not assessments[c].is_failed_retake
        )
        if retake_cnt > flt.max_retakes:
            return False

    # Enforce 0-TC policy eligibility & per-bucket cap_group_limit matching CP-SAT solver
    zero_credit_policies = ctx.get("zero_credit_policies") or {}
    pinned_set: set[str] = ctx.get("pinned_set") or set()
    force_include_set: set[str] = ctx.get("force_include_set") or set()
    anchor_map = ctx.get("anchor_map") or {}
    zc_group_counts: dict[str, int] = defaultdict(int)
    zc_group_limits: dict[str, int] = {}
    for c in added_codes_after:
        pol = zero_credit_policies.get(c)
        if pol is None:
            continue
        is_override = c in pinned_set or c in force_include_set or c in anchor_map
        if not pol.allow_in_cp_sat and not is_override:
            return False
        if pol.cap_group_key:
            zc_group_counts[pol.cap_group_key] += 1
            cur_lim = zc_group_limits.get(pol.cap_group_key)
            zc_group_limits[pol.cap_group_key] = (
                pol.cap_group_limit if cur_lim is None else max(cur_lim, pol.cap_group_limit)
            )
    for gkey, cnt in zc_group_counts.items():
        if cnt > zc_group_limits.get(gkey, 1):
            return False

    # Enforce ĐHNB K25+ KT/KN pairing when both halves are eligible and unpassed
    track_profile = ctx.get("track_profile")
    if (
        track_profile is not None
        and getattr(track_profile, "jp_curriculum_variant", "") == "dhnb_k25"
    ):
        eligible_set = set(ctx.get("eligible_new_codes") or ()) | d1_codes
        failed_codes: set[str] = ctx.get("failed_codes") or set()
        for kt_code, kn_code in JP_DHNB_K25_PAIRS:
            if kt_code in eligible_set and kn_code in eligible_set:
                kt_ov = kt_code in pinned_set or kt_code in force_include_set
                kn_ov = kn_code in pinned_set or kn_code in force_include_set
                one_failed_only = (kt_code in failed_codes) ^ (kn_code in failed_codes)
                if (
                    not (kt_ov ^ kn_ov)
                    and not one_failed_only
                    and (kt_code in all_taken) != (kn_code in all_taken)
                ):
                    return False

    return True


def _build_opportunity_if_valid(
    *,
    shape: UpgradeShape,
    target_course: WorkspaceCourse,
    real_sec: WorkspaceSection,
    replaced_code: str,
    replaced_group: str,
    base_cl: dict[str, Any],
    base_pillars: dict[str, float],
    cand_cl: dict[str, Any],
    min_score_gain: float,
    focus_pillar: RadarFocusPillar,
) -> RubricUpgradeOpportunity | None:
    base_score = float(base_cl["rubric_score"])
    new_score = float(cand_cl["rubric_score"])
    delta = round(new_score - base_score, 1)
    if delta < min_score_gain:
        return None

    cand_pillars = _pillar_scores_from_breakdown(cand_cl["rubric_breakdown"])
    pillar_deltas = {
        pid: round(cand_pillars.get(pid, 0.0) - base_pillars.get(pid, 0.0), 1)
        for pid in _PILLAR_SHORT_LABELS
    }
    if focus_pillar != "any" and pillar_deltas.get(focus_pillar, 0.0) <= 0.0:
        return None

    top_pid = max(pillar_deltas, key=lambda pid: (pillar_deltas[pid], pid))
    top_pdelta = pillar_deltas[top_pid]
    top_plabel = _PILLAR_SHORT_LABELS.get(top_pid, top_pid)

    reg = int(real_sec.registered) if real_sec.registered is not None else 0
    cap = int(real_sec.capacity) if real_sec.capacity is not None else 0
    rem = (
        max(0, cap - reg)
        if (real_sec.capacity is not None and real_sec.registered is not None)
        else 0
    )
    wp_gain = max(
        0, int(cand_cl.get("week_packed_pairs", 0)) - int(base_cl.get("week_packed_pairs", 0))
    )
    summary_vi = _describe_upgrade_summary(
        shape=shape,
        target_code=target_course.code,
        target_group=real_sec.label,
        replaced_code=replaced_code,
        replaced_group=replaced_group,
        base_cl=base_cl,
        cand_cl=cand_cl,
        top_pillar_label=top_plabel,
        top_pillar_delta=top_pdelta,
    )
    opp_id = f"{shape}:{target_course.code}:{real_sec.label}:{replaced_code or '-'}"
    return RubricUpgradeOpportunity(
        opportunity_id=opp_id,
        shape=shape,
        target_code=target_course.code,
        target_name=target_course.name,
        target_group=real_sec.label,
        replaced_code=replaced_code,
        replaced_group=replaced_group,
        base_score=base_score,
        new_score=new_score,
        score_delta=delta,
        top_pillar_id=top_pid,
        top_pillar_label=top_plabel,
        top_pillar_delta=top_pdelta,
        registered=reg,
        capacity=cap,
        remaining=rem,
        is_currently_full=real_sec.is_full,
        week_packed_gain=wp_gain,
        summary_vi=summary_vi,
        safe_steps=tuple(cand_cl.get("steps", ())),
        preview_cluster=cand_cl,
    )


def discover_rubric_upgrade_targets(
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    baseline_cluster: dict[str, Any],
    *,
    min_score_gain: float = 1.0,
    focus_pillar: RadarFocusPillar = "any",
    max_opportunities: int = 10,
    include_open_sections: bool = False,
    only_course_code: str | None = None,
    simulate_open_for_full: bool = True,
    catalog_overlay: dict[str, Any] | None = None,
) -> list[RubricUpgradeOpportunity]:
    """Discover Top-N What-If Rubric v2 upgrades over currently-FULL eligible sections."""
    flt_with_full = flt.model_copy(update={"exclude_full": False})
    ctx = _prepare_solve_context(workspace, flt_with_full, catalog_overlay=catalog_overlay)
    chosen_d1, chosen_add = _reconstruct_baseline_assignment(baseline_cluster, ctx, workspace)
    if not chosen_d1 and not chosen_add:
        return []

    scoring_counts = _compute_scoring_counts(ctx, workspace)
    base_tc = int(baseline_cluster.get("total_credits") or flt.min_credits)
    avail_add_tc = sum(
        max(0, ctx["courses_by_code"][c].credits)
        for c in ctx["eligible_new_codes"]
        if c in ctx["courses_by_code"] and ctx["usable_sections"].get(c)
    )
    max_possible_credits = max(
        base_tc,
        min(flt.max_credits, ctx["d1_credits"] + avail_add_tc),
    )

    base_cl = _build_and_score_candidate(
        chosen_d1=chosen_d1,
        chosen_add=chosen_add,
        flt=flt_with_full,
        workspace=workspace,
        ctx=ctx,
        max_possible_credits=max_possible_credits,
        scoring_counts=scoring_counts,
    )
    base_pillars = _pillar_scores_from_breakdown(base_cl["rubric_breakdown"])

    courses_by_code: dict[str, WorkspaceCourse] = ctx["courses_by_code"]
    usable_sections: dict[str, list[WorkspaceSection]] = ctx["usable_sections"]
    assessments: dict[str, CourseAssessment] = ctx["assessments"]
    d1_map: dict[str, str] = ctx["d1_map"]
    locked_map: dict[str, str] = ctx["locked_map"]
    pinned_set: set[str] = ctx["pinned_set"]
    force_include_set: set[str] = ctx["force_include_set"]
    eligible_new_codes: list[str] = ctx["eligible_new_codes"]

    d1_codes_set = set(chosen_d1)
    add_codes_set = {c.code for c, _, _ in chosen_add}
    planned_codes_set = d1_codes_set | add_codes_set
    filter_code = only_course_code.strip().upper() if only_course_code else ""

    def _want_section(sec: WorkspaceSection) -> bool:
        if not sec.slots:
            return False
        if include_open_sections:
            return True
        return sec.is_full

    best_by_key: dict[tuple[str, str, str, str], RubricUpgradeOpportunity] = {}

    def _record(opp: RubricUpgradeOpportunity | None) -> None:
        if opp is None:
            return
        k = (opp.shape, opp.target_code, opp.target_group, opp.replaced_code)
        prev = best_by_key.get(k)
        if prev is None or opp.score_delta > prev.score_delta:
            best_by_key[k] = opp

    # Count current D1 edits
    current_d1_edits = sum(
        1
        for dc, sec in chosen_d1.items()
        if dc in d1_map and not section_matches_group(sec, d1_map[dc])
    )

    # -------------------------------------------------------------------------
    # Shape 1: swap_section (alternative FULL section for an already-planned course)
    # -------------------------------------------------------------------------
    for idx, (c_obj, cur_sec, assess) in enumerate(chosen_add):
        if filter_code and c_obj.code != filter_code:
            continue
        if c_obj.code in locked_map:
            continue
        other_secs = [
            *chosen_d1.values(),
            *(s for j, (_, s, _) in enumerate(chosen_add) if j != idx),
        ]
        for alt in usable_sections.get(c_obj.code, ()):
            if section_matches_group(alt, cur_sec.label) or not _want_section(alt):
                continue
            if _assignment_has_conflict(alt, other_secs, flt_with_full):
                continue
            eval_sec = (
                _neutralize_target_seat_for_eval(alt, reference_sec=cur_sec)
                if simulate_open_for_full
                else alt
            )
            next_add = list(chosen_add)
            next_add[idx] = (c_obj, eval_sec, assess)
            cand_cl = _build_and_score_candidate(
                chosen_d1=chosen_d1,
                chosen_add=next_add,
                flt=flt_with_full,
                workspace=workspace,
                ctx=ctx,
                max_possible_credits=max_possible_credits,
                scoring_counts=scoring_counts,
            )
            _record(
                _build_opportunity_if_valid(
                    shape="swap_section",
                    target_course=c_obj,
                    real_sec=alt,
                    replaced_code=c_obj.code,
                    replaced_group=cur_sec.label,
                    base_cl=base_cl,
                    base_pillars=base_pillars,
                    cand_cl=cand_cl,
                    min_score_gain=min_score_gain,
                    focus_pillar=focus_pillar,
                )
            )

    if flt.allow_d1_edits and flt.max_d1_edits > 0:
        for dc, cur_sec in chosen_d1.items():
            if filter_code and dc != filter_code:
                continue
            if dc in locked_map or dc not in courses_by_code:
                continue
            other_secs = [
                *(s for k, s in chosen_d1.items() if k != dc),
                *(s for _, s, _ in chosen_add),
            ]
            was_edited = not section_matches_group(cur_sec, d1_map[dc])
            for alt in usable_sections.get(dc, ()):
                if section_matches_group(alt, cur_sec.label) or not _want_section(alt):
                    continue
                is_edit = not section_matches_group(alt, d1_map[dc])
                next_edits = current_d1_edits + (1 if is_edit else 0) - (1 if was_edited else 0)
                if next_edits > flt.max_d1_edits:
                    continue
                if _assignment_has_conflict(alt, other_secs, flt_with_full):
                    continue
                eval_sec = (
                    _neutralize_target_seat_for_eval(alt, reference_sec=cur_sec)
                    if simulate_open_for_full
                    else alt
                )
                next_d1 = dict(chosen_d1)
                next_d1[dc] = eval_sec
                cand_cl = _build_and_score_candidate(
                    chosen_d1=next_d1,
                    chosen_add=chosen_add,
                    flt=flt_with_full,
                    workspace=workspace,
                    ctx=ctx,
                    max_possible_credits=max_possible_credits,
                    scoring_counts=scoring_counts,
                )
                _record(
                    _build_opportunity_if_valid(
                        shape="swap_section",
                        target_course=courses_by_code[dc],
                        real_sec=alt,
                        replaced_code=dc,
                        replaced_group=cur_sec.label,
                        base_cl=base_cl,
                        base_pillars=base_pillars,
                        cand_cl=cand_cl,
                        min_score_gain=min_score_gain,
                        focus_pillar=focus_pillar,
                    )
                )

    # Candidate external eligible courses (not yet in baseline plan)
    external_candidates: list[str] = []
    for code in eligible_new_codes:
        if code in planned_codes_set:
            continue
        if filter_code and code != filter_code:
            continue
        secs_c = usable_sections.get(code, ())
        if any(_want_section(s) for s in secs_c):
            external_candidates.append(code)

    # Cap search breadth cleanly to stay < 15ms even on large catalogs
    external_candidates.sort(
        key=lambda c: (
            assessments[c].tier,
            -int(c in ctx["rubric_context"].get("graduation_path_codes", ())),
            -len(assessments[c].unlocks_tq_codes),
            assessments[c].workload,
            c,
        )
    )
    if not filter_code:
        external_candidates = external_candidates[:28]

    all_base_secs = [*chosen_d1.values(), *(s for _, s, _ in chosen_add)]
    base_total_tc = int(base_cl["total_credits"])

    # -------------------------------------------------------------------------
    # Shape 2: add_course (add an eligible FULL course within credit headroom)
    # -------------------------------------------------------------------------
    for code in external_candidates:
        c_obj = courses_by_code[code]
        assess = assessments[code]
        add_tc = max(0, c_obj.credits)
        if base_total_tc + add_tc > flt.max_credits:
            continue
        next_codes = add_codes_set | {code}
        if not _check_course_set_constraints(next_codes, d1_codes_set, ctx, flt=flt_with_full):
            continue
        secs_to_try = [s for s in usable_sections.get(code, ()) if _want_section(s)][:6]
        for sec in secs_to_try:
            if _assignment_has_conflict(sec, all_base_secs, flt_with_full):
                continue
            eval_sec = _neutralize_target_seat_for_eval(sec) if simulate_open_for_full else sec
            next_add = [*chosen_add, (c_obj, eval_sec, assess)]
            cand_cl = _build_and_score_candidate(
                chosen_d1=chosen_d1,
                chosen_add=next_add,
                flt=flt_with_full,
                workspace=workspace,
                ctx=ctx,
                max_possible_credits=max(max_possible_credits, base_total_tc + add_tc),
                scoring_counts=scoring_counts,
            )
            _record(
                _build_opportunity_if_valid(
                    shape="add_course",
                    target_course=c_obj,
                    real_sec=sec,
                    replaced_code="",
                    replaced_group="",
                    base_cl=base_cl,
                    base_pillars=base_pillars,
                    cand_cl=cand_cl,
                    min_score_gain=min_score_gain,
                    focus_pillar=focus_pillar,
                )
            )

    # -------------------------------------------------------------------------
    # Shape 3: swap_course (replace one non-pinned added course with a FULL course)
    # -------------------------------------------------------------------------
    replaceable_indices = [
        idx
        for idx, (c_old, _, _) in enumerate(chosen_add)
        if c_old.code not in pinned_set
        and c_old.code not in force_include_set
        and c_old.code not in locked_map
    ]
    for code in external_candidates:
        c_new = courses_by_code[code]
        a_new = assessments[code]
        secs_to_try = [s for s in usable_sections.get(code, ()) if _want_section(s)][:4]
        if not secs_to_try:
            continue
        for idx in replaceable_indices:
            c_old, _, _ = chosen_add[idx]
            new_tc = base_total_tc - max(0, c_old.credits) + max(0, c_new.credits)
            if new_tc < flt.min_credits or new_tc > flt.max_credits:
                continue
            next_codes = (add_codes_set - {c_old.code}) | {code}
            if not _check_course_set_constraints(next_codes, d1_codes_set, ctx, flt=flt_with_full):
                continue
            other_secs = [
                *chosen_d1.values(),
                *(s for j, (_, s, _) in enumerate(chosen_add) if j != idx),
            ]
            for sec in secs_to_try:
                if _assignment_has_conflict(sec, other_secs, flt_with_full):
                    continue
                eval_sec = (
                    _neutralize_target_seat_for_eval(sec, reference_sec=chosen_add[idx][1])
                    if simulate_open_for_full
                    else sec
                )
                next_add = list(chosen_add)
                next_add[idx] = (c_new, eval_sec, a_new)
                cand_cl = _build_and_score_candidate(
                    chosen_d1=chosen_d1,
                    chosen_add=next_add,
                    flt=flt_with_full,
                    workspace=workspace,
                    ctx=ctx,
                    max_possible_credits=max(max_possible_credits, new_tc),
                    scoring_counts=scoring_counts,
                )
                _record(
                    _build_opportunity_if_valid(
                        shape="swap_course",
                        target_course=c_new,
                        real_sec=sec,
                        replaced_code=c_old.code,
                        replaced_group="",
                        base_cl=base_cl,
                        base_pillars=base_pillars,
                        cand_cl=cand_cl,
                        min_score_gain=min_score_gain,
                        focus_pillar=focus_pillar,
                    )
                )

    ranked = sorted(
        best_by_key.values(),
        key=lambda o: (-o.score_delta, -o.top_pillar_delta, o.target_code, o.target_group),
    )
    return ranked[: max(1, min(30, int(max_opportunities)))]


def _section_matches_campus_pref(sec: PublicSectionSeat, pref: str) -> bool:
    if pref == "ANY":
        return True
    campuses = {sl.campus for sl in sec.slots if sl.campus in {"CS1", "CS2"}}
    if not campuses:
        return True
    return campuses == {pref}


def _baseline_day_slots(
    sections: Iterable[WorkspaceSection],
) -> dict[int, list[WorkspaceSlot]]:
    by_day: dict[int, list[WorkspaceSlot]] = defaultdict(list)
    for sec in sections:
        for sl in sec.slots:
            by_day[sl.day].append(sl)
    return by_day


def _patch_workspace_with_live_event(
    workspace: WorkspaceData,
    event: SeatSnapshotEvent,
    *,
    preserve_groups: Iterable[str] = (),
) -> WorkspaceData:
    code_up = event.course_code.upper()
    kept_sections = [s for s in workspace.sections if s.code.upper() != code_up]
    live_sections = [s.to_workspace_section() for s in event.sections]
    wanted_preserve = [str(g).strip() for g in preserve_groups if str(g).strip()]
    if wanted_preserve:
        for old_sec in workspace.sections:
            if old_sec.code.upper() != code_up:
                continue
            if any(section_matches_group(old_sec, pg) for pg in wanted_preserve) and not any(
                section_matches_group(ls, old_sec.label) or section_matches_group(ls, old_sec.group)
                for ls in live_sections
            ):
                live_sections.append(old_sec)
    merged_sections = tuple(kept_sections + live_sections)
    has_course = any(c.code.upper() == code_up for c in workspace.courses)
    if has_course:
        return workspace.model_copy(update={"sections": merged_sections})
    new_course = WorkspaceCourse(code=code_up, name=code_up, credits=3, outside_ctdt=True)
    return workspace.model_copy(
        update={
            "courses": (*workspace.courses, new_course),
            "sections": merged_sections,
        }
    )


def evaluate_seat_event_for_session(
    event: SeatSnapshotEvent,
    *,
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    baseline_cluster: dict[str, Any] | None,
    explicit_rules: Sequence[SeatWatchRule],
    smart_config: SmartRubricWatchConfig,
    catalog_overlay: dict[str, Any] | None = None,
) -> list[SeatAlertEvent]:
    """Evaluate one live ``SeatSnapshotEvent`` in RAM (<10ms) for Explicit + Smart Radar rules."""
    code_up = event.course_code.upper()
    open_secs = [s for s in event.sections if s.remaining >= 1]
    if not open_secs:
        return []

    courses_by_code = {c.code.upper(): c for c in workspace.courses}
    course_name = courses_by_code[code_up].name if code_up in courses_by_code else code_up
    ts = event.observed_at or _now_vn_iso()
    alerts: list[SeatAlertEvent] = []

    # Reconstruct baseline sections once (falling back to registered D1 before first Solve)
    base_sections_by_code: dict[str, WorkspaceSection] = {}
    all_ws_secs: dict[str, list[WorkspaceSection]] = defaultdict(list)
    for s in workspace.sections:
        all_ws_secs[s.code.upper()].append(s)
    if baseline_cluster is not None:
        base_group_map = _extract_baseline_groups(baseline_cluster)
        for c_k, grp in base_group_map.items():
            matched = _find_matching_section(c_k, grp, all_ws_secs, allow_fallback=False)
            if matched is not None:
                base_sections_by_code[c_k] = matched
    else:
        base_group_map = {}
        dropped_d1 = {c.strip().upper() for c in flt.excluded_codes}
        for c_k, grp in workspace.registered_d1.items():
            ck_up = c_k.strip().upper()
            if ck_up in dropped_d1:
                continue
            matched = _find_matching_section(ck_up, grp, all_ws_secs, allow_fallback=False)
            if matched is not None:
                base_sections_by_code[ck_up] = matched
    base_metrics = (
        compute_weekday_free_metrics(_baseline_day_slots(base_sections_by_code.values()))
        if base_sections_by_code
        else None
    )

    # -------------------------------------------------------------------------
    # Mode A: Explicit Watchlist Rules
    # -------------------------------------------------------------------------
    matching_rules = [r for r in explicit_rules if r.course_code.upper() == code_up]
    emitted_explicit_groups: set[str] = set()
    d1_reg_upper = {k.strip().upper(): v for k, v in workspace.registered_d1.items() if k.strip()}
    is_jp_course = is_japanese_language_course(code_up, course_name)
    for rule in matching_rules:
        eff_prefixes = rule.allowed_prefixes or flt.allowed_prefixes
        other_base_secs = [s for c_k, s in base_sections_by_code.items() if c_k != code_up]
        dhnb_jp_rule = (
            resolve_dhnb_japanese_groups(
                allowed_prefixes=eff_prefixes,
                detected_prefix=workspace.detected_prefix,
                program_name=workspace.program_name,
                program_id=workspace.program_id,
                student_class=workspace.student_class,
            )
            if (is_jp_course and flt.enforce_dhnb_japanese_groups and not rule.target_group)
            else None
        )
        jp_has_allowed_open = bool(
            dhnb_jp_rule
            and any(
                section_matches_dhnb_japanese_rule(s.group, dhnb_jp_rule["allowed_groups"])
                for s in event.sections
            )
        )
        for psec in open_secs:
            if psec.remaining < rule.min_seats:
                continue
            if code_up in d1_reg_upper and section_matches_group(psec, d1_reg_upper[code_up]):
                continue
            if rule.target_group:
                if not section_matches_group(psec, rule.target_group):
                    continue
            else:
                if eff_prefixes and not group_matches_prefixes(psec.group, eff_prefixes):
                    continue
                if (
                    dhnb_jp_rule
                    and jp_has_allowed_open
                    and not section_matches_dhnb_japanese_rule(
                        psec.group, dhnb_jp_rule["allowed_groups"]
                    )
                ):
                    continue

            if not _section_matches_campus_pref(psec, rule.campus_pref):
                continue

            ws_sec = psec.to_workspace_section()
            if rule.fit_current_schedule and _assignment_has_conflict(ws_sec, other_base_secs, flt):
                continue

            if rule.protect_free_weekdays and base_metrics is not None and ws_sec.slots:
                after_metrics = compute_weekday_free_metrics(
                    _baseline_day_slots([*other_base_secs, ws_sec])
                )
                if after_metrics.free_weekdays < base_metrics.free_weekdays:
                    continue

            if psec.label in emitted_explicit_groups:
                continue
            emitted_explicit_groups.add(psec.label)
            fit_tag = (
                "Khớp lịch hiện tại (theo tuần)"
                if rule.fit_current_schedule
                else "Đúng điều kiện theo dõi"
            )
            is_d1_swap = code_up in d1_reg_upper
            alerts.append(
                SeatAlertEvent(
                    alert_id=f"exp_{secrets.token_hex(6)}",
                    kind="explicit_watch",
                    course_code=code_up,
                    course_name=course_name,
                    group=psec.label,
                    registered=psec.registered,
                    capacity=psec.capacity,
                    remaining=psec.remaining,
                    source=event.source,
                    triggered_at=ts,
                    title_vi=f"{code_up} {psec.label} vừa mở {psec.remaining} suất!",
                    detail_vi=(
                        f"{course_name} · {psec.registered}/{psec.capacity} "
                        f"(trống {psec.remaining} suất) · {fit_tag}"
                    ),
                    safe_steps=(
                        {
                            "step": "Bước 1",
                            "action": "ĐỔI NHÓM Đ1" if is_d1_swap else "ĐĂNG KÝ MỚI Đ2",
                            "code": code_up,
                            "name": course_name,
                            "from_group": d1_reg_upper.get(code_up, "(Chưa ĐK)"),
                            "to_group": psec.label,
                            "note": f"Mở {psec.remaining} suất ({psec.registered}/{psec.capacity})",
                        },
                    ),
                )
            )

    # -------------------------------------------------------------------------
    # Mode B: Smart Rubric-Upgrade Radar
    # -------------------------------------------------------------------------
    if smart_config.enabled and baseline_cluster is not None:
        preserve_for_code: list[str] = []
        if code_up in base_group_map:
            preserve_for_code.append(base_group_map[code_up])
        if code_up in workspace.registered_d1:
            preserve_for_code.append(workspace.registered_d1[code_up])
        patched_ws = _patch_workspace_with_live_event(
            workspace, event, preserve_groups=preserve_for_code
        )
        opps = discover_rubric_upgrade_targets(
            patched_ws,
            flt,
            baseline_cluster,
            min_score_gain=smart_config.min_score_gain,
            focus_pillar=smart_config.focus_pillar,
            max_opportunities=3,
            include_open_sections=True,
            only_course_code=code_up,
            simulate_open_for_full=True,
            catalog_overlay=catalog_overlay,
        )
        open_group_map = {s.label: s for s in open_secs}
        for opp in opps:
            live_sec = open_group_map.get(opp.target_group) or find_matching_section_for_group(
                open_secs, opp.target_group
            )
            if live_sec is None or live_sec.remaining < 1:
                continue
            alerts.append(
                SeatAlertEvent(
                    alert_id=f"rub_{secrets.token_hex(6)}",
                    kind="rubric_upgrade",
                    course_code=opp.target_code,
                    course_name=opp.target_name or course_name,
                    group=opp.target_group,
                    registered=live_sec.registered,
                    capacity=live_sec.capacity,
                    remaining=live_sec.remaining,
                    source=event.source,
                    triggered_at=ts,
                    title_vi=(
                        f"Nâng điểm +{opp.score_delta:.1f}đ: {opp.target_code} {opp.target_group} "
                        f"mở {live_sec.remaining} suất"
                    ),
                    detail_vi=(
                        f"{opp.base_score:.1f}đ → {opp.new_score:.1f}đ (+{opp.score_delta:.1f}đ) · "
                        f"{live_sec.registered}/{live_sec.capacity} (trống {live_sec.remaining} suất) · "
                        f"{opp.summary_vi}"
                    ),
                    base_score=opp.base_score,
                    new_score=opp.new_score,
                    score_delta=opp.score_delta,
                    top_pillar_label=opp.top_pillar_label,
                    shape=opp.shape,
                    replaced_code=opp.replaced_code,
                    safe_steps=opp.safe_steps,
                    preview_cluster=opp.preview_cluster,
                )
            )

    return alerts

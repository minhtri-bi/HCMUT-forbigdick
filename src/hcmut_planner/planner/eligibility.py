"""HCMUT course eligibility audit, prefix/subgroup lock, TQ/HT/SH/TCTL, and workspace builders (Layer 3)."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from ..catalog.matcher import build_program_enrichment, match_program_for_workspace
from ..catalog.store import get_program_by_id, load_catalog_index, load_shared_courses
from ..domain.models import (
    Grade,
    InteractiveFilter,
    Rule,
    ScanAudit,
    Snapshot,
    Tier2Mode,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..domain.schedule import (
    campus as detect_campus,
)
from ..domain.schedule import (
    find_matching_section_for_group,
    section_matches_group,
)
from ..domain.schedule import (
    safe_parse_week_mask as _safe_parse_week_mask,
)
from ..domain.text import norm_group_key as _norm_group_key
from ..rules.academic import (
    CANONICAL_CATEGORY_LABELS,
    POLITICAL_CHAIN,
    AcademicStanding,
    CourseAssessment,
    assess_course,
    assess_tctd_warning,
    check_tctl_gate_with_tag,
    compute_canonical_block_quotas,
    compute_graduation_critical_path,
    compute_transitive_unlocks,
    evaluate_standing,
    grade_counts_as_attempted,
    infer_program_total_terms,
    is_management_b23,
    is_non_gpa_course,
    is_retake_eligible_course,
    reconcile_earned_credits,
)
from ..rules.config import is_japanese_language_course, load_tctd_curated, pe_part
from ..rules.tctd import (
    TctdStudentContext,
    audit_tctd_progress,
    evaluate_tctd_eligibility,
)
from ..rules.tracks import (
    StudentTrackProfile,
    group_matches_prefixes,
    normalize_section_base_group,
    resolve_dhnb_japanese_groups,
    resolve_student_track_profile,
    section_matches_dhnb_japanese_rule,
)
from ..rules.zero_credit import (
    ZeroCreditClassification,
    ZeroCreditSolverPolicy,
    audit_student_requirements,
    classify_zero_credit_course,
    solver_policy_for_course,
)
from .scoring import (
    _build_blocked_section_keys,
    _build_friend_target_map,
    _dedup_identical_sections,
    _grade_kind,
    _resolve_effective_anchor_mode,
    _section_hits_busy_slots,
    _section_is_blocked,
    _serialize_course_section,
)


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


def _prepare_solve_context(
    workspace: WorkspaceData,
    flt: InteractiveFilter,
    *,
    catalog_overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute course enrichment, eligibility audit, open sections, and locked-group constraints."""
    courses_by_code = {c.code.upper(): c for c in workspace.courses}
    synthetic_placeholder_codes: set[str] = set()
    for sec in workspace.sections:
        code = sec.code.upper()
        if code not in courses_by_code:
            fallback_tc = 0 if classify_zero_credit_course(code, credits=3).is_zero_credit else 3
            courses_by_code[code] = WorkspaceCourse(code=code, name=code, credits=fallback_tc)
            synthetic_placeholder_codes.add(code)
    for code in workspace.registered_d1:
        upper = code.upper()
        if upper not in courses_by_code:
            courses_by_code[upper] = WorkspaceCourse(code=upper, name=upper, credits=0)
            synthetic_placeholder_codes.add(upper)

    matched_prog: dict[str, Any] | None = None
    if workspace.program_id:
        matched_prog = get_program_by_id(workspace.program_id, overlay=catalog_overlay)
    if matched_prog is None and (
        workspace.program_name
        or workspace.program_code
        or workspace.student_class
        or courses_by_code
    ):
        match_name_query = workspace.program_name
        if (
            workspace.program_code
            and workspace.program_code.upper() not in match_name_query.upper()
        ):
            match_name_query = f"{match_name_query} {workspace.program_code}".strip()
        matched_prog = match_program_for_workspace(
            match_name_query,
            list(courses_by_code) + list(workspace.registered_d1),
            preferred_cohort=workspace.cohort_year,
            student_class=workspace.student_class,
            overlay=catalog_overlay,
        )
    program_enrichment = (
        build_program_enrichment(matched_prog, overlay=catalog_overlay) if matched_prog else None
    )
    matched_applicable_label = ""
    if matched_prog is not None:
        m_pid = str(matched_prog.get("id") or "")
        idx_t0 = load_catalog_index(overlay=catalog_overlay)
        for fac in idx_t0.get("faculties", ()):
            for maj in fac.get("majors", ()):
                for coh in maj.get("cohorts", ()):
                    if coh.get("program_id") == m_pid:
                        matched_applicable_label = str(coh.get("applicable_label") or "")
                        break
                if matched_applicable_label:
                    break
            if matched_applicable_label:
                break
    enr_courses: dict[str, dict[str, Any]] = (
        program_enrichment["courses"] if program_enrichment else {}
    )
    primary_prefixes: tuple[str, ...] = (
        tuple(program_enrichment["primary_prefixes"]) if program_enrichment else ()
    )
    program_tracks: list[dict[str, Any]] = (
        list(program_enrichment["tracks"]) if program_enrichment else []
    )
    track_labels: dict[str, str] = {
        str(t["id"]): str(t["label"]) for t in program_tracks if isinstance(t, dict) and t.get("id")
    }
    track_codes_map: dict[str, set[str]] = defaultdict(set)
    for t in program_tracks:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tid = str(t["id"])
        for tcode in t.get("codes", ()):
            track_codes_map[str(tcode).upper()].add(tid)
    program_tctl_gates: dict[str, int] = (
        dict(program_enrichment["tctl_gates"]) if program_enrichment else {}
    )

    shared_courses_meta = (
        load_shared_courses(overlay=catalog_overlay) if synthetic_placeholder_codes else {}
    )
    for code, c_obj in list(courses_by_code.items()):
        updates: dict[str, Any] = {}
        ec = enr_courses.get(code)
        if code in synthetic_placeholder_codes:
            sh_meta = shared_courses_meta.get(code) or {}
            restored_cr = int(
                (ec.get("credits") if isinstance(ec, dict) else None) or sh_meta.get("credits") or 0
            )
            restored_name = str(
                (ec.get("name") if isinstance(ec, dict) else None) or sh_meta.get("name") or ""
            ).strip()
            if (
                restored_cr > 0
                and not classify_zero_credit_course(
                    code, restored_name or c_obj.name, credits=restored_cr
                ).is_zero_credit
            ):
                updates["credits"] = restored_cr
            if restored_name and c_obj.name == code:
                updates["name"] = restored_name
        if c_obj.outside_ctdt:
            eff_outside_cat = c_obj.canonical_category or (
                "foreign_lang" if code.startswith("LA") else "free_elective"
            )
            if not c_obj.canonical_category:
                updates["canonical_category"] = eff_outside_cat
            if c_obj.is_mandatory is None or eff_outside_cat == "free_elective":
                updates["is_mandatory"] = False
            if c_obj.mandatory_term is not None:
                updates["mandatory_term"] = None
        elif ec is not None:
            if not c_obj.canonical_category and ec.get("category"):
                updates["canonical_category"] = str(ec["category"])
            if c_obj.is_mandatory is None:
                updates["is_mandatory"] = bool(ec.get("mandatory", False))
            if c_obj.mandatory_term is None and ec.get("mandatory_term") is not None:
                updates["mandatory_term"] = int(ec["mandatory_term"])
            if not c_obj.groups and ec.get("groups"):
                updates["groups"] = tuple(ec["groups"])
            if not c_obj.rules and ec.get("rules"):
                valid_rules = tuple(
                    Rule(kind=r["kind"], code=r["code"])
                    for r in ec["rules"]
                    if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", str(r.get("code", "")))
                )
                if valid_rules:
                    updates["rules"] = valid_rules
        elif not c_obj.canonical_category and c_obj.catalog in CANONICAL_CATEGORY_LABELS:
            updates["canonical_category"] = c_obj.catalog
        if updates:
            courses_by_code[code] = c_obj.model_copy(update=updates)

    has_tracks = bool(program_tracks) or any(
        g.startswith("F.") for c in courses_by_code.values() for g in c.groups
    )

    def _is_noncredit_grad_condition(c_obj: WorkspaceCourse | None) -> bool:
        if c_obj is None:
            return False
        zc = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
        )
        return not zc.schedulable

    def _is_non_tctl_course(c_obj: WorkspaceCourse | None) -> bool:
        if c_obj is None:
            return False
        return is_non_gpa_course(
            c_obj.code,
            c_obj.name,
            c_obj.credits,
            c_obj.groups,
            canonical_category=c_obj.canonical_category,
        )

    grades_by_code = {g.code.upper(): g for g in workspace.grades}
    active_set = {c.upper() for c in workspace.active}
    raw_d1_map = {k.upper(): v for k, v in workspace.registered_d1.items()}
    blocked_keys = _build_blocked_section_keys(flt.blocked_sections)
    locked_map = {
        k.upper(): v.upper()
        for k, v in flt.locked_groups.items()
        if k and v and (k.upper(), _norm_group_key(v)) not in blocked_keys
    }
    excluded_user = {c.upper() for c in flt.excluded_codes} - set(locked_map)
    raw_anchor_map = (
        {} if flt.anchor_mode == "none" else _build_friend_target_map(flt.anchor_plan_courses)
    )
    raw_anchor_display_groups = (
        {}
        if flt.anchor_mode == "none"
        else {
            t.code.strip().upper(): t.group.strip().upper()
            for t in flt.anchor_plan_courses
            if t.code.strip() and t.group.strip()
        }
    )
    prelim_anchor_mode = _resolve_effective_anchor_mode(
        flt.anchor_mode,
        has_anchor_courses=bool(raw_anchor_map),
        has_blocked_sections=bool(blocked_keys),
    )
    if prelim_anchor_mode == "edit":
        anchor_map = {c: g for c, g in raw_anchor_map.items() if c not in excluded_user}
        anchor_display_groups = {
            c: g for c, g in raw_anchor_display_groups.items() if c not in excluded_user
        }
    else:
        anchor_map = raw_anchor_map
        anchor_display_groups = raw_anchor_display_groups
    effective_anchor_mode = _resolve_effective_anchor_mode(
        flt.anchor_mode,
        has_anchor_courses=bool(anchor_map),
        has_blocked_sections=bool(blocked_keys),
    )
    d1_dropped_map = {c: grp for c, grp in raw_d1_map.items() if c in excluded_user}
    d1_map = {c: grp for c, grp in raw_d1_map.items() if c not in excluded_user}
    pinned_set = {c.upper() for c in flt.pinned_codes} | {c for c in locked_map if c not in d1_map}
    force_include_set = {c.upper() for c in flt.force_include_codes} - excluded_user
    override_set = pinned_set | force_include_set

    eff_tier2_mode: Tier2Mode = (
        "new_only"
        if (not flt.allow_retake and flt.tier2_mode in {"balanced", "prefer_new"})
        else flt.tier2_mode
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
        c_cat = c_obj.canonical_category if c_obj else ""
        if kind in {"passed", "exempt"}:
            earned_codes.add(code)
            if not _is_non_tctl_course(c_obj):
                computed_earned += c_credits
        elif kind == "improvable":
            earned_codes.add(code)
            if not _is_non_tctl_course(c_obj):
                computed_earned += c_credits
            c_name = c_obj.name if c_obj else code
            if is_retake_eligible_course(
                code, c_name, c_credits, c_groups, canonical_category=c_cat
            ):
                improvable[code] = (grade, bonus)
            else:
                non_gpa_passed.add(code)
        elif kind == "failed":
            failed_codes.add(code)

    computed_active = sum(
        courses_by_code[c].credits
        for c in (active_set - earned_codes)
        if c in courses_by_code and not _is_non_tctl_course(courses_by_code[c])
    )
    eff_earned, _ = reconcile_earned_credits(
        workspace.earned_credits,
        computed_earned,
        total_courses=len(workspace.courses),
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

    b23_done = any(
        is_management_b23(
            c,
            courses_by_code[c].groups if c in courses_by_code else (),
            canonical_category=(
                courses_by_code[c].canonical_category if c in courses_by_code else ""
            ),
            primary_prefixes=primary_prefixes,
        )
        for c in (effective_passed | set(d1_map))
    )

    pe_done_parts: set[int] = set()
    for c in effective_passed | set(d1_map):
        c_obj = courses_by_code.get(c)
        part = pe_part(c, c_obj.name if c_obj else "", c_obj.groups if c_obj else ())
        if part is not None:
            pe_done_parts.add(part)

    block_quotas = compute_canonical_block_quotas(
        program_enrichment, courses_by_code, primary_prefixes=primary_prefixes
    )
    block_done_credits: dict[str, int] = defaultdict(int)
    for c_done in effective_passed | set(d1_map):
        c_obj = courses_by_code.get(c_done)
        if c_obj is None or c_obj.credits <= 0:
            continue
        cat_d = c_obj.canonical_category
        if cat_d:
            block_done_credits[cat_d] += c_obj.credits

    effective_program_id_early = workspace.program_id or (
        str(program_enrichment.get("program_id") or "") if program_enrichment else ""
    )
    shared_courses_catalog = load_shared_courses(overlay=catalog_overlay)
    tctd_audit_early = audit_tctd_progress(
        block_quotas=block_quotas,
        courses_by_code=courses_by_code,
        grades=workspace.grades,
        active_codes=active_set,
        d1_codes=set(d1_map),
        shared_courses=shared_courses_catalog,
        program_enrichment=program_enrichment,
        program_id=effective_program_id_early,
        faculty_name=workspace.faculty_name,
        primary_prefixes=primary_prefixes,
        b23_done=b23_done,
        projected_tctl=standing.projected_tctl,
        assume_current_term_passed=flt.assume_current_term_passed,
    )
    block_done_credits["free_elective"] = max(
        int(block_done_credits.get("free_elective", 0)),
        int(tctd_audit_early["done"]),
    )

    elective_block_cats = {"management", "free_elective", "major_elective"}
    satisfied_elective_blocks: set[str] = {
        cat
        for cat in elective_block_cats
        if block_quotas.get(cat, 0) > 0 and block_done_credits.get(cat, 0) >= block_quotas[cat]
    }
    if b23_done:
        satisfied_elective_blocks.add("management")

    tctd_satisfied_early = bool(
        tctd_audit_early["status"] == "satisfied" or "free_elective" in satisfied_elective_blocks
    )
    enr_map_early = program_enrichment.get("courses") if program_enrichment else None
    ctdt_codes_early = (
        {str(k).strip().upper() for k in enr_map_early if str(k).strip()}
        if isinstance(enr_map_early, dict)
        else set()
    ) | {
        code_k
        for code_k, c_item in courses_by_code.items()
        if not c_item.outside_ctdt and c_item.canonical_category != "free_elective"
    }
    fe_quota_early = int(tctd_audit_early["quota"])
    fe_rem_early: int | None = int(tctd_audit_early["remaining"]) if fe_quota_early > 0 else None
    exempt_whole_school_keys = {
        str(k).strip().upper() for k in (load_tctd_curated().get("exempt_whole_school") or {})
    }
    exempt_outside_tctd_codes: set[str] = set()
    for ex_code in exempt_whole_school_keys:
        ex_obj = courses_by_code.get(ex_code)
        if ex_obj is None or not (
            ex_obj.outside_ctdt and ex_obj.canonical_category == "free_elective"
        ):
            continue
        ex_ctx = TctdStudentContext(
            program_id=effective_program_id_early,
            faculty_name=workspace.faculty_name,
            primary_prefixes=frozenset(p.strip().upper() for p in primary_prefixes if p),
            ctdt_codes=frozenset(ctdt_codes_early),
            taken_codes=frozenset((effective_passed | set(d1_map)) - {ex_code}),
            effective_passed_codes=frozenset(effective_passed),
            b23_done=b23_done,
            projected_tctl=standing.projected_tctl,
            free_elective_quota=fe_quota_early,
            free_elective_remaining=fe_rem_early,
            free_elective_satisfied=tctd_satisfied_early,
            rank_mode=flt.rank_mode,
        )
        ex_verdict = evaluate_tctd_eligibility(
            ex_code,
            ex_obj.name,
            ex_obj.credits,
            str((shared_courses_catalog.get(ex_code) or {}).get("cat") or ""),
            ctx=ex_ctx,
            strict_b23_block=True,
        )
        if ex_verdict.eligibility_kind in {"exempt", "conflict"}:
            exempt_outside_tctd_codes.add(ex_code)

    eff_cohort_year = workspace.cohort_year or (
        int(program_enrichment["cohort_year"])
        if program_enrichment and program_enrichment.get("cohort_year")
        else None
    )
    eff_faculty_id = str(program_enrichment.get("faculty_id") or "") if program_enrichment else ""
    eff_faculty_name = workspace.faculty_name or (
        str(program_enrichment.get("faculty") or "") if program_enrichment else ""
    )

    def _effective_plan_credits(c_obj: WorkspaceCourse) -> int:
        if c_obj.credits <= 0:
            return 0
        zc_tmp = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
        )
        return 0 if zc_tmp.is_zero_credit else c_obj.credits

    d1_credits_early = sum(
        _effective_plan_credits(courses_by_code[c]) for c in d1_map if c in courses_by_code
    )
    track_profile: StudentTrackProfile = resolve_student_track_profile(
        program_name=workspace.program_name,
        program_id=effective_program_id_early,
        program_code=workspace.program_code,
        faculty_id=eff_faculty_id,
        faculty_name=eff_faculty_name,
        student_class=workspace.student_class,
        detected_prefix=workspace.detected_prefix,
        allowed_prefixes=flt.allowed_prefixes,
        cohort_year=eff_cohort_year,
        course_codes=set(courses_by_code) | earned_codes | active_set | set(d1_map),
        course_names=[c.name for c in courses_by_code.values()],
        registered_d1=d1_map,
        target_semester=workspace.target_semester,
        projected_tctl=standing.projected_tctl,
        primary_prefixes=primary_prefixes,
    )
    requirements_audit_early = audit_student_requirements(
        profile=track_profile,
        courses_by_code=courses_by_code,
        earned_codes=earned_codes,
        active_codes=active_set,
        d1_codes=set(d1_map),
        assume_current_term_passed=flt.assume_current_term_passed,
        block_quotas=block_quotas,
        block_done_credits=block_done_credits,
        d1_credits=d1_credits_early,
        min_credits=flt.min_credits,
        term=workspace.term,
    )
    zero_credit_classes: dict[str, ZeroCreditClassification] = {}
    zero_credit_policies: dict[str, ZeroCreditSolverPolicy] = {}

    sections_by_code: dict[str, list[WorkspaceSection]] = defaultdict(list)
    for sec in workspace.sections:
        sections_by_code[sec.code.upper()].append(sec)

    unlocks_tq_sets: dict[str, set[str]] = defaultdict(set)
    unlocks_kn_sets: dict[str, set[str]] = defaultdict(set)
    for c_code, c_obj in courses_by_code.items():
        if c_code in earned_codes:
            continue
        for rule in c_obj.rules:
            req = rule.code.upper()
            if req == c_code:
                continue
            if rule.kind in {"prerequisite", "prior"}:
                unlocks_tq_sets[req].add(c_code)
            elif rule.kind == "recommended":
                unlocks_kn_sets[req].add(c_code)
    for downstream, prereq in POLITICAL_CHAIN.items():
        if downstream not in earned_codes:
            unlocks_kn_sets[prereq].add(downstream)

    unlocks_tq_by_code: dict[str, tuple[str, ...]] = {
        c_code: tuple(sorted(targets)) for c_code, targets in unlocks_tq_sets.items()
    }
    unlocks_by_code: dict[str, tuple[str, ...]] = {
        c_code: tuple(
            sorted(unlocks_tq_sets.get(c_code, set()) | unlocks_kn_sets.get(c_code, set()))
        )
        for c_code in (set(unlocks_tq_sets) | set(unlocks_kn_sets))
    }
    transitive_unlocks: dict[str, tuple[tuple[str, ...], int]] = compute_transitive_unlocks(
        unlocks_tq_sets
    )

    def _min_weekly_periods(secs: list[WorkspaceSection]) -> int:
        totals = [sum(sl.end - sl.start + 1 for sl in s.slots) for s in secs if s.slots]
        return min(totals) if totals else 0

    def _prereq_tq_ht_count(c_obj: WorkspaceCourse) -> int:
        return sum(1 for r in c_obj.rules if r.kind in {"prerequisite", "prior"})

    prefixes_cf = tuple(p.strip().casefold() for p in flt.allowed_prefixes if p.strip())

    def _group_matches_prefixes(group: str, allowed_cf: tuple[str, ...]) -> bool:
        return group_matches_prefixes(group, allowed_cf)

    dhnb_jp_rule = (
        resolve_dhnb_japanese_groups(
            allowed_prefixes=flt.allowed_prefixes,
            detected_prefix=workspace.detected_prefix,
            program_name=workspace.program_name,
            program_id=(
                workspace.program_id
                or (str(program_enrichment.get("program_id") or "") if program_enrichment else "")
            ),
            major_name=(str(program_enrichment.get("major") or "") if program_enrichment else ""),
            student_class=workspace.student_class,
            primary_prefixes=primary_prefixes,
        )
        if flt.enforce_dhnb_japanese_groups
        else None
    )

    def _is_english_or_non_jp_foreign_lang(c_obj: WorkspaceCourse, eff_cat: str = "") -> bool:
        code_u = c_obj.code.strip().upper()
        if is_japanese_language_course(code_u, c_obj.name, c_obj.catalog):
            return False
        cat = eff_cat or c_obj.canonical_category
        return code_u.startswith("LA") or cat == "foreign_lang"

    def _allows_prefix_fallback(c_obj: WorkspaceCourse, eff_cat: str = "") -> bool:
        if is_japanese_language_course(c_obj.code, c_obj.name, c_obj.catalog):
            return False
        zc = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=eff_cat or c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
            profile=track_profile,
        )
        if zc.bucket in {"pe", "defense", "sk_skills", "sp_oisp", "shcd", "remedial_en"}:
            return True
        if zc.bucket == "cntn_d3" and track_profile.requires_cntn_d3:
            return True
        return _is_english_or_non_jp_foreign_lang(c_obj, eff_cat)

    def _section_allowed_for_course(c_obj: WorkspaceCourse, sec: WorkspaceSection) -> bool:
        if not _group_matches_prefixes(sec.group, prefixes_cf):
            return False
        if dhnb_jp_rule is not None and is_japanese_language_course(
            c_obj.code, c_obj.name, c_obj.catalog
        ):
            return section_matches_dhnb_japanese_rule(sec.group, dhnb_jp_rule["allowed_groups"])
        return True

    excluded_reasons: dict[str, str] = {}
    excluded_tags: dict[str, str] = {}
    excluded_categories: dict[str, str] = {}
    assessments: dict[str, CourseAssessment] = {}

    def _exclude(c_code: str, category: str, reason: str, tag: str = "") -> None:
        excluded_reasons[c_code] = reason
        clean_tag = (tag or reason).strip()
        if len(clean_tag) > 30:
            clean_tag = clean_tag[:29].rstrip() + "…"
        excluded_tags[c_code] = clean_tag
        excluded_categories[c_code] = category

    usable_sections: dict[str, list[WorkspaceSection]] = {}
    course_sections_out: dict[str, list[dict[str, Any]]] = {}
    eligible_new_codes: list[str] = []
    pending_coreqs: dict[str, tuple[str, ...]] = {}
    attempted_codes: set[str] = (
        {c for c, g in grades_by_code.items() if grade_counts_as_attempted(g)}
        | effective_passed
        | active_set
    )
    friend_map = (
        _build_friend_target_map(flt.friend_targets)
        if flt.friend_match_mode != "off" and flt.friend_targets
        else {}
    )
    d1_original_sec: dict[str, WorkspaceSection | None] = {}
    d1_dropped_original_sec: dict[str, WorkspaceSection | None] = {}
    for d_code, d_grp in d1_dropped_map.items():
        d_secs = sections_by_code.get(d_code, [])
        d1_dropped_original_sec[d_code] = find_matching_section_for_group(d_secs, d_grp)
    d1_credits = sum(
        _effective_plan_credits(courses_by_code[c]) for c in d1_map if c in courses_by_code
    )
    lock_errors: list[str] = []
    lock_error_codes: set[str] = set()
    busy_lock_warnings: list[dict[str, str]] = []

    def _sort_open_sections_for_ui(
        c_code: str, secs: list[WorkspaceSection]
    ) -> list[WorkspaceSection]:
        cur_d1 = d1_map.get(c_code)
        return sorted(
            secs,
            key=lambda s: (
                not (cur_d1 is not None and section_matches_group(s, cur_d1)),
                _section_hits_busy_slots(s, flt.custom_busy_slots),
                min((sl.day for sl in s.slots), default=9),
                min((sl.start for sl in s.slots), default=99),
                s.label,
            ),
        )

    uncounted_d1_codes: set[str] = set()
    for code, cur_grp in d1_map.items():
        if code not in courses_by_code:
            continue
        c_obj = courses_by_code[code]
        all_secs = sections_by_code.get(code, [])
        orig = find_matching_section_for_group(all_secs, cur_grp)
        d1_original_sec[code] = orig
        # Guard against dropping a D1 corequisite partner while keeping its SH dependent in D1.
        if code not in force_include_set and d1_dropped_map:
            for rule in c_obj.rules:
                if rule.kind == "corequisite":
                    target = rule.code.upper()
                    if target in d1_dropped_map and target not in effective_passed:
                        lock_errors.append(
                            f"{code}: không thể hủy môn song hành Đ1 {target} khi vẫn giữ {code}"
                        )
                        lock_error_codes.add(code)
        orig_blocked = (orig is not None and _section_is_blocked(code, orig, blocked_keys)) or (
            orig is None and (code, _norm_group_key(cur_grp)) in blocked_keys
        )
        if orig_blocked:
            uncounted_d1_codes.add(code)
        allow_fallback = _allows_prefix_fallback(c_obj)
        orig_valid_jp = (
            dhnb_jp_rule is None
            or not is_japanese_language_course(c_obj.code, c_obj.name, c_obj.catalog)
            or section_matches_dhnb_japanese_rule(
                orig.group if orig is not None else cur_grp, dhnb_jp_rule["allowed_groups"]
            )
        ) and not orig_blocked
        has_prefix_match = any(_section_allowed_for_course(c_obj, s) for s in all_secs)
        d1_fallback_secs: set[int] = set()
        if allow_fallback and not has_prefix_match:
            zc_d1 = classify_zero_credit_course(
                c_obj.code,
                c_obj.name,
                credits=c_obj.credits,
                groups=c_obj.groups,
                canonical_category=c_obj.canonical_category,
                raw_catalog=c_obj.catalog,
                profile=track_profile,
            )
            if zc_d1.bucket == "pe":
                pref_list = [
                    s
                    for s in all_secs
                    if group_matches_prefixes(s.group, (track_profile.expected_pe_prefix,))
                ]
            else:
                boundary_pref = "CC" if track_profile.is_oisp else "L"
                pref_list = [
                    s for s in all_secs if group_matches_prefixes(s.group, (boundary_pref,))
                ]
            d1_fallback_secs = {id(s) for s in (pref_list or all_secs)}
        all_open_d1 = [
            s
            for s in all_secs
            if not _section_is_blocked(code, s, blocked_keys)
            and (
                (orig_valid_jp and section_matches_group(s, cur_grp))
                or (
                    (_section_allowed_for_course(c_obj, s) or id(s) in d1_fallback_secs)
                    and (not flt.exclude_full or not s.is_full)
                )
            )
        ]
        if not all_open_d1 and orig is not None and not orig_blocked:
            all_open_d1 = [orig]
        course_sections_out[code] = [
            _serialize_course_section(
                s,
                is_d1_original=section_matches_group(s, cur_grp),
                hits_busy=_section_hits_busy_slots(s, flt.custom_busy_slots),
            )
            for s in _sort_open_sections_for_ui(code, all_open_d1)
        ]

        if code in locked_map:
            want_grp = locked_map[code]
            unblocked_d1_all = [
                s for s in all_secs if not _section_is_blocked(code, s, blocked_keys)
            ]
            locked_hit = find_matching_section_for_group(
                all_open_d1, want_grp
            ) or find_matching_section_for_group(unblocked_d1_all, want_grp)
            if locked_hit is not None:
                usable_sections[code] = [locked_hit]
                if _section_hits_busy_slots(locked_hit, flt.custom_busy_slots):
                    busy_lock_warnings.append(
                        {
                            "code": code,
                            "group": locked_hit.label,
                            "reason": f"{code} ({locked_hit.label}) trùng giờ bận tự đánh dấu",
                        }
                    )
            else:
                lock_errors.append(f"{code}: không tìm thấy nhóm khóa '{want_grp}'")
                lock_error_codes.add(code)
                usable_sections[code] = [orig] if (orig is not None and not orig_blocked) else []
        elif (not flt.allow_d1_edits or flt.max_d1_edits == 0) and not orig_blocked:
            usable_sections[code] = (
                [orig]
                if orig is not None
                else [WorkspaceSection(code=code, group=cur_grp, slots=())]
            )
        else:
            d1_candidates = list(all_open_d1)
            d1_pref_grp = cur_grp if orig_valid_jp else None
            if orig is None and orig_valid_jp:
                d1_candidates.append(WorkspaceSection(code=code, group=cur_grp, slots=()))
            if flt.custom_busy_slots:
                non_busy_d1 = [
                    s
                    for s in d1_candidates
                    if not _section_hits_busy_slots(s, flt.custom_busy_slots)
                ]
                if non_busy_d1:
                    d1_candidates = non_busy_d1
                    if (
                        orig is not None
                        and orig_valid_jp
                        and orig not in d1_candidates
                        and _section_hits_busy_slots(orig, flt.custom_busy_slots)
                    ):
                        d1_candidates.append(orig)
                elif orig is not None and not orig_blocked:
                    d1_candidates = [orig]
            usable_sections[code] = _dedup_identical_sections(
                code,
                d1_candidates,
                d1_pref_grp,
                preferred_group_norm=friend_map.get(code, ""),
                anchor_group_norm=anchor_map.get(code, ""),
            )

        if not usable_sections.get(code) and code not in lock_error_codes:
            if orig_blocked:
                lock_errors.append(f"{code}: tất cả nhóm lớp Đ1 đã bị đánh dấu hết chỗ")
                lock_error_codes.add(code)
            else:
                usable_sections[code] = [WorkspaceSection(code=code, group=cur_grp, slots=())]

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
            unlocks_tq_codes=unlocks_tq_by_code.get(code, ()),
            prereq_tq_ht_count=_prereq_tq_ht_count(c_obj),
            canonical_category=c_obj.canonical_category,
            primary_prefixes=primary_prefixes,
            track_ids=track_codes_map.get(code, ()),
            is_mandatory_flag=c_obj.is_mandatory,
        )

    for code, course in sorted(courses_by_code.items()):
        if code in d1_map:
            continue
        if code in d1_dropped_map:
            _exclude(
                code,
                "user_excluded",
                f"Đã chọn hủy môn Đ1 ({d1_dropped_map[code]}) — bấm hoàn tác để giữ lại",
                "Đã chọn hủy Đ1",
            )
            continue
        if _is_noncredit_grad_condition(course):
            _exclude(
                code,
                "grad_cond",
                "Điều kiện tốt nghiệp / hoạt động sinh viên (không tính TC)",
                "ĐK tốt nghiệp · 0 TC",
            )
            continue
        if code in active_set:
            _exclude(code, "active", "Đang học trong học kỳ hiện tại", "Đang học kỳ này")
            continue
        if code in excluded_user:
            _exclude(code, "user_hidden", "Đã loại trừ theo lựa chọn của bạn", "Bạn đã ẩn môn này")
            continue

        is_retake = code in improvable
        is_failed = code in failed_codes
        is_prior_attempted = is_retake or is_failed
        if code in earned_codes and not is_retake and code not in force_include_set:
            g = grades_by_code[code]
            grade_lbl = g.letter or g.score
            if code in non_gpa_passed:
                _exclude(
                    code,
                    "completed",
                    f"Đã đạt (điểm {grade_lbl}) — môn 0 TC không tính GPA nên không xét học cải thiện",
                    "0 TC · không tính GPA",
                )
            else:
                short_grade = f"Đã đạt ({grade_lbl})"
                _exclude(
                    code,
                    "completed",
                    f"Đã đạt (điểm {grade_lbl})",
                    short_grade if len(short_grade) <= 30 else "Đã đạt",
                )
            continue
        if is_retake and eff_tier2_mode == "new_only" and code not in force_include_set:
            g = grades_by_code[code]
            _exclude(
                code,
                "completed",
                f"Đã qua ({g.letter or g.score}) — đang chọn chỉ học môn mới",
                "Đã đạt · lọc môn mới",
            )
            continue

        if (
            not is_retake
            and b23_done
            and code not in force_include_set
            and code not in exempt_outside_tctd_codes
            and is_management_b23(
                code,
                course.groups,
                canonical_category=course.canonical_category,
                primary_prefixes=primary_prefixes,
            )
        ):
            _exclude(
                code,
                "completed",
                "Đã đủ 3 TC khối Tự chọn Quản lý (B.2.3)",
                "Đã đủ khối B.2.3",
            )
            continue

        if (
            course.outside_ctdt
            and course.canonical_category == "free_elective"
            and not is_retake
            and not is_failed
            and code not in override_set
            and tctd_satisfied_early
        ):
            fe_done_lbl = int(tctd_audit_early["done"])
            fe_quota_lbl = int(tctd_audit_early["quota"])
            _exclude(
                code,
                "completed",
                f"Đã đủ {fe_done_lbl}/{fe_quota_lbl} TC khối Tự chọn tự do (TCTD) — bấm Ép vào nghiệm nếu vẫn muốn học thay thế",
                f"Đã đủ {fe_done_lbl}/{fe_quota_lbl} TC TCTD",
            )
            continue

        zc = classify_zero_credit_course(
            code,
            course.name,
            credits=course.credits,
            groups=course.groups,
            canonical_category=course.canonical_category,
            raw_catalog=course.catalog,
            profile=track_profile,
        )
        zero_credit_classes[code] = zc
        if zc.is_zero_credit and not is_retake:
            pre_policy = solver_policy_for_course(
                zc,
                profile=track_profile,
                requirements_audit=requirements_audit_early,
                zero_credit_mode=flt.zero_credit_mode,
                zero_credit_buckets=flt.zero_credit_buckets,
                is_failed_retake=is_failed,
                is_tier1=False,
                is_pinned=(code in pinned_set),
                is_force_included=(code in force_include_set),
                is_anchored=(code in anchor_map),
            )
            if pre_policy.exclude:
                _exclude(
                    code,
                    pre_policy.exclude_category,
                    pre_policy.exclude_reason,
                    pre_policy.exclude_tag,
                )
                continue

        if flt.enforce_tctl_gate and not is_prior_attempted and code not in override_set:
            eff_total_req = int(
                workspace.total_credits_required
                or (program_enrichment.get("total_credits") if program_enrichment else 0)
                or 0
            )
            gate_hit = check_tctl_gate_with_tag(
                code,
                standing,
                program_tctl_gates=program_tctl_gates,
                canonical_category=course.canonical_category,
                name=course.name,
                mandatory_term=course.mandatory_term,
                total_credits_required=eff_total_req,
            )
            if gate_hit:
                gate_msg, gate_tag = gate_hit
                _exclude(code, "prereq_gate", gate_msg, gate_tag)
                continue

        tq_blockers: list[str] = []
        tq_codes: list[str] = []
        ht_codes: list[str] = []
        sh_needed: list[str] = []
        unmet_kn: list[str] = []
        for rule in course.rules:
            target = rule.code.upper()
            if not target or target == code:
                continue
            if rule.kind == "prerequisite" and target not in effective_passed:
                tq_blockers.append(f"Thiếu tiên quyết (TQ) {target}")
                tq_codes.append(target)
            elif rule.kind == "prior" and target not in attempted_codes:
                tq_blockers.append(f"Thiếu học trước (HT) {target}")
                ht_codes.append(target)
            elif (
                rule.kind == "corequisite"
                and target not in effective_passed
                and target not in d1_map
            ):
                if target not in sh_needed:
                    sh_needed.append(target)
            elif rule.kind == "recommended" and target not in effective_passed:
                unmet_kn.append(target)
        if tq_blockers and not is_prior_attempted and code not in override_set:
            if tq_codes:
                all_missing = [*tq_codes, *ht_codes]
                tq_tag = (
                    f"Thiếu TQ: {tq_codes[0]}"
                    if len(all_missing) == 1
                    else f"Thiếu TQ: {tq_codes[0]} +{len(all_missing) - 1}"
                )
            else:
                tq_tag = (
                    f"Thiếu HT: {ht_codes[0]}"
                    if len(ht_codes) == 1
                    else f"Thiếu HT: {ht_codes[0]} +{len(ht_codes) - 1}"
                )
            _exclude(code, "prereq_gate", "; ".join(tq_blockers), tq_tag)
            continue
        # Corequisite (SH) is a hard MyBK enrollment rule: pinning/locking a course must STILL
        # enforce co-scheduling its SH partner (only explicit force_include_set bypasses SH).
        if sh_needed and not is_prior_attempted and code not in force_include_set:
            pending_coreqs[code] = tuple(sh_needed)

        raw_secs_for_course = sections_by_code.get(code, [])
        pref_secs_for_course = [
            s for s in raw_secs_for_course if _section_allowed_for_course(course, s)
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
            is_failed_retake=is_failed,
            weekly_periods=min_weekly_periods,
            unlocks_codes=unlocks_by_code.get(code, ()),
            unlocks_tq_codes=unlocks_tq_by_code.get(code, ()),
            prereq_tq_ht_count=_prereq_tq_ht_count(course),
            canonical_category=course.canonical_category,
            primary_prefixes=primary_prefixes,
            track_ids=track_codes_map.get(code, ()),
            is_mandatory_flag=course.is_mandatory,
        )
        assessments[code] = assessment

        if (
            eff_tier2_mode == "retake_only"
            and assessment.tier == 2
            and not is_retake
            and code not in override_set
        ):
            _exclude(
                code,
                "filtered",
                "Đang chọn Tầng 2 chỉ học cải thiện",
                "Đang lọc chỉ cải thiện",
            )
            continue

        if flt.exclude_projects and assessment.is_project and code not in override_set:
            _exclude(
                code,
                "filtered",
                "Môn Đồ án 1 TC (đang bật chế độ bỏ Đồ án)",
                "Đồ án 1 TC (đang ẩn)",
            )
            continue
        if (
            flt.exclude_unmet_kn_specialty
            and assessment.is_unmet_kn_specialty
            and not is_prior_attempted
            and code not in override_set
        ):
            kn_tag = (
                f"Thiếu KN: {unmet_kn[0]}"
                if len(unmet_kn) == 1
                else (
                    f"Thiếu KN: {unmet_kn[0]} +{len(unmet_kn) - 1}"
                    if unmet_kn
                    else "Thiếu kiến nghị"
                )
            )
            _exclude(
                code,
                "filtered",
                f"Chuyên ngành hổng nền (chưa học KN {', '.join(unmet_kn)})",
                kn_tag,
            )
            continue
        if (
            flt.exclude_political_skip
            and assessment.is_political_skip
            and not is_prior_attempted
            and code not in override_set
        ):
            _exclude(
                code,
                "filtered",
                f"Nhảy cóc chuỗi Chính trị (chưa học môn trước của {code})",
                "Chưa học môn CT trước",
            )
            continue
        if assessment.workload > flt.max_workload and code not in override_set:
            _exclude(
                code,
                "filtered",
                f"Độ nặng {assessment.workload}/5 vượt ngưỡng ({flt.max_workload}/5)",
                f"Nặng {assessment.workload}/5 (> {flt.max_workload}/5)",
            )
            continue
        if (
            flt.focus_track == "no_specialty"
            and assessment.specialty_groups
            and code not in override_set
        ):
            _exclude(
                code,
                "filtered",
                "Thuộc khối chuyên ngành định hướng (đang lọc Chưa khóa chuyên ngành)",
                "Lọc chưa khóa CN",
            )
            continue

        raw_secs = sections_by_code.get(code, [])
        if not raw_secs:
            _exclude(code, "no_section", "Không mở lớp trong đợt đăng ký này", "Không mở lớp")
            continue

        prefix_secs = [s for s in raw_secs if _group_matches_prefixes(s.group, prefixes_cf)]
        if not prefix_secs and _allows_prefix_fallback(course, assessment.canonical_category):
            if zc.bucket == "pe":
                pe_preferred = [
                    s
                    for s in raw_secs
                    if group_matches_prefixes(s.group, (track_profile.expected_pe_prefix,))
                ]
                prefix_secs = pe_preferred or list(raw_secs)
            else:
                boundary_pref = "CC" if track_profile.is_oisp else "L"
                boundary_secs = [
                    s for s in raw_secs if group_matches_prefixes(s.group, (boundary_pref,))
                ]
                prefix_secs = boundary_secs or list(raw_secs)

        if code in locked_map:
            want_grp = locked_map[code]
            unblocked_raw = [s for s in raw_secs if not _section_is_blocked(code, s, blocked_keys)]
            locked_hit = find_matching_section_for_group(unblocked_raw, want_grp)
            if locked_hit is not None:
                if dhnb_jp_rule is not None and is_japanese_language_course(
                    course.code, course.name, course.catalog
                ):
                    pref_for_ui = [
                        s
                        for s in prefix_secs
                        if section_matches_dhnb_japanese_rule(
                            s.group, dhnb_jp_rule["allowed_groups"]
                        )
                    ]
                else:
                    pref_for_ui = prefix_secs
                ui_open = [
                    s
                    for s in pref_for_ui
                    if (not flt.exclude_full or not s.is_full)
                    and not _section_is_blocked(code, s, blocked_keys)
                ]
                if locked_hit not in ui_open:
                    ui_open = [locked_hit, *ui_open]
                course_sections_out[code] = [
                    _serialize_course_section(
                        s,
                        is_d1_original=False,
                        hits_busy=_section_hits_busy_slots(s, flt.custom_busy_slots),
                    )
                    for s in _sort_open_sections_for_ui(code, ui_open)
                ]
                usable_sections[code] = [locked_hit]
                if zc.is_zero_credit:
                    zero_credit_policies[code] = solver_policy_for_course(
                        zc,
                        profile=track_profile,
                        requirements_audit=requirements_audit_early,
                        zero_credit_mode=flt.zero_credit_mode,
                        zero_credit_buckets=flt.zero_credit_buckets,
                        is_failed_retake=is_failed,
                        is_tier1=(assessment.tier == 1),
                        is_pinned=True,
                        is_force_included=(code in force_include_set),
                        is_anchored=(code in anchor_map),
                    )
                eligible_new_codes.append(code)
                if _section_hits_busy_slots(locked_hit, flt.custom_busy_slots):
                    busy_lock_warnings.append(
                        {
                            "code": code,
                            "group": locked_hit.label,
                            "reason": f"{code} ({locked_hit.label}) trùng giờ bận tự đánh dấu",
                        }
                    )
            else:
                lock_errors.append(f"{code}: không tìm thấy nhóm khóa '{want_grp}'")
                lock_error_codes.add(code)
            continue

        if not prefix_secs:
            opened_prefs = sorted(
                {
                    m_p.group(1).upper()
                    for s in raw_secs
                    if (m_p := re.match(r"^([A-Za-z]+)", s.group.strip()))
                }
            )
            opened_note = f" (hiện mở: {', '.join(opened_prefs[:4])})" if opened_prefs else ""
            _exclude(
                code,
                "no_section",
                f"Không có lớp thuộc nhóm {', '.join(flt.allowed_prefixes)}{opened_note}",
                "Ngoài khoa / nhóm",
            )
            continue
        if dhnb_jp_rule is not None and is_japanese_language_course(
            course.code, course.name, course.catalog
        ):
            std_jp_secs = [
                s
                for s in prefix_secs
                if section_matches_dhnb_japanese_rule(s.group, dhnb_jp_rule["allowed_groups"])
            ]
            std_jp_open = [
                s
                for s in std_jp_secs
                if (not flt.exclude_full or not s.is_full)
                and not _section_is_blocked(code, s, blocked_keys)
            ]
            if std_jp_open:
                pref_secs = std_jp_secs
            else:
                # Allow overflow A05+ sections when standard A01-A04 cohorts have none or all are full;
                # NEVER cross KHMT (A01-A02) <-> non-KHMT (A03-A04).
                overflow_jp_secs = [
                    s
                    for s in prefix_secs
                    if (m_ov := re.fullmatch(r"A(\d+)", normalize_section_base_group(s.group)))
                    and int(m_ov.group(1)) >= 5
                ]
                overflow_jp_open = [
                    s
                    for s in overflow_jp_secs
                    if (not flt.exclude_full or not s.is_full)
                    and not _section_is_blocked(code, s, blocked_keys)
                ]
                pref_secs = (
                    overflow_jp_secs if overflow_jp_open else (std_jp_secs or overflow_jp_secs)
                )
            if not pref_secs:
                _exclude(
                    code,
                    "no_section",
                    f"Không có lớp Tiếng Nhật nhóm {', '.join(dhnb_jp_rule['allowed_groups'])} "
                    f"({dhnb_jp_rule['cohort_label']})",
                    "Ngoài nhóm TN ĐHNB",
                )
                continue
        else:
            pref_secs = prefix_secs
        open_secs_unblocked = [s for s in pref_secs if not flt.exclude_full or not s.is_full]
        open_secs = [
            s for s in open_secs_unblocked if not _section_is_blocked(code, s, blocked_keys)
        ]
        if not open_secs:
            if open_secs_unblocked:
                _exclude(
                    code,
                    "no_section",
                    "Tất cả nhóm lớp mở đã bị đánh dấu hết chỗ",
                    "Đã đánh dấu hết chỗ",
                )
            else:
                _exclude(
                    code,
                    "no_section",
                    "Tất cả lớp phù hợp đã đủ sĩ số (full)",
                    "Hết chỗ",
                )
            continue

        course_sections_out[code] = [
            _serialize_course_section(
                s,
                is_d1_original=False,
                hits_busy=_section_hits_busy_slots(s, flt.custom_busy_slots),
            )
            for s in _sort_open_sections_for_ui(code, open_secs)
        ]
        avail_secs = (
            [s for s in open_secs if not _section_hits_busy_slots(s, flt.custom_busy_slots)]
            if flt.custom_busy_slots
            else open_secs
        )
        if not avail_secs:
            _exclude(code, "time_conflict", "trùng giờ bận tự đánh dấu", "Trùng giờ bận")
            continue
        usable_sections[code] = _dedup_identical_sections(
            code,
            avail_secs,
            None,
            preferred_group_norm=friend_map.get(code, ""),
            anchor_group_norm=anchor_map.get(code, ""),
        )
        if zc.is_zero_credit:
            zero_credit_policies[code] = solver_policy_for_course(
                zc,
                profile=track_profile,
                requirements_audit=requirements_audit_early,
                zero_credit_mode=flt.zero_credit_mode,
                zero_credit_buckets=flt.zero_credit_buckets,
                is_failed_retake=is_failed,
                is_tier1=(assessment.tier == 1),
                is_pinned=(code in pinned_set),
                is_force_included=(code in force_include_set),
                is_anchored=(code in anchor_map),
            )
        eligible_new_codes.append(code)

    # Fixed-point corequisite (SH) pruning: if required coreq B is not passed/D1 and cannot
    # be scheduled in the same term, prune A cleanly (including pinned/locked courses so SH is
    # never silently violated; only explicit force_include_set bypasses SH).
    eligible_set = set(eligible_new_codes)
    while pending_coreqs:
        pruned_any = False
        for c_code in list(eligible_new_codes):
            reqs = pending_coreqs.get(c_code)
            if not reqs or c_code in force_include_set:
                continue
            missing_sh = [req for req in reqs if req not in eligible_set]
            if missing_sh:
                eligible_new_codes.remove(c_code)
                eligible_set.discard(c_code)
                usable_sections.pop(c_code, None)
                course_sections_out.pop(c_code, None)
                zero_credit_policies.pop(c_code, None)
                sh_tag = (
                    f"Thiếu SH: {missing_sh[0]}"
                    if len(missing_sh) == 1
                    else f"Thiếu SH: {missing_sh[0]} +{len(missing_sh) - 1}"
                )
                _exclude(
                    c_code,
                    "prereq_gate",
                    f"Thiếu song hành (SH) {', '.join(missing_sh)} (chưa đạt và không thể đăng ký cùng HK)",
                    sh_tag,
                )
                pruned_any = True
        if not pruned_any:
            break

    corequisite_pairs: dict[str, tuple[str, ...]] = {
        c_code: tuple(req for req in reqs if req in eligible_set)
        for c_code, reqs in pending_coreqs.items()
        if c_code in eligible_set and any(req in eligible_set for req in reqs)
    }

    pin_errors = [
        *lock_errors,
        *(
            f"{c}: {excluded_reasons.get(c, 'không tìm thấy')}"
            for c in sorted(pinned_set)
            if c not in usable_sections and c not in d1_map and c not in lock_error_codes
        ),
    ]

    catalog_total_req = (
        int(program_enrichment.get("total_credits") or 0) if program_enrichment else 0
    )
    total_credits_required = (
        catalog_total_req
        if catalog_total_req > 0
        else (
            int(workspace.total_credits_required)
            if int(workspace.total_credits_required or 0) > 0
            else (sum(block_quotas.values()) or 128)
        )
    )
    total_terms = infer_program_total_terms(
        program_enrichment,
        courses_by_code,
        total_credits_required,
        program_name=workspace.program_name,
        program_id=effective_program_id_early,
    )
    graduation_path_codes = frozenset(
        compute_graduation_critical_path(
            courses_by_code,
            transitive_unlocks,
            earned_codes=earned_codes,
        )
    )
    pending_zero_credit_buckets: frozenset[str] = frozenset(
        str(b["id"])
        for b in requirements_audit_early.get("buckets", ())
        if isinstance(b, dict)
        and b.get("applicable")
        and int(b.get("remaining", 0)) > 0
        and b.get("status") != "satisfied"
    )
    eligible_pending_zc_codes: list[str] = []
    for c in eligible_new_codes:
        zc_item = zero_credit_classes.get(c)
        if zc_item is None or not zc_item.is_zero_credit or not zc_item.schedulable:
            continue
        if c not in failed_codes and zc_item.bucket not in pending_zero_credit_buckets:
            continue
        pol_item = zero_credit_policies.get(c)
        if (
            pol_item is None
            or pol_item.allow_in_cp_sat
            or c in pinned_set
            or c in force_include_set
        ):
            eligible_pending_zc_codes.append(c)

    d1_pending_zc_codes: list[str] = []
    for c in d1_map:
        c_obj = courses_by_code.get(c)
        if c_obj is None:
            continue
        zc_d1_item = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
            profile=track_profile,
        )
        if (
            zc_d1_item.is_zero_credit
            and zc_d1_item.schedulable
            and (c in failed_codes or zc_d1_item.bucket in pending_zero_credit_buckets)
        ):
            d1_pending_zc_codes.append(c)

    has_zero_credit_pending = bool(
        flt.zero_credit_mode != "exclude" and (eligible_pending_zc_codes or d1_pending_zc_codes)
    )
    eligible_graduation_path_count = sum(
        1 for c in eligible_new_codes if not assessments[c].is_retake and c in graduation_path_codes
    )
    eligible_graduation_course_count = sum(
        1
        for c in eligible_new_codes
        if not assessments[c].is_retake and courses_by_code[c].canonical_category == "graduation"
    )

    tctd_warning_codes_set: set[str] = set()
    taken_for_tctd_warn = effective_passed | set(d1_map)
    for c in eligible_new_codes:
        c_obj = courses_by_code.get(c)
        if c_obj is None or not c_obj.outside_ctdt:
            continue
        warn_obj = assess_tctd_warning(
            c,
            c_obj.name,
            outside_ctdt=True,
            canonical_category=c_obj.canonical_category,
            program_id=effective_program_id_early,
            b23_done=b23_done,
            free_elective_satisfied=tctd_satisfied_early,
            home_category=str((shared_courses_catalog.get(c) or {}).get("cat") or ""),
            credits=c_obj.credits,
            taken_codes=taken_for_tctd_warn,
            ctdt_codes=ctdt_codes_early,
            faculty_name=workspace.faculty_name,
        )
        if warn_obj is not None:
            tctd_warning_codes_set.add(c)

    rubric_context: dict[str, Any] = {
        "has_zero_credit_pending": has_zero_credit_pending,
        "pending_zero_credit_buckets": pending_zero_credit_buckets,
        "eligible_pending_zc_count": len(eligible_pending_zc_codes),
        "has_failed_zc_retake": any(c in failed_codes for c in eligible_pending_zc_codes),
        "total_terms": total_terms,
        "target_semester": workspace.target_semester,
        "total_credits_required": total_credits_required,
        "projected_tctl": standing.projected_tctl,
        "graduation_path_codes": graduation_path_codes,
        "eligible_graduation_path_count": eligible_graduation_path_count,
        "eligible_graduation_course_count": eligible_graduation_course_count,
        "tctd_warning_codes": frozenset(tctd_warning_codes_set),
    }

    return {
        "courses_by_code": courses_by_code,
        "program_enrichment": program_enrichment,
        "matched_applicable_label": matched_applicable_label,
        "primary_prefixes": primary_prefixes,
        "track_labels": track_labels,
        "has_tracks": has_tracks,
        "grades_by_code": grades_by_code,
        "active_set": active_set,
        "d1_map": d1_map,
        "locked_map": locked_map,
        "pinned_set": pinned_set,
        "force_include_set": force_include_set,
        "eff_tier2_mode": eff_tier2_mode,
        "earned_codes": earned_codes,
        "improvable": improvable,
        "failed_codes": failed_codes,
        "standing": standing,
        "b23_done": b23_done,
        "block_quotas": block_quotas,
        "block_done_credits": block_done_credits,
        "elective_block_cats": elective_block_cats,
        "satisfied_elective_blocks": satisfied_elective_blocks,
        "tctd_audit_early": tctd_audit_early,
        "tctd_satisfied_early": tctd_satisfied_early,
        "exempt_outside_tctd_codes": exempt_outside_tctd_codes,
        "dhnb_jp_rule": dhnb_jp_rule,
        "excluded_reasons": excluded_reasons,
        "excluded_tags": excluded_tags,
        "excluded_categories": excluded_categories,
        "assessments": assessments,
        "sections_by_code": sections_by_code,
        "usable_sections": usable_sections,
        "course_sections": course_sections_out,
        "eligible_new_codes": eligible_new_codes,
        "corequisite_pairs": corequisite_pairs,
        "d1_original_sec": d1_original_sec,
        "d1_dropped_map": d1_dropped_map,
        "d1_dropped_original_sec": d1_dropped_original_sec,
        "friend_map": friend_map,
        "anchor_map": anchor_map,
        "anchor_display_groups": anchor_display_groups,
        "effective_anchor_mode": effective_anchor_mode,
        "blocked_keys": blocked_keys,
        "uncounted_d1_codes": uncounted_d1_codes,
        "unlocks_by_code": unlocks_by_code,
        "unlocks_tq_by_code": unlocks_tq_by_code,
        "transitive_unlocks": transitive_unlocks,
        "d1_credits": d1_credits,
        "pin_errors": pin_errors,
        "busy_lock_warnings": busy_lock_warnings,
        "track_profile": track_profile,
        "requirements_audit_early": requirements_audit_early,
        "zero_credit_classes": zero_credit_classes,
        "zero_credit_policies": zero_credit_policies,
        "rubric_context": rubric_context,
    }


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
                wk_tuple = _safe_parse_week_mask(wk_raw)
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

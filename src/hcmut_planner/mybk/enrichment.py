"""CTDT enrichment, prerequisite/TCTL pre-scrape pruning, and workspace finalization."""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from ..catalog.matcher import build_program_enrichment, match_program_for_workspace
from ..catalog.store import load_shared_courses
from ..domain.models import (
    Grade,
    Rule,
    ScanAudit,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
)
from ..domain.text import facade_override
from ..rules.academic import (
    compute_canonical_block_quotas,
    evaluate_standing,
    grade_counts_as_attempted,
    infer_program_total_terms,
    infer_student_semesters,
    is_japanese_language_course,
    is_management_b23,
    is_non_gpa_category_or_code,
    is_non_gpa_course,
    reconcile_earned_credits,
)
from ..rules.config import SK_SUPPLEMENTARY_CODES
from ..rules.tctd import TctdStudentContext, audit_tctd_progress, select_auto_scan_tctd_codes
from ..rules.tracks import detect_class_prefix_from_progress, resolve_student_track_profile
from ..rules.zero_credit import classify_zero_credit_course, is_shcd_schedulable_code
from ..tables import canonicalize_mybk_grade_letter
from .http_client import ScanProgress
from .parsers import (
    _expand_sparse_search_prefixes,
    _normalize_optional_term,
)
from .security import _CTDT_ENGLISH_CODES, _PASSED_GRADE_LETTERS

logger = logging.getLogger(__name__)

_CAPSTONE_THESIS_RE = re.compile(
    r"(?:đồ\s*án\s*tốt\s*nghiệp|luận\s*văn\s*tốt\s*nghiệp|thực\s*tập\s*tốt\s*nghiệp|"
    r"\bđatn\b|\blvtn\b|\btttn\b|\bcapstone\b)",
    re.IGNORECASE,
)


def _has_unsatisfied_strict_prereq(
    c_obj: WorkspaceCourse,
    effective_passed: set[str],
    attempted_codes: set[str] | None = None,
) -> bool:
    """Return True iff ``c_obj`` has an unmet TQ (prerequisite) or unattempted HT (prior).

    - ``prerequisite`` (TQ): target must be in ``effective_passed``.
    - ``prior`` (HT): target must be in ``attempted_codes`` (any recorded attempt including F, or active).
    NEVER prunes on ``corequisite``, ``recommended``, or ``unresolved`` rules.
    """
    studied = effective_passed if attempted_codes is None else attempted_codes
    own_code = c_obj.code.strip().upper()
    for rule in c_obj.rules:
        if rule.kind not in {"prerequisite", "prior"}:
            continue
        req_code = rule.code.strip().upper()
        if not req_code or req_code == own_code:
            continue
        if rule.kind == "prerequisite" and req_code not in effective_passed:
            return True
        if rule.kind == "prior" and req_code not in studied:
            return True
    return False


def _is_capstone_or_thesis_course(c_obj: WorkspaceCourse) -> bool:
    """Return True for capstone / graduation thesis / graduation internship courses."""
    if c_obj.canonical_category in {"thesis", "capstone", "internship_grad"}:
        return True
    return bool(_CAPSTONE_THESIS_RE.search(c_obj.name or ""))


def _build_adaptive_search_prefixes(
    unknown_codes: Iterable[str],
) -> tuple[list[str], dict[str, list[str]]]:
    """Build adaptive 3-char prefix set-cover when >=2 distinct 4-char prefixes share ``code[:3]``, else 4-char."""
    cleaned = sorted(
        {c.strip().upper() for c in unknown_codes if isinstance(c, str) and len(c.strip()) >= 4}
    )
    by_p3: dict[str, list[str]] = {}
    for code in cleaned:
        by_p3.setdefault(code[:3], []).append(code)

    prefixes: list[str] = []
    prefix_expected: dict[str, list[str]] = {}
    for p3 in sorted(by_p3):
        grp = by_p3[p3]
        distinct_p4 = sorted({c[:4] for c in grp})
        if len(distinct_p4) >= 2:
            prefixes.append(p3)
            prefix_expected[p3] = grp
        else:
            p4 = distinct_p4[0]
            if p4 not in prefix_expected:
                prefixes.append(p4)
                prefix_expected[p4] = []
            prefix_expected[p4].extend(grp)
    return prefixes, prefix_expected


def _compute_truncation_subprefixes(
    pref: str,
    parsed_map: dict[str, tuple[str, str, int]],
    expected_codes: Iterable[str],
    already_found: dict[str, Any],
    already_searched: set[str],
    *,
    truncation_threshold: int = 35,
) -> list[tuple[str, list[str]]]:
    """Return finer sub-prefixes (3->4 or 4->5/exact-6) when MyBK search truncates high row counts."""
    if len(parsed_map) < truncation_threshold:
        return []
    missed = [c for c in expected_codes if c not in parsed_map and c not in already_found]
    if not missed:
        return []
    out: list[tuple[str, list[str]]] = []
    if len(pref) == 3:
        for p4 in sorted({c[:4] for c in missed if len(c) >= 4}):
            if p4 not in already_searched:
                out.append((p4, [c for c in missed if c.startswith(p4)]))
    elif len(pref) == 4:
        by_p5: dict[str, list[str]] = {}
        for c in missed:
            if len(c) >= 5:
                by_p5.setdefault(c[:5], []).append(c)
        for p5 in sorted(by_p5):
            grp = by_p5[p5]
            sub_p = grp[0] if len(grp) == 1 else p5
            if sub_p not in already_searched:
                out.append((sub_p, grp))
    return out


def _build_dkmh_workspace_course(
    code: str,
    name_c: str,
    tc_c: int,
    shared_courses: dict[str, dict[str, Any]],
    *,
    outside_ctdt: bool = False,
) -> WorkspaceCourse:
    """Build a WorkspaceCourse for a DKMH-discovered course absent from CTĐT, using catalog metadata."""
    upper = code.strip().upper()
    base = shared_courses.get(upper)
    clean_name = name_c.strip() if name_c else ""
    if base is not None:
        base_name = str(base.get("name") or "").strip()
        if clean_name and clean_name != upper and len(clean_name) > len(base_name):
            eff_name = clean_name
        else:
            eff_name = base_name or clean_name or upper
        base_cr = int(base.get("credits", 0))
        # Use catalog credits when DKMH row fell back to bare placeholder (name==code or default 3 != catalog)
        # or reported 0 while catalog has positive credits; otherwise preserve explicit DKMH credits.
        if ((clean_name == upper or tc_c == 3) and 0 <= base_cr <= 12) or (
            tc_c <= 0 and base_cr > 0
        ):
            eff_credits = base_cr
        else:
            eff_credits = tc_c if 0 <= tc_c <= 12 else base_cr
        home_cat = str(base.get("cat") or "")
    else:
        eff_name = clean_name or upper
        eff_credits = tc_c if 0 <= tc_c <= 12 else 0
        home_cat = ""

    zc_extra = classify_zero_credit_course(
        upper, eff_name, credits=eff_credits, canonical_category=home_cat
    )
    is_aux_non_tctd = upper.startswith("LA") or zc_extra.bucket in {
        "pe",
        "defense",
        "sk_skills",
        "sp_oisp",
        "shcd",
        "jp_lang",
        "jp_culture",
        "remedial_en",
        "cntn_d3",
    }
    if is_aux_non_tctd:
        bucket_to_cat = {
            "pe": "pe",
            "defense": "defense",
            "sk_skills": "soft_skills_env",
            "sp_oisp": "soft_skills_env",
            "jp_culture": "soft_skills_env",
            "jp_lang": "foreign_lang",
            "remedial_en": "foreign_lang",
            "shcd": "grad_condition",
            "cntn_d3": "major_core" if upper[2:3] in {"3", "4"} else "major_foundation",
        }
        cat = (
            "foreign_lang"
            if upper.startswith("LA")
            else bucket_to_cat.get(zc_extra.bucket, home_cat)
        )
        return WorkspaceCourse(
            code=upper,
            name=eff_name,
            credits=0 if zc_extra.is_zero_credit else eff_credits,
            mandatory_term=None,
            canonical_category=cat,
            is_mandatory=False if outside_ctdt else None,
            outside_ctdt=bool(outside_ctdt)
            if (upper.startswith("LA") and zc_extra.bucket not in {"remedial_en", "jp_lang"})
            else False,
        )

    if outside_ctdt:
        cat = "foreign_lang" if upper.startswith("LA") else "free_elective"
        return WorkspaceCourse(
            code=upper,
            name=eff_name,
            credits=eff_credits,
            mandatory_term=None,
            canonical_category=cat,
            is_mandatory=False,
            outside_ctdt=True,
        )

    cat = "foreign_lang" if upper.startswith("LA") else home_cat
    return WorkspaceCourse(
        code=upper,
        name=eff_name,
        credits=eff_credits,
        canonical_category=cat,
        outside_ctdt=False,
    )


def _prepare_course_enrichment(
    *,
    ctdt_data: dict[str, Any],
    tkb_data: dict[str, Any],
    registered_d1: dict[str, str],
    enrichment: dict[str, dict[str, Any]],
    protected_codes: Iterable[str] = (),
    target_term: str = "",
) -> dict[str, Any]:
    """Merge CTĐT + TKB + universal 13-faculty catalog enrichment and compute search prefixes."""
    courses_map: dict[str, WorkspaceCourse] = dict(ctdt_data["courses"])
    for act_code, (act_name, act_tc) in tkb_data.get("active_courses", {}).items():
        if act_code not in courses_map:
            courses_map[act_code] = WorkspaceCourse(
                code=act_code, name=act_name or act_code, credits=act_tc
            )
        elif courses_map[act_code].credits == 0 and act_tc > 0:
            prev_c = courses_map[act_code]
            courses_map[act_code] = prev_c.model_copy(update={"credits": act_tc})

    prog_raw_name = ctdt_data.get("program_name") or ""
    prog_raw_code = str(ctdt_data.get("program_code") or "").strip()
    match_name_query = (
        f"{prog_raw_name} {prog_raw_code}".strip()
        if prog_raw_code and prog_raw_code.upper() not in prog_raw_name.upper()
        else prog_raw_name
    )
    raw_ctdt_cohort = ctdt_data.get("cohort_year")
    preferred_cohort = int(raw_ctdt_cohort) if raw_ctdt_cohort else None
    detected_student_class = str(
        tkb_data.get("student_class") or ctdt_data.get("student_class") or ""
    ).strip()
    all_seen_codes = set(courses_map) | set(registered_d1) | set(tkb_data["active"])
    _match_prog_fn = facade_override(
        "hcmut_planner.mybk_scanner", "match_program_for_workspace", match_program_for_workspace
    )
    matched_prog = _match_prog_fn(
        match_name_query,
        all_seen_codes,
        preferred_cohort=preferred_cohort,
        student_class=detected_student_class,
    )
    matched_program_id = ""
    matched_program_code = prog_raw_code
    matched_faculty_name = str(ctdt_data.get("faculty_name") or "").strip()
    matched_cohort_year: int | None = preferred_cohort
    matched_primary_prefixes: list[str] = []
    matched_prog_note = ""
    matched_prog_enr: dict[str, Any] | None = None

    if matched_prog is not None:
        prog_enr = build_program_enrichment(matched_prog)
        matched_prog_enr = prog_enr
        matched_program_id = str(prog_enr.get("program_id") or "")
        matched_program_code = prog_raw_code or str(prog_enr.get("program_code") or "")
        matched_faculty_name = str(prog_enr.get("faculty") or "") or matched_faculty_name
        raw_cy = prog_enr.get("cohort_year")
        matched_cohort_year = int(raw_cy) if raw_cy else matched_cohort_year
        matched_primary_prefixes = list(prog_enr.get("primary_prefixes") or [])
        matched_prog_note = (
            f"Khớp CTĐT chính thức: {prog_enr['major']} "
            f"({prog_enr['cohort']} · {prog_enr['faculty']})."
        )
        # Protect real MyBK CTĐT for non-CQ tracks (CTQT 2+2, CTTA, ĐHNB, CNTN):
        # enrich metadata on MyBK courses while keeping MyBK's is_mandatory flag and
        # never injecting extra CQ-only courses absent from the student's actual MyBK CTĐT.
        early_track = resolve_student_track_profile(
            program_name=prog_raw_name,
            program_id=matched_program_id,
            program_code=prog_raw_code,
            faculty_id=str(matched_prog.get("faculty_id") or ""),
            faculty_name=matched_faculty_name,
            student_class=detected_student_class,
            detected_prefix=str(tkb_data.get("detected_prefix") or ""),
            cohort_year=matched_cohort_year,
            course_codes=all_seen_codes,
            course_names=[c.name for c in courses_map.values()],
            registered_d1=registered_d1,
            primary_prefixes=matched_primary_prefixes,
        )
        protect_non_cq_ctdt = len(ctdt_data["courses"]) >= 5 and (
            early_track.track in {"CTQT", "CTTA", "DHNB", "CNTN"}
            or (early_track.track == "SN" and "song_nganh" not in matched_program_id.lower())
            or (early_track.track == "CTTT" and not matched_program_id.lower().startswith("tt__"))
            or (early_track.track == "PFIEV" and not matched_program_id.lower().startswith("vp__"))
        )
        for code, meta in prog_enr["courses"].items():
            code_u = code.strip().upper()
            valid_rules = tuple(
                Rule.model_validate(r)
                for r in meta.get("rules", ())
                if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", str(r.get("code", "")))
            )
            eff_cat = "foreign_lang" if code_u.startswith("LA") else str(meta.get("category") or "")
            meta_mand = bool(meta.get("mandatory", False))
            meta_credits = int(meta["credits"])
            meta_groups = tuple(meta.get("groups", ()))
            force_zero_non_gpa = meta_credits == 0 and is_non_gpa_category_or_code(
                code_u, str(meta["name"]), meta_groups, canonical_category=eff_cat
            )
            if code in courses_map:
                old = courses_map[code]
                if protect_non_cq_ctdt and old.is_mandatory is not None:
                    eff_mand: bool | None = old.is_mandatory
                elif code_u in _CTDT_ENGLISH_CODES:
                    eff_mand = bool(old.is_mandatory) or meta_mand
                else:
                    eff_mand = meta_mand
                eff_credits = (
                    0
                    if force_zero_non_gpa
                    else (old.credits if (old.credits > 0 or meta_credits == 0) else meta_credits)
                )
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=old.name if len(old.name) > len(str(meta["name"])) else str(meta["name"]),
                    credits=eff_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=valid_rules,
                    catalog=old.catalog,
                    canonical_category=eff_cat,
                    is_mandatory=eff_mand,
                    outside_ctdt=False,
                )
            elif not protect_non_cq_ctdt:
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=str(meta["name"]),
                    credits=meta_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=valid_rules,
                    canonical_category=eff_cat,
                    is_mandatory=meta_mand,
                    outside_ctdt=False,
                )
    else:
        prog_low = prog_raw_name.lower()
        cs_major_codes = sum(1 for c in all_seen_codes if re.fullmatch(r"CO[23]\d{3}", c.upper()))
        is_cs_student = (
            any(k in prog_low for k in ("khoa học máy tính", "khmt", "7480101", "_mt_"))
            or cs_major_codes >= 2
        )
        for code, meta in enrichment.items():
            code_u = code.strip().upper()
            enr_cat = "foreign_lang" if code_u.startswith("LA") else ""
            meta_credits = int(meta["credits"])
            meta_groups = tuple(meta.get("groups", ()))
            force_zero_non_gpa = meta_credits == 0 and is_non_gpa_category_or_code(
                code_u, str(meta["name"]), meta_groups, canonical_category=enr_cat
            )
            if code in courses_map:
                old = courses_map[code]
                eff_credits = (
                    0
                    if force_zero_non_gpa
                    else (old.credits if (old.credits > 0 or meta_credits == 0) else meta_credits)
                )
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=old.name if len(old.name) > len(str(meta["name"])) else str(meta["name"]),
                    credits=eff_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=tuple(Rule.model_validate(r) for r in meta.get("rules", ())),
                    catalog=old.catalog,
                    canonical_category=enr_cat or old.canonical_category,
                    is_mandatory=(
                        (bool(old.is_mandatory) or meta.get("mandatory_term") is not None)
                        if code_u in _CTDT_ENGLISH_CODES
                        else old.is_mandatory
                    ),
                    outside_ctdt=old.outside_ctdt,
                )
            elif is_cs_student:
                courses_map[code] = WorkspaceCourse(
                    code=code,
                    name=str(meta["name"]),
                    credits=meta_credits,
                    mandatory_term=meta.get("mandatory_term"),
                    groups=meta_groups,
                    rules=tuple(Rule.model_validate(r) for r in meta.get("rules", ())),
                    canonical_category=enr_cat,
                    is_mandatory=(
                        meta.get("mandatory_term") is not None
                        if code_u in _CTDT_ENGLISH_CODES
                        else None
                    ),
                )

    for code, c_obj in list(courses_map.items()):
        if (
            code.strip().upper() in _CTDT_ENGLISH_CODES
            and c_obj.canonical_category != "foreign_lang"
        ):
            courses_map[code] = c_obj.model_copy(update={"canonical_category": "foreign_lang"})

    matched_faculty_id = (
        str(matched_prog.get("faculty_id") or "") if matched_prog is not None else ""
    )
    detected_prefix = str(
        detect_class_prefix_from_progress(
            registered_d1=registered_d1,
            course_codes=all_seen_codes,
            course_names=[c.name for c in courses_map.values()],
            program_name=prog_raw_name,
            student_class=detected_student_class,
            faculty_id=matched_faculty_id,
            fallback_prefix=str(tkb_data.get("detected_prefix") or ""),
        )["prefix"]
    )

    grades_map: dict[str, Grade] = ctdt_data["grades"]
    active_set = set(tkb_data["active"])
    active_term_canon = _normalize_optional_term(tkb_data.get("active_term"))
    target_term_canon = _normalize_optional_term(target_term)
    same_term_as_active = bool(
        target_term_canon and active_term_canon and target_term_canon == active_term_canon
    )
    prior_active_set = set() if same_term_as_active else active_set
    grades_unavailable = bool(ctdt_data.get("grades_unavailable"))
    prog_tctl_gates: dict[str, int] = (
        {
            str(k).strip().upper(): int(v)
            for k, v in (matched_prog_enr.get("tctl_gates") or {}).items()
            if str(k).strip() and v is not None
        }
        if matched_prog_enr is not None
        else {}
    )

    def _is_grad_cond(c_obj: WorkspaceCourse) -> bool:
        zc = classify_zero_credit_course(
            c_obj.code,
            c_obj.name,
            credits=c_obj.credits,
            groups=c_obj.groups,
            canonical_category=c_obj.canonical_category,
            raw_catalog=c_obj.catalog,
        )
        return not zc.schedulable

    def _is_non_tctl(c_obj: WorkspaceCourse) -> bool:
        return is_non_gpa_course(
            c_obj.code,
            c_obj.name,
            c_obj.credits,
            c_obj.groups,
            canonical_category=c_obj.canonical_category,
        )

    def _is_grade_passed(g: Grade) -> bool:
        canon_lt = canonicalize_mybk_grade_letter(g.letter) or ""
        return canon_lt in _PASSED_GRADE_LETTERS or (
            not canon_lt and g.score is not None and g.score >= 4.0
        )

    earned_codes = {c for c, g in grades_map.items() if _is_grade_passed(g)}
    computed_ctdt_earned = sum(
        courses_map[c].credits
        for c in earned_codes
        if c in courses_map and not _is_non_tctl(courses_map[c])
    )
    reconciled_earned, tctl_fix_note = reconcile_earned_credits(
        ctdt_data["earned_credits"],
        computed_ctdt_earned,
        total_courses=len(ctdt_data["courses"]),
    )
    earned_est = reconciled_earned if reconciled_earned is not None else computed_ctdt_earned
    active_est = sum(
        courses_map[c].credits
        for c in (prior_active_set - earned_codes)
        if c in courses_map and not _is_non_tctl(courses_map[c])
    )
    standing = evaluate_standing(earned_est, active_est, True)
    effective_passed = earned_codes | prior_active_set
    attempted_codes: set[str] = (
        {c for c, g in grades_map.items() if grade_counts_as_attempted(g)}
        | effective_passed
        | active_set
    )
    protected_set = set(registered_d1) | {
        c.strip().upper() for c in protected_codes if isinstance(c, str) and c.strip()
    }

    wanted_codes: set[str] = set(protected_set)
    pruned_count = 0
    for code, c_obj in courses_map.items():
        if code in protected_set:
            wanted_codes.add(code)
            continue
        if code in prior_active_set or _is_grad_cond(c_obj):
            continue
        if code.strip().upper() in _CTDT_ENGLISH_CODES:
            wanted_codes.add(code)
            continue
        g = grades_map.get(code)
        if g is not None and _is_grade_passed(g):
            lt = canonicalize_mybk_grade_letter(g.letter) or ""
            is_imp = lt in {"B+", "B", "C+", "C", "D+", "D"} or (
                not lt and g.score is not None and 4.0 <= g.score < 8.5
            )
            if not is_imp:
                continue
        if code not in grades_map and not grades_unavailable:
            if _has_unsatisfied_strict_prereq(c_obj, effective_passed, attempted_codes):
                pruned_count += 1
                continue
            code_u = code.strip().upper()
            if code_u in prog_tctl_gates:
                if standing.projected_tctl < prog_tctl_gates[code_u]:
                    pruned_count += 1
                    continue
            else:
                exempt_tctl_zero = (
                    code.startswith("SK")
                    or is_japanese_language_course(code, c_obj.name)
                    or is_shcd_schedulable_code(code)
                )
                if not exempt_tctl_zero:
                    if (
                        re.fullmatch(r"[A-Z]{2}3\d{3}", code)
                        and not standing.unlocks_3xxx
                        and not (c_obj.mandatory_term is not None and c_obj.mandatory_term <= 4)
                    ):
                        pruned_count += 1
                        continue
                    if (
                        re.fullmatch(r"[A-Z]{2}4\d{3}", code)
                        and standing.projected_tctl < 80
                        and not (c_obj.mandatory_term is not None and c_obj.mandatory_term <= 6)
                    ):
                        pruned_count += 1
                        continue
                if _is_capstone_or_thesis_course(c_obj) and standing.projected_tctl < 90:
                    pruned_count += 1
                    continue
        wanted_codes.add(code)

    is_sparse_ctdt = len(wanted_codes) <= len(registered_d1) + 5
    if is_sparse_ctdt:
        search_prefixes = _expand_sparse_search_prefixes(wanted_codes, registered_d1, active_set)
    else:
        search_prefixes, _ = _build_adaptive_search_prefixes(wanted_codes)
    if not search_prefixes:
        if matched_primary_prefixes:
            search_prefixes = [
                *(f"{p}20" for p in matched_primary_prefixes[:2]),
                *(f"{p}30" for p in matched_primary_prefixes[:2]),
                "SP10",
                "IM10",
                "MT10",
                "LA10",
                "LA20",
            ]
        else:
            search_prefixes = ["CO20", "CO30", "CO31", "SP10", "IM10", "MT10", "LA10", "LA20"]

    auto_tctd_codes: tuple[str, ...] = ()
    is_dual_degree_prog = (
        matched_prog_enr is not None and "song_nganh" in matched_program_id.lower()
    )
    if not is_dual_degree_prog and (matched_prog_enr is not None or len(courses_map) >= 15):
        if matched_prog_enr is not None:
            eff_tctd_primaries = matched_primary_prefixes
            block_quotas_tctd = compute_canonical_block_quotas(
                matched_prog_enr, courses_map, primary_prefixes=eff_tctd_primaries
            )
            eff_prog_ctdt_codes = {
                str(c).strip().upper()
                for c in (matched_prog_enr.get("courses") or {})
                if str(c).strip()
            }
        else:
            pfx_counts = Counter(
                c[:2].upper()
                for c in courses_map
                if len(c) >= 4
                and c[:2].isalpha()
                and c[:2].upper() not in {"MT", "PH", "SP", "LA", "PE", "MI", "SA", "SK"}
            )
            eff_tctd_primaries = [pfx for pfx, cnt in pfx_counts.most_common(2) if cnt >= 3]
            block_quotas_tctd = {}
            eff_prog_ctdt_codes = set()

        fe_quota_tctd = int(block_quotas_tctd.get("free_elective", 0) or 0)
        b23_done_tctd = any(
            is_management_b23(
                c,
                courses_map[c].groups if c in courses_map else (),
                canonical_category=(courses_map[c].canonical_category if c in courses_map else ""),
                primary_prefixes=eff_tctd_primaries,
            )
            for c in (effective_passed | set(registered_d1))
        )
        shared_for_tctd = load_shared_courses()
        tctd_audit = audit_tctd_progress(
            block_quotas=block_quotas_tctd,
            courses_by_code=courses_map,
            grades=grades_map.values(),
            active_codes=prior_active_set,
            d1_codes=set(registered_d1),
            shared_courses=shared_for_tctd,
            program_enrichment=matched_prog_enr,
            program_id=matched_program_id,
            faculty_name=matched_faculty_name,
            primary_prefixes=eff_tctd_primaries,
            b23_done=b23_done_tctd,
            projected_tctl=standing.projected_tctl,
            assume_current_term_passed=True,
        )
        needs_auto_tctd = (
            (tctd_audit["status"] != "satisfied" and int(tctd_audit["remaining"]) > 0)
            if fe_quota_tctd > 0
            else (int(tctd_audit["done"]) < 9)
        )
        if needs_auto_tctd:
            ctdt_codes_for_auto = eff_prog_ctdt_codes | {
                c_code.strip().upper()
                for c_code, c_item in courses_map.items()
                if not c_item.outside_ctdt and c_item.canonical_category != "free_elective"
            }
            tctd_ctx = TctdStudentContext(
                program_id=matched_program_id,
                faculty_name=matched_faculty_name,
                primary_prefixes=frozenset(p.strip().upper() for p in eff_tctd_primaries if p),
                ctdt_codes=frozenset(ctdt_codes_for_auto),
                taken_codes=frozenset(effective_passed | set(registered_d1)),
                effective_passed_codes=frozenset(effective_passed),
                b23_done=b23_done_tctd,
                projected_tctl=standing.projected_tctl,
                free_elective_quota=fe_quota_tctd,
                free_elective_remaining=(
                    int(tctd_audit["remaining"]) if fe_quota_tctd > 0 else None
                ),
                free_elective_satisfied=False,
            )
            _select_tctd_fn = facade_override(
                "hcmut_planner.mybk_scanner",
                "select_auto_scan_tctd_codes",
                select_auto_scan_tctd_codes,
            )
            auto_tctd_codes = _select_tctd_fn(
                shared_for_tctd,
                ctx=tctd_ctx,
                exclude_codes=(
                    set(courses_map)
                    | set(grades_map)
                    | active_set
                    | set(registered_d1)
                    | protected_set
                ),
                max_codes=8,
            )

    # Auto-scan K25+ Supplementary Skills (SK1001..SK4003) when student is K25+ and still needs SK quota
    auto_sk_codes: tuple[str, ...] = ()
    program_total_terms = infer_program_total_terms(
        matched_prog_enr,
        courses_map,
        int(ctdt_data.get("total_credits_required") or 0),
        program_name=prog_raw_name,
        program_id=matched_program_id,
    )
    scan_track_profile = resolve_student_track_profile(
        program_name=prog_raw_name,
        program_id=matched_program_id,
        program_code=matched_program_code,
        faculty_id=matched_faculty_id,
        faculty_name=matched_faculty_name,
        student_class=detected_student_class,
        detected_prefix=detected_prefix,
        cohort_year=matched_cohort_year,
        course_codes=all_seen_codes,
        course_names=[c.name for c in courses_map.values()],
        registered_d1=registered_d1,
        primary_prefixes=matched_primary_prefixes,
        total_terms=program_total_terms,
    )
    if scan_track_profile.sk_quota > 0 and (matched_prog_enr is not None or len(courses_map) >= 15):
        sk_done_codes = {
            c for c in (effective_passed | set(registered_d1)) if c.strip().upper().startswith("SK")
        }
        if len(sk_done_codes) < scan_track_profile.sk_quota:
            missing_sk = tuple(
                sorted(
                    c
                    for c in SK_SUPPLEMENTARY_CODES
                    if c not in sk_done_codes and c not in active_set
                )
            )
            if missing_sk:
                auto_sk_codes = missing_sk
                wanted_codes.update(missing_sk)
                sk_prefixes, _ = _build_adaptive_search_prefixes(missing_sk)
                for sk_p in sk_prefixes:
                    if sk_p not in search_prefixes:
                        search_prefixes.append(sk_p)

    return {
        "courses_map": courses_map,
        "grades_map": grades_map,
        "active_set": active_set,
        "detected_student_class": detected_student_class,
        "detected_prefix": detected_prefix,
        "matched_program_id": matched_program_id,
        "matched_program_code": matched_program_code,
        "matched_faculty_name": matched_faculty_name,
        "matched_cohort_year": matched_cohort_year,
        "matched_prog_note": matched_prog_note,
        "program_total_terms": program_total_terms,
        "reconciled_earned": reconciled_earned,
        "tctl_fix_note": tctl_fix_note,
        "standing": standing,
        "wanted_codes": wanted_codes,
        "auto_tctd_codes": auto_tctd_codes,
        "auto_sk_codes": auto_sk_codes,
        "pruned_count": pruned_count,
        "is_sparse_ctdt": is_sparse_ctdt,
        "search_prefixes": search_prefixes,
    }


def _finalize_workspace_from_scan(
    *,
    ctdt_data: dict[str, Any],
    tkb_data: dict[str, Any],
    enriched: dict[str, Any],
    registered_d1: dict[str, str],
    all_sections: list[WorkspaceSection],
    to_fetch_count: int,
    term_code: str,
    dot_dk_name: str,
    available_dots: tuple[str, ...],
    dot_start: str,
    dot_end: str,
    dot_is_open: bool,
    dot_status_note: str,
    prog: ScanProgress,
    audit_mode: str,
    app_diag_note: str = "",
    shared_cache_hits: int = 0,
    lag_mode_note: str = "",
) -> WorkspaceData:
    """Assemble final ``WorkspaceData`` and ``ScanAudit`` from pure-HTTP scan results."""
    courses_map: dict[str, WorkspaceCourse] = enriched["courses_map"]
    grades_map: dict[str, Grade] = enriched["grades_map"]
    active_set: set[str] = enriched["active_set"]
    standing = enriched["standing"]

    audit_notes = [
        (
            f"Đã xác minh chỉ đọc 100% — HTTP trực tiếp (0 Chromium): "
            f"{prog.allowed_requests} yêu cầu .action cho phép, "
            f"{prog.blocked_requests} yêu cầu ngoài danh mục bị chặn."
        ),
        (
            f"Nguồn quét: CTĐT {len(ctdt_data['courses'])} môn ({len(grades_map)} điểm) · "
            f"TKB {len(active_set)} môn đang học · "
            f"ĐKMH {to_fetch_count} môn ({len(all_sections)} nhóm lớp)."
        ),
    ]
    if lag_mode_note:
        audit_notes.append(lag_mode_note)
    if shared_cache_hits > 0:
        audit_notes.append(
            f"Tối ưu dùng chung dữ liệu lớp mở ĐKMH: {shared_cache_hits} lượt đọc từ cache RAM (giảm tải MyBK)."
        )
    if prog.partial_failed_codes:
        audit_notes.append(
            f"Bỏ qua an toàn {len(prog.partial_failed_codes)} môn phản hồi chậm từ MyBK: "
            f"{', '.join(prog.partial_failed_codes[:8])}."
        )
    if app_diag_note:
        audit_notes.append(app_diag_note)
    if enriched["matched_prog_note"]:
        audit_notes.append(str(enriched["matched_prog_note"]))
    if enriched["tctl_fix_note"]:
        audit_notes.append(str(enriched["tctl_fix_note"]))
    if prog.blocked_urls:
        audit_notes.append(f"URL bị chặn: {', '.join(prog.blocked_urls[:6])}")

    _, inferred_target_sem = infer_student_semesters(
        courses_by_code=courses_map,
        active_codes=active_set,
        registered_d1=registered_d1,
        earned_credits=standing.earned_credits,
        active_credits=standing.active_credits,
        term=term_code,
        active_term=tkb_data["active_term"],
        target_semester=None,
        program_name=ctdt_data["program_name"] or "",
        student_class=enriched["detected_student_class"],
        max_terms=enriched.get("program_total_terms"),
        program_id=enriched["matched_program_id"],
    )

    return WorkspaceData(
        term=term_code,
        dot_dk_name=dot_dk_name,
        available_dots=available_dots,
        dot_start=dot_start,
        dot_end=dot_end,
        dot_is_open=dot_is_open,
        dot_status_note=dot_status_note,
        active_term=tkb_data["active_term"],
        program_name=ctdt_data["program_name"] or "Chương trình đào tạo HCMUT",
        program_id=enriched["matched_program_id"],
        program_code=enriched.get("matched_program_code") or ctdt_data.get("program_code") or "",
        faculty_name=enriched["matched_faculty_name"],
        cohort_year=enriched["matched_cohort_year"],
        total_credits_required=int(ctdt_data.get("total_credits_required") or 0),
        student_class=enriched["detected_student_class"],
        detected_prefix=enriched["detected_prefix"],
        target_semester=inferred_target_sem,
        earned_credits=enriched["reconciled_earned"],
        gpa_4=ctdt_data["gpa_4"],
        gpa_10=ctdt_data["gpa_10"],
        courses=tuple(courses_map.values()),
        grades=tuple(grades_map.values()),
        active=tuple(tkb_data["active"]),
        registered_d1=registered_d1,
        sections=tuple(all_sections),
        current_tkb_rows=tuple(tkb_data.get("tkb_rows") or ()),
        scan_audit=ScanAudit(
            source_mode=f"mybk_live_{audit_mode}",
            read_only_verified=True,
            allowed_requests=prog.allowed_requests,
            blocked_requests=prog.blocked_requests,
            scanned_at=datetime.now(UTC).isoformat(timespec="seconds"),
            notes=tuple(audit_notes),
        ),
    )

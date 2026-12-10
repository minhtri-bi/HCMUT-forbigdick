"""Program matcher, enrichment builder, and TCTD / auxiliary catalog search (Layer 2)."""

from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

from ..domain.text import (
    fold_vi,
    infer_intake_year,
)
from ..rules.tctd import TctdStudentContext, is_qlcn_program, recommend_tctd_courses
from .parser import (
    _COURSE_CODE_RE,
    RULE_TAG_TO_KIND,
    _is_major_course_code,
    _program_code_matches,
    classify_canonical_category,
)
from .store import (
    describe_cohort_applicability,
    load_catalog_index,
    load_faculty_shard,
    load_shared_courses,
)


def _score_name_and_cohort(
    *,
    folded_name: str,
    name_tokens: set[str],
    wants_vp: bool,
    wants_tt: bool,
    wants_dual: bool,
    fac_id: str,
    fac_folded: str,
    maj_folded: str,
    c_year: int,
    cohort_label: str,
    major_years: Iterable[int],
    inferred_cohort: int | None,
) -> float:
    """Shared name + faculty + asymmetric floor cohort scoring used by both Tier 0 and Tier 2."""
    score = 0.0
    if folded_name and maj_folded:
        if maj_folded == folded_name:
            score += 65.0
        elif maj_folded in folded_name:
            score += 50.0 + min(10.0, len(maj_folded) / 4.0)
        elif len(folded_name) >= 5 and folded_name in maj_folded:
            score += 36.0
        else:
            maj_tokens = {t for t in re.findall(r"[a-z0-9]+", maj_folded) if len(t) >= 2}
            if maj_tokens and name_tokens:
                inter = len(maj_tokens & name_tokens)
                if inter:
                    score += 35.0 * (inter / len(maj_tokens | name_tokens))

        abbr = "".join(w[0] for w in maj_folded.split() if w and w[0].isalpha())
        if len(abbr) >= 3 and re.search(rf"\b{re.escape(abbr)}\b", folded_name):
            score += 30.0
        maj_no_kt = re.sub(r"^ky thuat\s+", "", maj_folded)
        abbr2 = "".join(w[0] for w in maj_no_kt.split() if w and w[0].isalpha())
        if len(abbr2) >= 3 and re.search(rf"\b{re.escape(abbr2)}\b", folded_name):
            score += 22.0

    if wants_vp:
        score += 18.0 if fac_id == "vp" else -12.0
    elif fac_id == "vp" and folded_name:
        score -= 6.0
    if wants_tt:
        score += 18.0 if fac_id == "tt" else -12.0
    elif fac_id == "tt" and folded_name:
        score -= 6.0
    if wants_dual:
        score += 14.0 if "song nganh" in maj_folded else -8.0
    elif "song nganh" in maj_folded and folded_name:
        score -= 6.0
    if fac_folded and fac_folded in folded_name:
        score += 10.0

    if inferred_cohort:
        app = describe_cohort_applicability(c_year, cohort_label, major_years)
        in_effective_range = c_year <= inferred_cohort and (
            app["intake_to"] is None or inferred_cohort <= int(app["intake_to"])
        )
        if c_year == inferred_cohort:
            score += 22.0
        elif 0 < c_year < inferred_cohort:
            score += max(0.0, 16.0 - 2.0 * (inferred_cohort - c_year))
            if cohort_label.startswith("Từ "):
                score += 2.0
        elif c_year > inferred_cohort:
            score -= 12.0 * (c_year - inferred_cohort)
        if in_effective_range:
            score += 10.0
    elif c_year == 2024:
        score += 1.6
    elif c_year == 2025:
        score += 1.4
    elif c_year == 2026:
        score += 1.1
    else:
        score += max(0.0, (c_year - 2018) * 0.15)
    return score


def _score_programs_for_workspace(
    programs: dict[str, dict[str, Any]],
    *,
    raw_name: str,
    folded_name: str,
    upper_name: str,
    name_tokens: set[str],
    wants_vp: bool,
    wants_tt: bool,
    wants_dual: bool,
    ws_codes: set[str],
    ws_major_codes: set[str],
    inferred_cohort: int | None,
) -> tuple[dict[str, Any] | None, float]:
    """Run exact Stage 1 (program_code) + Stage 2/3 (name + full course Jaccard + floor cohort) scoring."""
    if not programs:
        return None, -1.0

    # Stage 1: exact / authoritative program_code or 7-digit MOET code match
    stage1_matched_majors: set[tuple[str, str]] = set()
    if upper_name:
        code_matches: list[tuple[float, dict[str, Any]]] = []
        for prog in programs.values():
            pcode = str(prog.get("program_code") or "").upper()
            if _program_code_matches(upper_name, pcode):
                fac_id = str(prog.get("faculty_id") or "")
                maj_name = str(prog.get("major") or "")
                stage1_matched_majors.add((fac_id, maj_name))
                c_yr = int(prog.get("cohort_year") or 0)
                # Never let a future cohort (e.g. 2026 Format-2 PDF carrying the MOET code)
                # short-circuit away from a matching earlier cohort (e.g. 2024 Format-1 PDF).
                if inferred_cohort and c_yr > inferred_cohort and pcode != upper_name:
                    continue
                bonus = 100.0
                if pcode == upper_name:
                    bonus += 20.0
                if inferred_cohort:
                    if c_yr == inferred_cohort:
                        bonus += 25.0
                    elif c_yr > inferred_cohort:
                        bonus -= 20.0
                    else:
                        bonus -= min(12.0, (inferred_cohort - c_yr) * 1.5)
                maj_folded = fold_vi(maj_name)
                is_vp_prog = fac_id == "vp" or "viet phap" in maj_folded or "pfiev" in maj_folded
                is_tt_prog = fac_id == "tt" or "tien tien" in maj_folded
                is_dual_prog = "song nganh" in maj_folded
                if wants_vp == is_vp_prog:
                    bonus += 6.0 if wants_vp else 2.0
                else:
                    bonus -= 10.0
                if wants_tt == is_tt_prog:
                    bonus += 6.0 if wants_tt else 2.0
                else:
                    bonus -= 10.0
                if wants_dual == is_dual_prog:
                    bonus += 6.0 if wants_dual else 1.0
                else:
                    bonus -= 10.0
                prog_codes = set(prog.get("courses", {}).keys())
                if ws_codes and prog_codes:
                    all_union = len(ws_codes | prog_codes)
                    if all_union:
                        bonus += 15.0 * (len(ws_codes & prog_codes) / all_union)
                    if ws_major_codes:
                        prog_prefs = set(prog.get("primary_prefixes", []))
                        prog_major = {c for c in prog_codes if _is_major_course_code(c, prog_prefs)}
                        if prog_major:
                            m_inter = len(ws_major_codes & prog_major)
                            m_union = len(ws_major_codes | prog_major)
                            bonus += 15.0 * (m_inter / m_union)
                            bonus += 15.0 * (m_inter / len(ws_major_codes))
                code_matches.append((bonus, prog))
        if code_matches:
            code_matches.sort(key=lambda x: (-x[0], -int(x[1].get("cohort_year", 0))))
            return code_matches[0][1], code_matches[0][0]

    major_years_map: dict[tuple[str, str], list[int]] = defaultdict(list)
    for prog in programs.values():
        key_fm = (str(prog.get("faculty_id") or ""), str(prog.get("major") or ""))
        major_years_map[key_fm].append(int(prog.get("cohort_year") or 0))

    ws_prefs = {c[:2] for c in ws_major_codes}
    best_prog: dict[str, Any] | None = None
    best_score = -1.0

    for prog in programs.values():
        maj_name = str(prog.get("major") or "")
        fac_id = str(prog.get("faculty_id") or "")
        c_year = int(prog.get("cohort_year") or 0)
        key_fm = (fac_id, maj_name)

        score = _score_name_and_cohort(
            folded_name=folded_name,
            name_tokens=name_tokens,
            wants_vp=wants_vp,
            wants_tt=wants_tt,
            wants_dual=wants_dual,
            fac_id=fac_id,
            fac_folded=fold_vi(str(prog.get("faculty") or "")),
            maj_folded=fold_vi(maj_name),
            c_year=c_year,
            cohort_label=str(prog.get("cohort") or ""),
            major_years=major_years_map.get(key_fm, (c_year,)),
            inferred_cohort=inferred_cohort,
        )
        if key_fm in stage1_matched_majors:
            score += 60.0

        prog_codes = set(prog.get("courses", {}).keys())
        if ws_codes and prog_codes:
            all_inter = len(ws_codes & prog_codes)
            all_union = len(ws_codes | prog_codes)
            if all_union:
                score += 40.0 * (all_inter / all_union)

            prog_prefs = set(prog.get("primary_prefixes", []))
            if ws_major_codes:
                prog_major_codes = {c for c in prog_codes if _is_major_course_code(c, prog_prefs)}
                if prog_major_codes:
                    m_inter = len(ws_major_codes & prog_major_codes)
                    m_union = len(ws_major_codes | prog_major_codes)
                    score += 55.0 * (m_inter / m_union)
                    score += 25.0 * (m_inter / len(ws_major_codes))

            if ws_prefs and prog_prefs and (ws_prefs & prog_prefs):
                score += 12.0 * (len(ws_prefs & prog_prefs) / len(ws_prefs | prog_prefs))

        if score > best_score:
            best_score = score
            best_prog = prog

    if best_score < 5.0:
        return None, best_score
    return best_prog, best_score


def match_program_for_workspace(
    program_name: str,
    course_codes: Iterable[str],
    preferred_cohort: int | None = None,
    *,
    student_class: str = "",
    overlay: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Match a student workspace to the best HCMUT program dict using Tier-0 routing + floor matching.

    When `catalog is None`, pre-scores Tier 0 `index.json` to select the top 2 candidate faculties,
    lazily loading ONLY those 1-2 faculty shards (falling back to remaining shards only if score < 30.0).
    """
    raw_name = (program_name or "").strip()
    folded_name = fold_vi(raw_name)
    upper_name = raw_name.upper()
    ws_codes = {c.strip().upper() for c in course_codes if c and c.strip()}
    ws_major_codes = {c for c in ws_codes if _is_major_course_code(c)}
    inferred_cohort = (
        preferred_cohort
        if preferred_cohort is not None
        else infer_intake_year(raw_name, student_class)
    )
    name_tokens = set(re.findall(r"[a-z0-9]+", folded_name))
    wants_vp = "viet phap" in folded_name or "pfiev" in folded_name or "_vp_" in folded_name
    wants_tt = "tien tien" in folded_name or "advanced" in folded_name or "_tt_" in folded_name
    wants_dual = "song nganh" in folded_name

    # Explicit catalog dict path (backward compatible)
    if catalog is not None:
        best_prog, _ = _score_programs_for_workspace(
            catalog.get("programs", {}),
            raw_name=raw_name,
            folded_name=folded_name,
            upper_name=upper_name,
            name_tokens=name_tokens,
            wants_vp=wants_vp,
            wants_tt=wants_tt,
            wants_dual=wants_dual,
            ws_codes=ws_codes,
            ws_major_codes=ws_major_codes,
            inferred_cohort=inferred_cohort,
        )
        return best_prog

    # Lazy Tier-0 pre-scoring -> load ONLY top 2 candidate faculties
    idx = load_catalog_index(overlay=overlay)
    faculties = idx.get("faculties", [])
    if not faculties:
        return None

    ws_prefs = {c[:2] for c in ws_major_codes}
    fac_best_prescore: dict[str, float] = {}
    code_hit_faculties: set[str] = set()

    for fac in faculties:
        fac_id = str(fac["id"])
        fac_folded = fold_vi(str(fac["name"]))
        best_f = -999.0
        for maj in fac.get("majors", []):
            maj_folded = fold_vi(str(maj["name"]))
            cohorts = maj.get("cohorts", [])
            maj_years = [int(c.get("cohort_year", 0)) for c in cohorts]
            for coh in cohorts:
                pcode = str(coh.get("program_code") or "").upper()
                if _program_code_matches(upper_name, pcode):
                    code_hit_faculties.add(fac_id)
                    best_f = max(best_f, 150.0)
                    continue
                ps = _score_name_and_cohort(
                    folded_name=folded_name,
                    name_tokens=name_tokens,
                    wants_vp=wants_vp,
                    wants_tt=wants_tt,
                    wants_dual=wants_dual,
                    fac_id=fac_id,
                    fac_folded=fac_folded,
                    maj_folded=maj_folded,
                    c_year=int(coh.get("cohort_year", 0)),
                    cohort_label=str(coh.get("cohort") or ""),
                    major_years=maj_years,
                    inferred_cohort=inferred_cohort,
                )
                # Fast Tier 0 course routing via primary_prefixes + signature_codes
                prefs = set(coh.get("primary_prefixes", []))
                if ws_prefs and prefs and (ws_prefs & prefs):
                    ps += 25.0 * (len(ws_prefs & prefs) / len(ws_prefs | prefs))
                sigs = set(coh.get("signature_codes", []))
                if ws_codes and sigs:
                    sig_hits = len(ws_codes & sigs)
                    if sig_hits:
                        ps += 40.0 * (sig_hits / min(len(sigs), max(1, len(ws_major_codes))))
                best_f = max(best_f, ps)
        fac_best_prescore[fac_id] = best_f

    ranked_fids = [fid for fid, _ in sorted(fac_best_prescore.items(), key=lambda kv: -kv[1])]
    candidate_fids = list(dict.fromkeys([*sorted(code_hit_faculties), *ranked_fids[:2]]))

    candidate_programs: dict[str, dict[str, Any]] = {}
    for fid in candidate_fids:
        candidate_programs.update(load_faculty_shard(fid, overlay=overlay))

    best_prog, best_score = _score_programs_for_workspace(
        candidate_programs,
        raw_name=raw_name,
        folded_name=folded_name,
        upper_name=upper_name,
        name_tokens=name_tokens,
        wants_vp=wants_vp,
        wants_tt=wants_tt,
        wants_dual=wants_dual,
        ws_codes=ws_codes,
        ws_major_codes=ws_major_codes,
        inferred_cohort=inferred_cohort,
    )

    # Fallback to remaining shards ONLY if top-2 confidence is low (< 30.0)
    if best_score < 30.0:
        remaining_fids = [fid for fid in ranked_fids if fid not in set(candidate_fids)]
        if remaining_fids:
            for fid in remaining_fids:
                candidate_programs.update(load_faculty_shard(fid, overlay=overlay))
            best_prog, _ = _score_programs_for_workspace(
                candidate_programs,
                raw_name=raw_name,
                folded_name=folded_name,
                upper_name=upper_name,
                name_tokens=name_tokens,
                wants_vp=wants_vp,
                wants_tt=wants_tt,
                wants_dual=wants_dual,
                ws_codes=ws_codes,
                ws_major_codes=ws_major_codes,
                inferred_cohort=inferred_cohort,
            )

    return best_prog


def build_program_enrichment(
    program: dict[str, Any],
    *,
    catalog: dict[str, Any] | None = None,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Expand a compact program entry into normalized enrichment + full program metadata."""
    global_courses: dict[str, dict[str, Any]] = (
        catalog.get("courses", {}) if catalog is not None else load_shared_courses(overlay=overlay)
    )
    expanded_courses: dict[str, dict[str, Any]] = {}

    for code, pinfo in program.get("courses", {}).items():
        base = global_courses.get(code, {})
        code_u = code.strip().upper()
        rules_expanded = [
            {
                "code": str(r[0]).upper(),
                "kind": RULE_TAG_TO_KIND.get(str(r[1]).upper(), "unresolved"),
            }
            for r in pinfo.get("r", [])
            if isinstance(r, (list, tuple)) and len(r) >= 2
        ]
        eff_category = (
            "foreign_lang"
            if code_u.startswith("LA")
            else str(pinfo.get("cat") or base.get("cat") or "major_foundation")
        )
        course_name = str(base.get("name") or code)
        course_credits = int(base.get("credits", 0))
        groups_list = list(pinfo.get("g", []))
        # Repair legacy shards where "Kiến thức giáo dục chuyên nghiệp (Professional Education/Knowledge)"
        # (section S2) matched bare "professional" and mislabeled major courses as soft_skills_env.
        if (
            eff_category == "soft_skills_env"
            and course_credits >= 2
            and "S2" in groups_list
            and not code_u.startswith(("SK", "SP", "SA", "EN"))
            and not any(
                k in fold_vi(course_name)
                for k in (
                    "moi truong",
                    "ky nang",
                    "van hoa nhat",
                    "an toan lao dong",
                    "nang suat",
                    "environment",
                    "skill",
                    "ethic",
                )
            )
        ):
            name_f = fold_vi(course_name)
            if (
                bool(base.get("cap", False))
                or bool(base.get("intern", False))
                or any(
                    k in name_f
                    for k in ("do an tot nghiep", "luan van tot nghiep", "thuc tap ngoai truong")
                )
            ):
                eff_category = "graduation"
            elif re.fullmatch(r"[A-Z]{2}[345]\d{2}[0-9A-Z]", code_u):
                eff_category = "major_core"
            else:
                eff_category = "major_foundation"
        elif (
            eff_category in {"pe", "defense", "grad_condition"}
            and course_credits > 0
            and not code_u.startswith(("PE", "MI", "SA"))
        ):
            # Repair legacy shards where PDF block spillover dumped credit-bearing major/graduation
            # courses into 0-TC pe/defense sections (e.g. IM 2025 S1.9, MA/CK/GE/CSE/XD S4).
            name_f = fold_vi(course_name)
            if (
                bool(base.get("cap", False))
                or bool(base.get("intern", False))
                or any(
                    k in name_f
                    for k in ("do an tot nghiep", "luan van tot nghiep", "thuc tap ngoai truong")
                )
            ):
                eff_category = "graduation"
            elif pinfo.get("m") is True or pinfo.get("t") is not None:
                if re.fullmatch(r"[A-Z]{2}[345]\d{2}[0-9A-Z]", code_u):
                    eff_category = "major_core"
                else:
                    eff_category = "major_foundation"
            else:
                eff_category = "major_elective"
        eff_mandatory = bool(pinfo.get("m", False))
        if code_u in {"LA1003", "LA1005", "LA1007", "LA1009"} and pinfo.get("t") is not None:
            eff_mandatory = True
        expanded_courses[code] = {
            "name": course_name,
            "credits": course_credits,
            "groups": groups_list,
            "category": eff_category,
            "mandatory": eff_mandatory,
            "mandatory_term": pinfo.get("t"),
            "rules": rules_expanded,
            "lab": bool(base.get("lab", False)),
            "proj": bool(base.get("proj", False)),
            "intern": bool(base.get("intern", False)),
            "cap": bool(base.get("cap", False)),
        }

    block_quotas_out: dict[str, Any] = copy.deepcopy(program.get("block_quotas", {}))
    for bid, bq in block_quotas_out.items():
        if not isinstance(bq, dict) or bq.get("cat") != "soft_skills_env":
            continue
        title_s = str(bq.get("title") or "")
        title_f = fold_vi(title_s)
        if int(bq.get("credits") or 0) > 12 or any(
            k in title_f
            for k in ("giao duc chuyen nghiep", "professional education", "professional knowledge")
        ):
            bq["cat"] = classify_canonical_category(str(bid), title_s, title_s)

    return {
        "program_id": program.get("id", ""),
        "faculty_id": program.get("faculty_id", ""),
        "faculty": program.get("faculty", ""),
        "major": program.get("major", ""),
        "cohort": program.get("cohort", ""),
        "cohort_year": int(program.get("cohort_year", 0)),
        "program_code": program.get("program_code", ""),
        "total_credits": int(program.get("total_credits", 132)),
        "primary_prefixes": list(program.get("primary_prefixes", [])),
        "block_quotas": block_quotas_out,
        "tracks": copy.deepcopy(program.get("tracks", [])),
        "tctl_gates": dict(program.get("tctl_gates", {})),
        "courses": expanded_courses,
    }


def is_qlcn_program_id(program_id: str) -> bool:
    """Return True if ``program_id`` (or program label) belongs to Khoa QLCN (IM)."""
    return is_qlcn_program(program_id)


def search_tctd_catalog_courses(
    *,
    query: str = "",
    faculty: str = "",
    exclude_codes: Iterable[str] = frozenset(),
    program_id: str = "",
    include_ineligible: bool = False,
    limit: int = 40,
    overlay: dict[str, Any] | None = None,
    mode: str = "all",
    student_context: TctdStudentContext | None = None,
) -> dict[str, Any]:
    """Search official HCMUT catalog courses for Free Elective (TCTD) selection via tctd_engine."""
    shared = load_shared_courses(overlay=overlay)
    ctx = (
        student_context
        if student_context is not None
        else TctdStudentContext(program_id=program_id)
    )
    return recommend_tctd_courses(
        shared,
        ctx=ctx,
        query=query,
        faculty=faculty,
        mode=mode,
        exclude_codes=exclude_codes,
        include_ineligible=include_ineligible,
        limit=limit,
    )


_AUX_BUCKET_LABELS: dict[str, str] = {
    "sk_skills": "KN bổ trợ K25+ (SK*)",
    "shcd": "SHCD hội trường (SA0001–0009)",
    "remedial_en": "AV cơ bản (LA0017/19)",
    "jp_lang": "Tiếng Nhật (LA*)",
    "jp_culture": "Văn hóa Nhật (SP1043)",
    "pe": "Giáo dục Thể chất (PE*)",
    "defense": "Giáo dục Quốc phòng (MI*)",
    "sp_oisp": "KN OISP K≤24 (SP*)",
    "cntn_d3": "CNTN mở rộng (D.3)",
}
_AUX_BUCKET_ORDER: tuple[str, ...] = (
    "sk_skills",
    "shcd",
    "remedial_en",
    "jp_lang",
    "jp_culture",
    "pe",
    "defense",
    "sp_oisp",
    "cntn_d3",
)


def search_aux_catalog_courses(
    *,
    query: str = "",
    bucket: str = "",
    exclude_codes: Iterable[str] = frozenset(),
    limit: int = 60,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Search official catalog & seed metadata for auxiliary / 0-TC courses (SK/SA/LA/PE/MI/SP/CNTN D.3)."""
    from ..rules.config import load_aux_courses_seed
    from ..rules.zero_credit import classify_zero_credit_course

    shared = dict(load_shared_courses(overlay=overlay))
    for code_s, entry_s in load_aux_courses_seed().items():
        shared.setdefault(code_s, entry_s)

    q_fold = fold_vi(query or "")
    q_up = (query or "").strip().upper()
    bucket_filter = (bucket or "").strip().lower()
    excluded = {str(c).strip().upper() for c in exclude_codes if str(c).strip()}
    bucket_counts: Counter[str] = Counter()
    items: list[dict[str, Any]] = []

    for code, meta in sorted(shared.items()):
        upper = str(code).strip().upper()
        name = str(meta.get("name") or upper).strip() or upper
        credits = int(meta.get("credits") or 0)
        cat = str(meta.get("cat") or "").strip()
        zc = classify_zero_credit_course(upper, name, credits=credits, canonical_category=cat)
        if not zc.schedulable or zc.bucket not in _AUX_BUCKET_LABELS:
            continue
        bucket_counts[zc.bucket] += 1
        if bucket_filter and zc.bucket != bucket_filter:
            continue
        if (
            q_fold
            and q_up not in upper
            and q_fold not in fold_vi(name)
            and q_fold not in fold_vi(zc.bucket_label)
        ):
            continue
        items.append(
            {
                "code": upper,
                "name": name,
                "credits": credits,
                "faculty_prefix": upper[:2],
                "faculty_label": _AUX_BUCKET_LABELS[zc.bucket],
                "bucket": zc.bucket,
                "bucket_label": zc.bucket_label,
                "in_workspace": upper in excluded,
                "eligibility_kind": "aux_zero_credit",
                "eligibility_tag": zc.bucket_label,
                "note": zc.rule_ref or _AUX_BUCKET_LABELS[zc.bucket],
                "severity": "safe",
            }
        )

    order_map = {b: idx for idx, b in enumerate(_AUX_BUCKET_ORDER)}
    items.sort(
        key=lambda r: (bool(r["in_workspace"]), order_map.get(str(r["bucket"]), 99), r["code"])
    )
    total_matches = len(items)
    eff_limit = max(1, min(120, int(limit)))
    buckets_list = [
        {"id": b, "label": _AUX_BUCKET_LABELS[b], "count": bucket_counts.get(b, 0)}
        for b in _AUX_BUCKET_ORDER
        if bucket_counts.get(b, 0) > 0
    ]
    custom_cand: dict[str, Any] | None = None
    if (
        q_up
        and _COURSE_CODE_RE.fullmatch(q_up)
        and not any(it["code"] == q_up for it in items)
        and q_up not in excluded
    ):
        shared_hit = shared.get(q_up)
        cand_name = (
            str(shared_hit.get("name") or "").strip() if isinstance(shared_hit, dict) else ""
        )
        cand_credits = int(shared_hit.get("credits") or 0) if isinstance(shared_hit, dict) else 0
        cand_cat = str(shared_hit.get("cat") or "").strip() if isinstance(shared_hit, dict) else ""
        zc_custom = classify_zero_credit_course(
            q_up, cand_name or q_up, credits=cand_credits, canonical_category=cand_cat
        )
        if zc_custom.schedulable:
            in_local = isinstance(shared_hit, dict)
            note_txt = (
                "Có trong danh mục cục bộ — sẽ quét lớp mở trực tiếp từ MyBK."
                if in_local
                else "Mã chưa có trong danh mục cục bộ — sẽ quét lớp mở trực tiếp từ MyBK."
            )
            custom_cand = {
                "code": q_up,
                "name": cand_name or f"Mã môn tùy chọn ({q_up})",
                "credits": 0 if zc_custom.is_zero_credit else cand_credits,
                "bucket": zc_custom.bucket,
                "bucket_label": zc_custom.bucket_label or "Mã tùy chọn",
                "eligibility_kind": "aux_custom",
                "eligibility_tag": zc_custom.bucket_label or "Quét MyBK",
                "tctd_status": "custom",
                "tctd_note": note_txt,
                "note": note_txt,
            }
    return {
        "mode": "aux",
        "items": items[:eff_limit],
        "total_matches": total_matches,
        "total_matched": total_matches,
        "buckets": buckets_list,
        "faculties": [
            {"code": b["id"], "label": b["label"], "count": b["count"]} for b in buckets_list
        ],
        "custom_code_candidate": custom_cand,
    }


def _merged_official_courses(overlay: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Return merged dict of all official HCMUT courses (Tier-1 shared catalog + aux seed)."""
    from ..rules.config import load_aux_courses_seed

    merged = dict(load_shared_courses(overlay=overlay))
    for code_s, entry_s in load_aux_courses_seed().items():
        merged.setdefault(str(code_s).strip().upper(), entry_s)
    return merged


def lookup_catalog_course(
    course_code: str,
    *,
    overlay: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Look up a single HCMUT course code across all 13 faculties and 9 aux/0-TC buckets."""
    code_up = str(course_code or "").strip().upper()
    if not code_up:
        return None
    meta = _merged_official_courses(overlay=overlay).get(code_up)
    if not isinstance(meta, dict):
        return None
    name = str(meta.get("name") or code_up).strip() or code_up
    return {
        "code": code_up,
        "name": name,
        "credits": int(meta.get("credits") or 0),
        "cat": str(meta.get("cat") or "").strip(),
        "faculty_prefix": code_up[:2],
    }


def search_all_catalog_courses(
    *,
    query: str = "",
    exclude_codes: Iterable[str] = frozenset(),
    limit: int = 20,
    overlay: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Search all official HCMUT courses (13 faculties + aux) by code or Vietnamese name."""
    raw_q = str(query or "").strip()
    q_up = raw_q.upper()
    q_fold = fold_vi(raw_q)
    q_tokens = [tok for tok in re.findall(r"[a-z0-9]+", q_fold) if tok]
    excluded = {str(c).strip().upper() for c in exclude_codes if str(c).strip()}
    eff_limit = max(1, min(60, int(limit)))

    merged = _merged_official_courses(overlay=overlay)
    ranked: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    for code_raw, meta in merged.items():
        if not isinstance(meta, dict):
            continue
        code_up = str(code_raw).strip().upper()
        if not code_up or code_up in excluded:
            continue
        name = str(meta.get("name") or code_up).strip() or code_up
        name_fold = fold_vi(name)
        code_low = code_up.lower()
        if not q_fold:
            rank = 3
        elif code_up == q_up:
            rank = 0
        elif q_up and code_up.startswith(q_up):
            rank = 1
        elif name_fold.startswith(q_fold):
            rank = 2
        elif q_tokens and all((tok in code_low or tok in name_fold) for tok in q_tokens):
            rank = 3
        elif (q_up and q_up in code_up) or q_fold in name_fold:
            rank = 4
        else:
            continue
        ranked.append(
            (
                (rank, len(code_up), code_up),
                {
                    "code": code_up,
                    "name": name,
                    "credits": int(meta.get("credits") or 0),
                    "cat": str(meta.get("cat") or "").strip(),
                    "faculty_prefix": code_up[:2],
                },
            )
        )
    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked[:eff_limit]]

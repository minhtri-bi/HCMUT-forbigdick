"""Catalog bundle assembly and compatibility entrypoints (Layer 2)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

from ..domain.text import fold_vi
from ..rules.config import (
    ALL_JAPANESE_LANGUAGE_CODES,
    OISP_ALL_ZERO_SP_CODES,
    REMEDIAL_ENGLISH_CODES,
    load_aux_courses_seed,
)
from .course_categories import (
    _COURSE_CODE_RE,
    _GEN_ED_PREFIXES,
    CANONICAL_CATEGORIES,
    FACULTY_SHORT_IDS,
    KIND_TO_RULE_TAG,
    RULE_TAG_TO_KIND,
    _course_flags,
    _is_intrinsic_zero_credit_code,
    _is_major_course_code,
    _program_code_matches,
    classify_canonical_category,
    slugify,
)
from .pdf_layout import (
    _COURSE_CODE_INLINE_RE,
    _clean,
    _detect_table_columns,
    _fallback_parse_page_text,
    _is_track_heading,
    _make_pdf_parse_callbacks,
    _parse_block_heading,
    _parse_pdf_with_pypdf_fallback,
    _parse_spanning_cell_lines,
    parse_curriculum_pdf,
)

__all__ = [
    "CANONICAL_CATEGORIES",
    "FACULTY_SHORT_IDS",
    "KIND_TO_RULE_TAG",
    "RULE_TAG_TO_KIND",
    "_COURSE_CODE_INLINE_RE",
    "_COURSE_CODE_RE",
    "_GEN_ED_PREFIXES",
    "_clean",
    "_course_flags",
    "_detect_table_columns",
    "_fallback_parse_page_text",
    "_is_intrinsic_zero_credit_code",
    "_is_major_course_code",
    "_is_track_heading",
    "_make_pdf_parse_callbacks",
    "_parse_block_heading",
    "_parse_pdf_with_pypdf_fallback",
    "_parse_spanning_cell_lines",
    "_program_code_matches",
    "build_catalog_bundle",
    "classify_canonical_category",
    "faculty_id_for",
    "parse_curriculum_pdf",
    "slugify",
]

_KHMT_SPECIALTY_LABELS: dict[str, str] = {
    "F.1": "Công nghệ Dữ liệu & Dữ liệu lớn",
    "F.2": "Công nghệ Phần mềm",
    "F.3": "Khoa học Máy tính tổng hợp",
    "F.4": "An ninh hệ thống & mạng",
    "F.5": "Trí tuệ nhân tạo",
}


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write ``data`` to ``path`` using a unique temporary file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = Path(tf.name)
            tf.write(data)
            tf.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def faculty_id_for(faculty_name: str) -> str:
    folded = fold_vi(faculty_name)
    return FACULTY_SHORT_IDS.get(folded, slugify(faculty_name))


def _load_verified_khmt_2024() -> dict[str, dict[str, Any]]:
    """Load packaged verified `khmt_2024_enrichment.json` for zero-loss KHMT 2024 fidelity."""
    try:
        raw = (
            files("hcmut_planner").joinpath("khmt_2024_enrichment.json").read_text(encoding="utf-8")
        )
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, FileNotFoundError):
        local = Path(__file__).resolve().parent / "khmt_2024_enrichment.json"
        if local.is_file():
            return json.loads(local.read_text(encoding="utf-8"))
        return {}


def _infer_primary_prefixes(courses: dict[str, Any], faculty_id: str) -> list[str]:
    """Identify the 1-3 dominant major-specific 2-letter course prefixes for a program."""
    counts: Counter[str] = Counter()
    for code in courses:
        m = re.match(r"^([A-Z]{2})\d{4}$", code)
        if not m:
            continue
        pref = m.group(1)
        if pref in _GEN_ED_PREFIXES and not (
            (pref == "IM" and faculty_id == "im")
            or (pref == "CH" and faculty_id == "ch")
            or (pref == "EN" and faculty_id == "mt")
            or (pref in {"PH", "MT"} and faculty_id == "as")
        ):
            # Keep IM for Industrial Management, CH for Chemical, EN for Environment, AS/PH/MT for Applied Sci
            continue
        counts[pref] += 1
    if not counts:
        # Fallback to any 2-letter prefix
        for code in courses:
            m = re.match(r"^([A-Z]{2})\d{4}$", code)
            if m:
                counts[m.group(1)] += 1
    return [p for p, _ in counts.most_common(3)]


def _merge_khmt_2024_verified(
    prog_courses: dict[str, dict[str, Any]],
    mandatory_terms: dict[str, int],
    tracks: list[dict[str, Any]],
    tctl_gates: dict[str, int],
) -> tuple[dict[str, dict[str, Any]], dict[str, int], list[dict[str, Any]], dict[str, int]]:
    """Overlay verified `khmt_2024_enrichment.json` onto KHMT 2024 with zero precision loss."""
    verified = _load_verified_khmt_2024()
    if not verified:
        return prog_courses, mandatory_terms, tracks, tctl_gates

    merged_courses = copy.deepcopy(prog_courses)
    merged_terms = dict(mandatory_terms)
    f_track_codes: dict[str, list[str]] = defaultdict(list)

    for code, item in verified.items():
        code_u = code.upper()
        groups = [str(g) for g in item.get("groups", [])]
        rules_compact: list[list[str]] = []
        for r in item.get("rules", []):
            rc = str(r.get("code", "")).upper()
            rk = str(r.get("kind", ""))
            tag = KIND_TO_RULE_TAG.get(rk, "UN")
            if rc:
                rules_compact.append([rc, tag])
        m_term = item.get("mandatory_term")
        if m_term is not None:
            merged_terms[code_u] = int(m_term)

        # Determine canonical category from verified KHMT 2024 group codes
        cat = _khmt_group_to_cat(code_u, groups)
        is_mandatory = m_term is not None or any(
            g in {"A", "B.1", "B.2.1", "B.2.2", "B.3", "C", "D", "H", "I"} for g in groups
        )
        merged_courses[code_u] = {
            "name": str(item.get("name") or code_u),
            "credits": int(item.get("credits", 0)),
            "groups": groups,
            "cat": cat,
            "mandatory": is_mandatory,
            "rules": rules_compact,
        }
        for g in groups:
            if g in _KHMT_SPECIALTY_LABELS and code_u not in f_track_codes[g]:
                f_track_codes[g].append(code_u)

    verified_tracks = [
        {
            "id": gid,
            "label": _KHMT_SPECIALTY_LABELS[gid],
            "credits": 15,
            "codes": sorted(f_track_codes.get(gid, [])),
        }
        for gid in ("F.1", "F.2", "F.3", "F.4", "F.5")
        if f_track_codes.get(gid)
    ]
    merged_gates = dict(tctl_gates)
    merged_gates.setdefault("CO3335", 83)
    merged_gates.setdefault("CO4029", 89)
    merged_gates.setdefault("CO4337", 105)
    return merged_courses, merged_terms, verified_tracks, merged_gates


def _khmt_group_to_cat(code: str, groups: list[str]) -> str:
    if "A" in groups:
        return "math_science"
    if "B.1" in groups:
        return "political_law"
    if "B.2.1" in groups:
        return "intro"
    if "B.2.2" in groups:
        return "soft_skills_env"
    if "B.2.3" in groups:
        return "management"
    if "B.3" in groups:
        return "foreign_lang"
    if "C" in groups:
        return "major_foundation"
    if "D" in groups:
        return "major_core"
    if any(g.startswith(("E.", "F.")) for g in groups):
        return "major_elective"
    if "G" in groups:
        return "free_elective"
    if "H" in groups:
        return "graduation"
    if "I" in groups:
        return "defense"
    if any(g.startswith("J") for g in groups):
        return "pe"
    if "K" in groups:
        return "grad_condition"
    return classify_canonical_category(code, "", "", faculty_id="cse")


def _filter_tracks_for_shared_pdf_major(
    tracks: list[dict[str, Any]],
    major_name: str,
    sibling_major_names: Iterable[str] = (),
    *,
    shared_file_id: bool = False,
) -> list[dict[str, Any]]:
    """Isolate tracks belonging to ``major_name`` when a multi-specialty PDF spans multiple sibling majors
    (e.g. CTTT 2024 where HCMUT publishes separate Drive copies of the same 4-specialty PDF)."""
    if len(tracks) <= 1:
        return tracks
    major_f = fold_vi(major_name)
    if not major_f:
        return tracks
    matching = [t for t in tracks if major_f in fold_vi(str(t.get("label") or ""))]
    if not (0 < len(matching) < len(tracks)):
        return tracks
    if shared_file_id:
        return matching
    sibling_fs = [
        sf for s in sibling_major_names if (sf := fold_vi(s)) and sf != major_f and len(sf) >= 6
    ]
    if not sibling_fs:
        return tracks
    non_matching = [t for t in tracks if t not in matching]
    if len(matching) < 2:
        return tracks
    matched_siblings: set[str] = set()
    for t in non_matching:
        lf = fold_vi(str(t.get("label") or ""))
        hit = next((sf for sf in sibling_fs if sf in lf), None)
        if hit is None:
            return tracks
        matched_siblings.add(hit)
    if len(matched_siblings) >= 2:
        return matching
    return tracks


def _parse_pdf_worker(args: tuple[str, str, str, str]) -> tuple[tuple[str, str], dict[str, Any]]:
    """Top-level multiprocessing worker for parallel PDF parsing."""
    file_id, hint_kind, faculty_id, pdf_path_str = args
    res = parse_curriculum_pdf(
        Path(pdf_path_str),
        hint_kind=hint_kind,
        faculty_id=faculty_id,
    )
    return (file_id, hint_kind), res


def build_catalog_bundle(
    *,
    spa_index: dict[str, Any],
    pdf_dir: Path,
    download_results: dict[str, dict[str, Any]],
    parse_workers: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Parse all cached PDFs from `spa_index` into the compact bundle + full audit report."""
    # Pre-collect all unique (file_id, hint_kind) parse jobs and run them in parallel across CPU cores
    pdf_cache: dict[tuple[str, str], dict[str, Any]] = {}
    parse_stats: Counter[str] = Counter()
    failed_pdfs: list[dict[str, Any]] = []

    jobs: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    fid_majors: dict[str, set[str]] = defaultdict(set)
    fid_sha: dict[str, str] = {}
    sha_majors: dict[str, set[str]] = defaultdict(set)
    faculty_major_names: dict[str, set[str]] = defaultdict(set)
    for row in spa_index.get("rows", []):
        fac_id = faculty_id_for(str(row["faculty"]).strip())
        row_major_name = str(row["major"]).strip()
        row_major_key = f"{fac_id}__{slugify(row_major_name)}"
        if row_major_name:
            faculty_major_names[fac_id].add(row_major_name)
        for kind in ("combined", "ctdt", "khgd"):
            for item in row.get(kind, []):
                fid = str(item.get("file_id") or "")
                if not fid:
                    continue
                if kind in ("combined", "ctdt"):
                    fid_majors[fid].add(row_major_key)
                    if fid not in fid_sha:
                        p_sha = pdf_dir / f"{fid}.pdf"
                        if p_sha.is_file():
                            fid_sha[fid] = hashlib.sha256(p_sha.read_bytes()).hexdigest()
                    if fid in fid_sha:
                        sha_majors[fid_sha[fid]].add(row_major_key)
                key = (fid, kind)
                if key in jobs or key in pdf_cache:
                    continue
                dl_info = download_results.get(fid, {})
                if dl_info.get("status") not in ("downloaded", "cached"):
                    res = {
                        "status": "download_failed",
                        "error": dl_info.get("error", "not downloaded"),
                    }
                    pdf_cache[key] = res
                    parse_stats["download_failed"] += 1
                    failed_pdfs.append({"file_id": fid, "hint_kind": kind, **res})
                else:
                    jobs[key] = (fid, kind, fac_id, str(pdf_dir / f"{fid}.pdf"))

    workers = parse_workers if parse_workers is not None else min(8, max(2, os.cpu_count() or 4))
    t_parse = time.monotonic()
    total_jobs = len(jobs)
    done_jobs = 0
    if total_jobs > 0:
        if workers <= 1 or total_jobs <= 4:
            for job_args in jobs.values():
                key, res = _parse_pdf_worker(job_args)
                pdf_cache[key] = res
                parse_stats[res["status"]] += 1
                if res["status"] != "ok":
                    failed_pdfs.append({"file_id": key[0], "hint_kind": key[1], **res})
                done_jobs += 1
        else:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_parse_pdf_worker, job_args) for job_args in jobs.values()]
                for fut in as_completed(futs):
                    key, res = fut.result()
                    pdf_cache[key] = res
                    parse_stats[res["status"]] += 1
                    if res["status"] != "ok":
                        failed_pdfs.append({"file_id": key[0], "hint_kind": key[1], **res})
                    done_jobs += 1
                    if done_jobs % 50 == 0 or done_jobs == total_jobs:
                        print(
                            f"[parse] {done_jobs}/{total_jobs} "
                            f"(ok={parse_stats['ok']}, no_text={parse_stats['no_text_layer']}, "
                            f"err={parse_stats['parse_error']}) in {time.monotonic() - t_parse:.1f}s",
                            flush=True,
                        )

    def get_parsed(file_id: str, hint_kind: str, faculty_id: str) -> dict[str, Any]:
        key = (file_id, hint_kind)
        if key in pdf_cache:
            return pdf_cache[key]
        res = parse_curriculum_pdf(
            pdf_dir / f"{file_id}.pdf",
            hint_kind=hint_kind,
            faculty_id=faculty_id,
        )
        pdf_cache[key] = res
        parse_stats[res["status"]] += 1
        if res["status"] != "ok":
            failed_pdfs.append({"file_id": file_id, "hint_kind": hint_kind, **res})
        return res

    # Deduplicated global course registry: {code: {name, credits, cat, lab, proj, intern, cap}}
    global_courses: dict[str, dict[str, Any]] = {}
    global_course_name_votes: dict[str, Counter[str]] = defaultdict(Counter)
    global_course_cat_votes: dict[str, Counter[str]] = defaultdict(Counter)
    global_course_credit_votes: dict[str, Counter[int]] = defaultdict(Counter)

    programs_out: dict[str, dict[str, Any]] = {}
    faculties_order: list[str] = []
    faculties_map: dict[str, dict[str, Any]] = {}
    audit_programs: list[dict[str, Any]] = []

    for row in spa_index.get("rows", []):
        faculty_name = str(row["faculty"]).strip()
        major_name = str(row["major"]).strip()
        fac_id = faculty_id_for(faculty_name)
        maj_slug = slugify(major_name)
        major_id = f"{fac_id}__{maj_slug}"

        if fac_id not in faculties_map:
            faculties_order.append(fac_id)
            faculties_map[fac_id] = {
                "id": fac_id,
                "name": faculty_name,
                "majors": [],
            }

        # Group links strictly by numeric cohort_year (matching catalog/sync.py) so ctdt+khgd
        # always pair cleanly even when HCMUT mixes labels like "Từ 2024" vs "2024".
        cohorts_by_year: dict[int, dict[str, Any]] = {}
        for kind in ("combined", "ctdt", "khgd"):
            for item in row.get(kind, []):
                c_yr = int(item["cohort_year"])
                rec = cohorts_by_year.setdefault(
                    c_yr, {"cohort": str(item["cohort"]), "cohort_year": c_yr}
                )
                rec[kind] = item

        major_program_ids: list[str] = []
        # Sort cohorts newest-first for clean UX
        for cohort_year, bundle in sorted(cohorts_by_year.items(), key=lambda kv: -kv[0]):
            cohort_label = str(bundle["cohort"])
            prog_id = f"{major_id}__{cohort_year}"
            if prog_id in programs_out:
                prog_id = f"{major_id}__{slugify(cohort_label)}"

            comb_item = bundle.get("combined")
            ctdt_item = bundle.get("ctdt")
            khgd_item = bundle.get("khgd")

            prog_courses: dict[str, dict[str, Any]] = {}
            mandatory_terms: dict[str, int] = {}
            block_quotas: dict[str, dict[str, Any]] = {}
            tracks: list[dict[str, Any]] = []
            tctl_gates: dict[str, int] = {}
            program_code = ""
            total_credits: int | None = None
            source_format = ""
            file_ids_used: dict[str, str] = {}
            parse_statuses: dict[str, str] = {}
            inherited_ctdt_from: int | None = None
            inherited_src_fid = ""

            if comb_item:
                fid = comb_item["file_id"]
                file_ids_used["combined"] = fid
                parsed = get_parsed(fid, "combined", fac_id)
                parse_statuses["combined"] = parsed["status"]
                source_format = "combined_2026"
                if parsed["status"] == "ok":
                    prog_courses = copy.deepcopy(parsed["courses"])
                    mandatory_terms = dict(parsed["mandatory_terms"])
                    block_quotas = dict(parsed["block_quotas"])
                    tracks = list(parsed["tracks"])
                    tctl_gates = dict(parsed["tctl_gates"])
                    program_code = parsed.get("program_code", "")
                    total_credits = parsed.get("total_credits")
            else:
                source_format = "ctdt_khgd"
                if ctdt_item:
                    fid = ctdt_item["file_id"]
                    file_ids_used["ctdt"] = fid
                    parsed_c = get_parsed(fid, "ctdt", fac_id)
                    parse_statuses["ctdt"] = parsed_c["status"]
                    if parsed_c["status"] == "ok":
                        prog_courses = copy.deepcopy(parsed_c["courses"])
                        mandatory_terms = dict(parsed_c["mandatory_terms"])
                        block_quotas = dict(parsed_c["block_quotas"])
                        tracks = list(parsed_c["tracks"])
                        tctl_gates = dict(parsed_c["tctl_gates"])
                        program_code = parsed_c.get("program_code", "")
                        total_credits = parsed_c.get("total_credits")

                parsed_k: dict[str, Any] | None = None
                if khgd_item:
                    fid = khgd_item["file_id"]
                    file_ids_used["khgd"] = fid
                    parsed_k = get_parsed(fid, "khgd", fac_id)
                    parse_statuses["khgd"] = parsed_k["status"]

                # General structural inheritance: when HCMUT publishes ONLY an early-year KHGD PDF
                # (no CTĐT link yet, < 35 courses, <= 4 semesters, < 50% of declared total credits —
                # e.g. K2024 EE Dual Degree 1-page Year-1 KHGD), inherit the base CTĐT structure
                # from the nearest prior cohort of the exact same major, then overlay the newer
                # cohort's KHGD schedule/rules on top while keeping source_file_ids strictly truthful.
                if ctdt_item is None and parsed_k is not None and parsed_k["status"] == "ok":
                    k_courses = parsed_k["courses"]
                    k_terms = parsed_k["mandatory_terms"]
                    k_tc_target = parsed_k.get("total_credits") or 132
                    k_cr_sum = sum(int(v.get("credits") or 0) for v in k_courses.values())
                    max_k_sem = max(k_terms.values(), default=0)
                    if len(k_courses) < 35 and max_k_sem <= 4 and k_cr_sum < 0.5 * k_tc_target:
                        for prev_yr in sorted(
                            (y for y in cohorts_by_year if y < cohort_year),
                            reverse=True,
                        ):
                            prev_bundle = cohorts_by_year[prev_yr]
                            prev_src = prev_bundle.get("ctdt") or prev_bundle.get("combined")
                            prev_kind = "ctdt" if prev_bundle.get("ctdt") else "combined"
                            if not prev_src:
                                continue
                            parsed_prev = get_parsed(prev_src["file_id"], prev_kind, fac_id)
                            if parsed_prev["status"] == "ok" and len(parsed_prev["courses"]) >= 40:
                                prog_courses = copy.deepcopy(parsed_prev["courses"])
                                mandatory_terms = dict(parsed_prev["mandatory_terms"])
                                block_quotas = copy.deepcopy(parsed_prev["block_quotas"])
                                tracks = copy.deepcopy(parsed_prev["tracks"])
                                tctl_gates = dict(parsed_prev["tctl_gates"])
                                program_code = parsed_prev.get("program_code", "")
                                total_credits = parsed_k.get("total_credits") or parsed_prev.get(
                                    "total_credits"
                                )
                                prev_khgd = prev_bundle.get("khgd")
                                if prev_khgd:
                                    parsed_pk = get_parsed(prev_khgd["file_id"], "khgd", fac_id)
                                    if parsed_pk["status"] == "ok":
                                        for c, term in parsed_pk["mandatory_terms"].items():
                                            if term > max_k_sem:
                                                prev_t = mandatory_terms.get(c)
                                                if prev_t is None or term < prev_t:
                                                    mandatory_terms[c] = term
                                inherited_ctdt_from = prev_yr
                                inherited_src_fid = str(prev_src["file_id"])
                                break

                if parsed_k is not None and parsed_k["status"] == "ok":
                    if total_credits is None:
                        total_credits = parsed_k.get("total_credits")
                    for c, term in parsed_k["mandatory_terms"].items():
                        prev = mandatory_terms.get(c)
                        if prev is None or term < prev or inherited_ctdt_from is not None:
                            mandatory_terms[c] = term
                    for c, gate in parsed_k["tctl_gates"].items():
                        tctl_gates.setdefault(c, gate)
                    # Supplement missing courses / prereqs / credits from KHGD
                    for c, kinfo in parsed_k["courses"].items():
                        if c not in prog_courses:
                            prog_courses[c] = copy.deepcopy(kinfo)
                        else:
                            cur = prog_courses[c]
                            if (not cur["name"] or cur["name"] == c) and kinfo["name"]:
                                cur["name"] = kinfo["name"]
                            if cur["credits"] == 0 and kinfo["credits"] > 0:
                                cur["credits"] = kinfo["credits"]
                            if kinfo["rules"]:
                                seen_r = {(r[0], r[1]) for r in cur["rules"]}
                                for r in kinfo["rules"]:
                                    if (r[0], r[1]) not in seen_r:
                                        seen_r.add((r[0], r[1]))
                                        cur["rules"].append(r)

            # Preserve verified KHMT 2024 fidelity (F.1..F.5, rules, mandatory terms)
            is_khmt_2024 = (
                fac_id == "cse" and maj_slug == "khoa_hoc_may_tinh" and cohort_year == 2024
            )
            if is_khmt_2024:
                prog_courses, mandatory_terms, tracks, tctl_gates = _merge_khmt_2024_verified(
                    prog_courses, mandatory_terms, tracks, tctl_gates
                )
                program_code = program_code or "2024_MT_KHMT"
                total_credits = total_credits or 128

            # Resolve generic placeholder TCTL gates onto actual capstone/internship courses
            if tctl_gates:
                resolved_gates: dict[str, int] = {}
                for gk, gv in tctl_gates.items():
                    if not gk.startswith("_"):
                        resolved_gates[gk] = gv
                    else:
                        for c, info in prog_courses.items():
                            fl = _course_flags(info["name"], info["credits"], info["cat"])
                            if (
                                (gk == "_capstone" and fl["cap"])
                                or (
                                    gk == "_internship"
                                    and fl["intern"]
                                    and info["cat"] == "graduation"
                                )
                                or (
                                    gk == "_specialty_project"
                                    and "do an chuyen nganh" in fold_vi(info["name"])
                                )
                            ):
                                resolved_gates.setdefault(c, gv)
                tctl_gates = resolved_gates

            # Resolve missing total_credits (e.g. KHGD-only 5-year PFIEV cohorts) from the nearest
            # sibling cohort of the exact same major before falling back to 132.
            if total_credits is None:
                for sib_yr in sorted(
                    (y for y in cohorts_by_year if y != cohort_year),
                    key=lambda y: (abs(y - cohort_year), -y),
                ):
                    sib_b = cohorts_by_year[sib_yr]
                    sib_src = sib_b.get("ctdt") or sib_b.get("combined") or sib_b.get("khgd")
                    sib_kind = (
                        "ctdt"
                        if sib_b.get("ctdt")
                        else ("combined" if sib_b.get("combined") else "khgd")
                    )
                    if not sib_src:
                        continue
                    parsed_sib = get_parsed(sib_src["file_id"], sib_kind, fac_id)
                    if parsed_sib.get("status") == "ok" and parsed_sib.get("total_credits"):
                        total_credits = int(parsed_sib["total_credits"])
                        break

            # Isolate specialty tracks when a multi-specialty PDF covers multiple sibling majors (e.g. CTTT 2024)
            shared_src_fid = (
                file_ids_used.get("combined") or file_ids_used.get("ctdt") or inherited_src_fid
            )
            if tracks:
                is_shared_pdf = bool(
                    shared_src_fid
                    and (
                        len(fid_majors.get(shared_src_fid, ())) >= 2
                        or len(sha_majors.get(fid_sha.get(shared_src_fid, ""), ())) >= 2
                    )
                )
                tracks = _filter_tracks_for_shared_pdf_major(
                    tracks,
                    major_name,
                    faculty_major_names.get(fac_id, ()),
                    shared_file_id=is_shared_pdf,
                )

            # Update global deduplicated course registry
            compact_prog_courses: dict[str, dict[str, Any]] = {}
            prereq_count = 0
            khgd_mapped_count = 0
            for code_u, info in sorted(prog_courses.items()):
                name_v = _clean(info["name"]) or code_u
                cred_v = int(info["credits"])
                cat_v = info["cat"]
                if name_v != code_u:
                    global_course_name_votes[code_u][name_v] += 1
                global_course_cat_votes[code_u][cat_v] += 1
                global_course_credit_votes[code_u][cred_v] += 1

                m_term = mandatory_terms.get(code_u)
                if m_term is not None:
                    khgd_mapped_count += 1
                rules_list = info.get("rules", [])
                prereq_count += len(rules_list)

                entry: dict[str, Any] = {
                    "g": info.get("groups", []),
                    "cat": cat_v,
                    "m": bool(info.get("mandatory", m_term is not None)),
                    "t": m_term,
                    "r": rules_list,
                }
                compact_prog_courses[code_u] = entry

            audit_programs.append(
                {
                    "program_id": prog_id,
                    "faculty": faculty_name,
                    "faculty_id": fac_id,
                    "major": major_name,
                    "cohort": cohort_label,
                    "cohort_year": cohort_year,
                    "format": source_format,
                    "program_code": program_code,
                    "total_credits": total_credits,
                    "file_ids": file_ids_used,
                    "parse_statuses": parse_statuses,
                    "courses_count": len(compact_prog_courses),
                    "prereq_edges": prereq_count,
                    "khgd_terms_mapped": khgd_mapped_count,
                    "tracks_count": len(tracks),
                    **(
                        {"inherited_ctdt_from": inherited_ctdt_from}
                        if inherited_ctdt_from is not None
                        else {}
                    ),
                }
            )

            if not compact_prog_courses:
                # Record empty/unparseable programs in audit report, skip adding empty shells to runtime bundle
                continue

            primary_prefixes = _infer_primary_prefixes(compact_prog_courses, fac_id)
            programs_out[prog_id] = {
                "id": prog_id,
                "faculty_id": fac_id,
                "faculty": faculty_name,
                "major": major_name,
                "cohort": cohort_label,
                "cohort_year": cohort_year,
                "program_code": program_code,
                "total_credits": total_credits or 132,
                "primary_prefixes": primary_prefixes,
                "block_quotas": block_quotas,
                "tracks": tracks,
                "tctl_gates": tctl_gates,
                "courses": compact_prog_courses,
            }
            major_program_ids.append(prog_id)

        if major_program_ids:
            faculties_map[fac_id]["majors"].append(
                {
                    "id": major_id,
                    "name": major_name,
                    "program_ids": major_program_ids,
                }
            )

    # Finalize deduplicated top-level `courses` map
    for code_u in sorted(
        set(global_course_cat_votes)
        | set(global_course_credit_votes)
        | set(global_course_name_votes)
    ):
        name_best = (
            global_course_name_votes[code_u].most_common(1)[0][0]
            if global_course_name_votes[code_u]
            else code_u
        )
        # Non-credit universal HCMUT blocks (PE, Defense, Student Activities, Skills, CNTN D.3, 0-TC JP/SP, Grad conditions)
        if _is_intrinsic_zero_credit_code(code_u):
            cred_best = 0
        else:
            cred_votes = global_course_credit_votes[code_u]
            nonzero_votes = {k: v for k, v in cred_votes.items() if k > 0}
            zero_votes = cred_votes.get(0, 0)
            if nonzero_votes and sum(nonzero_votes.values()) >= zero_votes:
                cred_best = max(nonzero_votes.items(), key=lambda kv: (kv[1], kv[0]))[0]
            else:
                cred_best = cred_votes.most_common(1)[0][0] if cred_votes else 0
        cat_best = (
            global_course_cat_votes[code_u].most_common(1)[0][0]
            if global_course_cat_votes[code_u]
            else "major_foundation"
        )
        flags = _course_flags(name_best, cred_best, cat_best)
        global_courses[code_u] = {
            "name": name_best,
            "credits": cred_best,
            "cat": cat_best,
            "lab": flags["lab"],
            "proj": flags["proj"],
            "intern": flags["intern"],
            "cap": flags["cap"],
        }

    # Merge canonical auxiliary / 0-credit seed courses (26 JP K25+/NUT codes, LA0017/19, SA0001..0009,
    # SP1041/OISP skills) so packaged courses.json.gz stays reproducible without manual post-build patches.
    for code_s, seed_entry in sorted(load_aux_courses_seed().items()):
        code_u = code_s.strip().upper()
        seed_name = _clean(str(seed_entry.get("name") or code_u)) or code_u
        seed_credits = (
            0 if _is_intrinsic_zero_credit_code(code_u) else int(seed_entry.get("credits") or 0)
        )
        seed_cat = str(seed_entry.get("cat") or "soft_skills_env")
        existing_gc = global_courses.get(code_u)
        if existing_gc is None:
            flags_s = _course_flags(seed_name, seed_credits, seed_cat)
            global_courses[code_u] = {
                "name": seed_name,
                "credits": seed_credits,
                "cat": seed_cat,
                "lab": bool(seed_entry.get("lab", flags_s["lab"])),
                "proj": bool(seed_entry.get("proj", flags_s["proj"])),
                "intern": bool(seed_entry.get("intern", flags_s["intern"])),
                "cap": bool(seed_entry.get("cap", flags_s["cap"])),
            }
        else:
            existing_gc["credits"] = seed_credits
            if code_u in OISP_ALL_ZERO_SP_CODES or code_u.startswith("SK"):
                existing_gc["cat"] = "soft_skills_env"
            elif code_u in ALL_JAPANESE_LANGUAGE_CODES or code_u in REMEDIAL_ENGLISH_CODES:
                existing_gc["cat"] = "foreign_lang"
            cur_name = str(existing_gc.get("name") or "")
            if (
                not cur_name
                or cur_name == code_u
                or _COURSE_CODE_INLINE_RE.search(cur_name)
                or "(TQ)" in cur_name
            ):
                existing_gc["name"] = seed_name

    faculties_list = [faculties_map[fid] for fid in faculties_order if faculties_map[fid]["majors"]]
    all_cohorts = sorted({p["cohort_year"] for p in programs_out.values()}, reverse=True)
    fac_cnt = len(faculties_list)
    maj_cnt = sum(len(f["majors"]) for f in faculties_list)
    prog_cnt = len(programs_out)
    course_cnt = len(global_courses)

    catalog_data: dict[str, Any] = {
        "meta": {
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat(),
            "source_url": spa_index.get("index_url", ""),
            "chunk_url": spa_index.get("chunk_url", ""),
            "faculties_count": fac_cnt,
            "majors_count": maj_cnt,
            "programs_count": prog_cnt,
            "unique_courses_count": course_cnt,
            "total_faculties": fac_cnt,
            "total_majors": maj_cnt,
            "total_program_versions": prog_cnt,
            "total_unique_courses": course_cnt,
            "cohorts": all_cohorts,
        },
        "courses": global_courses,
        "faculties": faculties_list,
        "programs": programs_out,
    }

    dl_counts = Counter(r.get("status", "unknown") for r in download_results.values())
    empty_programs = [p for p in audit_programs if p["courses_count"] == 0]
    audit_report: dict[str, Any] = {
        "generated_at": catalog_data["meta"]["generated_at"],
        "source_index": {
            "index_url": spa_index.get("index_url", ""),
            "chunk_url": spa_index.get("chunk_url", ""),
            "faculties_count": spa_index.get("faculties_count", 0),
            "majors_count": spa_index.get("majors_count", 0),
            "total_links": spa_index.get("total_links", 0),
            "unique_file_ids_count": spa_index.get("unique_file_ids_count", 0),
        },
        "downloads": {
            "total_unique": len(download_results),
            "downloaded": dl_counts.get("downloaded", 0),
            "cached": dl_counts.get("cached", 0),
            "failed": dl_counts.get("failed", 0),
            "failed_items": [
                r
                for r in download_results.values()
                if r.get("status") not in ("downloaded", "cached")
            ],
        },
        "parsing": {
            "unique_pdf_parses": sum(parse_stats.values()),
            "by_status": dict(parse_stats),
            "failed_or_empty_pdfs": failed_pdfs,
        },
        "catalog_summary": {
            "faculties_count": catalog_data["meta"]["faculties_count"],
            "majors_count": catalog_data["meta"]["majors_count"],
            "programs_count": catalog_data["meta"]["programs_count"],
            "empty_programs_count": len(empty_programs),
            "unique_courses_count": catalog_data["meta"]["unique_courses_count"],
            "total_prereq_edges": sum(p["prereq_edges"] for p in audit_programs),
            "programs_with_khgd_terms": sum(
                1 for p in audit_programs if p["khgd_terms_mapped"] > 0
            ),
            "programs_with_tracks": sum(1 for p in audit_programs if p["tracks_count"] > 0),
            "cohorts": all_cohorts,
        },
        "empty_programs": empty_programs,
        "programs": audit_programs,
    }
    return catalog_data, audit_report

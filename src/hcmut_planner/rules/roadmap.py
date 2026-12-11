"""Curriculum progression roadmap, transitive unlocks, critical path, and health evaluator (Layer 1)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from ..domain.text import fold_vi
from .quotas import compute_canonical_block_quotas
from .standing import (
    CANONICAL_CATEGORY_LABELS,
    COURSE_TCTL_GATES,
    AcademicStanding,
    _infer_fallback_category,
)

_BLOCK_DISPLAY_ORDER: tuple[str, ...] = (
    "math_science",
    "political_law",
    "foreign_lang",
    "management",
    "soft_skills_env",
    "intro",
    "major_foundation",
    "major_core",
    "major_elective",
    "free_elective",
    "graduation",
)


def compute_transitive_unlocks(
    unlocks_tq_sets: Mapping[str, Iterable[str]],
) -> dict[str, tuple[tuple[str, ...], int]]:
    """Compute cycle-safe transitive downstream TQ/HT unlock closure and max acyclic chain depth."""
    adj: dict[str, tuple[str, ...]] = {}
    for src, targets in unlocks_tq_sets.items():
        u = str(src).strip().upper()
        if not u:
            continue
        cleaned = tuple(
            sorted(
                {str(t).strip().upper() for t in targets if str(t).strip().upper() not in {"", u}}
            )
        )
        if cleaned:
            adj[u] = cleaned

    out: dict[str, tuple[tuple[str, ...], int]] = {}
    for start, direct_targets in adj.items():
        # 1. Cycle-safe BFS for complete reachable downstream set (excluding start itself)
        visited: set[str] = {start}
        reachable: set[str] = set()
        queue = list(direct_targets)
        q_idx = 0
        while q_idx < len(queue):
            cur = queue[q_idx]
            q_idx += 1
            if cur in visited:
                continue
            visited.add(cur)
            reachable.add(cur)
            for nxt in adj.get(cur, ()):
                if nxt not in visited:
                    queue.append(nxt)

        # 2. Cycle-safe DFS for true max acyclic chain depth (bounded to avoid exponential blowup)
        max_depth = 0
        steps_budget = 512

        def _dfs(node: str, depth: int, path: set[str]) -> None:
            nonlocal max_depth, steps_budget
            max_depth = max(max_depth, depth)
            if steps_budget <= 0 or depth >= 12:
                return
            for nxt in adj.get(node, ()):
                if nxt in path:
                    continue
                steps_budget -= 1
                path.add(nxt)
                _dfs(nxt, depth + 1, path)
                path.remove(nxt)
                if steps_budget <= 0:
                    return

        _dfs(start, 0, {start})
        out[start] = (tuple(sorted(reachable)), max_depth)
    return out


_FIVE_YEAR_PROGRAM_MARKERS: tuple[str, ...] = (
    "pfiev",
    "viet phap",
    "vp__",
    "song nganh",
    "song_nganh",
    "kien truc",
    "ky su 5 nam",
    "5 nam",
)

_GRADUATION_NAME_MARKERS: tuple[str, ...] = (
    "do an tot nghiep",
    "luan van tot nghiep",
    "khoa luan tot nghiep",
    "thuc tap ngoai truong",
    "thuc tap tot nghiep",
    "do an chuyen nganh",
    "capstone",
    "thesis",
)


def infer_program_total_terms(
    program: Mapping[str, Any] | None,
    courses_by_code: Mapping[str, Any],
    total_credits_required: int = 0,
    *,
    program_name: str = "",
    program_id: str = "",
) -> int:
    """Infer curriculum horizon (8..12 terms) across all 13 HCMUT faculties (4-year vs 5-year)."""
    if isinstance(program, Mapping):
        raw_sem = program.get("total_semesters")
        if raw_sem is not None:
            try:
                sem_val = int(raw_sem)
                if sem_val > 0:
                    return max(8, min(12, sem_val))
            except (TypeError, ValueError):
                pass
        raw_yrs = program.get("duration_years")
        if raw_yrs is not None:
            try:
                yr_val = float(raw_yrs)
                if yr_val > 0:
                    return max(8, min(12, round(yr_val * 2)))
            except (TypeError, ValueError):
                pass

    max_mandatory_term = 0
    for c_obj in courses_by_code.values():
        mt = getattr(c_obj, "mandatory_term", None)
        if mt is None and isinstance(c_obj, Mapping):
            mt = c_obj.get("mandatory_term")
            if mt is None:
                mt = c_obj.get("t")
        if isinstance(mt, int) and not isinstance(mt, bool) and mt > max_mandatory_term:
            max_mandatory_term = mt
    if max_mandatory_term >= 9:
        return max(8, min(12, max_mandatory_term))

    marker_parts = [program_name, program_id]
    prog_credits = int(total_credits_required or 0)
    if isinstance(program, Mapping):
        for k in ("id", "program_id", "faculty_id", "faculty", "major", "name"):
            val = program.get(k)
            if val:
                marker_parts.append(str(val))
        prog_credits = max(prog_credits, int(program.get("total_credits") or 0))
    folded_meta = fold_vi(" ".join(marker_parts))

    if prog_credits >= 150:
        return 10

    explicit_5yr = any(m in folded_meta for m in _FIVE_YEAR_PROGRAM_MARKERS if m != "kien truc")
    if explicit_5yr:
        return 10

    if "kien truc" in folded_meta or "kien_truc" in folded_meta:
        # Real HCMUT Architecture curricula (xd__kien_truc__2020..2026) are 4-year / 132 TC / 8 terms;
        # only classify Architecture as 5-year when concrete 4-year evidence is absent.
        has_concrete_4yr_evidence = (max_mandatory_term == 8 and 0 < prog_credits < 150) or (
            0 < prog_credits < 145 and max_mandatory_term <= 8
        )
        if not has_concrete_4yr_evidence:
            return 10

    if max_mandatory_term >= 8:
        return max(8, min(12, max_mandatory_term))
    return 8


def compute_graduation_critical_path(
    courses_by_code: Mapping[str, Any],
    transitive_unlocks: Mapping[str, tuple[tuple[str, ...], int]],
    *,
    earned_codes: Iterable[str] = (),
) -> set[str]:
    """Identify courses that are Graduation targets or transitively unlock any Graduation target."""
    earned = {str(c).strip().upper() for c in earned_codes if str(c).strip()}
    graduation_targets: set[str] = set()
    for raw_code, c_obj in courses_by_code.items():
        code = str(raw_code).strip().upper()
        if not code or code in earned:
            continue
        cat = (
            str(
                getattr(c_obj, "canonical_category", "")
                if not isinstance(c_obj, Mapping)
                else c_obj.get("canonical_category", "")
            )
            .strip()
            .lower()
        )
        name = str(
            getattr(c_obj, "name", "") if not isinstance(c_obj, Mapping) else c_obj.get("name", "")
        )
        if cat == "graduation" or any(m in fold_vi(name) for m in _GRADUATION_NAME_MARKERS):
            graduation_targets.add(code)

    critical: set[str] = set(graduation_targets)
    if graduation_targets:
        for raw_code, (reachable, _depth) in transitive_unlocks.items():
            code = str(raw_code).strip().upper()
            if code and code not in earned and not graduation_targets.isdisjoint(reachable):
                critical.add(code)
    return critical


def evaluate_curriculum_health(
    program: dict[str, Any] | None,
    courses_by_code: dict[str, Any],
    *,
    earned_codes: set[str],
    active_codes: set[str],
    planned_codes: set[str],
    standing: AcademicStanding,
    target_semester: int = 4,
    program_name: str = "",
    faculty_name: str = "",
    cohort_year: int | None = None,
    primary_prefixes: Iterable[str] = (),
    eligible_codes: set[str] | None = None,
    d1_codes: set[str] | None = None,
    workspace_total_credits: int = 0,
) -> dict[str, Any]:
    """Rubric 3: Evaluate Curriculum Progress, Overdue KHGD, TQ/HT Bottlenecks & TCTL Gates."""
    faculty_str = (
        str(program.get("faculty") or "")
        if program
        else (faculty_name or "Đại học Bách Khoa TP.HCM")
    )
    major_str = str(program.get("major") or "") if program else (program_name or "CTĐT HCMUT")
    cohort_str = (
        str(program.get("cohort") or "")
        if program
        else (f"Khóa {cohort_year}" if cohort_year else "")
    )
    catalog_total_req = int(program.get("total_credits") or 0) if program else 0
    ws_total_req = int(workspace_total_credits or 0)
    if catalog_total_req > 0:
        total_req = catalog_total_req
        total_credits_source = "catalog"
    elif ws_total_req > 0:
        total_req = ws_total_req
        total_credits_source = "mybk"
    else:
        total_req = 128
        total_credits_source = "fallback"

    prefs = tuple(primary_prefixes) or (
        tuple(program.get("primary_prefixes", ())) if program else ()
    )
    quotas = compute_canonical_block_quotas(program, courses_by_code, primary_prefixes=prefs)

    # Downstream TQ/HT unlock graph (shared by per-block course lists & bottleneck table)
    tq_unlocks: dict[str, set[str]] = defaultdict(set)
    for code, c in courses_by_code.items():
        if code in earned_codes:
            continue
        for rule in getattr(c, "rules", ()):
            kind = getattr(rule, "kind", "")
            req_code = str(getattr(rule, "code", "")).upper()
            if kind in {"prerequisite", "prior"} and req_code and req_code != code:
                tq_unlocks[req_code].add(code)

    transitive_tq = compute_transitive_unlocks(tq_unlocks)
    d1_set_norm = {c.upper() for c in d1_codes} if d1_codes is not None else set()
    elig_set_norm = {c.upper() for c in eligible_codes} if eligible_codes is not None else set()

    earned_by_cat: dict[str, int] = defaultdict(int)
    active_by_cat: dict[str, int] = defaultdict(int)
    planned_by_cat: dict[str, int] = defaultdict(int)
    courses_by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)

    _status_rank = {"earned": 0, "active": 1, "planned": 2, "eligible": 3, "locked": 4}

    for code, c in courses_by_code.items():
        cr = int(getattr(c, "credits", 0) or 0)
        if cr <= 0:
            continue
        cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
            code,
            getattr(c, "name", ""),
            getattr(c, "groups", ()),
            prefs,
        )
        if cat in {"pe", "defense", "grad_condition"}:
            continue
        code_u = str(code).strip().upper()
        if code in earned_codes:
            earned_by_cat[cat] += cr
            c_status = "earned"
        elif code in active_codes:
            active_by_cat[cat] += cr
            c_status = "active"
        elif code in planned_codes:
            planned_by_cat[cat] += cr
            c_status = "planned"
        elif code_u in elig_set_norm:
            c_status = "eligible"
        else:
            c_status = "locked"

        m_term_raw = getattr(c, "mandatory_term", None)
        m_term_val = int(m_term_raw) if m_term_raw is not None else None
        is_mand_raw = getattr(c, "is_mandatory", None)
        trans_codes_for_c = transitive_tq.get(code_u, ((), 0))[0]
        courses_by_cat[cat].append(
            {
                "code": code_u,
                "name": str(getattr(c, "name", code_u) or code_u).strip(),
                "credits": cr,
                "status": c_status,
                "mandatory_term": m_term_val,
                "is_mandatory": bool(is_mand_raw) if is_mand_raw is not None else False,
                "has_open_sections": code_u in elig_set_norm,
                "unlocks_count": len(trans_codes_for_c),
            }
        )

    blocks: list[dict[str, Any]] = []
    for cat in _BLOCK_DISPLAY_ORDER:
        req = quotas.get(cat, 0)
        e_cr = earned_by_cat.get(cat, 0)
        a_cr = active_by_cat.get(cat, 0)
        p_cr = planned_by_cat.get(cat, 0)
        cat_courses = courses_by_cat.get(cat, [])
        if req <= 0 and (e_cr + a_cr + p_cr) <= 0:
            continue
        cat_courses.sort(
            key=lambda item: (
                _status_rank.get(str(item["status"]), 9),
                -int(item["unlocks_count"]) if item["status"] == "eligible" else 0,
                int(item["mandatory_term"]) if item["mandatory_term"] is not None else 99,
                str(item["code"]),
            )
        )
        label = CANONICAL_CATEGORY_LABELS.get(cat, (cat, cat))[0]
        pct = (
            round(min(100.0, 100.0 * (e_cr + a_cr) / req), 1)
            if req > 0
            else (100.0 if (e_cr + a_cr) > 0 else 0.0)
        )
        blocks.append(
            {
                "category": cat,
                "label": label,
                "earned": e_cr,
                "active": a_cr,
                "planned": p_cr,
                "required": req,
                "pct": pct,
                "courses": cat_courses,
            }
        )

    # Overdue mandatory KHGD courses (mandatory_term < target_semester and not earned/active)
    done_or_active = earned_codes | active_codes
    overdue_courses: list[dict[str, Any]] = []
    for code, c in courses_by_code.items():
        if code in done_or_active:
            continue
        cr = int(getattr(c, "credits", 0) or 0)
        m_term = getattr(c, "mandatory_term", None)
        if cr <= 0 or m_term is None or m_term >= target_semester:
            continue
        cat = getattr(c, "canonical_category", "") or _infer_fallback_category(
            code, getattr(c, "name", ""), getattr(c, "groups", ()), prefs
        )
        is_mand = getattr(c, "is_mandatory", None)
        if is_mand is False or cat in {
            "major_elective",
            "free_elective",
            "management",
            "pe",
            "defense",
            "grad_condition",
        }:
            continue
        overdue_courses.append(
            {
                "code": code,
                "name": getattr(c, "name", code),
                "mandatory_term": int(m_term),
                "credits": cr,
            }
        )
    overdue_courses.sort(key=lambda x: (x["mandatory_term"], x["code"]))
    overdue_courses = overdue_courses[:12]

    # Downstream TQ/HT bottleneck courses (uncompleted courses blocking >=1 uncompleted course via TQ/HT)
    bottlenecks: list[dict[str, Any]] = []
    for req_code, targets in tq_unlocks.items():
        if req_code in done_or_active or req_code not in courses_by_code:
            continue
        c_obj = courses_by_code[req_code]
        cr_val = int(getattr(c_obj, "credits", 0) or 0)
        if cr_val <= 0:
            continue
        sorted_targets = sorted(targets)
        trans_codes, chain_depth = transitive_tq.get(req_code, (tuple(sorted_targets), 1))
        if req_code in d1_set_norm:
            b_status = "d1"
        elif req_code in elig_set_norm:
            b_status = "eligible"
        else:
            b_status = "locked"
        bottlenecks.append(
            {
                "code": req_code,
                "name": getattr(c_obj, "name", req_code),
                "credits": cr_val,
                "unlocks_tq_count": len(sorted_targets),
                "unlocks_codes": sorted_targets,
                "transitive_unlocks_tq_count": len(trans_codes),
                "transitive_unlocks_tq_codes": list(trans_codes[:12]),
                "chain_depth": chain_depth,
                "status": b_status,
            }
        )
    bottlenecks.sort(
        key=lambda x: (
            -x["transitive_unlocks_tq_count"],
            -x["unlocks_tq_count"],
            getattr(courses_by_code.get(x["code"]), "mandatory_term", None) or 99,
            x["code"],
        )
    )
    bottlenecks = bottlenecks[:12]

    # Graduation & academic standing TCTL gates
    gates_map: dict[str, tuple[str, int]] = {
        "SV_N3": ("Bậc Năm 3 (mở môn 3xxx)", 55),
        "SV_N4": ("Bậc Năm 4 (mở môn 4xxx)", 85),
    }
    prog_gates = (program.get("tctl_gates") or {}) if program else {}
    for g_code, req_tc in prog_gates.items():
        gu = str(g_code).upper()
        g_name = (
            getattr(courses_by_code[gu], "name", gu) if gu in courses_by_code else f"Học phần {gu}"
        )
        gates_map[gu] = (g_name, int(req_tc))

    for code, c in courses_by_code.items():
        if code in gates_map:
            continue
        if code in COURSE_TCTL_GATES:
            req_tc, _ = COURSE_TCTL_GATES[code]
            gates_map[code] = (getattr(c, "name", code), req_tc)
            continue
        nf = fold_vi(getattr(c, "name", ""))
        if any(
            k in nf
            for k in (
                "do an tot nghiep",
                "luan van tot nghiep",
                "khoa luan tot nghiep",
                "capstone",
            )
        ):
            gates_map[code] = (getattr(c, "name", code), 100)
        elif "do an chuyen nganh" in nf:
            gates_map[code] = (getattr(c, "name", code), 85)
        elif any(k in nf for k in ("thuc tap ngoai truong", "thuc tap tot nghiep", "internship")):
            gates_map[code] = (getattr(c, "name", code), 80)

    tctl_gates = [
        {
            "code": g_code,
            "name": g_name,
            "required_tc": req_tc,
            "current_tc": standing.projected_tctl,
            "unlocked": standing.projected_tctl >= req_tc,
        }
        for g_code, (g_name, req_tc) in sorted(gates_map.items(), key=lambda kv: (kv[1][1], kv[0]))
    ]

    return {
        "faculty": faculty_str,
        "major": major_str,
        "cohort": cohort_str,
        "total_credits_required": total_req,
        "total_required": total_req,
        "total_credits_source": total_credits_source,
        "earned_credits": standing.earned_credits,
        "total_earned": standing.earned_credits,
        "active_credits": standing.active_credits,
        "total_active": standing.active_credits,
        "projected_tctl": standing.projected_tctl,
        "blocks": blocks,
        "overdue_courses": overdue_courses,
        "bottlenecks": bottlenecks,
        "tctl_gates": tctl_gates,
    }


__all__ = [
    "_BLOCK_DISPLAY_ORDER",
    "_FIVE_YEAR_PROGRAM_MARKERS",
    "_GRADUATION_NAME_MARKERS",
    "compute_graduation_critical_path",
    "compute_transitive_unlocks",
    "evaluate_curriculum_health",
    "infer_program_total_terms",
]

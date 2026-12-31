"""Deterministic demo workspace & extra-course section generator across 68 majors (Layer 2)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Literal

from ..domain.calendar_math import advance_term, resolve_current_term
from ..domain.models import (
    Grade,
    Rule,
    ScanAudit,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from ..rules.academic import infer_program_total_terms
from .matcher import build_program_enrichment
from .store import get_program_by_id, load_shared_courses

_DEMO_SLOT_WINDOWS: tuple[tuple[int, int, int, str, Literal["CS1", "CS2"]], ...] = (
    (2, 2, 4, "H6-201", "CS2"),
    (2, 7, 9, "H6-304", "CS2"),
    (3, 2, 4, "B4-205", "CS1"),
    (3, 7, 9, "H1-202", "CS2"),
    (4, 2, 4, "H2-301", "CS2"),
    (4, 7, 9, "C5-204", "CS1"),
    (5, 2, 4, "H6-402", "CS2"),
    (5, 7, 9, "B1-302", "CS1"),
    (6, 2, 4, "H3-201", "CS2"),
    (6, 7, 9, "H6-105", "CS2"),
    (7, 2, 4, "C4-202", "CS1"),
    (2, 4, 6, "B4-301", "CS1"),
    (3, 4, 6, "H6-204", "CS2"),
    (4, 4, 6, "B1-203", "CS1"),
    (5, 4, 6, "H1-305", "CS2"),
    (6, 4, 6, "C5-301", "CS1"),
    (2, 10, 12, "H2-203", "CS2"),
    (3, 10, 12, "B4-402", "CS1"),
    (4, 10, 12, "H6-501", "CS2"),
    (5, 10, 12, "C4-305", "CS1"),
    (6, 10, 12, "H3-303", "CS2"),
)


def build_demo_workspace_for_program(
    program_id: str,
    target_semester: int = 4,
    *,
    catalog: dict[str, Any] | None = None,
    overlay: dict[str, Any] | None = None,
) -> WorkspaceData:
    """Build a realistic interactive `WorkspaceData` demo for ANY of the 68 majors x any cohort."""
    if catalog is not None:
        prog = catalog.get("programs", {}).get(program_id)
    else:
        prog = get_program_by_id(program_id, overlay=overlay)
    if prog is None:
        raise KeyError(f"Unknown HCMUT program_id: {program_id!r}")

    enrichment = build_program_enrichment(prog, catalog=catalog, overlay=overlay)
    courses_map = enrichment["courses"]
    resolved_term = resolve_current_term()
    previous_term = advance_term(resolved_term, -1)

    ws_courses: list[WorkspaceCourse] = []
    for code, info in sorted(courses_map.items()):
        rules_tuple = tuple(
            Rule(kind=r["kind"], code=r["code"])
            for r in info["rules"]
            if re.fullmatch(r"^[A-Z][A-Z0-9_]{1,19}$", r["code"])
        )
        ws_courses.append(
            WorkspaceCourse(
                code=code,
                name=info["name"],
                credits=int(info["credits"]),
                mandatory_term=info["mandatory_term"],
                groups=tuple(info["groups"]),
                rules=rules_tuple,
                catalog=info["category"],
                canonical_category=info["category"],
                is_mandatory=bool(info["mandatory"]),
            )
        )

    total_credits_req = int(enrichment.get("total_credits") or prog.get("total_credits") or 0)
    max_terms = infer_program_total_terms(
        prog,
        {c.code: c for c in ws_courses},
        total_credits_req,
        program_name=enrichment["major"],
        program_id=program_id,
    )
    target_sem = max(1, min(max_terms, int(target_semester)))

    # Identify earlier-semester courses to mark passed, plus target-semester & elective offerings.
    has_terms = any(c.mandatory_term is not None for c in ws_courses)
    if has_terms:
        earlier_courses = [
            c
            for c in ws_courses
            if c.mandatory_term is not None and 1 <= c.mandatory_term < target_sem
        ]
        target_courses = [c for c in ws_courses if c.mandatory_term == target_sem]
        upcoming_courses = [
            c
            for c in ws_courses
            if c.mandatory_term is not None and c.mandatory_term == target_sem + 1
        ]
        earlier_code_set = {c.code for c in earlier_courses}
        remaining_credit_pool = sum(
            c.credits
            for c in ws_courses
            if c.code not in earlier_code_set
            and c.credits > 0
            and c.catalog not in {"pe", "defense", "grad_condition"}
        )
        if not target_courses and earlier_courses and remaining_credit_pool < 16:
            # Partial KHGD (e.g. only HK 1-2 parsed in catalog): promote the latest available term
            # from earlier_courses into target_courses so open offerings remain schedulable.
            max_earlier_term = max(
                (c.mandatory_term for c in earlier_courses if c.mandatory_term is not None),
                default=0,
            )
            if max_earlier_term >= 2:
                target_courses = [
                    c for c in earlier_courses if c.mandatory_term == max_earlier_term
                ]
                earlier_courses = [
                    c for c in earlier_courses if c.mandatory_term != max_earlier_term
                ]
        elif not target_courses and target_sem == 1:
            # Partial KHGD missing HK 1 rows (e.g. terms start at HK 3): select entry-level courses
            # with no TQ/HT prerequisites so HK 1 remains schedulable at 0 earned credits.
            target_courses = sorted(
                (
                    c
                    for c in ws_courses
                    if c.credits > 0
                    and c.catalog
                    in {
                        "math_science",
                        "intro",
                        "foreign_lang",
                        "political_law",
                        "major_foundation",
                    }
                    and c.code not in {"SP1033", "SP1035", "SP1037", "SP1039"}
                    and not re.fullmatch(r"[A-Z]{2}[34]\d{3}", c.code)
                    and not any(r.kind in {"prerequisite", "prior"} for r in c.rules)
                ),
                key=lambda c: (
                    0 if re.fullmatch(r"[A-Z]{2}1\d{3}", c.code) else 1,
                    c.mandatory_term or 99,
                    c.code,
                ),
            )[:8]
    else:
        # Synthesize semester ordering cleanly for cohorts without KHGD terms (e.g. 2019-2023)
        gen_and_found = [
            c
            for c in ws_courses
            if c.credits > 0
            and c.catalog
            in {"math_science", "intro", "foreign_lang", "political_law", "major_foundation"}
        ]
        mid = 0 if target_sem <= 1 else min(len(gen_and_found), max(10, (target_sem - 1) * 5))
        earlier_courses = gen_and_found[:mid]
        earlier_set_tmp = {c.code for c in earlier_courses}
        target_cats = (
            {"math_science", "intro", "foreign_lang", "political_law"}
            if target_sem <= 1
            else {"major_foundation", "major_core", "political_law", "foreign_lang"}
        )
        target_courses = [
            c
            for c in ws_courses
            if c.code not in earlier_set_tmp and c.credits > 0 and c.catalog in target_cats
        ][:5]
        upcoming_courses = []

    # Sort earlier courses deterministically; pick 2 retakeable C/C+ courses (credits >= 2, GPA-bearing)
    earlier_sorted = sorted(earlier_courses, key=lambda c: (c.mandatory_term or 99, c.code))
    target_floor = 0
    if total_credits_req > 0:
        if target_sem >= max_terms:
            target_floor = round(total_credits_req * 0.80)
        elif target_sem == max_terms - 1:
            target_floor = round(total_credits_req * 0.72)

    if has_terms and target_sem >= max_terms - 1:
        earlier_codes_cur = {c.code for c in earlier_sorted}
        target_upcoming_codes = {c.code for c in target_courses} | {
            c.code for c in upcoming_courses
        }
        ws_by_code = {c.code: c for c in ws_courses}

        # Satisfy any unnumbered direct TQ/HT prerequisites of target_courses (e.g. CI5001 -> CI5027).
        for tc in target_courses:
            for rule in tc.rules:
                if rule.kind not in {"prerequisite", "prior"}:
                    continue
                req_c = ws_by_code.get(rule.code)
                if (
                    req_c is not None
                    and req_c.mandatory_term is None
                    and req_c.code not in earlier_codes_cur
                    and req_c.code not in target_upcoming_codes
                    and not courses_map[req_c.code]["cap"]
                ):
                    earlier_sorted.append(req_c)
                    earlier_codes_cur.add(req_c.code)

        # Top up earlier_sorted with unnumbered non-graduation courses until realistic senior TCTL floor.
        if target_floor > 0:
            cur_tctl = sum(
                c.credits
                for c in earlier_sorted
                if c.credits > 0 and c.catalog not in {"pe", "defense", "grad_condition"}
            )
            if cur_tctl < target_floor:
                topup_candidates = sorted(
                    (
                        c
                        for c in ws_courses
                        if c.mandatory_term is None
                        and c.credits > 0
                        and c.code not in earlier_codes_cur
                        and c.code not in target_upcoming_codes
                        and c.catalog not in {"pe", "defense", "grad_condition", "graduation"}
                        and not courses_map[c.code]["cap"]
                        and not courses_map[c.code]["intern"]
                    ),
                    key=lambda c: (
                        0 if c.catalog in {"management", "soft_skills_env", "free_elective"} else 1,
                        c.code,
                    ),
                )
                for cand in topup_candidates:
                    if cur_tctl >= target_floor:
                        break
                    earlier_sorted.append(cand)
                    earlier_codes_cur.add(cand.code)
                    cur_tctl += cand.credits

    retake_pool = [
        c
        for c in earlier_sorted
        if c.credits >= 2
        and c.catalog not in {"pe", "defense", "grad_condition"}
        and not c.code.startswith(("PE", "MI", "SA", "LA"))
    ]
    # Prefer 3-4 TC math/science/foundation courses for realistic GPA improvement leverage
    retake_pool.sort(key=lambda c: (-c.credits, c.mandatory_term or 99, c.code))
    retake_codes = [c.code for c in retake_pool[:2]]

    pass_pattern = (
        ("A", 8.8, 4.0),
        ("B+", 8.1, 3.5),
        ("B", 7.4, 3.0),
        ("A", 9.0, 4.0),
        ("B+", 8.2, 3.5),
    )
    grades: list[Grade] = []
    earned_credits = 0
    gpa4_num = 0.0
    gpa10_num = 0.0
    gpa_den = 0

    for idx, c in enumerate(earlier_sorted):
        if c.code in retake_codes:
            if c.code == retake_codes[0]:
                letter, score, g4 = "C", 5.8, 2.0
            else:
                letter, score, g4 = "C+", 6.6, 2.5
        elif c.credits == 0 or c.catalog in {"pe", "defense", "grad_condition"}:
            letter, score, g4 = "DT", None, 0.0
        else:
            letter, score, g4 = pass_pattern[idx % len(pass_pattern)]
        grades.append(Grade(code=c.code, letter=letter, score=score, attempted=True))
        earned_credits += c.credits
        if c.credits > 0 and score is not None:
            gpa4_num += g4 * c.credits
            gpa10_num += score * c.credits
            gpa_den += c.credits

    # Ensure sufficient earned credits for realistic senior/final-term standing (incl. partial KHGD)
    if target_floor > 0 and target_sem >= max_terms - 1:
        earned_credits = max(earned_credits, target_floor)
    gpa_4 = round(gpa4_num / gpa_den, 2) if gpa_den else 3.25
    gpa_10 = round(gpa10_num / gpa_den, 2) if gpa_den else 7.80

    passed_codes = {g.code for g in grades}
    # Select open-section pool: target_semester mandatory + 2 retakeable + upcoming + electives (mgmt/specialty)
    open_pool: list[WorkspaceCourse] = []
    seen_open: set[str] = set()

    def add_open(c: WorkspaceCourse) -> None:
        if (
            c.code not in seen_open
            and c.credits > 0
            and c.catalog not in {"pe", "defense", "grad_condition"}
        ):
            seen_open.add(c.code)
            open_pool.append(c)

    for c in target_courses:
        if c.code not in passed_codes:
            add_open(c)
    for rc in retake_codes:
        match_c = next((c for c in ws_courses if c.code == rc), None)
        if match_c is not None:
            add_open(match_c)
    for c in upcoming_courses[:3]:
        if c.code not in passed_codes:
            add_open(c)

    # Add management + soft skills + specialty/major electives (up to 16 total open courses)
    elective_candidates = [
        c
        for c in ws_courses
        if c.code not in passed_codes
        and c.code not in seen_open
        and c.credits >= 2
        and c.catalog in {"management", "soft_skills_env", "major_elective", "major_core"}
        and not courses_map[c.code]["cap"]
        and not courses_map[c.code]["intern"]
    ]
    for c in elective_candidates:
        if len(open_pool) >= 16:
            break
        add_open(c)

    # Fallback pool when a final-term or partial-KHGD program still has few open credits
    if len(open_pool) < 6 or sum(c.credits for c in open_pool) < 18:
        fallback_candidates = sorted(
            (
                c
                for c in ws_courses
                if c.code not in passed_codes
                and c.code not in seen_open
                and c.credits > 0
                and c.catalog not in {"pe", "defense", "grad_condition", "graduation"}
                and not courses_map[c.code]["cap"]
                and not courses_map[c.code]["intern"]
            ),
            key=lambda c: (
                sum(
                    1
                    for r in c.rules
                    if r.kind in {"prerequisite", "prior"} and r.code not in passed_codes
                ),
                c.mandatory_term or 99,
                c.code,
            ),
        )
        for c in fallback_candidates:
            if len(open_pool) >= 16:
                break
            add_open(c)

    # Generate 3 non-overlapping open sections (L01, L02, L03) per course across CS1 & CS2
    # Assign primary window idx = course_idx % len(_DEMO_SLOT_WINDOWS) so L01 of the first 8 courses
    # occupy completely disjoint day/period slots (guaranteeing zero-conflict schedules!).
    sections: list[WorkspaceSection] = []
    n_win = len(_DEMO_SLOT_WINDOWS)
    weeks_full = tuple(range(1, 16))
    registered_d1: dict[str, str] = {}

    for c_idx, course in enumerate(open_pool):
        dur = max(2, min(4, course.credits))
        for s_idx, grp in enumerate(("L01", "L02", "L03")):
            # Spread L01 across disjoint slots, L02 and L03 shifted to alternative days/campuses
            w_idx = (c_idx + s_idx * 7) % n_win
            day, start, _end, room, campus = _DEMO_SLOT_WINDOWS[w_idx]
            end = min(16, start + dur - 1)
            cap = 75 if s_idx < 2 else 60
            reg = 42 + ((c_idx * 5 + s_idx * 9) % 24)
            sections.append(
                WorkspaceSection(
                    code=course.code,
                    group=grp,
                    subgroup="",
                    registered=min(reg, cap - 5),
                    capacity=cap,
                    action="Đăng ký",
                    slots=(
                        WorkspaceSlot(
                            day=day,
                            start=start,
                            end=end,
                            room=room,
                            campus=campus,
                            weeks=weeks_full,
                            weeks_raw="1-15",
                        ),
                    ),
                )
            )

    # Register 2 realistic D1 courses from target_courses (using their L01 section)
    for c in open_pool:
        if c.code in {tc.code for tc in target_courses} and c.code not in passed_codes:
            registered_d1[c.code] = "L01"
            if len(registered_d1) >= 2:
                break
    if not registered_d1 and open_pool:
        registered_d1[open_pool[0].code] = "L01"

    prog_label = f"{enrichment['major']} ({enrichment['cohort']})"
    if enrichment["program_code"]:
        prog_label = f"{enrichment['program_code']} — {prog_label}"

    return WorkspaceData(
        term=resolved_term,
        dot_dk_name=f"{resolved_term} · Demo CTĐT ({enrichment['major']})",
        available_dots=(f"{resolved_term} · Đợt 2 (Demo)",),
        dot_is_open=True,
        dot_status_note="Dữ liệu mô phỏng CTĐT chính thức ĐHBK TP.HCM (HCMUT)",
        active_term=previous_term,
        program_name=prog_label,
        program_id=program_id,
        faculty_name=enrichment["faculty"],
        cohort_year=int(enrichment["cohort_year"]) or None,
        student_class=f"L01-{enrichment['faculty_id'].upper()}",
        total_credits_required=total_credits_req,
        detected_prefix="L",
        target_semester=target_sem,
        earned_credits=earned_credits,
        gpa_4=gpa_4,
        gpa_10=gpa_10,
        courses=tuple(ws_courses),
        grades=tuple(grades),
        active=(),
        registered_d1=registered_d1,
        sections=tuple(sections),
        scan_audit=ScanAudit(
            source_mode=f"catalog_demo:{program_id}",
            read_only_verified=True,
            scanned_at=datetime.now(UTC).isoformat(),
            notes=(
                f"Khởi tạo demo từ CTĐT {enrichment['major']} ({enrichment['cohort']})",
                (
                    f"Đã nạp {len(ws_courses)} học phần, {len(grades)} môn đã đạt ({earned_credits} TC), "
                    f"{len(retake_codes)} môn cải thiện (C/C+), {len(registered_d1)} môn Đợt 1."
                ),
            ),
        ),
    )


_DEMO_EXTRA_CS1_WINDOWS: tuple[tuple[int, int, str], ...] = (
    (3, 2, "B4-205"),
    (4, 7, "C5-204"),
    (5, 7, "B1-302"),
    (7, 2, "C4-202"),
    (2, 4, "B4-301"),
    (4, 4, "B1-203"),
    (6, 4, "C5-301"),
    (3, 10, "B4-402"),
    (5, 10, "C4-305"),
    (2, 7, "B1-404"),
    (6, 7, "B4-201"),
    (7, 7, "C5-202"),
)


def _extract_section_intervals(existing_sections: Iterable[Any]) -> list[tuple[int, int, int]]:
    """Extract (day, start, end) intervals from WorkspaceSection models or dicts."""
    intervals: list[tuple[int, int, int]] = []
    for sec in existing_sections:
        raw_slots = sec.get("slots", ()) if isinstance(sec, dict) else getattr(sec, "slots", ())
        for sl in raw_slots or ():
            if isinstance(sl, dict):
                day = sl.get("day")
                start = sl.get("start")
                end = sl.get("end")
            else:
                day = getattr(sl, "day", None)
                start = getattr(sl, "start", None)
                end = getattr(sl, "end", None)
            if isinstance(day, int) and isinstance(start, int) and isinstance(end, int):
                intervals.append((day, start, end))
    return intervals


def build_demo_extra_course_and_sections(
    code: str,
    *,
    existing_sections: Iterable[Any] = (),
    outside_ctdt: bool = True,
    overlay: dict[str, Any] | None = None,
    class_prefix: str = "L",
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Build an official-catalog course payload and 2 deterministic non-overlapping demo sections."""
    upper = (code or "").strip().upper()
    if not upper:
        return None
    shared = load_shared_courses(overlay=overlay)
    base = shared.get(upper)
    if base is None:
        return None

    name = str(base.get("name") or upper).strip() or upper
    raw_credits = int(base.get("credits", 3) or 0)
    credits = raw_credits if 0 <= raw_credits <= 30 else 3
    home_cat = str(base.get("cat") or "").strip()

    from ..rules.zero_credit import classify_zero_credit_course

    zc = classify_zero_credit_course(upper, name, credits=credits, canonical_category=home_cat)
    is_aux_non_tctd = upper.startswith("LA") or zc.bucket in {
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
    if upper.startswith("LA"):
        canonical_cat = "foreign_lang"
    elif is_aux_non_tctd:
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
        canonical_cat = bucket_to_cat.get(zc.bucket, home_cat or "soft_skills_env")
    elif outside_ctdt:
        canonical_cat = "free_elective"
    else:
        canonical_cat = home_cat

    eff_outside_ctdt = (
        bool(outside_ctdt)
        if (upper.startswith("LA") and zc.bucket not in {"remedial_en", "jp_lang"})
        else (False if is_aux_non_tctd else bool(outside_ctdt))
    )
    course_payload: dict[str, Any] = {
        "code": upper,
        "name": name,
        "credits": 0 if zc.is_zero_credit else credits,
        "mandatory_term": None,
        "groups": (),
        "rules": (),
        "catalog": "ctdt",
        "canonical_category": canonical_cat,
        "is_mandatory": False,
        "outside_ctdt": eff_outside_ctdt,
    }

    dur = max(2, min(4, credits if credits > 0 else 3))
    occupied = _extract_section_intervals(existing_sections)
    seed = sum((idx + 1) * ord(ch) for idx, ch in enumerate(upper))
    n_win = len(_DEMO_EXTRA_CS1_WINDOWS)

    ranked_windows: list[tuple[int, int, int, int, int, str]] = []
    for offset in range(n_win):
        w_idx = (seed + offset) % n_win
        day, start, room = _DEMO_EXTRA_CS1_WINDOWS[w_idx]
        end = min(16, start + dur - 1)
        overlap_cnt = sum(
            1 for o_day, o_st, o_en in occupied if o_day == day and not (end < o_st or start > o_en)
        )
        ranked_windows.append((overlap_cnt, offset, day, start, end, room))
    ranked_windows.sort(key=lambda item: (item[0], item[1]))

    chosen: list[tuple[int, int, int, str]] = []
    for _ov, _off, day, start, end, room in ranked_windows:
        if not chosen:
            chosen.append((day, start, end, room))
        elif day != chosen[0][0]:
            chosen.append((day, start, end, room))
            break
    if len(chosen) < 2:
        d0, st0, en0, _r0 = chosen[0]
        for _ov, _off, day, start, end, room in ranked_windows:
            if day != d0 or end < st0 or start > en0:
                chosen.append((day, start, end, room))
                break

    pref_tok = re.sub(r"[^A-Z]", "", (class_prefix or "L").strip().upper()) or "L"
    weeks_full = tuple(range(1, 16))
    sections_payload: list[dict[str, Any]] = []
    for grp, (day, start, end, room) in zip(
        (f"{pref_tok}01", f"{pref_tok}02"), chosen, strict=True
    ):
        sections_payload.append(
            {
                "code": upper,
                "group": grp,
                "subgroup": "",
                "registered": 28,
                "capacity": 60,
                "action": "Đăng ký",
                "slots": [
                    {
                        "day": day,
                        "start": start,
                        "end": end,
                        "room": room,
                        "campus": "CS1",
                        "weeks": weeks_full,
                        "weeks_raw": "1-15",
                    }
                ],
            }
        )

    return course_payload, sections_payload

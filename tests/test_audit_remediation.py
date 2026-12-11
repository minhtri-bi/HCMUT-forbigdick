"""Comprehensive school-wide regression tests for audit_report.md remediation (Waves 1–3).

Covers multi-faculty HCMUT academic rules, week-aware scheduling, CP-SAT solver,
Rubric v2, Upgrade Radar, BKalendar, MyBK parsers, Seat Radar cache isolation,
frontend JS bundle logic, and Tampermonkey userscript v1.2.6 contracts.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from hcmut_planner.app.queues import FifoScanQueue
from hcmut_planner.catalog.matcher import build_program_enrichment
from hcmut_planner.catalog.parser import classify_canonical_category
from hcmut_planner.catalog.store import get_program_by_id, load_catalog_index, load_shared_courses
from hcmut_planner.domain.calendar_math import (
    _find_monday_of_index0,
    _weeks_list_to_indexed_tuple,
)
from hcmut_planner.domain.grade import (
    is_grade_attempted,
    is_grade_failed,
    is_grade_passed,
    is_grade_withdrawn,
)
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    PublicSectionSeat,
    Rule,
    SeatSnapshotEvent,
    SeatWatchRule,
    SmartRubricWatchConfig,
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import (
    campus,
    compute_weekday_free_metrics,
    find_matching_section_for_group,
    group_label_matches,
    parse_week_mask,
    section_has_internal_campus_violation,
)
from hcmut_planner.domain.text import is_summer_term
from hcmut_planner.mybk.parsers import (
    extract_dot_dk_code,
    parse_dkmh_sections_html,
    parse_mybk_ctdt_api_json,
    parse_mybk_tkb_tables,
    select_latest_dkmh_dot,
)
from hcmut_planner.mybk.seat_radar import PublicSeatCache
from hcmut_planner.mybk.tkb_paste_parser import parse_bkalendar_paste
from hcmut_planner.planner.calendar_ics import build_calendar_export_bundle
from hcmut_planner.planner.scoring import (
    _compute_safe_steps,
    _dedup_identical_sections,
    _grade_kind,
)
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.upgrade_radar import (
    _neutralize_target_seat_for_eval,
    evaluate_seat_event_for_session,
)
from hcmut_planner.rules.academic import (
    check_tctl_gate_with_tag,
    compute_canonical_block_quotas,
    evaluate_standing,
    grade_counts_as_attempted,
    infer_student_registration_profile,
    is_non_gpa_course,
    is_project_course,
)
from hcmut_planner.rules.gpa import build_gpa_workspace_summary
from hcmut_planner.rules.tctd import (
    TctdStudentContext,
    audit_tctd_progress,
    recommend_tctd_courses,
)
from hcmut_planner.rules.tracks import (
    detect_class_prefix_from_progress,
    match_student_class_track,
    resolve_student_track_profile,
)
from hcmut_planner.rules.zero_credit import (
    classify_zero_credit_course,
    evaluate_credit_floor_warning,
    solver_policy_for_course,
)

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"


def _slot(
    day: int,
    start: int,
    end: int,
    *,
    campus_val: str = "CS2",
    room: str = "H6-201",
    weeks: tuple[int, ...] = (1, 2, 3, 4),
) -> WorkspaceSlot:
    return WorkspaceSlot(
        day=day,
        start=start,
        end=end,
        room=room,
        campus=campus_val,  # type: ignore[arg-type]
        weeks=weeks,
    )


def _sec(
    code: str,
    group: str,
    slots: tuple[WorkspaceSlot, ...],
    *,
    subgroup: str = "",
    registered: int = 20,
    capacity: int = 60,
    restriction_note: str = "",
) -> WorkspaceSection:
    return WorkspaceSection(
        code=code,
        group=group,
        subgroup=subgroup,
        registered=registered,
        capacity=capacity,
        restriction_note=restriction_note,
        slots=slots,
    )


# ---------------------------------------------------------------------------
# C1: Group label canonical matching (L01 <-> L01_L01) & no D1 ghost sections
# ---------------------------------------------------------------------------


def test_c1_group_label_matching_and_no_d1_ghost_section() -> None:
    assert group_label_matches("L01", "L01_L01") is True
    assert group_label_matches("L01_L01", "L01") is True
    assert group_label_matches("L01-L01", "L01") is True
    assert group_label_matches("L01/L01", "L01") is True
    assert group_label_matches("L01", "L010") is False
    assert group_label_matches("L01_L01", "L01_L02") is False

    s_self = _sec("CO2013", "L01", (_slot(2, 2, 4),), subgroup="L01")
    s_lab2 = _sec("CO2013", "L01", (_slot(2, 7, 9),), subgroup="L02")
    assert find_matching_section_for_group([s_lab2, s_self], "L01") is s_self
    assert find_matching_section_for_group([s_self, s_lab2], "L01_L02") is s_lab2

    ws = WorkspaceData(
        term="HK262",
        earned_credits=45,
        registered_d1={"CO2013": "L01"},
        courses=(
            WorkspaceCourse(code="CO2013", name="Hệ cơ sở dữ liệu", credits=4, is_mandatory=True),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, is_mandatory=True),
        ),
        sections=(
            _sec("CO2013", "L01", (_slot(2, 2, 4),), subgroup="L01"),
            # Clashes with CO2013 L01_L01 on T2 P2-4 -> must NOT be chosen alongside it
            _sec("CO2017", "L01", (_slot(2, 2, 4),)),
            _sec("CO2017", "L02", (_slot(3, 2, 4),)),
        ),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=7, max_credits=12, allowed_prefixes=("L",)),
    )
    assert res["clusters"], f"Expected feasible cluster, got {res.get('error')}"
    top = res["clusters"][0]
    assert top["d1_edits"] == []
    co2013_steps = [st for st in top["steps"] if st["code"] == "CO2013"]
    assert co2013_steps and co2013_steps[0]["action"] == "GIỮ NGUYÊN Đ1"
    co2017_steps = [st for st in top["steps"] if st["code"] == "CO2017"]
    assert co2017_steps and co2017_steps[0]["to_group"] == "L02"


# ---------------------------------------------------------------------------
# C3: Safe steps credit-cap ordering & no false campus-switch swap deadlock
# ---------------------------------------------------------------------------


def test_c3_safe_steps_credit_cap_and_no_false_campus_switch_deadlock() -> None:
    courses = {
        "CO2001": WorkspaceCourse(code="CO2001", name="Môn A", credits=6),
        "CO2003": WorkspaceCourse(code="CO2003", name="Môn B", credits=6),
        "CO2005": WorkspaceCourse(code="CO2005", name="Môn C (bỏ)", credits=3),
        "CO2007": WorkspaceCourse(code="CO2007", name="Môn D (mới)", credits=3),
    }
    sec_a_old = _sec("CO2001", "L01", (_slot(2, 2, 4, campus_val="CS1"),))
    sec_a_new = _sec("CO2001", "L02", (_slot(3, 2, 4, campus_val="CS2"),))
    sec_b_old = _sec("CO2003", "L01", (_slot(2, 8, 10, campus_val="CS2"),))
    sec_b_new = _sec("CO2003", "L02", (_slot(3, 8, 10, campus_val="CS1"),))
    sec_drop = _sec("CO2005", "L01", (_slot(4, 2, 4, campus_val="CS2"),))
    sec_new = _sec("CO2007", "L01", (_slot(5, 2, 4, campus_val="CS2"),))

    from hcmut_planner.rules.academic import assess_course

    assess_new = assess_course(
        "CO2007",
        "Môn D (mới)",
        3,
        (),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )

    # 1. Credit cap: d1_credits_before = 15 (6+6+3), max_credits = 15, dropping CO2005 (3 TC) &
    #    adding CO2007 (3 TC) -> CO2007 MUST run AFTER HỦY MÔN Đ1 (dep_tier == 3)!
    steps = _compute_safe_steps(
        {"CO2001": "L01", "CO2003": "L01"},
        {"CO2001": sec_a_new, "CO2003": sec_b_new},
        {"CO2001": sec_a_old, "CO2003": sec_b_old},
        [(courses["CO2007"], sec_new, assess_new)],
        2,
        True,
        d1_dropped_map={"CO2005": "L01"},
        d1_dropped_original={"CO2005": sec_drop},
        max_credits=15,
        d1_credits_before=15,
        courses_by_code=courses,
    )
    order_codes = [s["code"] for s in steps]
    assert order_codes.index("CO2005") < order_codes.index("CO2007")
    co2007_step = next(s for s in steps if s["code"] == "CO2007")
    assert co2007_step["dep_tier"] == 3
    # 2. Non-overlapping CS1/CS2 swaps must NOT trigger fake circular-swap warning
    assert all("vòng lặp" not in (s.get("note") or "").lower() for s in steps)


# ---------------------------------------------------------------------------
# C4 & C5: Pinned/D1 SH corequisites & KN effective_passed check
# ---------------------------------------------------------------------------


def test_c4_corequisite_enforced_for_pinned_and_d1_drop_guard() -> None:
    ws = WorkspaceData(
        term="HK262",
        earned_credits=20,
        courses=(
            WorkspaceCourse(
                code="PH1003",
                name="Vật lý đại cương 1",
                credits=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="PH1007",
                name="Thí nghiệm Vật lý",
                credits=1,
                is_mandatory=True,
                rules=(Rule(code="PH1003", kind="corequisite"),),
            ),
        ),
        sections=(
            # Only PH1007 has open sections; PH1003 has NO open section & is not passed/active
            _sec("PH1007", "L01", (_slot(2, 2, 4),)),
        ),
    )
    # Pinning PH1007 without PH1003 must NOT bypass SH corequisite
    res_pin = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=0,
            max_credits=10,
            allowed_prefixes=("L",),
            pinned_codes=("PH1007",),
        ),
    )
    excluded_map = {e["code"]: e for e in res_pin["excluded"]}
    assert "PH1007" in excluded_map

    # Dropping D1 PH1003 while keeping D1 PH1007 must be blocked (pin_error / cannot keep solo PH1007)
    ws_d1 = ws.model_copy(
        update={
            "registered_d1": {"PH1003": "L01", "PH1007": "L01"},
            "sections": (
                _sec("PH1003", "L01", (_slot(3, 2, 4),)),
                _sec("PH1007", "L01", (_slot(2, 2, 4),)),
            ),
        }
    )
    res_drop = solve_interactive(
        ws_d1,
        InteractiveFilter(
            min_credits=0,
            max_credits=10,
            allowed_prefixes=("L",),
            excluded_codes=("PH1003",),
        ),
    )
    assert res_drop["pin_errors"]
    assert any("PH1003" in err and "PH1007" in err for err in res_drop["pin_errors"])


def test_c5_kn_recommended_uses_effective_passed_for_active_courses() -> None:
    ws = WorkspaceData(
        term="HK262",
        earned_credits=60,
        active=("CO2013",),
        courses=(
            WorkspaceCourse(code="CO2013", name="Hệ cơ sở dữ liệu", credits=4),
            WorkspaceCourse(
                code="CO3029",
                name="Khai phá dữ liệu",
                credits=3,
                groups=("F.1",),
                canonical_category="major_elective",
                rules=(Rule(code="CO2013", kind="recommended"),),
            ),
        ),
        sections=(_sec("CO3029", "L01", (_slot(2, 2, 4),)),),
    )
    res_assume = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=10,
            allowed_prefixes=("L",),
            assume_current_term_passed=True,
            exclude_unmet_kn_specialty=True,
        ),
    )
    assert any(c["code"] == "CO3029" for c in res_assume["candidates"])

    res_no_assume = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=10,
            allowed_prefixes=("L",),
            assume_current_term_passed=False,
            exclude_unmet_kn_specialty=True,
        ),
    )
    assert any(e["code"] == "CO3029" for e in res_no_assume["excluded"])


# ---------------------------------------------------------------------------
# C8, H6, H7, H14: Multi-faculty tracks, TCTL gates, summer/probation, GPA, TCTD
# ---------------------------------------------------------------------------


def test_c8_h14_schoolwide_tracks_tctl_gates_project_and_block_i() -> None:
    # 1. CQ class codes across CK, CH, QL/IM, GT, DD/EE must NOT misclassify as CTQT/CTTT
    for cq_cls in (
        "CK24CDT01",
        "ME24CDT01",
        "CH24CN01",
        "CK24CN01",
        "QL24CN01",
        "GT24TT01",
        "DD24KTDT01",
    ):
        assert match_student_class_track(cq_cls) is None, f"Misclassified CQ class {cq_cls}"

    # 2. Ambiguous DD24DT01 with CQ major L01 in D1 resolves to CQ (not CTQT)
    prof_dd = resolve_student_track_profile(
        student_class="DD24DT01",
        registered_d1={"EE2003": "L01"},
        program_name="Kỹ thuật Điện - Điện tử",
    )
    assert prof_dd.track == "CQ"

    # 3. ĐHNB student whose only D1 course is shared gen-ed SP1031 L01 stays DHNB (prefix A)
    det_dhnb = detect_class_prefix_from_progress(
        registered_d1={"SP1031": "L01"},
        program_name="Khoa học Máy tính ĐHNB",
        student_class="MT24KHNB",
        section_groups=["A01", "L01"],
    )
    assert det_dhnb["track"] == "DHNB"
    assert det_dhnb["prefix"] == "A"

    # 4. TCTL gates: IM3001 & LA3021 exempt from 3xxx SV_N3; 5xxx gated by SV_N4
    st_n2 = evaluate_standing(earned_credits=35, active_credits=0)
    assert check_tctl_gate_with_tag("IM3001", st_n2, name="Quản trị kinh doanh cho kỹ sư") is None
    assert check_tctl_gate_with_tag("LA3021", st_n2, name="Tiếng Pháp 5") is None
    assert check_tctl_gate_with_tag("ME5001", st_n2, name="Thiết kế nâng cao") is not None

    # 5. PFIEV Aerospace 3-TC course in E.1 is NOT a 1-TC project; 1-TC CO3009 IS
    assert is_project_course("TR3015", "Khí động lực học", 3, ("E.1",)) is False
    assert is_project_course("CO3009", "Đồ án tổng hợp", 1, ("E.1",)) is True

    # 6. Credit-bearing course in group "I" is NOT GDQP/non-GPA; 0-TC MI1003 IS
    assert is_non_gpa_course("CH3011", "Quá trình và thiết bị", 3, ("I",)) is False
    assert is_non_gpa_course("MI1003", "Giáo dục Quốc phòng", 0, ("I",)) is True

    # 7. Missing D1 course in workspace.courses restores credits/name from catalog
    ws_missing_d1 = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        earned_credits=45,
        registered_d1={"CO2013": "L01"},
        courses=(),
        sections=(_sec("CO2013", "L01", (_slot(2, 2, 4),)),),
    )
    res_d1 = solve_interactive(
        ws_missing_d1,
        InteractiveFilter(min_credits=4, max_credits=10, allowed_prefixes=("L",)),
    )
    assert res_d1["d1_courses"]
    assert res_d1["d1_courses"][0]["credits"] == 4


def test_h6_summer_term_probation_and_pinned_zero_credit_policy() -> None:
    assert is_summer_term("HK253") is True
    assert is_summer_term("20253") is True
    assert is_summer_term("HK262") is False

    # HK3 summer disables 11-TC credit floor warning
    floor_summer = evaluate_credit_floor_warning(plan_credits=6, min_credits=3, term="HK253")
    assert floor_summer["below_floor"] is False
    assert floor_summer["warning"] == ""
    assert floor_summer["min_credits"] == 0

    # HK3 summer caps registration profile presets at <= 8 TC; probation (GPA < 2.0) caps at <= 14 TC
    standing_prob = evaluate_standing(earned_credits=40, active_credits=0, gpa_4=1.75)
    prof_prob = infer_student_registration_profile(
        program=None,
        courses_by_code={},
        assessments={},
        standing=standing_prob,
        curriculum_health={},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=["L01"],
        term="HK262",
    )
    assert prof_prob["progress_summary"]["credit_cap_policy"]["kind"] == "probation"
    assert prof_prob["recommended_preset"]["filter_patch"]["max_credits"] <= 14

    standing_ok = evaluate_standing(earned_credits=40, active_credits=0, gpa_4=3.2)
    prof_sum = infer_student_registration_profile(
        program=None,
        courses_by_code={},
        assessments={},
        standing=standing_ok,
        curriculum_health={},
        earned_codes=set(),
        active_codes=set(),
        failed_codes=set(),
        improvable={},
        registered_d1={},
        section_groups=["L01"],
        term="HK253",
    )
    assert prof_sum["progress_summary"]["credit_cap_policy"]["kind"] == "summer"
    assert prof_sum["recommended_preset"]["filter_patch"]["max_credits"] <= 8

    # Pinning a 0-TC course when cap_limit == 0 still gets cap_group_limit >= 1 (avoids CP-SAT INFEASIBLE)
    tp = resolve_student_track_profile(student_class="MT25KH01", program_name="KHMT K25")
    sk_cls = classify_zero_credit_course("SK1001", "Kỹ năng mềm", credits=0, profile=tp)
    pol = solver_policy_for_course(
        sk_cls,
        profile=tp,
        requirements_audit={"buckets": [{"id": "sk_skills", "remaining": 0, "d1": 1, "quota": 1}]},
        is_pinned=True,
    )
    assert pol.allow_in_cp_sat is True
    assert pol.cap_group_limit >= 1


def test_h4_h7_grade_ssot_gpa_non_gpa_fails_and_tctd_conflict_audit() -> None:
    # 1. Domain grade SSOT: RT/17.0 is withdrawn (not failed/attempted), CH/13.0/15.0 ungraded
    g_rt = {"code": "CO2003", "letter": "RT", "score": 17.0}
    g_rt_model = Grade(code="CO2003", letter="RT", score=None)
    g_kd = Grade(code="CO2007", letter="KD", score=4.5)
    g_ch = {"code": "CO2011", "letter": "CH", "score": 15.0}
    g_dat = Grade(code="PE1003", letter="Đ", score=None)
    assert is_grade_withdrawn(g_rt) is True
    assert is_grade_withdrawn(g_rt_model) is True
    assert is_grade_failed(g_rt) is False
    assert is_grade_attempted(g_rt) is False
    assert grade_counts_as_attempted(g_rt_model) is False
    assert _grade_kind(g_rt_model)[0] == "withdrawn"

    assert is_grade_passed(g_kd) is False
    assert is_grade_failed(g_kd) is True
    assert is_grade_passed(g_ch) is False
    assert is_grade_attempted(g_ch) is False
    assert _grade_kind(Grade(code="CO2011", letter="CH", score=None))[0] == "ungraded"
    assert is_grade_passed(g_dat) is True

    # 2. GPA summary: CT/VT/KD appear in retake_candidates & unretaken_failed_credits; RT excluded
    ws_gpa = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        earned_credits=10,
        courses=(
            WorkspaceCourse(code="CO1005", name="Nhập môn ĐT", credits=3),
            WorkspaceCourse(code="CO2003", name="CTDL & GT", credits=4),
            WorkspaceCourse(code="CO2013", name="CSDL", credits=4),
            WorkspaceCourse(code="CO2017", name="HĐH", credits=3),
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4),
        ),
        grades=(
            Grade(code="CO1005", letter="A", score=9.0),
            Grade(code="CO2003", letter="CT", score=0.0),
            Grade(code="CO2013", letter="VT", score=0.0),
            Grade(code="CO2017", letter="RT", score=None),
            Grade(code="MT1003", letter="B+", score=8.2),
        ),
    )
    gs = build_gpa_workspace_summary(ws_gpa)
    retake_codes = {r["code"] for r in gs["retake_candidates"]}
    assert "CO2003" in retake_codes
    assert "CO2013" in retake_codes
    assert "CO2017" not in retake_codes
    # CT(4) + VT(4) = 8 TC failed / 128 TC = 6.25% > 5% honors downgrade risk (RT not counted!)
    assert gs["credit_reconciliation"]["retake_total_credits"] == 8
    assert gs["credit_reconciliation"]["retake_exceeds_5pct"] is True

    # 3. TCTD audit does NOT double-count conflict pair IM1021 + CI3289
    shared = load_shared_courses()
    audit = audit_tctd_progress(
        block_quotas={"free_elective": 9},
        courses_by_code={},
        grades=[
            Grade(code="IM1021", letter="A", score=9.0),
            Grade(code="CI3289", letter="A", score=8.8),
        ],
        active_codes=(),
        d1_codes=(),
        shared_courses=shared,
        program_id="cse__khoa_hoc_may_tinh__2024",
    )
    assert audit["done"] == 3
    assert len(audit["ineligible_outside_courses"]) == 1

    # 4. TCTD recommender hides courses already inside student's own CTĐT
    rec = recommend_tctd_courses(
        shared,
        ctx=TctdStudentContext(
            program_id="cse__khoa_hoc_may_tinh__2024",
            ctdt_codes=frozenset({"IM1021", "CO1005"}),
        ),
        mode="all",
        limit=100,
    )
    assert all(item["code"] != "IM1021" for item in rec["items"])


# ---------------------------------------------------------------------------
# C9: Catalog "Professional Education" repair, deep-copy cache & 318 quotas
# ---------------------------------------------------------------------------


def test_c9_catalog_professional_education_and_quota_sanity() -> None:
    assert (
        classify_canonical_category(
            "S2",
            "Kiến thức giáo dục chuyên nghiệp (Professional Education)",
            "Kiến thức giáo dục chuyên nghiệp (Professional Education)",
        )
        != "soft_skills_env"
    )
    assert (
        classify_canonical_category(
            "B.4",
            "Kỹ năng nghề nghiệp chuyên nghiệp (Professional career skills)",
            "Kỹ năng nghề nghiệp chuyên nghiệp (Professional career skills)",
        )
        == "soft_skills_env"
    )

    ch21 = get_program_by_id("ch__ky_thuat_hoa_hoc__2021")
    assert ch21 is not None
    enr_ch21 = build_program_enrichment(ch21)
    assert enr_ch21["courses"]["CH2003"]["category"] != "soft_skills_env"

    ge24 = get_program_by_id("ge__ky_thuat_dia_chat__2024")
    assert ge24 is not None
    enr_ge24 = build_program_enrichment(ge24)
    assert enr_ge24["block_quotas"]["S2"]["cat"] != "soft_skills_env"

    # Mutating returned load_catalog_index()['faculties'] must not corrupt @lru_cache
    idx1 = load_catalog_index()
    orig_len = len(idx1["faculties"])
    idx1["faculties"].clear()
    idx2 = load_catalog_index()
    assert len(idx2["faculties"]) == orig_len

    # Legacy 2020-2023 unparsed shards no longer blow past total_credits + 15
    for pid in (
        "cse__khoa_hoc_may_tinh__2020",
        "ma__ky_thuat_vat_lieu__2023",
        "mt__quan_ly_tai_nguyen_va_moi_truong__2023",
        "ch__ky_thuat_hoa_hoc__2021",
    ):
        prog = get_program_by_id(pid)
        assert prog is not None
        enr = build_program_enrichment(prog)
        cmap = {
            c: WorkspaceCourse(
                code=c,
                name=info["name"],
                credits=info["credits"],
                groups=tuple(info["groups"]),
                canonical_category=info["category"],
                is_mandatory=info["mandatory"],
                mandatory_term=info["mandatory_term"],
            )
            for c, info in enr["courses"].items()
        }
        q = compute_canonical_block_quotas(
            enr, cmap, primary_prefixes=enr.get("primary_prefixes", ())
        )
        assert sum(q.values()) <= int(prog["total_credits"]) + 15, f"{pid}: {q}"


# ---------------------------------------------------------------------------
# C6, C10, C11, C12, C13, H13: Calendar, Seat Cache, MyBK Parsers
# ---------------------------------------------------------------------------


def test_c10_c11_c12_c13_calendar_seat_cache_ctdt_and_dot_selection() -> None:
    # C10: HK1 cross-year weeks 36..52, 1 keeps weeks 36..39 (largest-gap rollover)
    hk1_weeks = tuple(range(36, 53)) + (1,)
    indexed = _weeks_list_to_indexed_tuple(hk1_weeks)
    assert indexed[0] == 36
    assert 37 in indexed and 38 in indexed and 39 in indexed and 1 in indexed

    # H13: HK2 rollover threshold (>= 45, not >= 26)
    mon_hk2 = _find_monday_of_index0(None, 3, 252)
    assert mon_hk2.year == 2026
    mon_hk2_late_dec = _find_monday_of_index0(None, 51, 252)
    assert mon_hk2_late_dec.year == 2025

    # C6 + H13: BKalendar paste supports CNTN D.3 codes & filters to detected_sem (12-col Student 2024+)
    paste = (
        "Học kỳ\tMã MH\tTên MH\tSố TC\tTC HP\tNhóm-Tổ\tThứ\tTiết\tGiờ học\tPhòng\tCơ sở\tTuần học\n"
        "20252\tCO200B\tMôn mở rộng CNTN\t0\t0\tTN01\t2\t2-3\t07:00-08:50\tH6-201\tCS2\t--|03|05|07\n"
        "20251\tCO1005\tMôn kỳ cũ\t3\t3\tL01\t3\t2-4\t07:00-09:50\tH6-101\tCS2\t36|37|38|39\n"
    )
    detected_sem, parsed_rows = parse_bkalendar_paste(paste)
    assert detected_sem == 252
    codes_parsed = {r.code for r in parsed_rows}
    assert "CO200B" in codes_parsed
    assert "CO1005" not in codes_parsed

    # H13: excluded_holiday_weeks counts unique holiday Mondays, not per-row sum
    preview = build_calendar_export_bundle(
        semester=252,
        include_dkmh_window=False,
        rows=[
            TkbCalendarRow(
                code="CO2003",
                name="CTDL",
                group="L01",
                weekday=2,
                start_hm=(7, 0),
                end_hm=(9, 50),
                room="H6-201",
                campus="CS2",
                weeks=(2, 3, None, 5),
            ),
            TkbCalendarRow(
                code="CO2013",
                name="CSDL",
                group="L01",
                weekday=4,
                start_hm=(7, 0),
                end_hm=(9, 50),
                room="H6-202",
                campus="CS2",
                weeks=(2, 3, None, 5),
            ),
        ],
    )
    assert preview["excluded_holiday_weeks"] == 1
    assert all(ev.get("has_exdate") is True for ev in preview["events"])

    # C11: PublicSeatCache enforces strict term/dot isolation
    cache = PublicSeatCache()
    sec_261 = PublicSectionSeat(course_code="CO2013", group="L01", registered=40, capacity=60)
    cache.ingest(
        SeatSnapshotEvent(
            dot_id="HK261_D1",
            term="HK261",
            course_code="CO2013",
            sections=(sec_261,),
            source="crowd",
            observed_at="2026-01-01T08:00:00+07:00",
        )
    )
    assert cache.get("CO2013", dot_id="HK261_D1", term="HK261") is not None
    assert cache.get("CO2013", dot_id="HK262_D1", term="HK262") is None
    assert cache.get("CO2013", term="HK262") is None

    # C12: parse_mybk_ctdt_api_json skips 0/0.0 in-progress term in BANGDIEM_HOCKY
    grade_terms = [
        {
            "maNamHocHocKy": "20251",
            "soTCTLChung": 52,
            "diemTBTLChungHe4": 3.42,
            "diemTBTLChung": 8.35,
        },
        {
            "maNamHocHocKy": "20252",
            "soTCTLChung": 0,
            "diemTBTLChungHe4": 0.0,
            "diemTBTLChung": 0.0,
        },
    ]
    parsed_ctdt = parse_mybk_ctdt_api_json({}, {}, [], [], grade_terms=grade_terms)
    assert parsed_ctdt["earned_credits"] == 52
    assert parsed_ctdt["gpa_4"] == pytest.approx(3.42)
    assert parsed_ctdt["gpa_10"] == pytest.approx(8.35)
    # Freshman with only 0/0.0 term still falls back cleanly to 0 / 0.0
    parsed_freshman = parse_mybk_ctdt_api_json({}, {}, [], [], grade_terms=[grade_terms[1]])
    assert parsed_freshman["earned_credits"] == 0
    assert parsed_freshman["gpa_4"] == pytest.approx(0.0)
    assert parsed_freshman["gpa_10"] == pytest.approx(0.0)

    # C13: select_latest_dkmh_dot prefer_open=True prefers open dot over closed newer dot
    dots = [
        {
            "dot_id": "10",
            "hv_id": "100",
            "dot_code": "HK262_D2",
            "term_code": "HK262",
            "sort_key": (262, 20, 10),
            "is_open": True,
        },
        {
            "dot_id": "11",
            "hv_id": "100",
            "dot_code": "HK262_BS",
            "term_code": "HK262",
            "sort_key": (262, 30, 11),
            "is_open": False,
        },
    ]
    selected_open = select_latest_dkmh_dot(dots, prefer_open=True)
    selected_latest = select_latest_dkmh_dot(dots, prefer_open=False)
    assert selected_open is not None and selected_open["dot_code"] == "HK262_D2"
    assert selected_latest is not None and selected_latest["dot_code"] == "HK262_BS"


# ---------------------------------------------------------------------------
# H1, H2, H3, H8, H15: Dedup, Upgrade Radar, Intra-section travel, Sunday, Parsers, Queue
# ---------------------------------------------------------------------------


def test_h1_h2_h3_h8_h15_dedup_radar_campus_sunday_parsers_and_queue() -> None:
    # H1: _dedup_identical_sections prefers unrestricted over restricted section
    s_rest = _sec(
        "CO2013",
        "L01",
        (_slot(2, 2, 4),),
        registered=10,
        capacity=60,
        restriction_note="Chỉ dành cho ngành KTMT",
    )
    s_open = _sec("CO2013", "L02", (_slot(2, 2, 4),), registered=20, capacity=60)
    deduped = _dedup_identical_sections("CO2013", [s_rest, s_open], current_d1_group=None)
    assert len(deduped) == 1
    assert deduped[0].group == "L02"

    # H2: _neutralize_target_seat_for_eval mirrors tight baseline (rem=8 <= 10) -> no fake seat gain
    tight_ref = _sec("CO2013", "L01", (_slot(2, 2, 4),), registered=52, capacity=60)  # rem = 8
    full_alt = _sec("CO2013", "L02", (_slot(3, 2, 4),), registered=60, capacity=60)
    neutral = _neutralize_target_seat_for_eval(full_alt, reference_sec=tight_ref)
    assert neutral.capacity is not None and neutral.registered is not None
    assert (neutral.capacity - neutral.registered) == 8

    # H2 Mode A: skip same-group D1 (A01 -> A01) & block forbidden A03 for KHMT ĐHNB
    ws_jp = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        program_name="Khoa học Máy tính ĐHNB",
        student_class="MT24KHNB",
        detected_prefix="A",
        registered_d1={"LA1019": "A01"},
        courses=(WorkspaceCourse(code="LA1019", name="Tiếng Nhật 1", credits=0),),
        sections=(_sec("LA1019", "A01", (_slot(2, 2, 4),)),),
    )
    ev_jp = SeatSnapshotEvent(
        dot_id="HK262_D2",
        term="HK262",
        course_code="LA1019",
        source="crowd",
        observed_at="2026-02-01T08:00:00+07:00",
        sections=(
            PublicSectionSeat(
                course_code="LA1019",
                group="A01",
                registered=30,
                capacity=40,
                slots=(_slot(2, 2, 4),),
            ),
            PublicSectionSeat(
                course_code="LA1019",
                group="A03",
                registered=30,
                capacity=40,
                slots=(_slot(3, 2, 4),),
            ),
            PublicSectionSeat(
                course_code="LA1019",
                group="A02",
                registered=30,
                capacity=40,
                slots=(_slot(4, 2, 4),),
            ),
        ),
    )
    alerts = evaluate_seat_event_for_session(
        ev_jp,
        workspace=ws_jp,
        flt=InteractiveFilter(min_credits=0, max_credits=10, allowed_prefixes=("A",)),
        baseline_cluster=None,
        explicit_rules=(SeatWatchRule(rule_id="r1", course_code="LA1019"),),
        smart_config=SmartRubricWatchConfig(enabled=False),
    )
    alert_groups = [a.group for a in alerts]
    assert alert_groups == ["A02"]

    # H3: intra-section CS1 <-> CS2 same-day violation detected & rejected by solver
    bad_sec = _sec(
        "ME2011",
        "L01",
        (
            _slot(2, 2, 4, campus_val="CS1", room="B1-101"),
            _slot(2, 5, 6, campus_val="CS2", room="H6-201"),
        ),
    )
    assert section_has_internal_campus_violation(bad_sec, min_gap=2, forbid_switch=False) is True
    assert section_has_internal_campus_violation(bad_sec, min_gap=0, forbid_switch=True) is True
    ws_h3 = WorkspaceData(
        term="HK262",
        earned_credits=30,
        courses=(WorkspaceCourse(code="ME2011", name="Cơ khí", credits=3, is_mandatory=True),),
        sections=(bad_sec,),
    )
    res_h3 = solve_interactive(
        ws_h3,
        InteractiveFilter(min_credits=3, max_credits=6, allowed_prefixes=("L",), min_gap_periods=2),
    )
    assert not res_h3["clusters"]

    # H8: Sunday tracked & formatted as Chủ nhật
    wf = compute_weekday_free_metrics({8: [_slot(8, 2, 4)]})
    assert wf.has_sunday is True
    assert wf.free_weekdays == 5

    # H15: campus("BK-CS1"/"BK-CS2"/fallback), parse_week_mask, parsers, queue cancel
    assert campus("BK-CS1", "B4-201") == "CS1"
    assert campus("BK-CS2", "H6-201") == "CS2"
    assert campus("Cơ sở 1", "") == "CS1"
    assert campus("UNKNOWN", "H6-304") == "CS2"
    assert parse_week_mask("35-38-41") == (35, 38, 41)
    assert parse_week_mask("45-03") == (1, 2, 3, 45, 46, 47, 48, 49, 50, 51, 52)

    assert extract_dot_dk_code("20252 - Đợt đăng ký 2") == ("HK252_D2", "HK252")
    assert extract_dot_dk_code("20252 - Hiệu chỉnh đăng ký") == ("HK252_HC", "HK252")

    tkb_tables = [
        [
            ["Mã MH", "Tên MH", "TC", "Nhóm"],
            ["CO2013", "Hệ CSDL", "4", "DTQ01"],
        ]
    ]
    tkb_parsed = parse_mybk_tkb_tables("20252 (Hiện hành)", tkb_tables)
    assert "CO2013" in tkb_parsed["active"]
    assert tkb_parsed["detected_prefix"] == "DTQ"

    sec_html = (
        "<table class='gridTable'>"
        "<tr><th>Nhóm</th><th>Sĩ số</th><th>Ngôn ngữ</th><th>N-L</th><th>GV</th><th>GV BT</th><th>Si so LT</th><th>Action</th></tr>"
        "<tr><td>L01</td><td>10/50</td><td>V</td><td>-</td><td>GV A</td><td>-</td><td>50</td><td>Đăng ký</td></tr>"
        "<tr><td colspan='8'><table>"
        "<tr><td>Thứ CN</td><td>2-4</td><td>H6-201</td><td>BK-CS2</td><td>BT</td><td>--35-38-41</td></tr>"
        "<tr><td>Chưa biết</td><td>Chưa biết</td><td>-</td><td>BK-CS2</td><td>TN</td><td>--</td></tr>"
        "</table></td></tr>"
        "</table>"
    )
    secs_cn = parse_dkmh_sections_html("CO2013", sec_html)
    assert len(secs_cn) == 1
    assert secs_cn[0].slots[0].day == 8
    assert secs_cn[0].slots[0].campus == "CS2"
    assert "TBA" in secs_cn[0].restriction_note

    # FifoScanQueue.wait_for_slot exits cleanly when ticket is cancelled via release()
    q = FifoScanQueue(max_concurrent=1, max_queued=5)
    t1, pos1, _, _ = q.reserve()
    t2, pos2, _, _ = q.reserve()
    assert pos1 == 0 and pos2 == 1
    errors: list[RuntimeError] = []

    def _waiter() -> None:
        try:
            q.wait_for_slot(t2)
        except RuntimeError as exc:
            errors.append(exc)

    th = threading.Thread(target=_waiter, daemon=True)
    th.start()
    time.sleep(0.05)
    q.release(t2)
    th.join(timeout=2.0)
    assert not th.is_alive()
    assert errors and isinstance(errors[0], RuntimeError)
    q.release(t1)


# ---------------------------------------------------------------------------
# C2, C6, C7, H9, H10, H12, H13: Node.js verification of built app.js & userscript
# ---------------------------------------------------------------------------


def test_c2_h9_h12_h13_frontend_js_logic_in_node() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    # Quick static sanity for PERIOD_TIMES 15..16 and no dead DOM IDs
    assert '15: ["20:00", "20:50"]' in app_js
    assert '16: ["21:00", "21:50"]' in app_js
    assert "applyMobileTabUi" not in app_js
    assert "inpRadarCourseSearch" not in app_js
    assert '"btnTabCourses"' not in app_js

    # Execute extracted real functions from app.js inside Node vm
    def _extract_fn(pattern: str) -> str:
        m = re.search(pattern, app_js)
        assert m is not None, f"Could not extract {pattern}"
        return m.group(0)

    fn_ordered = _extract_fn(r"function getOrderedPlanSteps\(plan\) \{[\s\S]*?\n  \}")
    fn_norm_grp = _extract_fn(r"function normalizeGroupKey\(group\) \{[\s\S]*?\n  \}")
    fn_classify = _extract_fn(r"function classifyGpa4\(g4\) \{[\s\S]*?\n  \}")
    fn_share_tuples = _extract_fn(
        r"function buildShareCourseTuplesFromPlan\(plan\) \{[\s\S]*?\n  \}"
    )
    fn_tm_share = _extract_fn(
        r"function buildTampermonkeyPayloadFromShare\(decoded, selectedCodes = null\) \{[\s\S]*?\n  \}"
    )
    fn_clashes = _extract_fn(
        r"function findSectionClashes\(sec, courseCode, curPlan, opts = \{\}\) \{[\s\S]*?\n  \}"
    )
    fn_radar_steps = _extract_fn(r"function renderInlineStepsHtml\(item\) \{[\s\S]*?\n  \}")

    script = f"""
const assert = require("assert");
const state = {{
  stepsSortMode: "hot",
  result: {{ candidates: [], d1_courses: [] }},
  filter: {{ min_gap_periods: 2, forbid_same_day_switch: false }},
  customBlocks: [],
}};
const $ = () => null;
const escapeHtml = (s) => String(s ?? "");
const mapStepToTampermonkeyAction = (a) => {{
  const s = String(a || "").toUpperCase();
  if (s.includes("HỦY")) return "drop_d1";
  if (s.includes("ĐỔI")) return "swap_d1";
  if (s.includes("MỚI")) return "new";
  return "keep_d1";
}};
const hotScores = {{ CO3001: 99, PH1007: 95, PH1003: 10, CO2005: 80, CO2001: 20, CO2002: 90 }};
const computeStepHotness = (st) => ({{ score: hotScores[st.code] || 0, level: "hot" }});

{fn_norm_grp}
{fn_ordered}
{fn_classify}
{fn_share_tuples}
{fn_tm_share}
{fn_clashes}
{fn_radar_steps}

// 1. C2: hot sort preserves dep_tier (0->1->2->3->4), keeps swap_d1 topo order, & keeps SH coreq_deps before dependent
const planSteps = {{
  steps: [
    {{ step: "Bước 1", action: "HỦY MÔN Đ1", code: "CO1005", dep_tier: 1 }},
    {{ step: "Bước 2", action: "ĐỔI NHÓM Đ1", code: "CO2001", dep_tier: 2, swap_order: 0 }},
    {{ step: "Bước 3", action: "ĐỔI NHÓM Đ1", code: "CO2002", dep_tier: 2, swap_order: 1 }},
    {{ step: "Bước 4", action: "ĐĂNG KÝ MỚI Đ2", code: "PH1003", dep_tier: 3, coreq_deps: [] }},
    {{ step: "Bước 5", action: "ĐĂNG KÝ MỚI Đ2", code: "PH1007", dep_tier: 3, coreq_deps: ["PH1003"] }},
    {{ step: "Bước 6", action: "ĐĂNG KÝ MỚI Đ2", code: "CO3001", dep_tier: 3, coreq_deps: [] }},
    {{ step: "Giữ nguyên", action: "GIỮ NGUYÊN Đ1", code: "MT1003", dep_tier: 4 }},
  ],
}};
const ord = getOrderedPlanSteps(planSteps).map((x) => x.st.code);
assert.deepStrictEqual(ord, ["CO1005", "CO2001", "CO2002", "CO3001", "PH1003", "PH1007", "MT1003"]);

// 2. C1 / H13: normalizeGroupKey collapses self-doubled X_X -> X but keeps L01_L02 distinct
assert.strictEqual(normalizeGroupKey("L01_L01"), "L01");
assert.strictEqual(normalizeGroupKey("L01-L01"), "L01");
assert.strictEqual(normalizeGroupKey("L01_L02"), "L01_L02");

// 3. GPA rounding consistency: 3.19565 rounds to 3.20 -> Giỏi
assert.strictEqual(classifyGpa4(3.19565).label, "Giỏi");

// 4. H13: buildShareCourseTuplesFromPlan keeps TBA course (CO4337) & omits HỦY MÔN Đ1 (CO1005)
const tuples = buildShareCourseTuplesFromPlan({{
  day_schedule: {{
    "2": [{{ code: "CO2013", group: "L01", name: "CSDL", start: 2, end: 4, room: "H6-201", campus: "CS2", week_list: [1, 3, 5] }}],
  }},
  steps: [
    {{ action: "HỦY MÔN Đ1", code: "CO1005", from_group: "L01", name: "Dropped", credits: 3 }},
    {{ action: "ĐĂNG KÝ MỚI Đ2", code: "CO4337", to_group: "L01", name: "ĐATN", credits: 4 }},
  ],
  added_courses: [{{ code: "CO4337", group: "L01", name: "ĐATN", credits: 4 }}],
}});
const tCodes = tuples.map((t) => t[0]);
assert.ok(tCodes.includes("CO2013") && tCodes.includes("CO4337") && !tCodes.includes("CO1005"));

// 5. C6 + C7: buildTampermonkeyPayloadFromShare accepts CNTN D.3 CO200B & emits structured slots
const tmPayload = buildTampermonkeyPayloadFromShare({{
  dotCode: "HK262_D2",
  label: "CNTN",
  courses: [{{ code: "CO200B", group: "TN01", credits: 0, name: "CNTN D3", slots: [{{ day: 2, start: 2, end: 4, weeks: [1, 3, 5] }}] }}],
}});
assert.ok(tmPayload && tmPayload.targets.length === 1);
assert.strictEqual(tmPayload.targets[0].code, "CO200B");
assert.deepStrictEqual(tmPayload.targets[0].slots, [{{ day: 2, start: 2, end: 4, weeks: [1, 3, 5] }}]);

// 6. H3: findSectionClashes detects intra-section CS1<->CS2 travel violation
const intraClashes = findSectionClashes(
  {{ slots: [{{ day: 2, start: 2, end: 4, campus: "CS1", weeks: [1, 2] }}, {{ day: 2, start: 5, end: 6, campus: "CS2", weeks: [1, 2] }}] }},
  "ME2011",
  {{ day_schedule: {{}} }}
);
assert.ok(intraClashes.some((c) => c.includes("CS1↔CS2")));

// 7. H12: renderInlineStepsHtml formats HỦY MÔN Đ1 cleanly without empty arrow
const dropHtml = renderInlineStepsHtml({{
  safe_steps: [{{ step: "Bước 1", action: "HỦY MÔN Đ1", code: "CO2039", from_group: "L01", to_group: "" }}],
}});
assert.ok(dropHtml.includes("Hủy CO2039 (L01)") && !dropHtml.includes("CO2039 → </span>"));
console.log("FRONTEND_NODE_AUDIT_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FRONTEND_NODE_AUDIT_OK" in proc.stdout


def test_c6_c7_h10_userscript_schedule_week_aware_and_drop_guard_in_node() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    body = (WEB_DIR / "bkplan-dkmh-highlighter.user.js").read_text(encoding="utf-8")

    # Extract pure helper functions from userscript and verify directly in Node
    def _extract(pattern: str) -> str:
        m = re.search(pattern, body)
        assert m is not None, f"Could not extract {pattern}"
        return m.group(0)

    fn_valid_grp = _extract(r"function isValidGroupCode\(raw\) \{[\s\S]*?\n  \}")
    fn_match_pos = _extract(r"function matchesPositionalWeekMask\(s\) \{[\s\S]*?\n  \}")
    fn_parse_periods = _extract(r"function parsePeriodsRange\(raw\) \{[\s\S]*?\n  \}")
    fn_parse_weeks = _extract(r"function parseWeeksCell\(raw\) \{[\s\S]*?\n  \}")
    fn_share_week = _extract(r"function slotsShareWeek\(a, b\) \{[\s\S]*?\n  \}")
    fn_parse_sched = _extract(r"function parseScheduleString\(scheduleText\) \{[\s\S]*?\n  \}")
    fn_detect_conf = _extract(
        r"function detectExtraRegisteredConflicts\(targetMap, regMap, regSchedules\) \{[\s\S]*?\n  \}"
    )

    script = f"""
const assert = require("assert");
const COURSE_CODE_EXACT_RE = /^[A-Z]{{2}}\\d{{3}}[0-9A-Z]$/;
const GROUP_CODE_RE = /^[A-Za-z][A-Za-z0-9_/-]{{1,19}}$/;
const NON_GROUP_TOKEN_RE = /^(?:CN|T[2-8]|CS[12]|HK\\d*|LT|BT|TN|TH)$/i;
const ROOM_OR_PERIOD_TOKEN_RE = /^(?:[A-Z]\\d{{1,2}}[-.]\\d{{2,4}}[A-Z]?|P\\d{{1,2}}(?:-\\d{{1,2}})?)$/i;
const formatDayShort = (d) => (d === 8 ? "CN" : `T${{d}}`);
const formatSlotOverlap = (d, s, e) => `${{formatDayShort(d)}} (${{s}}–${{e}})`;

{fn_valid_grp}
{fn_match_pos}
{fn_parse_periods}
{fn_parse_weeks}
{fn_share_week}
{fn_parse_sched}
{fn_detect_conf}

// 1. C6: CNTN D.3 codes accepted
assert.strictEqual(COURSE_CODE_EXACT_RE.test("CO200B"), true);
assert.strictEqual(COURSE_CODE_EXACT_RE.test("EE100E"), true);

// 2. H10: weekday/campus/room/period tokens rejected as group codes; real prefixes accepted
for (const bad of ["CN", "T2", "T8", "CS1", "CS2", "HK", "BT", "H6-304", "B4-201", "P2-3", "P15-16"]) {{
  assert.strictEqual(isValidGroupCode(bad), false, `Should reject ${{bad}}`);
}}
for (const good of ["L01", "L01_L01", "A02", "DTQ01", "CCQ02", "VP01"]) {{
  assert.strictEqual(isValidGroupCode(good), true, `Should accept ${{good}}`);
}}

// 2b. C7: parseWeeksCell handles MyBK positional, pipe, range, and dash-list masks accurately
assert.deepStrictEqual(parseWeeksCell("123456789012345"), [1,2,3,4,5,6,7,8,9,10,11,12,13,14,15]);
assert.deepStrictEqual(parseWeeksCell("--3456789012345--"), [3,4,5,6,7,8,9,10,11,12,13,14,15]);
assert.deepStrictEqual(parseWeeksCell("-------8-0-2-4-----"), [8, 10, 12, 14]);
assert.deepStrictEqual(parseWeeksCell("------7-9-1-3------"), [7, 9, 11, 13]);
assert.deepStrictEqual(parseWeeksCell("35|36|37|--|39"), [35, 36, 37, 39]);
assert.deepStrictEqual(parseWeeksCell("35-36---39-40"), [35, 36, 39, 40]);
assert.deepStrictEqual(parseWeeksCell("45-03"), [45,46,47,48,49,50,51,52,1,2,3]);
assert.strictEqual(
  slotsShareWeek({{ weeks: parseWeeksCell("-------8-0-2-4-----") }}, {{ weeks: parseWeeksCell("------7-9-1-3------") }}),
  false
);
assert.strictEqual(
  slotsShareWeek({{ weeks: parseWeeksCell("123456789012345") }}, {{ weeks: [2, 3, 4] }}),
  true
);

// 3. C7: parseScheduleString parses backend "Thứ 2 P2-3 (H6-304)" format
const parsedP = parseScheduleString("Thứ 2 P2-3 (H6-304), CN P7-9 (B4-201)");
assert.strictEqual(parsedP.length, 2);
assert.deepStrictEqual(
  parsedP.map((s) => [s.day, s.start, s.end]),
  [[2, 2, 3], [8, 7, 9]]
);

// 4. C7: detectExtraRegisteredConflicts is week-aware (alternating-week Labs do NOT clash!)
const targetMap = new Map([
  ["EE2904", {{ code: "EE2904", action: "new", to_group: "L01", schedule: "T2 P2-4", slots: [{{ day: 2, start: 2, end: 4, weeks: [2, 4, 6, 8] }}] }}],
]);
const regMap = new Map([["EE2901", new Set(["L01"])]]);
const regSchedulesDisjoint = new Map([["EE2901", [{{ day: 2, start: 2, end: 4, weeks: [1, 3, 5, 7] }}]]]);
const confDisjoint = detectExtraRegisteredConflicts(targetMap, regMap, regSchedulesDisjoint);
assert.strictEqual(confDisjoint[0].clashesWith.length, 0);

const regSchedulesSame = new Map([["EE2901", [{{ day: 2, start: 2, end: 4, weeks: [2, 4] }}]]]);
const confSame = detectExtraRegisteredConflicts(targetMap, regMap, regSchedulesSame);
assert.strictEqual(confSame[0].clashesWith.length, 1);

console.log("USERSCRIPT_NODE_AUDIT_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "USERSCRIPT_NODE_AUDIT_OK" in proc.stdout
    # Static check: drop_d1 unloaded guard present and strictly 1 .click(
    assert "hasSettledEmptyRegisteredListInDom" in body
    assert "isUnsafeSearchSubmitElement" in body
    assert "seenRegisteredCodes" in body
    assert body.count(".click(") == 1
    assert json.loads(json.dumps({"ok": True}))["ok"] is True


def test_review_hardening_week_masks_drop_coreqs_sentinels_tracks_and_cache() -> None:
    """Verify reviewer-discovered edge cases across domain, rules, planner, parsers, calendar, and radar."""
    from types import SimpleNamespace

    from hcmut_planner.domain.calendar_math import _find_monday_of_index0
    from hcmut_planner.mybk.parsers import _looks_like_group_token
    from hcmut_planner.mybk.seat_radar import (
        PublicSeatCache,
        PublicSectionSeat,
        SeatFeedHub,
        SeatSnapshotEvent,
        _dot_scope_matches,
    )
    from hcmut_planner.planner.scoring import _compute_safe_steps, _grade_kind

    # 1. parse_week_mask: boolean positional masks, --2-digit dash lists, ranges, non-mod-10 masks
    assert parse_week_mask("1-1-1-1-1-1-1-1") == (1, 3, 5, 7, 9, 11, 13, 15)
    assert parse_week_mask("--35-36-37--") == (35, 36, 37)
    assert parse_week_mask("35-36---39-40") == (35, 36, 39, 40)
    assert parse_week_mask("35-38-01") == (1, 35, 38)
    assert parse_week_mask("12-45-78-90") == (1, 2, 4, 5, 7, 8, 10, 11)
    assert parse_week_mask("1-3") == (1, 2, 3)

    # 2. _compute_safe_steps: drop SH dependent BEFORE SH coreq partner (PH, EE, CH multi-faculty)
    c_coreq = WorkspaceCourse(code="PH1003", name="Vật lý đại cương 1", credits=4)
    c_dep = WorkspaceCourse(
        code="PH1007",
        name="Thí nghiệm Vật lý",
        credits=1,
        rules=(Rule(code="PH1003", kind="corequisite"),),
    )
    s_coreq = _sec("PH1003", "L01", (_slot(2, 2, 4, room="B4-201", campus_val="CS1"),))
    s_dep = _sec("PH1007", "L01", (_slot(3, 2, 4, room="B4-202", campus_val="CS1"),))
    drop_steps = _compute_safe_steps(
        d1_map={},
        d1_chosen={},
        d1_original={},
        added=[],
        min_gap=1,
        forbid_switch=False,
        d1_dropped_map={"PH1003": "L01", "PH1007": "L01"},
        d1_dropped_original={"PH1003": s_coreq, "PH1007": s_dep},
        courses_by_code={"PH1003": c_coreq, "PH1007": c_dep},
    )
    assert [st["code"] for st in drop_steps] == ["PH1007", "PH1003"]

    # 3. _grade_kind parity with domain.grade on MyBK numeric sentinels (12=MT, 21=DT, 17=RT)
    assert _grade_kind(SimpleNamespace(code="LA1003", letter=None, score=12.0)) == ("exempt", 0)  # type: ignore[arg-type]
    assert _grade_kind(SimpleNamespace(code="PE1003", letter=None, score=21.0)) == ("exempt", 0)  # type: ignore[arg-type]
    assert _grade_kind(SimpleNamespace(code="CO1003", letter=None, score=17.0)) == ("withdrawn", 0)  # type: ignore[arg-type]

    # 4. detect_class_prefix_from_progress parity with resolve_student_track_profile for ambiguous CQ class
    det_mt = detect_class_prefix_from_progress(
        program_name="Kỹ thuật Môi trường",
        student_class="MT24TN01",
        registered_d1={"EN2001": "L01"},
        section_groups=["L01", "TN01"],
    )
    prof_mt = resolve_student_track_profile(
        program_name="Kỹ thuật Môi trường",
        student_class="MT24TN01",
        registered_d1={"EN2001": "L01"},
    )
    assert det_mt["track"] == "CQ" and prof_mt.track == "CQ"
    # Genuine CNTN program name still resolves to CNTN even with L01 D1
    det_cntn = detect_class_prefix_from_progress(
        program_name="Khoa học Máy tính CNTN",
        student_class="MT24TN01",
        registered_d1={"CO2003": "L01"},
        section_groups=["L01", "TN01"],
    )
    assert det_cntn["track"] == "CNTN"

    # 5. PublicSeatCache / _dot_scope_matches / SeatFeedHub.get_hot_pool strict scope isolation
    assert _dot_scope_matches("HK262_D1", "705", "") is False
    assert _dot_scope_matches("HK262_D1", "705", "HK262") is True
    assert _dot_scope_matches("HK262_D1", "HK262_D2", "HK262") is False
    assert _dot_scope_matches("HK262_D1", "HK262_D1", "HK262") is True

    cache = PublicSeatCache()
    cache.ingest(
        SeatSnapshotEvent(
            dot_id="705",
            term="HK252",
            course_code="CO2003",
            sections=(
                PublicSectionSeat(
                    course_code="CO2003",
                    group="L01",
                    registered=10,
                    capacity=50,
                    dot_id="705",
                    term="HK252",
                ),
            ),
        )
    )
    hub = SeatFeedHub(cache=cache)
    hub.register_session("s_hk262", watched_codes={"CO2003"}, dot_id="HK262_D1")
    hot_pool = hub.get_hot_pool(dot_id="")
    assert len(hot_pool) == 1 and hot_pool[0][0] == "CO2003"

    # 6. Parsers room/period token rejection & Calendar HK1 Jan rollover
    assert not _looks_like_group_token("H6-304")
    assert not _looks_like_group_token("B4-201")
    assert not _looks_like_group_token("P2-3")
    assert _looks_like_group_token("L01") and _looks_like_group_token("DTQ01")
    assert _find_monday_of_index0(None, 2, 251).year == 2026
    assert _find_monday_of_index0(None, 36, 251).year == 2025


def test_playwright_audit_remediation_web_and_userscript_e2e(tmp_path: Path) -> None:
    """Real browser E2E: TBA tfoot, P15-16 desktop/mobile, mobile custom-block edit, GPA guard, TM v1.2.6."""
    import threading

    playwright_sync = pytest.importorskip("playwright.sync_api")

    from hcmut_planner.app.server import create_server
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program

    ws = build_demo_workspace_for_program("cse__khoa_hoc_may_tinh__2024", target_semester=5)
    tba_course = WorkspaceCourse(
        code="CO4337",
        name="Đồ án tốt nghiệp (KHMT)",
        credits=4,
        groups=("E.2",),
        canonical_category="graduation",
    )
    # Guarantee deterministic active-only block completion on `management` (earned=0, active=3/3)
    mgmt_codes = {c.code for c in ws.courses if c.canonical_category == "management"} | {
        "IM1013",
        "IM1023",
        "IM1025",
        "IM1031",
    }
    filtered_grades = tuple(g for g in ws.grades if g.code not in mgmt_codes)
    active_with_mgmt = tuple(dict.fromkeys((*ws.active, "IM1023")))
    ws_with_tba = ws.model_copy(
        update={
            "courses": (*ws.courses, tba_course),
            "grades": filtered_grades,
            "active": active_with_mgmt,
            "registered_d1": {**ws.registered_d1, "CO4337": "L01"},
        }
    )
    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws_with_tba, save_cache=False)
    state.run_solve(state.last_filter)
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    userscript = (WEB_DIR / "bkplan-dkmh-highlighter.user.js").read_text(encoding="utf-8")

    try:
        with playwright_sync.sync_playwright() as p:
            browser = None
            for launch_kw in (
                {"channel": "msedge", "headless": True},
                {"channel": "chrome", "headless": True},
                {"headless": True},
            ):
                try:
                    browser = p.chromium.launch(**launch_kw)
                    break
                except (playwright_sync.Error, OSError):
                    continue
            if browser is None:
                pytest.skip("No Chromium/Edge executable available")

            # Part 1: BK Plan Web App desktop + mobile QA
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            console_errs: list[str] = []
            page_errs: list[str] = []
            page.on(
                "console",
                lambda m: console_errs.append(m.text) if m.type == "error" else None,
            )
            page.on("pageerror", lambda e: page_errs.append(str(e)))
            page.goto(base_url, wait_until="networkidle")
            page.wait_for_selector("#timetableGrid tbody tr", timeout=15000)

            # TBA <tfoot> present
            tfoot = page.locator("#timetableGrid tfoot tr.tt-tba-row")
            assert tfoot.count() == 1 and "CO4337" in tfoot.inner_text()

            # Period 15-16 custom block saves and renders on desktop & mobile
            page.click("#btnAddCustomBlock")
            page.wait_for_selector("#customBlockModal:not([hidden])", timeout=5000)
            page.fill("#cbTitle", "Lớp tối P15-16")
            page.select_option("#cbDay", "4")
            page.select_option("#cbStartPeriod", "15")
            page.select_option("#cbEndPeriod", "16")
            page.click("#btnCbSave")
            page.wait_for_timeout(700)
            tt_text = page.locator("#timetableGrid").inner_text()
            assert "20:00" in tt_text and "21:00" in tt_text and "Lớp tối P15-16" in tt_text

            # Mobile 390x844: custom block renders & clicking opens edit modal with 0 overflow
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(400)
            cb_card = page.locator("#mobileAgendaList [data-custom-block-id]").first
            assert cb_card.count() == 1 and "Lớp tối P15-16" in cb_card.inner_text()
            cb_card.click()
            page.wait_for_selector("#customBlockModal:not([hidden])", timeout=5000)
            assert page.locator("#cbTitle").input_value() == "Lớp tối P15-16"
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            assert (
                page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth") == 0
            )

            # GPA custom course rejects non-GPA PE1003
            page.set_viewport_size({"width": 1366, "height": 768})
            page.wait_for_timeout(200)
            page.click("#btnTabGpa")
            page.wait_for_timeout(400)
            page.click("#btnAddCustomGpaCourse")
            page.wait_for_selector("#gpaCustomCourseModal:not([hidden])", timeout=5000)
            page.fill("#inpGpaCustomName", "Thể chất 1")
            page.fill("#inpGpaCustomCode", "PE1003")
            page.fill("#inpGpaCustomCredits", "2")
            page.click("#gpaCustomCourseForm button[type='submit']")
            page.wait_for_timeout(300)
            assert not page.locator("#gpaCustomCourseModal").is_hidden()
            assert "không tính vào GPA" in page.locator("#gpaCustomModalErr").inner_text()
            assert console_errs == [] and page_errs == []

            # Export PNG modal displays honest native pixel dimensions (no false "PNG 2× Retina")
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            page.click("#btnModePlanner")
            page.wait_for_timeout(200)
            page.click("#btnExportMenu")
            page.wait_for_timeout(150)
            page.click("#btnOpenExportPng")
            page.wait_for_selector("#exportPngModal:not([hidden])", timeout=5000)
            png_meta = page.locator("#pngPreviewMeta").inner_text()
            assert "1920 × 1080 px · PNG" in png_meta and "Retina" not in png_meta
            page.keyboard.press("Escape")

            # BKalendar #calPreviewList click on GG ↗ link with data-has-exdate='1' fires EXDATE toast
            page.evaluate(
                """() => {
                  const listEl = document.getElementById("calPreviewList");
                  listEl.hidden = false;
                  listEl.innerHTML =
                    '<a class="btn btn-ghost btn-xs cal-ev-gg-btn" href="#noop" ' +
                    'data-has-exdate="1">GG ↗</a>';
                  const a = listEl.querySelector("a.cal-ev-gg-btn");
                  a.addEventListener("click", (ev) => ev.preventDefault());
                  a.click();
                }"""
            )
            page.wait_for_function(
                '() => (document.getElementById("toastRegion")?.innerText || "").includes("EXDATE")',
                timeout=5000,
            )
            toast_text = page.locator("#toastRegion").inner_text()
            assert "EXDATE" in toast_text
            assert console_errs == [] and page_errs == []
            page.wait_for_timeout(150)

            # Compare Plans modal displays week labels on diff slots
            cmp_btn = page.locator("#btnComparePlans")
            assert cmp_btn.is_visible() and not cmp_btn.is_disabled()
            cmp_btn.click()
            page.wait_for_selector("#comparePlansModal:not([hidden])", timeout=5000)
            diff_txt = page.locator("#cmpDiffGrid").inner_text()
            assert re.search(r"T\d", diff_txt), (
                f"Expected week label in #cmpDiffGrid, got: {diff_txt[:240]}"
            )
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Roadmap: active-only completion shows "Đủ sau khi qua môn kỳ này" (not "✓ Đủ chuẩn khối")
            page.click("#btnTabRoadmap")
            page.wait_for_selector(".rm-block-card[data-roadmap-block='management']", timeout=8000)
            mgmt_card = page.locator(".rm-block-card[data-roadmap-block='management']").first
            assert "is-complete" not in (mgmt_card.get_attribute("class") or "")
            mgmt_card.click()
            page.wait_for_selector("#rmBlockDetailPanel", timeout=5000)
            panel_txt = page.locator("#rmBlockDetailPanel").inner_text()
            assert "Đủ sau khi qua môn kỳ này" in panel_txt
            assert "✓ Đủ chuẩn khối" not in panel_txt
            assert console_errs == [] and page_errs == []

            # Part 2: Tampermonkey v1.2.6 live DOM AJAX drop_d1 + search button + write guard
            tm_page = browser.new_page()
            tm_errs: list[str] = []
            tm_page.on("pageerror", lambda e: tm_errs.append(str(e)))
            tm_page.route(
                "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
                lambda route: route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body=(
                        "<!doctype html><html><body>"
                        '<div class="input-group">'
                        '<input id="txtMSMH" type="text"/>'
                        '<span class="input-group-btn"><button id="btnSearch" type="button" '
                        'onclick="window.__searchClicked=(window.__searchClicked||0)+1;">'
                        "Tìm môn đăng ký</button></span></div>"
                        '<div class="panel panel-default">'
                        '<div class="panel-heading"><h4 class="panel-title">Danh sách môn học đã đăng ký</h4></div>'
                        '<div id="ketQuaDangKy" class="panel-body"></div>'
                        "</div></body></html>"
                    ),
                ),
            )
            tm_page.goto(
                "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
                wait_until="domcontentloaded",
            )
            tm_page.add_script_tag(content=userscript)
            tm_page.wait_for_selector("#bkplan-tm-hud .bkplan-tm-textarea")
            payload = json.dumps(
                {
                    "version": 1,
                    "source": "plan",
                    "plan_label": "Phương án #1",
                    "dot_code": "HK262_D2",
                    "targets": [
                        {
                            "step": "Bước 1",
                            "action": "drop_d1",
                            "code": "CO2003",
                            "name": "CTDL",
                            "from_group": "L01",
                            "to_group": "",
                        },
                        {
                            "step": "Bước 2",
                            "action": "new",
                            "code": "CO2039",
                            "name": "LTNC",
                            "from_group": "",
                            "to_group": "L02",
                        },
                    ],
                }
            )
            tm_page.fill("#bkplan-tm-hud .bkplan-tm-textarea", payload)
            tm_page.click("#bkplan-tm-hud .bkplan-tm-btn-primary")
            tm_page.wait_for_timeout(350)
            first_cls = (
                tm_page.locator("#bkplan-tm-hud .bkplan-tm-item").first.get_attribute("class") or ""
            )
            assert "is-done" not in first_cls

            tm_page.locator("#bkplan-tm-hud .bkplan-tm-find-btn").last.click()
            tm_page.wait_for_timeout(350)
            assert tm_page.evaluate("() => window.__searchClicked || 0") == 1
            assert tm_page.locator("#txtMSMH").input_value() == "CO2039"

            tm_page.evaluate(
                """() => {
                  document.getElementById("ketQuaDangKy").innerHTML =
                    '<div class="panel panel-info"><div class="panel-heading"><div class="panel-title">CO2003 - CTDL</div></div>' +
                    '<div class="panel-body"><table><tr><td>L01</td><td>3</td></tr></table></div></div>';
                }"""
            )
            tm_page.wait_for_timeout(350)
            assert "is-done" not in (
                tm_page.locator("#bkplan-tm-hud .bkplan-tm-item").first.get_attribute("class") or ""
            )
            tm_page.evaluate(
                '() => { document.getElementById("ketQuaDangKy").innerHTML = "<p>Chưa đăng ký môn học nào</p>"; }'
            )
            tm_page.wait_for_selector("#bkplan-tm-hud .bkplan-tm-item.is-done", timeout=5000)
            assert "is-done" in (
                tm_page.locator("#bkplan-tm-hud .bkplan-tm-item").first.get_attribute("class") or ""
            )
            assert tm_errs == []
            browser.close()
    finally:
        server.shutdown()


def test_c12_reconcile_enrichment_grade_tctl_ssot_and_gpa_sentinels() -> None:
    """C12 + H7 + H14: reconcile_earned_credits(0, 68), enrichment Grade/TCTL SSOT, GPA sentinel SSOT."""
    from hcmut_planner.mybk.enrichment import _prepare_course_enrichment
    from hcmut_planner.rules.academic import reconcile_earned_credits

    # 1. C12: reconcile_earned_credits reconciles active-term 0 header when computed_earned > 0
    rec_val, rec_note = reconcile_earned_credits(0, 68, total_courses=45)
    assert rec_val == 68 and rec_note is not None
    assert reconcile_earned_credits(0, 0, total_courses=10) == (0, None)
    assert reconcile_earned_credits(None, 42) == (42, None)
    assert reconcile_earned_credits(80, 40, total_courses=50)[0] == 40

    # 2. C12 + H14: _prepare_course_enrichment delegates grade & TCTL parsing to domain/grade & academic SSOT
    courses_low_tctl = {
        "CO1005": WorkspaceCourse(code="CO1005", name="Nhập môn Điện toán", credits=3),
        "EE1005": WorkspaceCourse(code="EE1005", name="Mạch điện", credits=3),
        "ME1005": WorkspaceCourse(code="ME1005", name="Vẽ kỹ thuật", credits=3),
        "CH1005": WorkspaceCourse(code="CH1005", name="Hóa đại cương", credits=3),
        "MT1003": WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4),
        "MT1005": WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4),
        "IM3001": WorkspaceCourse(
            code="IM3001", name="Quản trị kinh doanh", credits=3, canonical_category="management"
        ),
        "LA3021": WorkspaceCourse(
            code="LA3021", name="Tiếng Pháp 3", credits=2, canonical_category="foreign_lang"
        ),
        "CO3005": WorkspaceCourse(code="CO3005", name="Nguyên lý ngôn ngữ lập trình", credits=4),
        "ME5001": WorkspaceCourse(code="ME5001", name="Chuyên đề Cơ khí cao học", credits=3),
    }
    # Numeric MyBK sentinels (13.0/15.0/17.0/20.0) with letter=None MUST NOT count as passed!
    enr_low = _prepare_course_enrichment(
        ctdt_data={
            "program_name": "Synthetic Multi-Faculty Program",
            "student_class": "CK25L01",
            "earned_credits": 0,
            "courses": courses_low_tctl,
            "grades": {
                "CO1005": Grade.model_construct(code="CO1005", letter=None, score=12.0),  # MT
                "EE1005": Grade.model_construct(code="EE1005", letter=None, score=21.0),  # DT
                "ME1005": Grade.model_construct(code="ME1005", letter=None, score=13.0),  # ungraded
                "CH1005": Grade.model_construct(code="CH1005", letter=None, score=15.0),  # CH
                "MT1003": Grade.model_construct(code="MT1003", letter=None, score=17.0),  # RT
                "MT1005": Grade.model_construct(code="MT1005", letter=None, score=20.0),  # sentinel
            },
        },
        tkb_data={"active": [], "active_courses": {}, "detected_prefix": "L"},
        registered_d1={},
        enrichment={},
    )
    wanted_low = enr_low["wanted_codes"]
    # Passed exempt 12.0/21.0 are excluded (not improvable); sentinels 13/15/17/20 stay wanted!
    assert "CO1005" not in wanted_low and "EE1005" not in wanted_low
    assert {"ME1005", "CH1005", "MT1003", "MT1005"}.issubset(wanted_low)
    # H14 TCTL SSOT: IM3001 (B23) & LA3021 (LA*) are NEVER pruned at 6 TCTL; CO3005 & ME5001 ARE pruned!
    assert "IM3001" in wanted_low and "LA3021" in wanted_low
    assert "CO3005" not in wanted_low and "ME5001" not in wanted_low

    # C12 active-term header=0 with 68 TC of real passed grades reconciles to 68 -> unlocks 3xxx, still gates 5xxx!
    passed_courses = {
        f"XX10{i:02d}": WorkspaceCourse(code=f"XX10{i:02d}", name=f"Môn nền {i}", credits=4)
        for i in range(17)
    }
    passed_grades = {code: Grade(code=code, letter="A", score=8.8) for code in passed_courses}
    enr_68 = _prepare_course_enrichment(
        ctdt_data={
            "program_name": "Synthetic 68TC Program",
            "student_class": "CO23L01",
            "earned_credits": 0,
            "courses": {
                **passed_courses,
                "XX3005": WorkspaceCourse(code="XX3005", name="Môn chuyên ngành năm 3", credits=4),
                "XX5013": WorkspaceCourse(code="XX5013", name="Chuyên đề nâng cao 5xxx", credits=3),
            },
            "grades": passed_grades,
        },
        tkb_data={"active": [], "active_courses": {}, "detected_prefix": "L"},
        registered_d1={},
        enrichment={},
    )
    assert "XX3005" in enr_68["wanted_codes"]  # 68 >= 55 -> 3xxx unlocked!
    assert "XX5013" not in enr_68["wanted_codes"]  # 68 < 85 -> 5xxx gated!

    # 3. H7: build_gpa_workspace_summary normalizes numeric MyBK sentinels via domain/grade SSOT
    ws_sentinels = WorkspaceData(
        term="HK262",
        earned_credits=0,
        courses=(
            WorkspaceCourse(code="CO1005", name="Môn thật B", credits=3),
            WorkspaceCourse(code="LA1003", name="Anh văn 1 (12=MT)", credits=2),
            WorkspaceCourse(code="LA1005", name="Anh văn 2 (21=DT)", credits=2),
            WorkspaceCourse(code="CO2003", name="Rút môn (17=RT)", credits=4),
            WorkspaceCourse(code="CO2013", name="Sentinel 13", credits=4),
            WorkspaceCourse(code="CO2017", name="Sentinel 15", credits=3),
            WorkspaceCourse(code="CO2039", name="Sentinel 20", credits=3),
            WorkspaceCourse(code="EE2003", name="Cấm thi CT+13", credits=3),
        ),
    ).model_copy(
        update={
            "grades": (
                Grade.model_construct(code="CO1005", letter=None, score=7.5),
                Grade.model_construct(code="LA1003", letter=None, score=12.0),
                Grade.model_construct(code="LA1005", letter=None, score=21.0),
                Grade.model_construct(code="CO2003", letter=None, score=17.0),
                Grade.model_construct(code="CO2013", letter=None, score=13.0),
                Grade.model_construct(code="CO2017", letter=None, score=15.0),
                Grade.model_construct(code="CO2039", letter=None, score=20.0),
                Grade.model_construct(code="EE2003", letter="CT", score=13.0),
            ),
        }
    )
    gpa_sum = build_gpa_workspace_summary(ws_sentinels)
    by_code = {row["code"]: row for row in gpa_sum["graded_courses"]}
    assert by_code["CO1005"]["letter"] == "B" and by_code["CO1005"]["gpa4"] == 3.0
    assert by_code["LA1003"]["letter"] == "MT" and by_code["LA1003"]["gpa_status"] == "exempt"
    assert by_code["LA1005"]["letter"] == "DT" and by_code["LA1005"]["gpa_status"] == "exempt"
    assert by_code["CO2003"]["letter"] == "RT" and by_code["CO2003"]["gpa_status"] == "withdrawn"
    assert by_code["EE2003"]["gpa_status"] == "failed_non_gpa" and by_code["EE2003"]["score"] == 0.0
    # 13.0, 15.0, 20.0 MUST NOT turn into A+ (4.0)!
    for skipped_code in ("CO2013", "CO2017", "CO2039"):
        assert skipped_code not in by_code
    assert gpa_sum["current"]["gpa_credits"] == 3
    assert gpa_sum["current"]["computed_gpa_4"] == 3.0
    # Reconciled earned credits = 3 (CO1005) + 2 (MT) + 2 (DT) = 7 (header was 0)
    assert gpa_sum["current"]["earned_credits"] == 7


def test_h15_observer_struts_prime_dynamic_hocky_and_security_gates() -> None:
    """H15 + P2 security: Observer primes GET /dkmh/home.action & discovers hocKyId dynamically; blocks arbitrary external static GET."""
    from hcmut_planner.mybk.seat_radar import EphemeralObserverPoller, SeatFeedHub
    from hcmut_planner.mybk.security import (
        OBSERVER_ALLOWED_DKMH_GET,
        OBSERVER_ALLOWED_DKMH_POST,
        is_allowed_observer_request,
        is_request_allowed_readonly,
    )

    # 1. Observer allowlist preserves 3 strict POST actions + non-PII GET /dkmh/home.action only
    assert len(OBSERVER_ALLOWED_DKMH_POST) == 3
    assert OBSERVER_ALLOWED_DKMH_GET == frozenset({"/dkmh/home.action"})
    assert is_allowed_observer_request("GET", "https://mybk.hcmut.edu.vn/dkmh/home.action") is True
    assert (
        is_allowed_observer_request("POST", "https://mybk.hcmut.edu.vn/dkmh/home.action") is False
    )
    assert (
        is_allowed_observer_request("GET", "https://mybk.hcmut.edu.vn/dkmh/ketQuaDangKyView.action")
        is False
    )
    assert (
        is_allowed_observer_request(
            "POST", "https://mybk.hcmut.edu.vn/dkmh/ketQuaDangKyView.action"
        )
        is False
    )
    assert (
        is_allowed_observer_request("GET", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action")
        is False
    )

    # 2. P2 security.py: block arbitrary third-party hosts even for .js/.css/.png; allow Google Fonts & *.hcmut.edu.vn static
    assert is_request_allowed_readonly("GET", "https://evil.example/payload.js") is False
    assert is_request_allowed_readonly("GET", "https://attacker.com/exfil.png?secret=1") is False
    assert is_request_allowed_readonly("GET", "https://evil-hcmut.edu.vn/app.css") is False
    assert (
        is_request_allowed_readonly("GET", "https://fonts.googleapis.com/css2?family=Inter") is True
    )
    assert is_request_allowed_readonly("GET", "https://fonts.gstatic.com/s/inter/v1.woff2") is True
    assert is_request_allowed_readonly("GET", "https://cdn.hcmut.edu.vn/static/app.css") is True

    # 3. Cold-start observer without dot_id or hoc_ky_id primes GET /dkmh/home.action & discovers hocKyId=745
    now_t = [1000.0]
    hub = SeatFeedHub(clock=lambda: now_t[0])
    hub.register_session("s_cold", ["CO2039"])
    seen_calls: list[tuple[str, dict[str, str]]] = []
    fail_first_dot = [True]

    def _dynamic_fetch(url: str, form: dict[str, str], _cookie: str) -> tuple[int, str, str, float]:
        seen_calls.append((url, dict(form)))
        if url.endswith("/dkmh/home.action"):
            return (
                200,
                "",
                "<html><tr onclick='getDanhSachDotDK(this, 745)'><td>HK271</td></tr></html>",
                0.15,
            )
        if url.endswith("getDanhSachDotDK.action"):
            assert form.get("hocKyId") == "745", f"Expected dynamic hocKyId=745, got {form}"
            if fail_first_dot[0]:
                fail_first_dot[0] = False
                return 503, "", "Temporarily overloaded", 0.2
            return (
                200,
                "",
                (
                    "<table><tr onclick=\"getLichDangKyByDotDKId(this, 555, 945, true, '')\">"
                    "<td>HK271_D1</td><td>Đang mở</td></tr></table>"
                ),
                0.15,
            )
        if url.endswith("searchMonHocDangKy.action"):
            assert form.get("dotDKId") == "945"
            return (
                200,
                "",
                '<tr onclick="getThongTinNhomLopMonHoc(this, 8888)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                0.15,
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return (
                200,
                "",
                (
                    "<table class='gridTable'><tbody>"
                    "<tr><td>L01</td><td>45/50</td><td>V</td><td></td><td></td><td></td><td></td><td>Đăng ký</td></tr>"
                    "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-101</td><td>CS2</td><td>12345</td></tr></table></td></tr>"
                    "</tbody></table>"
                ),
                0.15,
            )
        return 500, "", "unexpected", 0.1

    obs = EphemeralObserverPoller(
        hub,
        clock=lambda: now_t[0],
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=_dynamic_fetch,
    )
    obs.inject_session(
        [{"name": "JSESSIONID", "value": "OBS_COLD", "domain": "mybk.hcmut.edu.vn"}],
        ttl_seconds=3600,
        start_thread=False,
    )
    # First poll: primes /dkmh/home.action (discovers 745), hits 503 on getDanhSachDotDK -> BACKOFF
    assert obs.poll_once() == 0
    assert obs.status_snapshot()["state"] == "BACKOFF"
    # Advance past 15s backoff: retries getDanhSachDotDK with cached hocKyId=745 (NO fallback to 710, NO redundant home GET)
    now_t[0] += 20.0
    assert obs.poll_once() == 1
    home_calls = [u for u, _ in seen_calls if u.endswith("/dkmh/home.action")]
    assert len(home_calls) == 1
    snap = hub.cache.get("CO2039", dot_id="945")
    assert snap is not None and snap.term == "HK271" and snap.sections[0].registered == 45


def test_c9_all_312_full_curricula_quotas_and_zero_pe_defense_spillover() -> None:
    """C9: 0/318 credit-bearing pe/defense/soft_skills_env spillover; 312/312 full curricula in [70%, 135%]."""
    idx = load_catalog_index()
    pids = [
        c["program_id"]
        for fac in idx.get("faculties", [])
        for maj in fac.get("majors", [])
        for c in maj.get("cohorts", [])
    ]
    assert len(pids) == 318
    out_of_range_full: list[tuple[str, int, int, int]] = []
    bad_zero_cat: list[tuple[str, str, str]] = []
    for pid in pids:
        prog = get_program_by_id(pid)
        assert prog is not None
        enr = build_program_enrichment(prog)
        tot = int(enr.get("total_credits") or 0)
        cmap: dict[str, WorkspaceCourse] = {}
        for code, info in (enr.get("courses") or {}).items():
            cr = int(info.get("credits") or 0)
            cat = str(info.get("category") or "")
            if cat in {"pe", "defense", "grad_condition"} and cr > 0:
                bad_zero_cat.append((pid, code, cat))
            cmap[code] = WorkspaceCourse(
                code=code,
                name=str(info.get("name") or code),
                credits=cr,
                groups=tuple(info.get("groups") or ()),
                canonical_category=cat,
                is_mandatory=info.get("mandatory"),
                mandatory_term=info.get("mandatory_term"),
            )
        quotas = compute_canonical_block_quotas(
            enr, cmap, primary_prefixes=enr.get("primary_prefixes") or ()
        )
        qsum = sum(quotas.values())
        if len(cmap) > 15 and tot > 0 and (qsum < tot * 0.70 or qsum > tot * 1.35):
            out_of_range_full.append((pid, qsum, tot, len(cmap)))

    assert bad_zero_cat == [], (
        f"Credit-bearing pe/defense/grad_condition found: {bad_zero_cat[:10]}"
    )
    assert out_of_range_full == [], f"Full curricula out of [70%, 135%]: {out_of_range_full}"


def test_h5_quick_refresh_cross_term_does_not_leak_previous_term_d1() -> None:
    """H5: When Quick Refresh switches terms and ketqua_ok=False, drop stale D1/dates from old term."""
    import io
    from http.client import HTTPMessage
    from urllib.error import HTTPError
    from urllib.request import HTTPCookieProcessor, HTTPSHandler, build_opener
    from urllib.response import addinfourl

    from hcmut_planner.mybk.http_client import (
        ScanProgress,
        _ReadOnlyHttpClient,
        _ReadOnlyRedirectHandler,
    )
    from hcmut_planner.mybk.scanner import _quick_refresh_dkmh_via_http

    def _resp(url: str, body: str) -> addinfourl:
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    class _CrossTermHandler(HTTPSHandler):
        def __init__(self, target_term: str, target_dot: str, hk_id: str) -> None:
            super().__init__()
            self._term = target_term
            self._dot = target_dot
            self._hk_id = hk_id

        def https_open(self, req):  # type: ignore[override]
            url = req.full_url
            if "dangKyMonHocForm.action" in url:
                return _resp(
                    url,
                    f"<table><tr onclick='getDanhSachDotDK(this, {self._hk_id})'><td>{self._term}</td></tr></table>",
                )
            if "getDanhSachDotDK.action" in url:
                return _resp(
                    url,
                    f"<table><tr onclick=\"getLichDangKyByDotDKId(this, 991, 555, true, '')\">"
                    f"<td>{self._dot}</td><td>Đang mở</td></tr></table>",
                )
            if "ketQuaDangKyView.action" in url:
                return _resp(url, "<div>OK</div>")
            if "getLichDangKy.action" in url:
                return _resp(url, "<div></div>")
            if "getDanhSachMonHocDangKy.action" in url:
                return _resp(url, "<table><tr><td>CO2017</td></tr></table>")
            if "getKetQuaDangKy.action" in url:
                raise HTTPError(url, 500, "Server Error", HTTPMessage(), io.BytesIO(b"err"))
            if "searchMonHocDangKy.action" in url:
                return _resp(
                    url,
                    '<tr onclick="getThongTinNhomLopMonHoc(this, 1001)"><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr>',
                )
            if "getThongTinNhomLopMonHoc.action" in url:
                return _resp(
                    url,
                    "<table class='gridTable'>"
                    "<tr><td>L01</td><td>12/40</td><td>V</td><td></td><td></td><td></td><td></td><td>Chọn</td></tr>"
                    "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>1234</td></tr></table></td></tr>"
                    "</table>",
                )
            return _resp(url, "")

    old_ws = WorkspaceData(
        term="HK252",
        dot_dk_name="HK252_D2",
        dot_start="01/01/2026 08:00",
        dot_end="05/01/2026 17:00",
        courses=(WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),),
        sections=(_sec("CO2017", "L01", (_slot(2, 2, 4),), registered=35, capacity=40),),
        registered_d1={"CO2017": "L01"},
    )

    def _run_refresh(target_term: str, target_dot: str, hk_id: str) -> WorkspaceData:
        prog = ScanProgress()
        client = _ReadOnlyHttpClient(
            {"cookies": [{"name": "JSESSIONID", "value": "sid-h5", "domain": "mybk.hcmut.edu.vn"}]},
            prog=prog,
            timeout=5.0,
        )
        client._opener = build_opener(
            HTTPCookieProcessor(client.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _CrossTermHandler(target_term, target_dot, hk_id),
        )
        try:
            return _quick_refresh_dkmh_via_http(
                existing_workspace=old_ws,
                quick_codes=("CO2017",),
                storage_state={
                    "cookies": [
                        {"name": "JSESSIONID", "value": "sid-h5", "domain": "mybk.hcmut.edu.vn"}
                    ]
                },
                target_dot_hint=target_dot,
                client=client,
                prog=prog,
                audit_mode="test",
                emit=lambda _s, _p, _m: None,
            )
        finally:
            client.close()

    # Cross-term (HK252 -> HK261) with ketqua_ok=False MUST drop old registered_d1 & dot dates
    ws_new_term = _run_refresh("HK261", "HK261_D1", "725")
    assert ws_new_term.term == "HK261"
    assert ws_new_term.registered_d1 == {}
    assert ws_new_term.dot_start == "" and ws_new_term.dot_end == ""

    # Same-term same-dot (HK252_D2 -> HK252_D2) with ketqua_ok=False preserves D1 & dot dates
    ws_same_dot = _run_refresh("HK252", "HK252_D2", "710")
    assert ws_same_dot.term == "HK252"
    assert ws_same_dot.registered_d1 == {"CO2017": "L01"}
    assert ws_same_dot.dot_start == "01/01/2026 08:00" and ws_same_dot.dot_end == "05/01/2026 17:00"

    # Same-term DIFFERENT dot (HK252_D2 -> HK252_D3): preserves D1, MUST NOT leak old dot dates!
    ws_diff_dot = _run_refresh("HK252", "HK252_D3", "710")
    assert ws_diff_dot.term == "HK252"
    assert ws_diff_dot.registered_d1 == {"CO2017": "L01"}
    assert ws_diff_dot.dot_start == "" and ws_diff_dot.dot_end == ""


def test_p1_p2_chunked_encoding_docs_agents_and_hygiene(tmp_path: Path) -> None:
    """§2 P1/P2 + §3C Low + AGENTS.md: chunked JSON POST, docs/AGENTS/config/requirements/JS hygiene."""
    import socket

    from hcmut_planner.app.server import create_server

    repo_root = Path(__file__).resolve().parents[1]

    # 1. Static hygiene assertions (AGENTS.md, docs.html, hcmut_requirements.json, config.py, web JS/HTML)
    agents_txt = (repo_root / "AGENTS.md").read_text(encoding="utf-8")
    assert "18 cohesive modules" in agents_txt
    assert "16 cohesive modules" not in agents_txt

    docs_txt = (WEB_DIR / "docs.html").read_text(encoding="utf-8")
    assert "lemmecum" not in docs_txt.lower()
    assert "HK3" in docs_txt and "14 TC" in docs_txt
    assert "EXDATE" in docs_txt

    req_json = json.loads(
        (repo_root / "src" / "hcmut_planner" / "hcmut_requirements.json").read_text(
            encoding="utf-8"
        )
    )
    assert req_json["tracks"]["CNTN"]["prefixes"] == ["TN", "L"]

    cfg_txt = (repo_root / "src" / "hcmut_planner" / "rules" / "config.py").read_text(
        encoding="utf-8"
    )
    assert "hcmut-dkmh-planner-dev" not in cfg_txt

    api_js = (WEB_DIR / "js" / "03_api_and_filters.js").read_text(encoding="utf-8")
    assert '$("stepperMaxD1")' not in api_js

    wp_js = (WEB_DIR / "js" / "14_wallpaper_exporter.js").read_text(encoding="utf-8")
    idx_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert "PNG 2× Retina" not in wp_js
    assert "PNG 2× Retina" not in idx_html

    # 2. HTTP Transfer-Encoding: chunked JSON handling & smuggling / size guards
    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _raw_http(req_bytes: bytes) -> tuple[int, str]:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(req_bytes)
            chunks: list[bytes] = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
            raw = b"".join(chunks).decode("utf-8", errors="replace")
            head, _, body = raw.partition("\r\n\r\n")
            status_line = head.splitlines()[0] if head else "HTTP/1.1 0"
            return int(status_line.split()[1]), body

    try:
        csrf = state.csrf_token
        load_bytes = json.dumps({"source": "demo"}).encode("utf-8")
        req_load = (
            f"POST /api/workspace/load HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(load_bytes)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii") + load_bytes
        st_load, body_load = _raw_http(req_load)
        assert st_load == 200, f"Demo load failed with {st_load}: {body_load}"

        payload_bytes = json.dumps(
            {"rank_mode": "balanced", "min_credits": 14, "max_credits": 18}
        ).encode("utf-8")
        # Split across two valid HTTP chunks (with chunk extension on chunk #1)
        part1, part2 = payload_bytes[:12], payload_bytes[12:]
        chunked_wire = (
            f"{len(part1):x};ext=1\r\n".encode("ascii")
            + part1
            + b"\r\n"
            + f"{len(part2):x}\r\n".encode("ascii")
            + part2
            + b"\r\n0\r\n\r\n"
        )
        req_ok = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Content-Type: application/json\r\n"
            f"Transfer-Encoding: chunked\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii") + chunked_wire
        st_ok, body_ok = _raw_http(req_ok)
        assert st_ok == 200, f"Chunked POST failed with {st_ok}: {body_ok}"
        parsed_ok = json.loads(body_ok)
        assert parsed_ok.get("ok") is True and parsed_ok.get("filter", {}).get("max_credits") == 18

        # CL + TE smuggling attempt -> 400
        req_smuggle = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Content-Length: 2\r\n"
            f"Transfer-Encoding: chunked\r\n"
            f"Connection: close\r\n\r\n0\r\n\r\n"
        ).encode("ascii")
        st_smuggle, _ = _raw_http(req_smuggle)
        assert st_smuggle == 400

        # Malformed / non-RFC chunk sizes -> 400
        for bad_size in ("ZZZZ", "0x2", "+2"):
            req_bad = (
                f"POST /api/solve HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Origin: http://127.0.0.1:{port}\r\n"
                f"X-CSRF-Token: {csrf}\r\n"
                f"Transfer-Encoding: chunked\r\n"
                f"Connection: close\r\n\r\n{bad_size}\r\n{{}}\r\n0\r\n\r\n"
            ).encode("ascii")
            st_bad, _ = _raw_http(req_bad)
            assert st_bad == 400, f"Expected 400 for chunk size {bad_size!r}, got {st_bad}"

        # Oversized chunked body (> 2 MB declared chunk size) -> 413
        req_big = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Transfer-Encoding: chunked\r\n"
            f"Connection: close\r\n\r\n300000\r\n"
        ).encode("ascii")
        st_big, _ = _raw_http(req_big)
        assert st_big == 413

        def _raw_http_halfclose(req_bytes: bytes) -> tuple[int, str]:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                try:
                    sock.sendall(req_bytes)
                    sock.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                chunks: list[bytes] = []
                while True:
                    try:
                        data = sock.recv(4096)
                    except OSError:
                        break
                    if not data:
                        break
                    chunks.append(data)
                raw = b"".join(chunks).decode("utf-8", errors="replace")
                head, _, body = raw.partition("\r\n\r\n")
                status_line = head.splitlines()[0] if head else "HTTP/1.1 0"
                return int(status_line.split()[1]), body

        # RFC 9112 chunked edge cases: valid multi-line trailers -> 200; abrupt EOF / bare LF -> 400
        req_trailers_ok = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Transfer-Encoding: chunked\r\n"
            f"Connection: close\r\n\r\n2\r\n{{}}\r\n0\r\nX-Trailer-1: a\r\nX-Trailer-2: b\r\n\r\n"
        ).encode("ascii")
        st_tr_ok, _ = _raw_http_halfclose(req_trailers_ok)
        assert st_tr_ok == 200

        for label, wire_bad in (
            ("eof_after_zero", b"2\r\n{}\r\n0\r\n"),
            ("unterminated_trailer", b"2\r\n{}\r\n0\r\nX-Trailer: val"),
            ("bare_lf", b"2\n{}\n0\n\n"),
            ("stray_cr_in_size", b"2\r\r\n{}\r\n0\r\n\r\n"),
        ):
            req_b = (
                f"POST /api/solve HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Origin: http://127.0.0.1:{port}\r\n"
                f"X-CSRF-Token: {csrf}\r\n"
                f"Transfer-Encoding: chunked\r\n"
                f"Connection: close\r\n\r\n"
            ).encode("ascii") + wire_bad
            st_b, _ = _raw_http_halfclose(req_b)
            assert st_b == 400, f"Expected 400 for {label}, got {st_b}"

        # Cumulative multi-chunk body exceeding MAX_JSON_BODY_BYTES (4 x 600 KB = 2.4 MB) -> 413
        big_part = b"a" * (600 * 1024)
        multi_chunk_wire = (
            (f"{len(big_part):x}\r\n".encode("ascii") + big_part + b"\r\n") * 4
        ) + b"0\r\n\r\n"
        req_cum_big = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Transfer-Encoding: chunked\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii") + multi_chunk_wire
        st_cum_big, _ = _raw_http_halfclose(req_cum_big)
        assert st_cum_big == 413

        # Content-Length edge cases: truncated -> 400, leading zeros -> 200, >16 significant digits -> 413,
        # empty TE + CL -> 400, empty duplicate CL -> 400, conflicting duplicate CL -> 400
        req_trunc_cl = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Content-Length: 100\r\n"
            f"Connection: close\r\n\r\n{{}}"
        ).encode("ascii")
        assert _raw_http_halfclose(req_trunc_cl)[0] == 400

        req_leadzero_cl = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Content-Length: 00000000000000000002\r\n"
            f"Connection: close\r\n\r\n{{}}"
        ).encode("ascii")
        assert _raw_http_halfclose(req_leadzero_cl)[0] == 200

        req_huge_cl = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: {csrf}\r\n"
            f"Content-Length: 99999999999999999\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        assert _raw_http_halfclose(req_huge_cl)[0] == 413

        for bad_hdr_label, hdr_lines in (
            ("empty_te_with_cl", "Transfer-Encoding: \r\nContent-Length: 2\r\n"),
            ("empty_dup_cl", "Content-Length: \r\nContent-Length: 2\r\n"),
            ("conflicting_dup_cl", "Content-Length: 2\r\nContent-Length: 4\r\n"),
            ("trailing_comma_te", "Transfer-Encoding: chunked,\r\n"),
        ):
            req_hdr = (
                f"POST /api/solve HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Origin: http://127.0.0.1:{port}\r\n"
                f"X-CSRF-Token: {csrf}\r\n"
                f"{hdr_lines}"
                f"Connection: close\r\n\r\n{{}}"
            ).encode("ascii")
            st_hdr, _ = _raw_http_halfclose(req_hdr)
            assert st_hdr == 400, f"Expected 400 for {bad_hdr_label}, got {st_hdr}"

        # Error-path _drain_small_body_or_close survives >4300-digit CL & empty TE without crashing
        req_drain_huge = (
            f"POST /api/solve HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"X-CSRF-Token: invalid-token\r\n"
            f"Content-Length: {'9' * 5000}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        assert _raw_http_halfclose(req_drain_huge)[0] == 403
    finally:
        server.shutdown()


def test_review_round2_observer_edge_cases_gpa_non_gpa_retakes_and_cntn_spillover() -> None:
    """Verify observer priming failures, multi-semester term sync, GPA CT/VT multi-attempt retakes & CNTN D.3 spillover."""
    from hcmut_planner.domain.models import PublicSectionSeat
    from hcmut_planner.mybk.seat_radar import EphemeralObserverPoller, SeatFeedHub
    from hcmut_planner.rules.gpa import build_gpa_workspace_summary

    # 1. Observer: GET /dkmh/home.action CAS 302 revokes & wipes cookies immediately
    now1 = [1000.0]
    hub1 = SeatFeedHub(clock=lambda: now1[0])
    hub1.register_session("s_cas", ["CO2039"])
    obs_cas = EphemeralObserverPoller(
        hub1,
        clock=lambda: now1[0],
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=lambda _u, _f, _c: (302, "https://sso.hcmut.edu.vn/cas/login", "", 0.05),
    )
    obs_cas.inject_session(
        [{"name": "JSESSIONID", "value": "CAS_WIPE", "domain": "mybk.hcmut.edu.vn"}],
        start_thread=False,
    )
    assert obs_cas.poll_once() == 0
    assert obs_cas.status_snapshot()["state"] == "PAUSED"
    assert obs_cas.has_active_cookies() is False

    # 2. Observer: non-200 (404) on /dkmh/home.action MUST NOT set _struts_primed=True; retries home after backoff
    now2 = [1000.0]
    hub2 = SeatFeedHub(clock=lambda: now2[0])
    hub2.register_session("s_404", ["CO2039"])
    home_attempts = [0]
    dot_hks_seen: list[str] = []

    def _fetch_404_then_ok(url: str, form: dict[str, str], _c: str) -> tuple[int, str, str, float]:
        if url.endswith("/dkmh/home.action"):
            home_attempts[0] += 1
            if home_attempts[0] == 1:
                return 404, "", "Not Found", 0.05
            return 200, "", "<html><body>No hocKyId here</body></html>", 0.05
        if url.endswith("getDanhSachDotDK.action"):
            dot_hks_seen.append(str(form.get("hocKyId") or ""))
            return 200, "", "", 0.05
        return 500, "", "", 0.05

    obs_404 = EphemeralObserverPoller(
        hub2,
        clock=lambda: now2[0],
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=_fetch_404_then_ok,
    )
    obs_404.inject_session(
        [{"name": "JSESSIONID", "value": "RETRY_404", "domain": "mybk.hcmut.edu.vn"}],
        start_thread=False,
    )
    assert obs_404.poll_once() == 0
    assert obs_404.status_snapshot()["state"] == "BACKOFF"
    assert obs_404._struts_primed is False
    assert dot_hks_seen == []
    # After backoff, retries /dkmh/home.action (200 with 0 hocKyId -> falls back to ["710"])
    now2[0] += 20.0
    assert obs_404.poll_once() == 0
    assert home_attempts[0] == 2
    assert obs_404._struts_primed is True
    assert dot_hks_seen == ["710"]

    # 3. Observer: term_hint=HK271 (closed) -> falls through to HK272 (open) -> updates obs._term & snapshot term to HK272!
    now3 = [1000.0]
    hub3 = SeatFeedHub(clock=lambda: now3[0])
    hub3.register_session("s_multi", ["CO2039"])

    def _fetch_multi_sem(url: str, form: dict[str, str], _c: str) -> tuple[int, str, str, float]:
        if url.endswith("/dkmh/home.action"):
            return (
                200,
                "",
                (
                    "<table>"
                    "<tr onclick='getDanhSachDotDK(this, 750)'><td>HK272</td></tr>"
                    "<tr onclick='getDanhSachDotDK(this, 745)'><td>HK271</td></tr>"
                    "</table>"
                ),
                0.05,
            )
        if url.endswith("getDanhSachDotDK.action"):
            if form.get("hocKyId") == "745":
                return (
                    200,
                    "",
                    (
                        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 10, 945, true, 'Closed')\">"
                        "<td>HK271_D1</td><td>Đã đóng</td></tr></table>"
                    ),
                    0.05,
                )
            return (
                200,
                "",
                (
                    "<table><tr onclick=\"getLichDangKyByDotDKId(this, 11, 950, false, '')\">"
                    "<td>HK272_D1</td><td>Đang mở</td></tr></table>"
                ),
                0.05,
            )
        if url.endswith("searchMonHocDangKy.action"):
            return (
                200,
                "",
                '<tr onclick="getThongTinNhomLopMonHoc(this, 7777)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                0.05,
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return (
                200,
                "",
                (
                    "<table class='gridTable'><tbody>"
                    "<tr><td>L01</td><td>20/50</td><td>V</td><td></td><td></td><td></td><td></td><td>Đăng ký</td></tr>"
                    "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-101</td><td>CS2</td><td>12345</td></tr></table></td></tr>"
                    "</tbody></table>"
                ),
                0.05,
            )
        return 500, "", "", 0.05

    obs_multi = EphemeralObserverPoller(
        hub3,
        clock=lambda: now3[0],
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=_fetch_multi_sem,
    )
    obs_multi.inject_session(
        [{"name": "JSESSIONID", "value": "MULTI_SEM", "domain": "mybk.hcmut.edu.vn"}],
        term="HK271",
        start_thread=False,
    )
    assert obs_multi.poll_once() == 1
    snap_multi = hub3.cache.get("CO2039", dot_id="950")
    assert snap_multi is not None and snap_multi.term == "HK272"
    assert obs_multi._term == "HK272"

    # 4. Observer: fallback dot_code='HK_745' resolves 'HK271' from semester_map (never corrupts to 'HK')
    now4 = [1000.0]
    hub4 = SeatFeedHub(clock=lambda: now4[0])
    hub4.register_session("s_fb", ["CO2039"])

    def _fetch_fallback_dot(url: str, form: dict[str, str], _c: str) -> tuple[int, str, str, float]:
        if url.endswith("/dkmh/home.action"):
            return (
                200,
                "",
                "<table><tr onclick='getDanhSachDotDK(this, 745)'><td>HK271</td></tr></table>",
                0.05,
            )
        if url.endswith("getDanhSachDotDK.action"):
            return (
                200,
                "",
                (
                    "<table><tr onclick=\"getLichDangKyByDotDKId(this, 10, 945, false, '')\">"
                    "<td>Đợt đăng ký chung</td><td>Đang mở</td></tr></table>"
                ),
                0.05,
            )
        if url.endswith("searchMonHocDangKy.action"):
            return (
                200,
                "",
                '<tr onclick="getThongTinNhomLopMonHoc(this, 7777)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                0.05,
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return (
                200,
                "",
                (
                    "<table class='gridTable'><tbody>"
                    "<tr><td>L01</td><td>20/50</td><td>V</td><td></td><td></td><td></td><td></td><td>Đăng ký</td></tr>"
                    "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-101</td><td>CS2</td><td>12345</td></tr></table></td></tr>"
                    "</tbody></table>"
                ),
                0.05,
            )
        return 500, "", "", 0.05

    obs_fb = EphemeralObserverPoller(
        hub4,
        clock=lambda: now4[0],
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=_fetch_fallback_dot,
    )
    obs_fb.inject_session(
        [{"name": "JSESSIONID", "value": "FB_DOT", "domain": "mybk.hcmut.edu.vn"}],
        start_thread=False,
    )
    assert obs_fb.poll_once() == 1
    assert obs_fb._term == "HK271"

    # 5. Observer: cold start with pre-existing crowd_dot STILL primes /dkmh/home.action once
    now5 = [1000.0]
    hub5 = SeatFeedHub(clock=lambda: now5[0])
    hub5.register_session("s_crowd", ["CO2039"])
    hub5.publish_public_sections(
        dot_id="945",
        term="HK271",
        course_code="CO2039",
        sections=(
            PublicSectionSeat(course_code="CO2039", group="L01", registered=10, capacity=50),
        ),
        source="crowd",
    )
    now5[0] += 40.0  # Make crowd snapshot stale so observer polls CO2039
    calls5: list[str] = []

    def _fetch_crowd_prime(url: str, _form: dict[str, str], _c: str) -> tuple[int, str, str, float]:
        calls5.append(url)
        if url.endswith("/dkmh/home.action"):
            return (
                200,
                "",
                "<html><tr onclick='getDanhSachDotDK(this, 745)'><td>HK271</td></tr></html>",
                0.05,
            )
        if url.endswith("searchMonHocDangKy.action"):
            return (
                200,
                "",
                '<tr onclick="getThongTinNhomLopMonHoc(this, 7777)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                0.05,
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return (
                200,
                "",
                (
                    "<table class='gridTable'><tbody>"
                    "<tr><td>L01</td><td>11/50</td><td>V</td><td></td><td></td><td></td><td></td><td>Đăng ký</td></tr>"
                    "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-101</td><td>CS2</td><td>12345</td></tr></table></td></tr>"
                    "</tbody></table>"
                ),
                0.05,
            )
        return 500, "", "", 0.05

    obs_cp = EphemeralObserverPoller(
        hub5,
        clock=lambda: now5[0],
        min_spacing_seconds=0.05,
        crowd_fresh_seconds=35.0,
        sleep_fn=lambda _s: None,
        fetch_fn=_fetch_crowd_prime,
    )
    obs_cp.inject_session(
        [{"name": "JSESSIONID", "value": "CROWD_PRIME", "domain": "mybk.hcmut.edu.vn"}],
        start_thread=False,
    )
    assert obs_cp.poll_once() == 1
    assert calls5[0].endswith("/dkmh/home.action")
    assert not any(u.endswith("getDanhSachDotDK.action") for u in calls5)

    # 6. GPA: CT/VT/KD failed_non_gpa with attempts=2 counts historical retake credits in 5% rule
    ws_ct = WorkspaceData(
        term="HK262",
        courses=(
            WorkspaceCourse(code="EE2003", name="Mạch điện", credits=3),
            WorkspaceCourse(code="CO1005", name="NMĐT", credits=3),
        ),
        active=("EE2003",),
        grades=(
            Grade(code="EE2003", letter="CT", score=None, attempts=2),
            Grade(code="CO1005", letter="B", score=7.5, attempts=1),
        ),
    )
    gsum_ct = build_gpa_workspace_summary(ws_ct)
    ee_row = next(r for r in gsum_ct["graded_courses"] if r["code"] == "EE2003")
    assert ee_row["retake_credits"] == 3
    assert gsum_ct["credit_reconciliation"]["retake_total_credits"] == 6

    # 7. Catalog matcher: CNTN D.3 alphabetic-suffix upper-level spillover classifies as major_core
    synth_prog = {
        "id": "synth__cntn__2025",
        "faculty_id": "cse",
        "faculty": "Khoa KH&KT Máy tính",
        "major": "KHMT CNTN",
        "cohort": "Khóa 2025",
        "cohort_year": 2025,
        "total_credits": 132,
        "primary_prefixes": ["CO"],
        "courses": {
            "CO300A": {"cat": "defense", "m": True, "t": 5, "g": ["S2"], "r": []},
            "ME403A": {"cat": "soft_skills_env", "m": True, "t": 7, "g": ["S2"], "r": []},
        },
        "block_quotas": {},
    }
    enr_cntn = build_program_enrichment(
        synth_prog,
        catalog={
            "courses": {
                "CO300A": {"name": "Chuyên đề CNTN", "credits": 3, "cat": "defense"},
                "ME403A": {
                    "name": "Thiết kế hệ cơ điện tử CNTN",
                    "credits": 3,
                    "cat": "soft_skills_env",
                },
            }
        },
    )
    assert enr_cntn["courses"]["CO300A"]["category"] == "major_core"
    assert enr_cntn["courses"]["ME403A"]["category"] == "major_core"


def test_phase1_bkalendar_dom_id_integrity_and_ci_workflow(tmp_path: Path) -> None:
    """Phase 1: #calPreviewList binds EXDATE toast, DOM ID integrity guard catches dead IDs, CI covers fix/**."""
    import importlib.util

    repo_root = Path(__file__).resolve().parent.parent
    web_dir = repo_root / "src" / "hcmut_planner" / "web"
    bkal_js = (web_dir / "js" / "10_bkalendar.js").read_text(encoding="utf-8")
    assert '$("calEventsList")' not in bkal_js
    assert '$("calPreviewList")?.addEventListener("click"' in bkal_js

    # DOM ID integrity guard in scripts/build_web_bundle.py
    spec = importlib.util.spec_from_file_location(
        "build_web_bundle_p1", repo_root / "scripts" / "build_web_bundle.py"
    )
    assert spec is not None and spec.loader is not None
    bundler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bundler)
    assert bundler.find_missing_dom_ids(web_dir) == []

    # Negative check: synthetic dead DOM IDs in both $() and document.getElementById() must be caught
    fake_web = tmp_path / "web"
    fake_js = fake_web / "js"
    fake_js.mkdir(parents=True)
    (fake_web / "index.html").write_text('<div id="calPreviewList"></div>', encoding="utf-8")
    (fake_js / "01_theme_studio.js").write_text(
        'document.getElementById("calPreviewList");\ndocument.getElementById("deadThemeControl");\n',
        encoding="utf-8",
    )
    (fake_js / "10_bkalendar.js").write_text(
        '$("calPreviewList")?.click();\n$("calEventsList")?.addEventListener("click", () => {});\n',
        encoding="utf-8",
    )
    missing = bundler.find_missing_dom_ids(fake_web, fake_js)
    assert missing == [
        ("01_theme_studio.js", 2, "deadThemeControl"),
        ("10_bkalendar.js", 2, "calEventsList"),
    ]

    # CI workflow covers fix/** branches, bundle check, scripts ruff, and node --check
    ci_yml = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert '"fix/**"' in ci_yml
    assert "scripts/build_web_bundle.py --check" in ci_yml
    assert "node --check src/hcmut_planner/web/app.js" in ci_yml
    assert "node --check src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js" in ci_yml

"""Curriculum matching, cohort selection, and catalog updates."""

from __future__ import annotations

import json
import re
import threading
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

import pytest
from hk262_scenarios import _sample_hk262_workspace
from pydantic import ValidationError

from hcmut_planner import webapp
from hcmut_planner.app.server import create_server
from hcmut_planner.catalog import sync as catalog_sync
from hcmut_planner.catalog.demo import (
    build_demo_extra_course_and_sections,
    build_demo_workspace_for_program,
)
from hcmut_planner.catalog.matcher import (
    is_qlcn_program_id,
    match_program_for_workspace,
    search_tctd_catalog_courses,
)
from hcmut_planner.catalog.store import (
    clear_catalog_caches,
    describe_cohort_applicability,
    empty_overlay,
    get_program_by_id,
    list_faculties_and_programs,
    load_hcmut_catalog,
    load_local_overlay,
    save_local_overlay,
)
from hcmut_planner.catalog.sync import (
    _safe_https_fetch,
    check_hcmut_page_updates,
    fetch_and_ingest_hcmut_updates,
)
from hcmut_planner.domain.models import (
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.text import infer_intake_year, infer_target_semester_for_intake
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache
from hcmut_planner.mybk.parsers import parse_mybk_ctdt_tables, parse_mybk_tkb_tables
from hcmut_planner.planner.rubric import score_plan_rubric
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    assess_course,
    build_plan_ranking_rubric,
    check_tctl_gate,
    compute_transitive_unlocks,
    course_catalog_label,
    effective_plan_ranking_weights,
    evaluate_standing,
    focus_relevance,
    is_management_b23,
    is_retake_eligible_course,
)


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_all_13_faculties_catalog_coverage_and_multi_faculty_matching():
    cat = load_hcmut_catalog()
    meta = cat["meta"]
    assert meta["faculties_count"] == 13
    assert meta["majors_count"] == 68
    assert meta["programs_count"] == 318
    assert meta["unique_courses_count"] >= 2000
    assert 2019 not in meta["cohorts"]
    assert min(meta["cohorts"]) >= 2020 and max(meta["cohorts"]) <= 2027

    tree = list_faculties_and_programs(cat)
    assert len(tree["faculties"]) == 13
    assert sum(len(f["majors"]) for f in tree["faculties"]) == 68

    # Verify matching across CK, EE, XD, CH, IM, PFIEV (VP), CTTT (TT), and KHMT
    match_cases = [
        ("Kỹ thuật Cơ khí 2024", ["ME2003", "ME2009", "ME3005"], "ck"),
        ("Kỹ thuật Điện - Điện tử 2024", ["EE2003", "EE2005", "EE3011"], "ee"),
        ("Kỹ thuật Xây dựng 2024", ["CI2003", "CI2007", "CI3011"], "xd"),
        ("Kỹ thuật Hóa học 2024", ["CH2003", "CH2007", "CH3005"], "ch"),
        ("Quản lý Công nghiệp 2024", ["IM2001", "IM3001", "IM3011"], "im"),
        ("Việt Pháp (PFIEV) Hệ thống năng lượng 2024", ["EE2003", "ME2003"], "vp"),
        (
            "Chương trình Tiên tiến Vi mạch - Hệ thống phần cứng 2024",
            ["EE2401", "EE2405"],
            "tt",
        ),
        ("Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024", ["CO2003", "CO2017", "CO3029"], "cse"),
    ]
    for prog_name, codes, expected_fac in match_cases:
        matched = match_program_for_workspace(prog_name, codes, catalog=cat)
        assert matched is not None, f"Failed to match {prog_name}"
        assert matched["faculty_id"] == expected_fac, (
            f"Expected {expected_fac} for {prog_name}, got {matched['faculty_id']}"
        )


def test_universal_multi_faculty_rules_qlcn_im_fix_and_6_criterion_workload():
    # 1. QLCN IM2xxx/IM3xxx/IM4xxx are NEVER general management B.2.3
    assert not is_management_b23(
        "IM3001", (), canonical_category="major_core", primary_prefixes=("IM",)
    )
    assert not is_management_b23("IM3001", ("B.2.3",), primary_prefixes=("IM",))
    assert not is_management_b23("IM2005", (), primary_prefixes=("IM",))
    assert not is_management_b23("IM4011", (), primary_prefixes=("IM",))
    # For non-IM faculties, IM1023/IM1025 ARE general management B.2.3
    assert is_management_b23("IM1023", ("B.2.3",), primary_prefixes=("CO",))
    assert is_management_b23(
        "IM1025", (), canonical_category="management", primary_prefixes=("ME",)
    )

    # 2. QLCN IM3xxx workload is scored as a real Year-3 major course (>= 3/5), NOT 1/5 general ed!
    a_im_major = assess_course(
        "IM3011",
        "Quản trị Vận hành Nâng cao",
        3,
        ("D",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category="major_core",
        primary_prefixes=("IM",),
        prereq_tq_ht_count=2,
    )
    assert a_im_major.workload >= 3
    assert a_im_major.workload_score >= 5
    assert any("TQ/HT" in f and "+1đ" in f for f in a_im_major.workload_factors)

    # 3. Non-CS Lab/Project/Graduation intensity (Cơ khí, Điện, Hóa)
    a_me_proj = assess_course(
        "ME3015",
        "Đồ án Thiết kế Máy",
        3,
        ("D",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category="major_core",
        primary_prefixes=("ME",),
    )
    assert a_me_proj.workload >= 3
    assert any("+2đ" in f for f in a_me_proj.workload_factors)

    a_ch_cap = assess_course(
        "CH4337",
        "Đồ án Tốt nghiệp Kỹ thuật Hóa học",
        4,
        ("H",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category="graduation",
        primary_prefixes=("CH",),
    )
    assert a_ch_cap.workload == 5
    assert any("+3đ" in f for f in a_ch_cap.workload_factors)

    # 4. Universal retake eligibility across all faculties
    assert not is_retake_eligible_course("SK1001", "Kỹ năng mềm", 1, (), canonical_category="")
    assert not is_retake_eligible_course("SA0002", "Hoạt động SV", 1, ())
    assert not is_retake_eligible_course("PE1001", "Thể chất 1", 1, ())
    assert not is_retake_eligible_course("MI1003", "Quốc phòng", 4, ())
    assert not is_retake_eligible_course(
        "XX1001", "Điều kiện tốt nghiệp", 2, (), canonical_category="grad_condition"
    )
    # Non-KHMT faculty where block 'I' holds a real credit-bearing major course
    assert is_retake_eligible_course(
        "ME3005", "Công nghệ Chế tạo Máy", 3, ("I",), canonical_category="major_core"
    )

    # 5. Universal TCTL gates: program_tctl_gates -> COURSE_TCTL_GATES -> generic graduation -> SV_N3/SV_N4
    st_82 = evaluate_standing(earned_credits=82, active_credits=0)
    assert check_tctl_gate("EE4337", st_82, program_tctl_gates={"EE4337": 95}) is not None
    assert check_tctl_gate("EE4337", st_82, program_tctl_gates={"EE4337": 80}) is None
    assert check_tctl_gate("ME4999", st_82, name="Đồ án Tốt nghiệp Cơ khí") is not None
    assert check_tctl_gate("ME4888", st_82, name="Đồ án Chuyên ngành Cơ khí") is not None
    st_75 = evaluate_standing(earned_credits=75, active_credits=0)
    assert check_tctl_gate("CI3999", st_75, name="Thực tập ngoài trường") is not None
    assert check_tctl_gate("CI3999", st_82, name="Thực tập ngoài trường") is None

    # 6. course_catalog_label prioritizes track_labels and canonical_category
    short_t, full_t = course_catalog_label(
        "EE3101",
        "Hệ thống Điện tử Công suất",
        ("D.1",),
        "",
        canonical_category="major_elective",
        track_labels={"D.1": "Điện tử Công suất"},
    )
    assert short_t == "CN D.1" and full_t == "Điện tử Công suất"
    short_c, _ = course_catalog_label(
        "ME2003", "Cơ lý thuyết", (), "major_foundation", canonical_category="major_foundation"
    )
    assert short_c == "Cơ sở ngành"


def test_dynamic_d1_redistribution_roadmap_tq_priority_seat_safety_and_curriculum_health():
    # 1. has_d1=False redistributes d1_stability proportionally across all 9 criteria -> EXACT 100
    all_modes = (
        "balanced",
        "on_track",
        "capstone_prep",
        "free_days",
        "max_credits",
        "keep_d1",
        "light_load",
        "gpa_boost",
        "exam_safe",
    )
    for mode in all_modes:
        w_no_d1 = effective_plan_ranking_weights(mode, has_d1=False)
        assert w_no_d1["d1_stability"] == 0
        assert sum(w_no_d1.values()) == 100
        rubric_no_d1 = build_plan_ranking_rubric(mode, has_d1=False, has_tracks=False)
        assert sum(item["max_score"] for item in rubric_no_d1) == 100
        d1_item = next(item for item in rubric_no_d1 if item["key"] == "d1_stability")
        assert d1_item["active"] is False and d1_item["max_score"] == 0
        unlock_item = next(item for item in rubric_no_d1 if item["key"] == "curriculum_unlock")
        assert "chuyên ngành F" not in unlock_item["detail"]

    # 2. score_plan_rubric with has_d1=False, has_tracks=False
    base_cl = {
        "total_credits": 16,
        "d1_edits_count": 0,
        "avg_workload": 2.4,
        "max_workload": 3,
        "term_avg_workload": 2.4,
        "heavy_btl_count": 0,
        "study_days": 4,
        "free_weekdays": 1,
        "max_daily_periods": 6,
        "has_saturday": False,
        "early_late_count": 0,
        "unlocks_total": 2,
        "unlocks_tq_total": 2,
        "unlocks_kn_total": 0,
        "overdue_taken_count": 1,
        "on_term_taken_count": 1,
        "future_elective_count": 0,
        "block_needed_hits": 2,
        "block_overfill_count": 0,
        "section_seats": [[40, 80], [30, 80]],
        "gpa_leverage_points": 0.0,
        "specialty": "Không khóa CN",
        "focus_hits": 0,
        "has_retake": False,
        "kn_warnings": [],
        "tight_warnings": [],
        "lunch_tips": [],
        "campus_switches": 0,
        "idle_periods": 2,
        "added_courses": [
            {"code": "ME2003", "credits": 3, "tier": 1, "workload": 3, "is_retake": False},
            {"code": "ME2005", "credits": 3, "tier": 1, "workload": 2, "is_retake": False},
        ],
    }
    flt_on_track = InteractiveFilter(min_credits=12, max_credits=18, rank_mode="on_track")
    s_nod1, _, bd_nod1, _ = score_plan_rubric(
        base_cl,
        flt_on_track,
        has_d1=False,
        has_tracks=False,
        max_possible_credits=16,
        eligible_overdue_count=1,
        eligible_on_term_count=1,
    )
    assert sum(b["max_score"] for b in bd_nod1) == 100
    d1_row = next(b for b in bd_nod1 if b["key"] == "d1_stability")
    assert d1_row["active"] is False and d1_row["max_score"] == 0 and d1_row["score"] == 0.0
    unlock_row = next(b for b in bd_nod1 if b["key"] == "curriculum_unlock")
    assert "chuyên ngành F" not in unlock_row["detail"]
    assert s_nod1 > 75.0

    # 3. Overdue KHGD + TQ/HT priority + block_quota_fit overfill penalty
    skipped_overdue_cl = {
        **base_cl,
        "overdue_taken_count": 0,
        "on_term_taken_count": 0,
        "future_elective_count": 2,
        "unlocks_total": 2,
        "unlocks_tq_total": 0,
        "unlocks_kn_total": 2,
        "block_needed_hits": 1,
        "block_overfill_count": 1,
    }
    s_good, _, bd_good, _ = score_plan_rubric(
        base_cl,
        flt_on_track,
        has_d1=True,
        has_tracks=False,
        max_possible_credits=16,
        eligible_overdue_count=1,
        eligible_on_term_count=1,
    )
    s_bad, _, bd_bad, _ = score_plan_rubric(
        skipped_overdue_cl,
        flt_on_track,
        has_d1=True,
        has_tracks=False,
        max_possible_credits=16,
        eligible_overdue_count=1,
        eligible_on_term_count=1,
    )
    g_map = {b["key"]: b["score"] for b in bd_good}
    b_map = {b["key"]: b["score"] for b in bd_bad}
    assert s_good > s_bad
    assert g_map["roadmap_timing"] > b_map["roadmap_timing"]
    assert g_map["curriculum_unlock"] > b_map["curriculum_unlock"]
    assert g_map["block_quota_fit"] > b_map["block_quota_fit"]

    # 4. seat_safety: 18/20 (2 seats left, 10%) MUST score strictly worse than 110/120 (10 seats left, 8.3%)
    cl_small_tight = {
        **base_cl,
        "section_seats": [[18, 20]],
        "tight_warnings": ["ME2003 L01 sát chỗ (18/20)"],
    }
    cl_large_10left = {
        **base_cl,
        "section_seats": [[110, 120]],
        "tight_warnings": ["ME2003 L02 sát chỗ (110/120)"],
    }
    flt_bal = InteractiveFilter(min_credits=12, max_credits=18, rank_mode="balanced")
    _, _, bd_18_20, _ = score_plan_rubric(
        cl_small_tight, flt_bal, has_d1=True, max_possible_credits=16
    )
    _, _, bd_110_120, _ = score_plan_rubric(
        cl_large_10left, flt_bal, has_d1=True, max_possible_credits=16
    )
    seat_18_20 = next(b["score"] for b in bd_18_20 if b["key"] == "seat_safety")
    seat_110_120 = next(b["score"] for b in bd_110_120 if b["key"] == "seat_safety")
    assert seat_18_20 < seat_110_120

    # 5. Dynamic focus tracks validation & relevance
    flt_dyn = InteractiveFilter(focus_track="track:D.1.2")
    assert flt_dyn.focus_track == "track:D.1.2"
    with pytest.raises(ValidationError):
        InteractiveFilter(focus_track="track:bad space!")
    with pytest.raises(ValidationError):
        InteractiveFilter(focus_track="unknown_track")

    a_dyn = assess_course(
        "IU3061",
        "Bảo trì Hệ thống Công nghiệp",
        3,
        ("D.1.2",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        track_ids=("D.1.2",),
    )
    assert focus_relevance(a_dyn, "track:D.1.2") == 3
    assert focus_relevance(a_dyn, "track:D.1.3") == 0

    # 6. Rubric 3: evaluate_curriculum_health exact shape on real non-CS program demo
    ws_ck = build_demo_workspace_for_program("ck__ky_thuat_co_khi__2024", target_semester=4)
    res_ck = solve_interactive(
        ws_ck,
        InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("L",), max_workload=5),
    )
    assert res_ck["clusters"]
    ch = res_ck["curriculum_health"]
    expected_ch_keys = {
        "faculty",
        "major",
        "cohort",
        "total_credits_required",
        "earned_credits",
        "active_credits",
        "projected_tctl",
        "blocks",
        "overdue_courses",
        "bottlenecks",
        "tctl_gates",
    }
    assert expected_ch_keys.issubset(set(ch.keys()))
    assert "cơ khí" in ch["faculty"].lower()
    assert len(ch["blocks"]) >= 3
    assert any(g["code"] == "SV_N3" for g in ch["tctl_gates"])
    assert any(g["code"] == "SV_N4" for g in ch["tctl_gates"])
    # Dynamic focus_tracks for Cơ khí must NOT contain KHMT's 'data' track
    ck_track_ids = [t["id"] for t in res_ck["focus_tracks"]]
    assert "all" in ck_track_ids and "data" not in ck_track_ids


def test_webapp_catalog_programs_and_program_demo_load_endpoints(tmp_path: Path):
    server, _state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        # 1. GET /api/catalog/programs returns all 13 faculties & 68 majors
        with urlopen(f"{base}/api/catalog/programs") as resp:
            assert resp.status == 200
            cat_payload = json.loads(resp.read().decode("utf-8"))
        assert cat_payload["ok"] is True
        assert cat_payload["meta"]["faculties_count"] == 13
        assert cat_payload["meta"]["majors_count"] == 68
        assert len(cat_payload["faculties"]) == 13
        first_cohort = cat_payload["faculties"][0]["majors"][0]["cohorts"][0]
        assert {
            "program_id",
            "cohort",
            "cohort_year",
            "total_credits",
            "courses_count",
            "tracks_count",
        }.issubset(set(first_cohort.keys()))

        # 2. POST /api/workspace/load with source="program_demo" across non-CS faculties
        for pid in ("im__quan_ly_cong_nghiep__2026", "ee__ky_thuat_dien__2024"):
            req_demo = Request(
                f"{base}/api/workspace/load",
                data=json.dumps(
                    {"source": "program_demo", "program_id": pid, "target_semester": 4}
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with urlopen(req_demo) as resp:
                assert resp.status == 200
                loaded = json.loads(resp.read().decode("utf-8"))
            assert loaded["ok"] is True
            assert loaded["filter"]["focus_track"] == "all"
            assert loaded["filter"]["allowed_prefixes"] == ["L"]
            res = loaded["result"]
            assert len(res["workload_rubric"]) == 6
            assert len(res["plan_ranking_rubric"]) == 12
            assert len(res["plan_ranking_modes"]) == 9
            assert len(res["plan_ranking_pillars"]) == 4
            assert "curriculum_health" in res
            assert "focus_tracks" in res
            assert len(res["clusters"]) >= 1

            # GET /api/state exposes program_id, faculty_name, cohort_year
            with urlopen(f"{base}/api/state") as resp:
                st_data = json.loads(resp.read().decode("utf-8"))
            wmeta = st_data["workspace_meta"]
            assert wmeta["program_id"] == pid
            assert wmeta["faculty_name"]
            assert isinstance(wmeta["cohort_year"], int) and wmeta["cohort_year"] >= 2019

        # 3. POST /api/solve accepts new rank modes (on_track, exam_safe) & dynamic focus_track,
        #    while strictly rejecting extra fields (extra="forbid") and invalid focus_track
        for mode in ("on_track", "exam_safe"):
            req_solve = Request(
                f"{base}/api/solve",
                data=json.dumps(
                    {
                        "min_credits": 10,
                        "max_credits": 18,
                        "allowed_prefixes": ["L"],
                        "max_workload": 5,
                        "rank_mode": mode,
                        "focus_track": "all",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with urlopen(req_solve) as resp:
                solved = json.loads(resp.read().decode("utf-8"))
            assert solved["ok"] is True
            assert solved["result"]["rank_mode"] == mode

        for bad_endpoint, bad_payload in [
            ("/api/workspace/load", {"source": "program_demo", "program_id": ""}),
            ("/api/workspace/load", {"source": "program_demo", "program_id": "nonexistent__2099"}),
            ("/api/solve", {"min_credits": 12, "max_credits": 18, "unknown_extra": 1}),
            ("/api/solve", {"min_credits": 12, "max_credits": 18, "focus_track": "bad_track"}),
        ]:
            req_bad = Request(
                f"{base}{bad_endpoint}",
                data=json.dumps(bad_payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with pytest.raises(HTTPError) as exc_bad:
                urlopen(req_bad)
            assert exc_bad.value.code == 400
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_cohort_pruning_2020_plus_floor_matching_and_intake_semester():
    # 1. Catalog & hierarchy contain ONLY cohorts 2020..2027 (2019 absent), 13 faculties, 68 majors, 318 programs
    cat = load_hcmut_catalog()
    tree = list_faculties_and_programs(cat)
    meta = tree["meta"]
    assert meta["faculties_count"] == 13 and meta["total_faculties"] == 13
    assert meta["majors_count"] == 68 and meta["total_majors"] == 68
    assert meta["programs_count"] == 318 and meta["total_program_versions"] == 318
    assert meta["unique_courses_count"] == meta["total_unique_courses"] >= 2000

    all_cohort_years: set[int] = set()
    total_cohorts = 0
    for fac in tree["faculties"]:
        for maj in fac["majors"]:
            for coh in maj["cohorts"]:
                total_cohorts += 1
                cy = int(coh["cohort_year"])
                all_cohort_years.add(cy)
                assert 2020 <= cy <= 2027
                assert coh["applicable_label"]
                assert coh["k_range"]
                assert coh["birth_years"]
                assert coh["start_term"].startswith("HK")
    assert total_cohorts == 318
    assert 2019 not in all_cohort_years

    # 2. describe_cohort_applicability exact labels for Từ 2024 (when 2026 exists) and Từ 2026
    d24 = describe_cohort_applicability(2024, "Từ 2024", [2026, 2024, 2023, 2022, 2021, 2020])
    assert d24["k_range"] == "K24–K25"
    assert d24["birth_years"] == "2k6–2k7"
    assert d24["start_term"] == "HK241"
    assert "K24–K25" in d24["applicable_label"] and "2k6–2k7" in d24["applicable_label"]

    d26 = describe_cohort_applicability(2026, "Từ 2026", [2026, 2024, 2023, 2022, 2021, 2020])
    assert d26["k_range"] == "K26+"
    assert d26["birth_years"] == "2k8+"
    assert d26["start_term"] == "HK261"
    assert "K26+" in d26["applicable_label"] and "2k8+" in d26["applicable_label"]

    # 3. Asymmetric floor cohort matching: K25 -> Từ 2024 (NEVER 2026), K26 -> Từ 2026, K23 -> 2023
    khmt_codes = ["CO2003", "CO2017", "CO3029"]
    ee_codes = ["EE2003", "EE2005", "EE3011"]

    m_k25_name = match_program_for_workspace(
        "Khoa học Máy tính - DH_MT_KHMT_2025", khmt_codes, catalog=cat
    )
    assert m_k25_name is not None and m_k25_name["cohort_year"] == 2024

    m_k25_cls = match_program_for_workspace(
        "Khoa học Máy tính", khmt_codes, student_class="MT25KH01", catalog=cat
    )
    assert m_k25_cls is not None and m_k25_cls["cohort_year"] == 2024

    m_ee25_cls = match_program_for_workspace(
        "Kỹ thuật Điện", ee_codes, student_class="DD25TD1", catalog=cat
    )
    assert m_ee25_cls is not None and m_ee25_cls["cohort_year"] == 2024

    m_k26_name = match_program_for_workspace(
        "Khoa học Máy tính - DH_MT_KHMT_2026", khmt_codes, catalog=cat
    )
    assert m_k26_name is not None and m_k26_name["cohort_year"] == 2026

    m_k26_cls = match_program_for_workspace(
        "Khoa học Máy tính", khmt_codes, student_class="MT26KH01", catalog=cat
    )
    assert m_k26_cls is not None and m_k26_cls["cohort_year"] == 2026

    m_k23 = match_program_for_workspace("Khoa học Máy tính K23", khmt_codes, catalog=cat)
    assert m_k23 is not None and m_k23["cohort_year"] == 2023

    # 4. infer_intake_year & infer_target_semester_for_intake exact mapping
    assert infer_intake_year("Khoa học Máy tính", "MT25KH01") == 2025
    assert infer_intake_year("", "DD26TD1") == 2026
    assert infer_target_semester_for_intake("HK262", 2026) == 2
    assert infer_target_semester_for_intake("HK262", 2025) == 4
    assert infer_target_semester_for_intake("HK262", 2024) == 6
    assert infer_target_semester_for_intake("HK262", 2023) == 8

    # 5. End-to-end student_class forwarding in solve_interactive() & MyBK parsers
    ctdt_parsed = parse_mybk_ctdt_tables(
        "Ngành: Khoa học Máy tính\nLớp: MT25KH01\nSố tín chỉ tích lũy: 42",
        [],
    )
    assert ctdt_parsed["student_class"] == "MT25KH01"
    tkb_parsed = parse_mybk_tkb_tables(
        "20261 - Học kỳ 1(Hiện hành)\nLớp sinh viên: DD25TD1",
        [],
    )
    assert tkb_parsed["student_class"] == "DD25TD1"

    ws_k25 = _sample_hk262_workspace().model_copy(
        update={
            "program_name": "Khoa học Máy tính",
            "program_id": "",
            "cohort_year": None,
            "student_class": "MT25KH01",
        }
    )
    res_k25 = solve_interactive(
        ws_k25, InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("A",))
    )
    assert res_k25["summary"]["cohort_year"] == 2024
    assert res_k25["summary"]["program_id"].endswith("__2024")


def test_four_tier_curricula_storage_and_lazy_loaders():
    pkg_dir = Path(webapp.__file__).resolve().parent
    curricula_dir = pkg_dir / "curricula"
    assert (curricula_dir / "index.json").is_file()
    assert (curricula_dir / "courses.json.gz").is_file()
    shards = sorted((curricula_dir / "faculties").glob("*.json.gz"))
    assert len(shards) == 13
    assert not (pkg_dir / "hcmut_curricula.json.gz").exists()

    clear_catalog_caches()
    tree = list_faculties_and_programs()
    assert tree["meta"]["storage_mode"] == "tiered_4layer"
    assert tree["meta"]["overlay_count"] == 0
    assert tree["meta"]["faculties_count"] == 13
    assert tree["meta"]["majors_count"] == 68
    assert tree["meta"]["programs_count"] == 318

    prog_ck = get_program_by_id("ck__ky_thuat_co_khi__2024")
    assert prog_ck is not None
    assert prog_ck["faculty_id"] == "ck"
    assert prog_ck["cohort_year"] == 2024
    assert len(prog_ck["courses"]) >= 30


def test_catalog_auto_diff_live_fetch_ssrf_and_webapp_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. Strict HTTPS SSRF allowlist rejects arbitrary hosts & HTTP downgrade
    with pytest.raises(ValueError):
        _safe_https_fetch("https://evil.example.com/curriculum.pdf")
    with pytest.raises(ValueError):
        _safe_https_fetch("http://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019")

    # 2. Mocked remote index diff classifies new_major, new_cohort, and updated_pdf
    base_idx = list_faculties_and_programs()
    sample_coh = base_idx["faculties"][0]["majors"][0]["cohorts"][0]
    sample_fac = base_idx["faculties"][0]
    sample_maj = base_idx["faculties"][0]["majors"][0]
    mock_remote = {
        "source_url": "https://hcmut.edu.vn/bai-viet/chuong-trinh-dao-tao-tu-khoa-2019",
        "chunk_url": "https://hcmut.edu.vn/js/home/mock.js",
        "rows": [
            {
                "key": "cse__khoa_hoc_luong_tu__2027",
                "faculty_id": "cse",
                "faculty": "Khoa Khoa học và Kỹ thuật Máy tính",
                "major": "Khoa học Lượng tử",
                "cohort": "Từ 2027",
                "cohort_year": 2027,
                "file_ids": {"combined": "1AbCdEfGhIjKlMnOpQrStUvWxYz01"},
            },
            {
                "key": f"{sample_fac['id']}__{sample_maj['id'].split('__', 1)[-1]}__2028",
                "faculty_id": sample_fac["id"],
                "faculty": sample_fac["name"],
                "major": sample_maj["name"],
                "cohort": "Từ 2028",
                "cohort_year": 2028,
                "file_ids": {"combined": "1ZyXwVuTsRqPoNmLkJiHgFeDcBa02"},
            },
            {
                "key": sample_coh["program_id"],
                "faculty_id": sample_fac["id"],
                "faculty": sample_fac["name"],
                "major": sample_maj["name"],
                "cohort": sample_coh["cohort"],
                "cohort_year": sample_coh["cohort_year"],
                "file_ids": {"combined": "1UpdatedFileIdMock000000000003"},
            },
        ],
    }
    diff = check_hcmut_page_updates(
        min_cohort=2020, overlay=empty_overlay(), remote_index=mock_remote
    )
    by_key = {u["key"]: u["kind"] for u in diff["updates"]}
    assert by_key["cse__khoa_hoc_luong_tu__2027"] == "new_major"
    assert (
        by_key[f"{sample_fac['id']}__{sample_maj['id'].split('__', 1)[-1]}__2028"] == "new_cohort"
    )
    assert by_key[sample_coh["program_id"]] == "updated_pdf"

    # 3. Mocked PDF ingestion into Tier 3 overlay (local atomic save + cloud RAM-only)
    monkeypatch.setattr(
        catalog_sync,
        "_download_drive_pdf_bytes_safe",
        lambda fid, **_kw: b"%PDF-1.4\n%mock-pdf-bytes\n",
    )
    monkeypatch.setattr(
        catalog_sync,
        "parse_curriculum_pdf",
        lambda _buf, **_kw: {
            "status": "ok",
            "program_code": "2027_MT_KHLT",
            "total_credits": 132,
            "mandatory_terms": {"CO1005": 1, "CO2003": 3, "CO3999": 5},
            "block_quotas": {},
            "tracks": [],
            "tctl_gates": {},
            "courses": {
                "CO1005": {
                    "name": "Nhập môn Điện toán",
                    "credits": 3,
                    "groups": ["C"],
                    "cat": "intro",
                    "mandatory": True,
                    "rules": [],
                },
                "CO2003": {
                    "name": "Cấu trúc Dữ liệu và Giải thuật",
                    "credits": 4,
                    "groups": ["C"],
                    "cat": "major_foundation",
                    "mandatory": True,
                    "rules": [],
                },
                "CO3999": {
                    "name": "Tính toán Lượng tử Ứng dụng",
                    "credits": 3,
                    "groups": ["D"],
                    "cat": "major_core",
                    "mandatory": True,
                    "rules": [["CO2003", "TQ"]],
                },
            },
        },
    )
    ov_updated, sync_res = fetch_and_ingest_hcmut_updates(
        ["cse__khoa_hoc_luong_tu__2027"],
        min_cohort=2020,
        overlay=empty_overlay(),
        raw_pdf_cache_dir=None,
        remote_index=mock_remote,
    )
    assert len(sync_res["ingested"]) == 1
    assert sync_res["meta"]["overlay_count"] == 1
    assert get_program_by_id("cse__khoa_hoc_luong_tu__2027", overlay=ov_updated) is not None

    # Local atomic disk persistence round-trip
    local_root = tmp_path / "local_overlay_test"
    save_local_overlay(local_root, ov_updated)
    reloaded = load_local_overlay(local_root)
    assert "cse__khoa_hoc_luong_tu__2027" in reloaded["programs"]

    # 4. Webapp endpoints: CSRF, extra="forbid", rate limit, public_demo 403, local persist vs cloud RAM-only
    monkeypatch.setattr(catalog_sync, "fetch_remote_hcmut_index", lambda **_kw: mock_remote)

    # Local server
    srv, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path / "srv_local")
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as r:
            m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', r.read().decode("utf-8"))
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        # Missing CSRF -> 403
        for ep in ("/api/catalog/check_updates", "/api/catalog/fetch_updates"):
            with pytest.raises(HTTPError) as exc:
                urlopen(Request(f"{base}{ep}", data=b"{}", method="POST"))
            assert exc.value.code == 403

        # extra="forbid" -> 400
        with pytest.raises(HTTPError) as exc_ex:
            urlopen(
                Request(
                    f"{base}/api/catalog/check_updates",
                    data=b'{"bad":1}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_ex.value.code == 400

        with pytest.raises(HTTPError) as exc_ex2:
            urlopen(
                Request(
                    f"{base}/api/catalog/fetch_updates",
                    data=b'{"keys":["k"],"bad":1}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_ex2.value.code == 400

        # Valid check_updates -> 200; immediate repeat -> 429 rate-limited
        with urlopen(
            Request(
                f"{base}/api/catalog/check_updates",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as r_chk:
            chk_data = json.loads(r_chk.read().decode("utf-8"))
        assert chk_data["ok"] is True
        assert len(chk_data["updates"]) == 3

        with pytest.raises(HTTPError) as exc_rl:
            urlopen(
                Request(
                    f"{base}/api/catalog/check_updates",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_rl.value.code == 429

        # Valid fetch_updates -> 200, persists local overlay & surfaces program_id in /api/catalog/programs
        with urlopen(
            Request(
                f"{base}/api/catalog/fetch_updates",
                data=json.dumps({"keys": ["cse__khoa_hoc_luong_tu__2027"]}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as r_fet:
            fet_data = json.loads(r_fet.read().decode("utf-8"))
        assert fet_data["ok"] is True
        assert fet_data["ingested"][0]["program_id"] == "cse__khoa_hoc_luong_tu__2027"
        assert fet_data["meta"]["overlay_count"] == 1
        assert (tmp_path / "srv_local" / "data" / "cache" / "curricula_overlay.json.gz").is_file()

        with urlopen(f"{base}/api/catalog/programs") as r_progs:
            progs_after = json.loads(r_progs.read().decode("utf-8"))
        assert progs_after["meta"]["overlay_count"] == 1
    finally:
        srv.shutdown()
        th.join()
        srv.server_close()

    # Cloud mode: fetch_updates stays strictly RAM-only (0 disk writes!)
    cloud_root = tmp_path / "srv_cloud"
    srv_c, _ = create_server(host="0.0.0.0", port=0, root_dir=cloud_root, cloud_mode=True)
    base_c = f"http://127.0.0.1:{srv_c.server_address[1]}"
    th_c = threading.Thread(target=srv_c.serve_forever, daemon=True)
    th_c.start()
    try:
        jar = CookieJar()
        op = build_opener(HTTPCookieProcessor(jar))
        with op.open(f"{base_c}/") as rc:
            m_c = re.search(r'name="csrf-token" content="([^"]+)"', rc.read().decode("utf-8"))
        assert m_c is not None
        csrf_c = m_c.group(1)
        with op.open(
            Request(
                f"{base_c}/api/catalog/fetch_updates",
                data=json.dumps({"keys": ["cse__khoa_hoc_luong_tu__2027"]}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_c},
                method="POST",
            )
        ) as r_fc:
            fc_data = json.loads(r_fc.read().decode("utf-8"))
        assert fc_data["ok"] is True and fc_data["meta"]["overlay_count"] == 1
        assert not (cloud_root / "data" / "cache" / "curricula_overlay.json.gz").exists()
    finally:
        srv_c.shutdown()
        th_c.join()
        srv_c.server_close()

    # Public demo mode: fetch_updates returns 403
    srv_d, _ = create_server(
        host="0.0.0.0", port=0, root_dir=tmp_path / "srv_demo", public_demo=True
    )
    base_d = f"http://127.0.0.1:{srv_d.server_address[1]}"
    th_d = threading.Thread(target=srv_d.serve_forever, daemon=True)
    th_d.start()
    try:
        jar_d = CookieJar()
        op_d = build_opener(HTTPCookieProcessor(jar_d))
        with op_d.open(f"{base_d}/") as rd:
            m_d = re.search(r'name="csrf-token" content="([^"]+)"', rd.read().decode("utf-8"))
        assert m_d is not None
        csrf_d = m_d.group(1)
        with pytest.raises(HTTPError) as exc_pd:
            op_d.open(
                Request(
                    f"{base_d}/api/catalog/fetch_updates",
                    data=json.dumps({"keys": ["cse__khoa_hoc_luong_tu__2027"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_d},
                    method="POST",
                )
            )
        assert exc_pd.value.code == 403
    finally:
        srv_d.shutdown()
        th_d.join()
        srv_d.server_close()


def test_transitive_unlocks_bfs_cycle_safety_and_curriculum_health():
    """Verify multi-hop transitive unlocks + chain_depth, cycle safety, bottlenecks status, and d1_courses enrichment."""
    # 1. Direct helper: multi-hop + diamond + cycles + self-loop
    trans = compute_transitive_unlocks(
        {
            "A": {"B", "C"},
            "B": {"C"},
            "C": {"D"},
            "X": {"Y"},
            "Y": {"X"},
            "Z": {"Z"},
            "P": {"Q"},
            "Q": {"R"},
            "R": {"Q"},
        }
    )
    assert trans["A"] == (("B", "C", "D"), 3)  # Diamond A->B->C->D has depth 3!
    assert trans["B"] == (("C", "D"), 2)
    assert trans["C"] == (("D",), 1)
    assert trans["X"] == (("Y",), 1)  # Cycle X<->Y terminates cleanly without including X
    assert trans["Y"] == (("X",), 1)
    assert "Z" not in trans  # Self-loop ignored
    assert trans["P"] == (("Q", "R"), 2)

    # 2. End-to-end solve_interactive enrichment on candidates[], d1_courses[], added_courses[], curriculum_health
    courses = (
        WorkspaceCourse(code="ZZ1001", name="Nền tảng 1", credits=3, mandatory_term=1),
        WorkspaceCourse(
            code="ZZ2001",
            name="Cơ sở 2",
            credits=3,
            mandatory_term=2,
            rules=(Rule(kind="prerequisite", code="ZZ1001"),),
        ),
        WorkspaceCourse(
            code="ZZ3001",
            name="Chuyên ngành 3",
            credits=3,
            mandatory_term=3,
            rules=(Rule(kind="prerequisite", code="ZZ2001"),),
        ),
        WorkspaceCourse(
            code="ZZ4001",
            name="Nâng cao 4",
            credits=3,
            mandatory_term=4,
            rules=(Rule(kind="prior", code="ZZ3001"),),
        ),
        WorkspaceCourse(code="ZZ1002", name="Nền tảng Đ1", credits=3, mandatory_term=1),
        WorkspaceCourse(
            code="ZZ2002",
            name="Tiếp nối Đ1",
            credits=3,
            mandatory_term=2,
            rules=(Rule(kind="prerequisite", code="ZZ1002"),),
        ),
    )
    sections = (
        WorkspaceSection(
            code="ZZ1001",
            group="A01",
            registered=35,
            capacity=40,
            slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
        ),
        WorkspaceSection(
            code="ZZ1002",
            group="A01",
            registered=38,
            capacity=40,
            slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-102", campus="CS2"),),
        ),
    )
    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        program_name="Synthetic Graph Test",
        detected_prefix="A",
        target_semester=4,
        earned_credits=30,
        courses=courses,
        registered_d1={"ZZ1002": "A01"},
        sections=sections,
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=3, max_credits=9, allowed_prefixes=("A",), max_workload=5),
    )

    # Candidate ZZ1001 unlocks ZZ2001 -> ZZ3001 -> ZZ4001 transitively (count=3, depth=3)
    cand_map = {c["code"]: c for c in res["candidates"]}
    assert "ZZ1001" in cand_map
    assert cand_map["ZZ1001"]["transitive_unlocks_tq_count"] == 3
    assert cand_map["ZZ1001"]["transitive_unlocks_tq_codes"] == ["ZZ2001", "ZZ3001", "ZZ4001"]
    assert cand_map["ZZ1001"]["chain_depth"] == 3

    # Cluster added_courses[] carries transitive fields too
    added_map = {c["code"]: c for c in res["clusters"][0]["added_courses"]}
    assert added_map["ZZ1001"]["transitive_unlocks_tq_count"] == 3
    assert added_map["ZZ1001"]["chain_depth"] == 3

    # d1_courses[] carries unlocks + transitive + seat info (remaining=2, capacity=40, tight=True)
    d1_map_out = {c["code"]: c for c in res["d1_courses"]}
    assert "ZZ1002" in d1_map_out
    assert d1_map_out["ZZ1002"]["unlocks_tq_codes"] == ["ZZ2002"]
    assert d1_map_out["ZZ1002"]["transitive_unlocks_tq_count"] == 1
    assert d1_map_out["ZZ1002"]["chain_depth"] == 1
    assert d1_map_out["ZZ1002"]["remaining"] == 2
    assert d1_map_out["ZZ1002"]["capacity"] == 40
    assert d1_map_out["ZZ1002"]["tight"] is True

    # curriculum_health totals & bottlenecks sorted by transitive_unlocks_tq_count desc with accurate status
    ch = res["curriculum_health"]
    assert ch["total_earned"] == ch["earned_credits"]
    assert ch["total_active"] == ch["active_credits"]
    assert ch["total_required"] == ch["total_credits_required"]
    bn_map = {b["code"]: b for b in ch["bottlenecks"]}
    assert bn_map["ZZ1001"]["transitive_unlocks_tq_count"] == 3
    assert bn_map["ZZ1001"]["chain_depth"] == 3
    assert bn_map["ZZ1001"]["status"] == "eligible"
    assert bn_map["ZZ1002"]["status"] == "d1"
    assert bn_map["ZZ2001"]["status"] == "locked"
    assert ch["bottlenecks"][0]["code"] == "ZZ1001"


def test_tctd_official_catalog_search_qlcn_and_demo_synthesizer():
    """Verify official TCTD search, QĐ 2928 disqualifications, QLCN filtering, and demo extra synthesizer."""
    # 1. is_qlcn_program_id distinguishes Khoa QLCN from unrelated "quản lý" programs
    assert is_qlcn_program_id("im__quan_ly_cong_nghiep__2024") is True
    assert is_qlcn_program_id("im") is True
    assert is_qlcn_program_id("IM__logistics__2024") is True
    assert is_qlcn_program_id("qlcn__2024") is True
    assert is_qlcn_program_id("Quản lý Công nghiệp") is True
    assert is_qlcn_program_id("") is False
    assert is_qlcn_program_id("cse__khoa_hoc_may_tinh__2024") is False
    assert is_qlcn_program_id("mt__quan_ly_tai_nguyen_va_moi_truong__2024") is False

    # 2. Accent-insensitive + case-insensitive search on official catalog
    res_acc = search_tctd_catalog_courses(query="kinh te hoc vi mo")
    assert any(it["code"] == "IM1003" and it["eligible"] is True for it in res_acc["items"])
    res_code = search_tctd_catalog_courses(query="im1003")
    assert res_code["items"][0]["code"] == "IM1003"
    assert res_code["items"][0]["tctd_status"] == "needs_approval"

    # 3. Default search prioritizes IM* for non-QLCN students and excludes IM* for QLCN students
    res_cse = search_tctd_catalog_courses(program_id="cse__khoa_hoc_may_tinh__2024", limit=20)
    assert res_cse["is_qlcn_student"] is False
    assert res_cse["items"]
    assert res_cse["items"][0]["prefix"] == "IM"
    assert res_cse["items"][0]["recommended_group"] == "qlcn_im"
    assert res_cse["faculties"][0]["code"] == "IM"

    for qlcn_pid in ("im__quan_ly_cong_nghiep__2024", "qlcn__2024"):
        res_qlcn = search_tctd_catalog_courses(program_id=qlcn_pid, limit=40)
        assert res_qlcn["is_qlcn_student"] is True
        assert all(it["prefix"] != "IM" for it in res_qlcn["items"])
        assert all(f["code"] != "IM" for f in res_qlcn["faculties"])
        assert search_tctd_catalog_courses(faculty="IM", program_id=qlcn_pid)["items"] == []
        res_qlcn_exact = search_tctd_catalog_courses(query="IM1003", program_id=qlcn_pid)
        assert len(res_qlcn_exact["items"]) == 1
        assert res_qlcn_exact["items"][0]["eligible"] is False
        assert res_qlcn_exact["items"][0]["tctd_status"] == "warning"
        assert "QLCN" in res_qlcn_exact["items"][0]["tctd_note"]

    # 4. QĐ 2928 disqualifications hidden by default, surfaced with warning on exact 6-char code
    disallowed_exact_codes = (
        "MT1003",  # Toán / KHTN đại cương
        "PH1003",  # Vật lý đại cương
        "CH1003",  # Hóa đại cương
        "SP1031",  # LLCT
        "LA1003",  # Ngoại ngữ
        "PE1003",  # GDTC (0 TC)
        "MI1003",  # GDQP (0 TC)
        "IM1025",  # B.2.3 quản lý đại cương
        "CO1005",  # Nhập môn
        "CO4337",  # Đồ án tốt nghiệp
        "CO3000",  # 0-TC placeholder
        "EN1003",  # Kỹ năng mềm / Môi trường
    )
    for bad_pref in ("SP", "LA", "PE", "MI"):
        assert search_tctd_catalog_courses(faculty=bad_pref)["items"] == []
    for gen_ed_pref in ("MT", "PH"):
        assert all(
            not it["code"].startswith(f"{gen_ed_pref}1")
            for it in search_tctd_catalog_courses(faculty=gen_ed_pref)["items"]
        )
    for kw_probe, forbidden in (
        ("giai tich", "MT1003"),
        ("triet hoc", "SP1031"),
        ("anh van", "LA1003"),
        ("quan ly du an", "IM1025"),
        ("nhap mon dien toan", "CO1005"),
        ("do an tot nghiep", "CO4337"),
        ("con nguoi va moi truong", "EN1003"),
        ("tu chon tu do", "CO3000"),
    ):
        found_codes = {it["code"] for it in search_tctd_catalog_courses(query=kw_probe)["items"]}
        assert forbidden not in found_codes

    for bad_code in disallowed_exact_codes:
        res_exact = search_tctd_catalog_courses(query=bad_code.lower())
        assert len(res_exact["items"]) == 1, f"Expected exact match for {bad_code}"
        item = res_exact["items"][0]
        assert item["code"] == bad_code
        assert item["eligible"] is False
        assert item["tctd_status"] == "warning"
        assert "QĐ 2928" in item["tctd_note"]

    # 5. include_ineligible=True includes >0-TC ineligible courses but still hides 0-TC / ENG_* / exclude_codes
    res_inc_sp = search_tctd_catalog_courses(faculty="SP", include_ineligible=True)
    assert any(
        it["code"] == "SP1031" and it["eligible"] is False and it["tctd_status"] == "warning"
        for it in res_inc_sp["items"]
    )
    res_inc_b23 = search_tctd_catalog_courses(query="quan ly du an", include_ineligible=True)
    assert any(
        it["code"] == "IM1025" and it["eligible"] is False and it["tctd_status"] == "warning"
        for it in res_inc_b23["items"]
    )
    res_inc_zero = search_tctd_catalog_courses(
        query="tu chon tu do", include_ineligible=True, limit=100
    )
    assert all(
        it["credits"] > 0 and not it["code"].startswith("ENG_") for it in res_inc_zero["items"]
    )
    assert (
        search_tctd_catalog_courses(
            query="IM1003", exclude_codes={"IM1003"}, include_ineligible=True
        )["items"]
        == []
    )

    # 6. build_demo_extra_course_and_sections builds valid Tier-2 outside_ctdt course + 2 non-overlapping sections
    assert build_demo_extra_course_and_sections("ZZ9999") is None
    existing_blocker = [
        WorkspaceSection(
            code="CO2017",
            group="L01",
            registered=20,
            capacity=60,
            slots=(WorkspaceSlot(day=3, start=2, end=4, room="B4-205", campus="CS1"),),
        )
    ]
    built = build_demo_extra_course_and_sections(
        "im1003", existing_sections=existing_blocker, outside_ctdt=True
    )
    assert built is not None
    course_dict, sec_dicts = built
    course_obj = WorkspaceCourse.model_validate(course_dict)
    assert course_obj.code == "IM1003"
    assert course_obj.credits == 3
    assert course_obj.catalog == "ctdt"
    assert course_obj.canonical_category == "free_elective"
    assert course_obj.is_mandatory is False
    assert course_obj.mandatory_term is None
    assert course_obj.outside_ctdt is True
    tier_check = assess_course(
        course_obj.code,
        course_obj.name,
        course_obj.credits,
        course_obj.groups,
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category=course_obj.canonical_category,
        is_mandatory_flag=course_obj.is_mandatory,
    )
    assert tier_check.tier == 2

    assert len(sec_dicts) == 2
    secs = [WorkspaceSection.model_validate(sd) for sd in sec_dicts]
    assert [s.group for s in secs] == ["L01", "L02"]
    assert all(s.registered == 28 and s.capacity == 60 for s in secs)
    assert all(s.slots and s.slots[0].campus == "CS1" for s in secs)
    sl0, sl1 = secs[0].slots[0], secs[1].slots[0]
    assert sl0.day != sl1.day or sl0.end < sl1.start or sl1.end < sl0.start
    # Neither section overlaps the existing blocker slot (day 3, 2..4)
    for sl in (sl0, sl1):
        assert sl.day != 3 or sl.end < 2 or sl.start > 4

    built_la = build_demo_extra_course_and_sections("LA1003", outside_ctdt=True)
    assert built_la is not None
    la_course = WorkspaceCourse.model_validate(built_la[0])
    assert la_course.canonical_category == "foreign_lang"
    assert la_course.outside_ctdt is True
    assert la_course.is_mandatory is False

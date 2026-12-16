"""Academic standing, credits, and track-specific eligibility."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from urllib.request import Request, urlopen

import pytest
from hk262_scenarios import _sample_hk262_workspace

from hcmut_planner.app.server import create_server
from hcmut_planner.catalog.demo import build_demo_workspace_for_program
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import campus, normalize_mybk_grade, parse_week_mask
from hcmut_planner.domain.text import infer_intake_year, infer_target_semester_for_intake
from hcmut_planner.mybk import enrichment as mybk_enrichment
from hcmut_planner.mybk.enrichment import _expand_sparse_search_prefixes
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache
from hcmut_planner.mybk.parsers import (
    extract_active_from_tkb_json,
    parse_dkmh_semester_map,
    parse_dkmh_term_courses_html,
    parse_mybk_ctdt_tables,
    parse_mybk_tkb_tables,
)
from hcmut_planner.planner.eligibility import _prepare_solve_context
from hcmut_planner.planner.rubric import _grade_kind
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    assess_course,
    check_tctl_gate,
    evaluate_standing,
    is_project_course,
    reconcile_earned_credits,
)
from hcmut_planner.rules.config import is_japanese_language_course, load_local_khmt_enrichment
from hcmut_planner.rules.gpa import build_gpa_workspace_summary
from hcmut_planner.rules.tracks import (
    detect_class_prefix_from_progress,
    resolve_dhnb_japanese_groups,
    section_matches_dhnb_japanese_rule,
)


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_tables_handles_b10_b11_campus_and_mybk_special_grade_codes():
    assert campus("", "B10-205") == "CS1"
    assert campus("", "B11-101") == "CS1"
    assert campus("", "C10-302") == "CS1"
    assert campus("", "H6-201") == "CS2"

    assert normalize_mybk_grade(None, "12") == ("MT", None)
    assert normalize_mybk_grade(None, "21") == ("DT", None)
    assert normalize_mybk_grade("--", "13") == (None, None)
    assert normalize_mybk_grade("C", "6.0") == ("C", 6.0)

    header = ["Mã MH", "Tên môn học", "Số TC", "Điểm số", "Điểm chữ"]
    rows = [
        ["LA1003", "Anh văn 1", "2", "12", "--"],
        ["MI1003", "GDQP", "0", "21", ""],
        ["MT1005", "Giải tích 2", "4", "6.0", "C"],
    ]
    parsed = parse_mybk_ctdt_tables("", [[header, *rows]])
    assert (parsed["grades"]["LA1003"].letter, parsed["grades"]["LA1003"].score) == ("MT", None)
    assert (parsed["grades"]["MI1003"].letter, parsed["grades"]["MI1003"].score) == ("DT", None)
    assert (parsed["grades"]["MT1005"].letter, parsed["grades"]["MT1005"].score) == ("C", 6.0)

    assert parse_week_mask("123--678---") == (1, 2, 3, 6, 7, 8)


def test_assemble_drops_group_k_activity_courses():
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        courses=(
            WorkspaceCourse(
                code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4, groups=("C",)
            ),
            WorkspaceCourse(code="SA4001", name="Hoạt động sinh viên", credits=0, groups=("K",)),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SA4001",
                group="L01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=3, room="H6-201", campus="CS2"),),
            ),
        ),
    )
    ctx = _prepare_solve_context(
        ws, InteractiveFilter(allowed_prefixes=("L",), enforce_tctl_gate=False)
    )
    assert ctx.eligible_new_codes == ["CO2017"]
    assert ctx.excluded_categories.get("SA4001") == "grad_cond"


def test_hcmut_tctl_standing_and_course_assessment():
    st_n3 = evaluate_standing(earned_credits=42, active_credits=18, assume_current_term_passed=True)
    assert st_n3.projected_tctl == 60
    assert st_n3.year_level == "SV_N3"
    assert st_n3.unlocks_3xxx and not st_n3.unlocks_4xxx
    assert check_tctl_gate("CO3029", st_n3) is None
    assert check_tctl_gate("CO3335", st_n3) is not None
    assert check_tctl_gate("CO4029", st_n3) is not None
    assert check_tctl_gate("CO4337", st_n3) is not None
    assert check_tctl_gate("CO4031", st_n3) is not None

    st_n2 = evaluate_standing(
        earned_credits=42, active_credits=18, assume_current_term_passed=False
    )
    assert st_n2.projected_tctl == 42
    assert st_n2.year_level == "SV_N2"
    assert check_tctl_gate("CO3029", st_n2) is not None

    assert is_project_course("CO3101", "Đồ án Tổng hợp - hướng CNPM", 1, ("E.1",))
    assert not is_project_course("CO3029", "Khai phá Dữ liệu", 3, ("F.1", "F.3", "F.5"))

    a_skip = assess_course(
        "SP1037",
        "Tư tưởng Hồ Chí Minh",
        2,
        ("B.1",),
        is_retake=False,
        unmet_kn_codes=("SP1039",),
        active_or_d1_codes={"SP1033"},
        earned_codes={"SP1031"},
    )
    assert a_skip.is_political_skip

    a_conc = assess_course(
        "SP1035",
        "Chủ nghĩa Xã hội Khoa học",
        2,
        ("B.1",),
        is_retake=False,
        unmet_kn_codes=("SP1033",),
        active_or_d1_codes={"SP1033"},
        earned_codes={"SP1031"},
    )
    assert not a_conc.is_political_skip


def test_fresh_machine_enrichment_ctdt_merge_tkb_credits_and_sparse_fallback(tmp_path):
    # 1. Bundled KHMT enrichment works even in a completely empty directory (fresh clone / uv tool install)
    enr = load_local_khmt_enrichment(tmp_path)
    assert len(enr) >= 100
    assert "CO2017" in enr and enr["CO2017"]["credits"] == 3
    assert "CO3029" in enr

    # 2. CTĐT parser merges duplicate course rows across tabs without clobbering credits/grades & supports KD/KĐ
    ctdt = parse_mybk_ctdt_tables(
        "Ngành: Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024\nSố tín chỉ tích lũy: 40",
        [
            [
                ["1", "CO2003", "Cấu trúc Dữ liệu và Giải thuật", "", "", "4"],
                ["2", "MI1003", "Giáo dục Quốc phòng", "--", "KĐ", "0"],
            ],
            [
                ["1", "CO2003 - CTDL", "CTDL", "6.2", "C", ""],
            ],
        ],
    )
    assert ctdt["courses"]["CO2003"].credits == 4
    assert ctdt["courses"]["CO2003"].name == "Cấu trúc Dữ liệu và Giải thuật"
    assert ctdt["grades"]["CO2003"].letter == "C"
    assert ctdt["grades"]["MI1003"].letter in {"KD", "KĐ"}

    # 3. TKB parser extracts active_courses credits (via header or positional cell) so active_credits > 0
    tkb = parse_mybk_tkb_tables(
        "20261 - Học kỳ 1 Năm học 2026 - 2027(Hiện hành)",
        [
            [
                ["Mã MH", "Tên môn học", "Số TC", "Nhóm lớp"],
                ["CO2007", "Kiến trúc Máy tính", "4", "A01_A01"],
                ["CO2003", "Cấu trúc Dữ liệu", "4", "A01_A02"],
                ["LA2021", "Tiếng Nhật 3", "0", "A02"],
            ]
        ],
    )
    assert tkb["active"] == ["CO2007", "CO2003", "LA2021"]
    assert tkb["active_courses"]["CO2007"] == ("Kiến trúc Máy tính", 4)
    assert tkb["active_courses"]["CO2003"] == ("Cấu trúc Dữ liệu", 4)
    assert tkb["active_courses"]["LA2021"] == ("Tiếng Nhật 3", 0)

    # 4. Sparse CTĐT fallback expands prefixes for both CS (CO) and non-CS (EE) majors
    cs_prefs = _expand_sparse_search_prefixes({"CO2017", "SP1033"}, {"CO2017": "A01"}, set())
    assert {"CO20", "CO30", "CO31", "SP10", "IM10", "MT10"}.issubset(set(cs_prefs))
    ee_prefs = _expand_sparse_search_prefixes({"EE2003"}, {"EE2003": "L01"}, set())
    assert {"EE10", "EE20", "EE30", "SP10", "MT10"}.issubset(set(ee_prefs))


def test_mybk_double_counted_tctl_reconciliation_and_3layer_active_capture():
    # 1. Exact 2x MyBK CTĐT bug (header reports 80/113 while real passed courses sum to 40 TC)
    eff, note = reconcile_earned_credits(80, 40, total_courses=50)
    assert eff == 40
    assert note is not None and "80 → 40" in note

    # Also auto-heals cached workspaces with exact 2x bug when computed_earned >= 20
    eff_cached, _ = reconcile_earned_credits(80, 40, total_courses=0)
    assert eff_cached == 40

    # Normal matching TCTL and small synthetic unit workspaces stay untouched
    assert reconcile_earned_credits(42, 42, total_courses=50) == (42, None)
    assert reconcile_earned_credits(42, 14, total_courses=0) == (42, None)

    # 2. solve_interactive auto-corrects header 80 -> 40 TC and excludes active CO2011
    ws_base = _sample_hk262_workspace()
    passed_40_courses = (
        WorkspaceCourse(code="CO1007", name="Cấu trúc Rời rạc", credits=4, groups=("A",)),
        WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, groups=("A",)),
        WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, groups=("A",)),
        WorkspaceCourse(code="MT1007", name="Đại số Tuyến tính", credits=3, groups=("A",)),
        WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4, groups=("A",)),
        WorkspaceCourse(code="PH1007", name="Thí nghiệm Vật lý", credits=1, groups=("A",)),
        WorkspaceCourse(code="SP1031", name="Triết học", credits=3, groups=("B.1",)),
        WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, groups=("B.2",)),
        WorkspaceCourse(code="LA1005", name="Anh văn 2", credits=2, groups=("B.2",)),
        WorkspaceCourse(code="LA1007", name="Anh văn 3", credits=2, groups=("B.2",)),
        WorkspaceCourse(code="LA1009", name="Anh văn 4", credits=2, groups=("B.2",)),
        WorkspaceCourse(code="CO1005", name="Nhập môn Điện toán", credits=3, groups=("C",)),
        WorkspaceCourse(code="CO1023", name="Hệ thống số", credits=3, groups=("D",)),
        WorkspaceCourse(code="CO1027", name="Kỹ thuật Lập trình", credits=3, groups=("D",)),
        WorkspaceCourse(code="CO2011", name="Mô hình hóa Toán học", credits=3, groups=("A",)),
        WorkspaceCourse(
            code="CO3065", name="Công nghệ Phần mềm Nâng cao", credits=3, groups=("F.2",)
        ),
    )
    passed_40_grades = tuple(
        Grade(code=c.code, letter="B", score=7.5, attempted=True)
        for c in passed_40_courses
        if c.code not in {"CO2011", "CO3065"}
    )
    existing_codes = {c.code for c in passed_40_courses}
    merged_courses = (
        *passed_40_courses,
        *(c for c in ws_base.courses if c.code not in existing_codes),
    )
    ws_bug80 = ws_base.model_copy(
        update={
            "earned_credits": 80,
            "courses": merged_courses,
            "grades": passed_40_grades,
            "active": ("CO2011",),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="CO2011",
                    group="A01",
                    registered=20,
                    capacity=50,
                    slots=(WorkspaceSlot(day=3, start=10, end=11, room="B4-403", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="CO3065",
                    group="A01",
                    registered=20,
                    capacity=50,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B4-504", campus="CS1"),),
                ),
            ),
        }
    )
    res_fix = solve_interactive(
        ws_bug80,
        InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("A",), max_workload=5),
    )
    assert res_fix["standing"]["earned_credits"] == 40
    assert res_fix["standing"]["active_credits"] == 3
    assert res_fix["standing"]["projected_tctl"] == 43
    assert res_fix["standing"]["unlocks_3xxx"] is False
    excl_map = {e["code"]: e["reason"] for e in res_fix["excluded"]}
    assert "Đang học" in excl_map["CO2011"]
    assert "SV_N3" in excl_map["CO3065"]

    # 3. Passive TKB JSON extractor catches CO2011 for active term 20261 and ignores 20262
    j_codes, j_courses = extract_active_from_tkb_json(
        [
            {
                "data": [
                    {
                        "hocKy": "20261",
                        "monHoc": [
                            {
                                "maMonHoc": "CO2011",
                                "tenMonHoc": "Mô hình hóa Toán học",
                                "soTinChi": 3,
                            },
                            {"maMonHoc": "CO2003", "tenMonHoc": "CTDL & GT", "soTinChi": 4},
                        ],
                    },
                    {
                        "hocKy": "20262",
                        "monHoc": [
                            {"maMonHoc": "CO2017", "tenMonHoc": "Hệ điều hành", "soTinChi": 3},
                        ],
                    },
                ]
            }
        ],
        active_term_hint="20261",
    )
    assert j_codes == ["CO2011", "CO2003"]
    assert j_courses["CO2011"] == ("Mô hình hóa Toán học", 3)
    assert "CO2017" not in j_codes

    # 4. DKMH semester map + ketQuaDangKyView cross-check extracts active HK261 courses cleanly
    form_html = """
    <table>
      <tr onclick="ketQuaDangKyView(this, 710)"><td>Học kỳ 2 năm học 2026-2027 (HK262)</td></tr>
      <tr onclick="ketQuaDangKyView(this, 700)"><td>Học kỳ 1 năm học 2026-2027 (20261)</td></tr>
    </table>
    """
    sem_map = parse_dkmh_semester_map(form_html)
    assert sem_map["HK262"] == "710"
    assert sem_map["HK261"] == "700"

    act_html = """
    <div class="panel">
      <div class="panel-title">CO2011 - Mô hình hóa Toán học</div>
      <table><tr><th>Mã MH</th><th>Tên môn học</th><th>Số TC</th><th>Nhóm</th></tr>
      <tr><td>CO2011</td><td>Mô hình hóa Toán học</td><td>3</td><td>A01</td></tr></table>
    </div>
    """
    dkmh_codes, dkmh_courses = parse_dkmh_term_courses_html(act_html)
    assert dkmh_codes == ["CO2011"]
    assert dkmh_courses["CO2011"] == ("Mô hình hóa Toán học", 3)


def test_smart_learning_progress_inference_class_prefix_and_presets(tmp_path: Path):
    # 1. Multi-signal class prefix detection (NEVER blindly defaults to 'A'!)
    d_jp = detect_class_prefix_from_progress(
        course_codes=["LA1045", "SP1043", "CO2003"],
        program_name="Khoa học Máy tính",
        section_groups=["A01", "L01"],
    )
    assert d_jp["prefix"] == "A"
    assert d_jp["available_in_sections"] is True
    assert d_jp["recommended_prefixes"] == ["A"]

    d_vp = detect_class_prefix_from_progress(
        program_name="Việt Pháp (PFIEV) Hệ thống năng lượng",
        faculty_id="vp",
        section_groups=["VP01", "L01"],
    )
    assert d_vp["prefix"] == "VP" and d_vp["recommended_prefixes"] == ["VP"]

    d_tt = detect_class_prefix_from_progress(
        program_name="Chương trình Tiên tiến Vi mạch - Hệ thống phần cứng",
        faculty_id="tt",
        section_groups=["TT01"],
    )
    assert d_tt["prefix"] == "TT" and d_tt["recommended_prefixes"] == ["TT"]

    d_cc = detect_class_prefix_from_progress(
        program_name="Khoa học Máy tính (Chương trình CLC / OISP)",
        section_groups=["CC01", "CC02"],
    )
    assert d_cc["prefix"] == "CC" and d_cc["recommended_prefixes"] == ["CC"]

    d_me = detect_class_prefix_from_progress(
        course_codes=["ME2003", "ME2009", "MT1003"],
        program_name="Kỹ thuật Cơ khí 2024",
        faculty_id="ck",
        section_groups=["L01", "L02"],
    )
    assert d_me["prefix"] == "L" and d_me["recommended_prefixes"] == ["L"]

    # 2. Strategy recommendations: low GPA -> gpa_boost_plan; failed/overdue -> on_track_recovery; heavy D1 -> exam_safe_balance
    ws_base = _sample_hk262_workspace()

    # Low GPA (2.40) + retakeable MT1005 (C, 4TC), no failed/overdue/bottleneck -> gpa_boost_plan
    ws_low_gpa = ws_base.model_copy(
        update={
            "gpa_4": 2.40,
            "registered_d1": {"SP1033": "A02"},
            "grades": (
                Grade(code="CO1027", letter="B+", score=8.0, attempted=True),
                Grade(code="MT1005", letter="C", score=5.8, attempted=True),
            ),
        }
    )
    flt_explicit = InteractiveFilter(
        min_credits=10, max_credits=18, allowed_prefixes=("A",), rank_mode="balanced"
    )
    res_low = solve_interactive(ws_low_gpa, flt_explicit)
    # Caller's explicit filter must NOT be mutated
    assert flt_explicit.rank_mode == "balanced"
    sp_low = res_low["student_profile"]
    assert sp_low["recommended_preset"]["id"] == "gpa_boost_plan"
    assert sp_low["recommended_preset"]["filter_patch"]["rank_mode"] == "gpa_boost"
    assert sp_low["recommended_preset"]["filter_patch"]["retake_min_grade"] == "C"
    assert len(sp_low["alternative_presets"]) == 2
    expected_patch_keys = {
        "allowed_prefixes",
        "focus_track",
        "rank_mode",
        "min_credits",
        "max_credits",
        "max_workload",
        "tier2_mode",
        "allow_retake",
        "retake_min_grade",
        "max_d1_edits",
    }
    assert expected_patch_keys == set(sp_low["recommended_preset"]["filter_patch"].keys())

    # Failed course -> on_track_recovery
    ws_fail = ws_base.model_copy(
        update={
            "gpa_4": 3.10,
            "grades": (
                *ws_base.grades,
                Grade(code="CO2003", letter="F", score=2.5, attempted=True),
            ),
            "active": ("CO2007", "MT2013"),
        }
    )
    res_fail = solve_interactive(
        ws_fail, InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("A",))
    )
    assert res_fail["student_profile"]["recommended_preset"]["id"] == "on_track_recovery"
    assert res_fail["student_profile"]["progress_summary"]["failed_count"] >= 1

    # Heavy D1 (CO2017 + CO2039 both workload >= 4), good GPA, 0 failed/overdue -> exam_safe_balance
    ws_heavy_d1 = ws_base.model_copy(
        update={
            "gpa_4": 3.35,
            "target_semester": 2,  # ensures no overdue courses
            "grades": (Grade(code="CO1027", letter="A", score=9.0, attempted=True),),
        }
    )
    res_heavy = solve_interactive(
        ws_heavy_d1, InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("A",))
    )
    assert res_heavy["student_profile"]["progress_summary"]["d1_heavy_count"] >= 2
    assert res_heavy["student_profile"]["recommended_preset"]["id"] == "exam_safe_balance"
    assert res_heavy["student_profile"]["recommended_preset"]["filter_patch"]["rank_mode"] == (
        "exam_safe"
    )

    # 3. Exposed via POST /api/solve in webapp
    srv, _ = create_server(host="127.0.0.1", port=0, root_dir=tmp_path / "srv_prof")
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as r:
            m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', r.read().decode("utf-8"))
        assert m_csrf is not None
        csrf = m_csrf.group(1)
        with urlopen(
            Request(
                f"{base}/api/workspace/load",
                data=json.dumps(
                    {
                        "source": "program_demo",
                        "program_id": "ck__ky_thuat_co_khi__2024",
                        "target_semester": 4,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as r_ld:
            ld = json.loads(r_ld.read().decode("utf-8"))
        assert "student_profile" in ld["result"]
        assert ld["result"]["student_profile"]["class_detection"]["prefix"] == "L"

        with urlopen(
            Request(
                f"{base}/api/solve",
                data=json.dumps(
                    {
                        "min_credits": 10,
                        "max_credits": 18,
                        "allowed_prefixes": ["L"],
                        "max_workload": 5,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as r_sv:
            sv = json.loads(r_sv.read().decode("utf-8"))
        assert sv["ok"] is True
        prof = sv["result"]["student_profile"]
        assert prof["program_detection"]["program_id"] == "ck__ky_thuat_co_khi__2024"
        assert prof["class_detection"]["prefix"] == "L"
        assert prof["recommended_preset"]["id"] in {
            "on_track_recovery",
            "gpa_boost_plan",
            "exam_safe_balance",
            "d2_safe_keep",
            "balanced_progress",
        }
    finally:
        srv.shutdown()
        th.join()
        srv.server_close()


def test_semester_inference_no_false_hk6_tre_ky_chuan() -> None:
    """Verify CTĐT edition year `_2024` never triggers false HK 6 / Trễ kỳ chuẩn."""
    from hcmut_planner.domain.text import (
        infer_student_intake_year,
    )
    from hcmut_planner.rules.registration_profile import infer_student_semesters

    # (1) infer_student_intake_year vs infer_intake_year + 5-digit MyBK term parsing
    assert (
        infer_student_intake_year(
            student_class="",
            program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        )
        is None
    )
    assert (
        infer_student_intake_year(
            student_class="",
            program_name="Kỹ thuật Cơ khí (Từ 2024)",
        )
        is None
    )
    assert (
        infer_intake_year(
            program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
            student_class="",
        )
        == 2024
    )
    assert (
        infer_student_intake_year(
            student_class="MT25KH01",
            program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        )
        == 2025
    )
    assert (
        infer_intake_year(
            program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
            student_class="MT25KH01",
        )
        == 2025
    )
    assert infer_student_intake_year(student_class="", program_name="KHMT K25") == 2025
    assert infer_target_semester_for_intake("20261", 2025) == 3
    assert infer_target_semester_for_intake("HK262", 2025) == 4
    assert infer_target_semester_for_intake("20261", 2024) == 5
    assert infer_target_semester_for_intake("HK262", 2024) == 6

    # (2) Real HK 3 student (IELTS-exempted ~60 TC projected, active 20261 -> planning HK262)
    ws_base = _sample_hk262_workspace()
    courses_extra = list(ws_base.courses)
    existing_codes = {c.code for c in courses_extra}
    hk3_additions = [
        WorkspaceCourse(
            code="CO2011",
            name="Mô hình hóa Toán học",
            credits=3,
            groups=("A",),
            mandatory_term=3,
        ),
        WorkspaceCourse(
            code="CO2001",
            name="Kỹ năng Chuyên nghiệp cho Kỹ sư",
            credits=3,
            groups=("A",),
            mandatory_term=6,
        ),
        WorkspaceCourse(
            code="SP1033",
            name="Kinh tế chính trị Mác - Lênin",
            credits=2,
            groups=("B1",),
            mandatory_term=4,
        ),
    ]
    for item in hk3_additions:
        if item.code not in existing_codes:
            courses_extra.append(item)
            existing_codes.add(item.code)

    # Mark HK 1-2 courses as earned so overdue_count == 0
    hk12_passed = tuple(
        Grade(code=c.code, letter="A", score=8.5, attempted=True)
        for c in courses_extra
        if c.mandatory_term in (1, 2)
    )
    ws_hk3 = ws_base.model_copy(
        update={
            "program_name": "Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
            "student_class": "",
            "term": "HK262",
            "active_term": "20261",
            "target_semester": 4,
            "earned_credits": 42,
            "gpa_4": 3.40,
            "courses": tuple(courses_extra),
            "grades": hk12_passed,
            "active": ("CO2003", "CO2007", "CO2011", "CO2001", "MT2013"),
            "registered_d1": {
                "CO2017": "A01",
                "CO2039": "A01",
                "SP1033": "A01",
            },
        }
    )
    res_hk3 = solve_interactive(
        ws_hk3,
        InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("A",)),
    )
    ps_hk3 = res_hk3["student_profile"]["progress_summary"]
    assert ps_hk3["current_semester"] == 3
    assert ps_hk3["effective_semester"] == 4
    assert ps_hk3["active_term"] == "20261"
    assert ps_hk3["planning_term"] == "HK262"
    assert ps_hk3["pace_status"] == "Đúng tiến độ"
    all_presets_hk3 = [
        res_hk3["student_profile"]["recommended_preset"],
        *res_hk3["student_profile"]["alternative_presets"],
    ]
    bal_presets = [p for p in all_presets_hk3 if p["id"] == "balanced_progress"]
    assert bal_presets and "đang HK 3, xếp HK 4" in bal_presets[0]["rationale"]

    # (3) Explicit student_class="MT24KH01" on HK262 / 20261 -> current=5, effective=6
    ws_k24 = ws_hk3.model_copy(update={"student_class": "MT24KH01"})
    res_k24 = solve_interactive(
        ws_k24,
        InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("A",)),
    )
    ps_k24 = res_k24["student_profile"]["progress_summary"]
    assert ps_k24["current_semester"] == 5
    assert ps_k24["effective_semester"] == 6

    c_sem, p_sem = infer_student_semesters(
        courses_by_code={c.code: c for c in ws_k24.courses},
        active_codes=ws_k24.active,
        registered_d1=ws_k24.registered_d1,
        earned_credits=42,
        active_credits=18,
        term="HK262",
        active_term="20261",
        target_semester=None,
        program_name=ws_k24.program_name,
        student_class="MT24KH01",
    )
    assert (c_sem, p_sem) == (5, 6)

    # (4) program_demo (active=(), target_semester=4, program_name="... (Từ 2024)")
    ws_demo = build_demo_workspace_for_program("ck__ky_thuat_co_khi__2024", target_semester=4)
    assert "(Từ 2024)" in ws_demo.program_name
    assert ws_demo.active == ()
    res_demo = solve_interactive(
        ws_demo,
        InteractiveFilter(min_credits=10, max_credits=18, allowed_prefixes=("L",)),
    )
    ps_demo = res_demo["student_profile"]["progress_summary"]
    assert ps_demo["current_semester"] is None
    assert ps_demo["effective_semester"] == 4


def test_dhnb_japanese_group_rules_unit_and_solver_end_to_end():
    # 1. is_japanese_language_course
    assert is_japanese_language_course("LA2025", "Tiếng Nhật 3") is True
    assert is_japanese_language_course("LA2027", "Tiếng Nhật 4") is True
    assert is_japanese_language_course("LA1045", "Tiếng Nhật 1") is True
    assert is_japanese_language_course("JP102", "Japanese 2") is True
    assert is_japanese_language_course("ZZ9999", "Tiếng Nhật 5") is True
    assert is_japanese_language_course("SP1043", "Văn hóa Nhật Bản") is False
    assert is_japanese_language_course("LA1003", "Anh văn 1") is False
    assert is_japanese_language_course("CO2017", "Hệ điều hành") is False

    # 2. resolve_dhnb_japanese_groups + section_matches_dhnb_japanese_rule
    r_khmt_code = resolve_dhnb_japanese_groups(
        allowed_prefixes=("A",), program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024"
    )
    assert r_khmt_code is not None and r_khmt_code["allowed_groups"] == ("A01", "A02")
    r_khmt_pid = resolve_dhnb_japanese_groups(
        allowed_prefixes=("A",), program_id="cse__khoa_hoc_may_tinh__2024"
    )
    assert r_khmt_pid is not None and r_khmt_pid["allowed_groups"] == ("A01", "A02")
    r_khmt_cls = resolve_dhnb_japanese_groups(allowed_prefixes=("A",), student_class="MT24KHM1")
    assert r_khmt_cls is not None and r_khmt_cls["allowed_groups"] == ("A01", "A02")

    assert section_matches_dhnb_japanese_rule("A01", ("A01", "A02")) is True
    assert section_matches_dhnb_japanese_rule("A01_A01", ("A01", "A02")) is True
    assert section_matches_dhnb_japanese_rule("a02", ("A01", "A02")) is True
    assert section_matches_dhnb_japanese_rule("a2", ("A01", "A02")) is True
    assert section_matches_dhnb_japanese_rule("A03", ("A01", "A02")) is False
    assert section_matches_dhnb_japanese_rule("A04_A01", ("A01", "A02")) is False
    assert section_matches_dhnb_japanese_rule("L01", ("A01", "A02")) is True

    # Other ĐHNB majors -> (A03, A04), including KTMT & Khoa Môi trường (mt__*)
    for kw in (
        {"program_id": "cse__ky_thuat_may_tinh__2024"},
        {"program_name": "Kỹ thuật Máy tính - DH_DHNB_7480106_2024"},
        {"program_id": "eee__ky_thuat_dien__2024", "program_name": "Kỹ thuật Điện ĐHNB"},
        {"program_id": "ck__ky_thuat_co_khi__2024", "program_name": "Kỹ thuật Cơ khí ĐHNB"},
        {"program_id": "mt__ky_thuat_moi_truong__2024", "program_name": "Kỹ thuật Môi trường ĐHNB"},
    ):
        r_other = resolve_dhnb_japanese_groups(allowed_prefixes=("A",), **kw)
        assert r_other is not None and r_other["allowed_groups"] == ("A03", "A04")

    # Non-ĐHNB prefixes -> None
    assert (
        resolve_dhnb_japanese_groups(
            allowed_prefixes=("L",), program_id="cse__khoa_hoc_may_tinh__2024"
        )
        is None
    )
    assert (
        resolve_dhnb_japanese_groups(
            allowed_prefixes=("CC",), program_id="cse__khoa_hoc_may_tinh__2024"
        )
        is None
    )

    def _slot(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="H6-201", campus="CS2")

    # 3. End-to-end solve_interactive: KHMTDHNB schedules only A01/A02 for LA2025, allows CO2017 A03
    ws_khmt = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        courses=(
            WorkspaceCourse(code="LA2025", name="Tiếng Nhật 3", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="LA2025", group="A01", registered=15, capacity=40, slots=(_slot(2, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A03", registered=10, capacity=40, slots=(_slot(3, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A04", registered=10, capacity=40, slots=(_slot(4, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A03", registered=20, capacity=60, slots=(_slot(5, 2, 4),)
            ),
        ),
    )
    flt_a = InteractiveFilter(min_credits=3, max_credits=9, allowed_prefixes=("A",), max_workload=5)
    res_khmt = solve_interactive(ws_khmt, flt_a)
    assert res_khmt["summary"]["dhnb_japanese_rule"]["allowed_groups"] == ["A01", "A02"]
    la_groups_khmt = {
        st["to_group"]
        for cl in res_khmt["clusters"]
        for st in cl["steps"]
        if st["code"] == "LA2025"
    }
    assert la_groups_khmt == {"A01"}
    co_groups_khmt = {
        st["to_group"]
        for cl in res_khmt["clusters"]
        for st in cl["steps"]
        if st["code"] == "CO2017"
    }
    assert "A03" in co_groups_khmt

    # KHMTDHNB excludes LA2025 with A01, A02 reason when only A03/A04 exist
    ws_khmt_only_34 = ws_khmt.model_copy(
        update={
            "sections": tuple(
                s for s in ws_khmt.sections if not (s.code == "LA2025" and s.group == "A01")
            )
        }
    )
    res_khmt_excl = solve_interactive(ws_khmt_only_34, flt_a)
    excl_map_khmt = {e["code"]: e["reason"] for e in res_khmt_excl["excluded"]}
    assert "LA2025" in excl_map_khmt
    assert "A01, A02" in excl_map_khmt["LA2025"]

    # 4. Other ĐHNB (Điện - Điện tử ĐHNB) schedules only A03/A04 for LA2025, allows EE2003 A01
    ws_ee = WorkspaceData(
        term="HK262",
        program_name="Kỹ thuật Điện - DH_DHNB_2024",
        program_id="eee__ky_thuat_dien__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        courses=(
            WorkspaceCourse(code="LA2025", name="Tiếng Nhật 3", credits=3, mandatory_term=4),
            WorkspaceCourse(code="EE2003", name="Mạch điện 1", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="LA2025", group="A01", registered=15, capacity=40, slots=(_slot(2, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A02", registered=15, capacity=40, slots=(_slot(3, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A03", registered=12, capacity=40, slots=(_slot(4, 2, 4),)
            ),
            WorkspaceSection(
                code="EE2003", group="A01", registered=20, capacity=60, slots=(_slot(5, 2, 4),)
            ),
        ),
    )
    res_ee = solve_interactive(ws_ee, flt_a)
    assert res_ee["summary"]["dhnb_japanese_rule"]["allowed_groups"] == ["A03", "A04"]
    la_groups_ee = {
        st["to_group"] for cl in res_ee["clusters"] for st in cl["steps"] if st["code"] == "LA2025"
    }
    assert la_groups_ee == {"A03"}
    ee_groups = {
        st["to_group"] for cl in res_ee["clusters"] for st in cl["steps"] if st["code"] == "EE2003"
    }
    assert "A01" in ee_groups

    # Other ĐHNB excludes LA2025 with A03, A04 reason when only A01/A02 exist
    ws_ee_only_12 = ws_ee.model_copy(
        update={
            "sections": tuple(
                s for s in ws_ee.sections if not (s.code == "LA2025" and s.group == "A03")
            )
        }
    )
    res_ee_excl = solve_interactive(ws_ee_only_12, flt_a)
    excl_map_ee = {e["code"]: e["reason"] for e in res_ee_excl["excluded"]}
    assert "LA2025" in excl_map_ee
    assert "A03, A04" in excl_map_ee["LA2025"]

    # 5. D1 behavior:
    # 5a. KHMTDHNB with D1 LA2025: A02 never swaps to A03/A04 even when allow_d1_edits=True
    ws_khmt_d1 = ws_khmt.model_copy(
        update={
            "registered_d1": {"LA2025": "A02"},
            "sections": (
                WorkspaceSection(
                    code="LA2025", group="A02", registered=20, capacity=40, slots=(_slot(2, 2, 4),)
                ),
                WorkspaceSection(
                    code="LA2025", group="A03", registered=10, capacity=40, slots=(_slot(3, 2, 4),)
                ),
                WorkspaceSection(
                    code="LA2025", group="A04", registered=10, capacity=40, slots=(_slot(4, 2, 4),)
                ),
                WorkspaceSection(
                    code="CO2017", group="A03", registered=20, capacity=60, slots=(_slot(5, 2, 4),)
                ),
            ),
        }
    )
    res_khmt_d1 = solve_interactive(
        ws_khmt_d1,
        InteractiveFilter(
            min_credits=3,
            max_credits=9,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_workload=5,
        ),
    )
    for cl in res_khmt_d1["clusters"]:
        for st in cl["steps"]:
            if st["code"] == "LA2025":
                assert st["to_group"] == "A02"

    # 5b. Other ĐHNB (KTMT ĐHNB) with D1 LA2025: A02 swaps to A03/A04 when allow_d1_edits=True,
    #     or emits mismatch warning when allow_d1_edits=False
    ws_ktmt_d1 = WorkspaceData(
        term="HK262",
        program_name="Kỹ thuật Máy tính - DH_DHNB_7480106_2024",
        program_id="cse__ky_thuat_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        registered_d1={"LA2025": "A02"},
        courses=(
            WorkspaceCourse(code="LA2025", name="Tiếng Nhật 3", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="LA2025", group="A02", registered=20, capacity=40, slots=(_slot(2, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A03", registered=12, capacity=40, slots=(_slot(3, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A04", registered=12, capacity=40, slots=(_slot(4, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A01", registered=20, capacity=60, slots=(_slot(5, 2, 4),)
            ),
        ),
    )
    res_ktmt_swap = solve_interactive(
        ws_ktmt_d1,
        InteractiveFilter(
            min_credits=3,
            max_credits=9,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_workload=5,
        ),
    )
    ktmt_la_groups = {
        st["to_group"]
        for cl in res_ktmt_swap["clusters"]
        for st in cl["steps"]
        if st["code"] == "LA2025"
    }
    assert ktmt_la_groups <= {"A03", "A04"} and len(ktmt_la_groups) >= 1

    res_ktmt_keep = solve_interactive(
        ws_ktmt_d1,
        InteractiveFilter(
            min_credits=3,
            max_credits=9,
            allowed_prefixes=("A",),
            allow_d1_edits=False,
            max_workload=5,
        ),
    )
    assert res_ktmt_keep["clusters"]
    assert any(
        "lệch quy tắc Tiếng Nhật" in w for w in res_ktmt_keep["clusters"][0]["tight_warnings"]
    )

    # 6. enforce_dhnb_japanese_groups=False lifts the restriction cleanly
    res_lifted = solve_interactive(
        ws_khmt_only_34,
        InteractiveFilter(
            min_credits=3,
            max_credits=9,
            allowed_prefixes=("A",),
            enforce_dhnb_japanese_groups=False,
            max_workload=5,
        ),
    )
    assert res_lifted["summary"]["dhnb_japanese_rule"] is None
    lifted_la_groups = {
        st["to_group"]
        for cl in res_lifted["clusters"]
        for st in cl["steps"]
        if st["code"] == "LA2025"
    }
    assert lifted_la_groups & {"A03", "A04"}


def test_exempt_pass_grade_aliases_and_diemdat_unlock_english_prereqs():
    """M/MIỄN/MIEN/Đ/ĐẠT/DAT aliases and diemDat=1 unlock LA1005 while preserving real grade D."""
    from hcmut_planner.domain.schedule import canonicalize_mybk_grade_letter
    from hcmut_planner.mybk.parsers import parse_mybk_ctdt_api_json

    # 1. tables.py canonicalization & normalization (NFC + NFD + case-insensitive, D stays D)
    for alias in ("M", "m", "MIỄN", "MIEN", "Mie\u0302\u0303n"):
        assert canonicalize_mybk_grade_letter(alias) == "MT"
        assert normalize_mybk_grade(alias, None) == ("MT", None)
        assert normalize_mybk_grade(None, alias) == ("MT", None)
    for alias in ("Đ", "đ", "ĐẠT", "DAT", "Đa\u0323t"):
        assert canonicalize_mybk_grade_letter(alias) == "DT"
        assert normalize_mybk_grade(alias, None) == ("DT", None)
        assert normalize_mybk_grade(None, alias) == ("DT", None)
    assert canonicalize_mybk_grade_letter("D") == "D"
    assert normalize_mybk_grade("D", "4.5") == ("D", 4.5)

    # 2. mybk_scanner.py HTML table parser
    ctdt_html = parse_mybk_ctdt_tables(
        "Ngành: Khoa học Máy tính\nSố tín chỉ tích lũy: 20/128",
        [
            [
                ["1", "LA1003", "Anh văn 1", "--", "M", "2"],
                ["2", "LA1005", "Anh văn 2", "--", "MIỄN", "2"],
                ["3", "MI1003", "GDQP", "--", "Đ", "0"],
                ["4", "PE1003", "GDTC 1", "--", "ĐẠT", "0"],
                ["5", "MT1003", "Giải tích 1", "4.5", "D", "4"],
            ]
        ],
    )
    assert ctdt_html["grades"]["LA1003"].letter == "MT"
    assert ctdt_html["grades"]["LA1005"].letter == "MT"
    assert ctdt_html["grades"]["MI1003"].letter == "DT"
    assert ctdt_html["grades"]["PE1003"].letter == "DT"
    assert ctdt_html["grades"]["MT1003"].letter == "D"
    assert ctdt_html["grades"]["MT1003"].score == pytest.approx(4.5)

    # 3. mybk_scanner.py API JSON parser (aliases + diemDat=1 fallback without clobbering MT)
    ctdt_api = parse_mybk_ctdt_api_json(
        student_info={"code": "2510001", "classCode": "MT25KH01"},
        ctdt_info={"tenctdt": "Khoa học Máy tính", "sotctl": "20/128"},
        ctdt_rows=[
            {"mamonhoc": "LA1003", "tenmonhoc": "Anh văn 1", "sotc": 2, "diemchu": "M"},
            {
                "mamonhoc": "LA1005",
                "tenmonhoc": "Anh văn 2",
                "sotc": 2,
                "diemchu": "",
                "diemso": None,
                "diemdat": 1,
            },
            {
                "mamonhoc": "MT1003",
                "tenmonhoc": "Giải tích 1",
                "sotc": 4,
                "diemchu": "D",
                "diemso": 4.5,
            },
        ],
        grade_rows=[
            # Empty letter/score with diemDat=1 must NOT overwrite existing MT on LA1003
            {"maMonHoc": "LA1003", "diemChu": "", "diemSo": None, "diemDat": 1},
            {"maMonHoc": "LA1007", "diemChu": "Đ", "diemSo": None, "diemDat": True},
            {"maMonHoc": "LA1009", "diemChu": "", "diemSo": None, "diemDat": 1},
        ],
    )
    assert ctdt_api["grades"]["LA1003"].letter == "MT"
    assert ctdt_api["grades"]["LA1005"].letter == "DT"
    assert ctdt_api["grades"]["LA1007"].letter == "DT"
    assert ctdt_api["grades"]["LA1009"].letter == "DT"
    assert ctdt_api["grades"]["MT1003"].letter == "D"
    assert ctdt_api["grades"]["MT1003"].score == pytest.approx(4.5)

    # 4. planner_advanced._grade_kind
    for alias in ("M", "MIỄN", "MIEN", "Đ", "ĐẠT", "DAT", "Đa\u0323t"):
        assert _grade_kind(Grade(code="LA1003", letter=alias)) == ("exempt", 0)
    assert _grade_kind(Grade(code="MT1003", letter="D", score=4.5)) == ("improvable", 40)

    # 5. _prepare_solve_context unlocks LA1005 when LA1003 has M or Đ, while D remains improvable
    for exempt_lt in ("M", "Đ"):
        ws_aud = WorkspaceData(
            term="HK262",
            target_semester=2,
            detected_prefix="L",
            courses=(
                WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
                WorkspaceCourse(
                    code="LA1005",
                    name="Anh văn 2",
                    credits=2,
                    mandatory_term=2,
                    rules=(Rule(kind="prerequisite", code="LA1003"),),
                ),
                WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, mandatory_term=1),
            ),
            grades=(
                Grade(code="LA1003", letter=exempt_lt),
                Grade(code="MT1003", letter="D", score=4.5),
            ),
            sections=(
                WorkspaceSection(
                    code="LA1005",
                    group="L01",
                    slots=(WorkspaceSlot(day=2, start=2, end=3, room="B4-201", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="MT1003",
                    group="L01",
                    slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-201", campus="CS2"),),
                ),
            ),
        )
        ctx_aud = _prepare_solve_context(
            ws_aud,
            InteractiveFilter(allowed_prefixes=("L",), allow_retake=True, enforce_tctl_gate=False),
        )
        assert "LA1003" not in ctx_aud.eligible_new_codes
        assert "LA1003" in ctx_aud.earned_codes
        assert "LA1005" in ctx_aud.eligible_new_codes
        assert "MT1003" in ctx_aud.improvable
        assert ctx_aud.improvable["MT1003"][1] == 40

    # 6. gpa_engine.build_gpa_workspace_summary + solve_interactive end-to-end unlock
    for exempt_lt, expected_canon in (("M", "MT"), ("Đ", "DT")):
        ws = WorkspaceData(
            term="HK262",
            earned_credits=10,
            courses=(
                WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
                WorkspaceCourse(
                    code="LA1005",
                    name="Anh văn 2",
                    credits=2,
                    mandatory_term=2,
                    rules=(Rule(kind="prerequisite", code="LA1003"),),
                ),
                WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, mandatory_term=1),
            ),
            grades=(
                Grade(code="LA1003", letter=exempt_lt),
                Grade(code="MT1003", letter="D", score=4.5),
            ),
            sections=(
                WorkspaceSection(
                    code="LA1005",
                    group="L01",
                    registered=10,
                    capacity=35,
                    slots=(WorkspaceSlot(day=2, start=2, end=3, room="B4-201", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="MT1003",
                    group="L01",
                    registered=10,
                    capacity=60,
                    slots=(WorkspaceSlot(day=3, start=2, end=4, room="B4-202", campus="CS1"),),
                ),
            ),
        )
        gpa_sum = build_gpa_workspace_summary(ws)
        by_code = {row["code"]: row for row in gpa_sum["graded_courses"]}
        assert by_code["LA1003"]["letter"] == expected_canon
        assert by_code["LA1003"]["is_exempt"] is True
        assert by_code["LA1003"]["counted_in_gpa"] is False
        assert by_code["MT1003"]["letter"] == "D"
        assert by_code["MT1003"]["is_exempt"] is False
        assert by_code["MT1003"]["counted_in_gpa"] is True
        assert gpa_sum["current"]["exempt_credits"] == 2

        res = solve_interactive(
            ws, InteractiveFilter(min_credits=2, max_credits=10, allowed_prefixes=("L",))
        )
        assert res["status"] == "OPTIMAL"
        cand_codes = {c["code"] for c in res["candidates"]}
        excl_map = {e["code"]: e for e in res["excluded"]}
        assert "LA1005" in cand_codes
        assert "LA1003" in excl_map and excl_map["LA1003"]["category"] == "completed"


def test_audit_h4_failed_and_improvable_exempt_from_academic_gates_only() -> None:
    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=40,  # < 55 -> unlocks_3xxx=False
        courses=(
            WorkspaceCourse(
                code="CO3029",
                name="Khai phá Dữ liệu",
                credits=3,
                groups=("F.1",),
                rules=(
                    Rule(kind="prerequisite", code="CO9001"),
                    Rule(kind="recommended", code="CO9002"),
                ),
            ),
            WorkspaceCourse(
                code="CO3065",
                name="CNPM nâng cao",
                credits=3,
                groups=("F.2",),
                rules=(
                    Rule(kind="prior", code="CO9003"),
                    Rule(kind="recommended", code="CO9004"),
                ),
            ),
            WorkspaceCourse(code="SP1035", name="Chủ nghĩa XHKH", credits=2, groups=("B.1",)),
            WorkspaceCourse(
                code="CO3061",
                name="Nhập môn Trí tuệ Nhân tạo",
                credits=3,
                groups=("F.5",),
                rules=(Rule(kind="prerequisite", code="CO9001"),),
            ),
            WorkspaceCourse(code="CO3099", name="Đồ án Tổng hợp", credits=1, groups=("E.1",)),
            WorkspaceCourse(
                code="IM1023", name="Quản lý sản xuất cho kỹ sư", credits=3, groups=("B.2.3",)
            ),
            WorkspaceCourse(
                code="IM1025", name="Quản lý dự án cho kỹ sư", credits=3, groups=("B.2.3",)
            ),
        ),
        grades=(
            Grade(code="CO3029", letter="F", score=2.5, attempted=True),
            Grade(code="CO3065", letter="C", score=6.0, attempted=True),
            Grade(code="SP1035", letter="F", score=2.0, attempted=True),
            Grade(code="CO3099", letter="F", score=2.0, attempted=True),
            Grade(code="IM1023", letter="F", score=2.5, attempted=True),
            Grade(code="IM1025", letter="A", score=9.0, attempted=True),
        ),
        sections=(
            WorkspaceSection(
                code="CO3029",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO3065",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-102", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SP1035",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=4, start=2, end=3, room="C6-201", campus="CS1"),),
            ),
            WorkspaceSection(
                code="CO3061",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-103", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO3099",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=6, start=2, end=3, room="H6-104", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1023",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="H6-105", campus="CS2"),),
            ),
        ),
    )

    # 1. Failed & improvable courses bypass TCTL, TQ/HT, unmet KN, and political skip;
    #    ungraded courses, satisfied B.2.3, and exclude_projects remain enforced.
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=2,
            max_credits=12,
            allowed_prefixes=("A",),
            enforce_tctl_gate=True,
            exclude_unmet_kn_specialty=True,
            exclude_political_skip=True,
            exclude_projects=True,
            tier2_mode="balanced",
            max_workload=5,
        ),
    )
    cand_codes = {c["code"] for c in res["candidates"]}
    excl_by_code = {e["code"]: e for e in res["excluded"]}
    assert {"CO3029", "CO3065", "SP1035"} <= cand_codes
    assert "CO3061" in excl_by_code and excl_by_code["CO3061"]["category"] == "prereq_gate"
    assert "CO3099" in excl_by_code and excl_by_code["CO3099"]["category"] == "filtered"
    assert "IM1023" in excl_by_code and excl_by_code["IM1023"]["category"] == "completed"

    # 2. focus_track="no_specialty" still filters failed/improvable specialty unless overridden
    res_nospec = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=2,
            max_credits=12,
            allowed_prefixes=("A",),
            focus_track="no_specialty",
            tier2_mode="balanced",
            max_workload=5,
        ),
    )
    excl_nospec = {e["code"]: e for e in res_nospec["excluded"]}
    assert "CO3029" in excl_nospec and excl_nospec["CO3029"]["category"] == "filtered"
    assert "CO3065" in excl_nospec and excl_nospec["CO3065"]["category"] == "filtered"

    res_override = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=2,
            max_credits=12,
            allowed_prefixes=("A",),
            focus_track="no_specialty",
            exclude_projects=True,
            force_include_codes=("CO3029", "CO3099", "IM1023"),
            tier2_mode="balanced",
            max_workload=5,
        ),
    )
    ov_cands = {c["code"] for c in res_override["candidates"]}
    assert {"CO3029", "CO3099", "IM1023"} <= ov_cands


def test_audit_m2_scanner_active_est_no_double_count_passed_retake() -> None:
    courses = {
        "MT1005": WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4),
        "PH1003": WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4),
        "ZZ3001": WorkspaceCourse(code="ZZ3001", name="Chuyên ngành năm 3", credits=3),
    }
    base_ctdt = {
        "program_name": "Synthetic Scanner Test",
        "student_class": "ZZ2501",
        "earned_credits": 52,
        "gpa_4": 3.0,
        "gpa_10": 7.5,
        "courses": courses,
        "grades": {
            "MT1005": Grade(code="MT1005", letter="C", score=6.0),
            "PH1003": Grade(code="PH1003", letter="F", score=2.0),
        },
    }

    # 1. Active retake of already-passed MT1005 (C) must NOT add to active_credits / projected_tctl
    enr_passed_retake = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=base_ctdt,
        tkb_data={
            "active_term": "HK261",
            "student_class": "ZZ2501",
            "active": ["MT1005"],
            "active_courses": {},
            "detected_prefix": "A",
            "tkb_rows": [],
        },
        registered_d1={},
        enrichment={},
    )
    st_pass = enr_passed_retake["standing"]
    assert st_pass.active_credits == 0
    assert st_pass.projected_tctl == 52
    assert st_pass.unlocks_3xxx is False
    assert "ZZ3001" not in enr_passed_retake["wanted_codes"]

    # 2. Active retake of failed PH1003 (F) IS counted, while passed MT1005 is still excluded
    enr_mixed = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=base_ctdt,
        tkb_data={
            "active_term": "HK261",
            "student_class": "ZZ2501",
            "active": ["MT1005", "PH1003"],
            "active_courses": {},
            "detected_prefix": "A",
            "tkb_rows": [],
        },
        registered_d1={},
        enrichment={},
    )
    st_mix = enr_mixed["standing"]
    assert st_mix.active_credits == 4
    assert st_mix.projected_tctl == 56
    assert st_mix.unlocks_3xxx is True
    assert "ZZ3001" in enr_mixed["wanted_codes"]

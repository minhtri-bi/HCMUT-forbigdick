"""Unit and integration tests for HCMUT rules, interactive CP-SAT solver, MyBK scanner, and web UI."""

from __future__ import annotations

import csv
import io
import json
import re
import shutil
import subprocess
import threading
import time
from http.client import HTTPMessage
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener, urlopen
from urllib.response import addinfourl

import pytest
from pydantic import ValidationError

from hcmut_planner import webapp
from hcmut_planner.app import errors as app_errors
from hcmut_planner.app import queues as app_queues
from hcmut_planner.app import routes_workspace as app_routes_workspace
from hcmut_planner.app import schemas as app_schemas
from hcmut_planner.app import server as app_server
from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.app import state as app_state
from hcmut_planner.app import workspace_store as app_workspace_store
from hcmut_planner.app.schemas import FetchExtraCoursesRequest, ScanStartRequest
from hcmut_planner.app.server import create_server
from hcmut_planner.catalog import store as catalog_store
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
from hcmut_planner.cli import _default_local_root
from hcmut_planner.domain.calendar_math import (
    date_of_index,
    parse_semester_number,
    parse_week_pipe_string,
    period_to_hm,
    resolve_start_monday_utc,
)
from hcmut_planner.domain.models import (
    CustomBusySlot,
    Grade,
    InteractiveFilter,
    Rule,
    ScanAudit,
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import campus, normalize_mybk_grade, parse_week_mask
from hcmut_planner.domain.text import infer_intake_year, infer_target_semester_for_intake
from hcmut_planner.mybk import enrichment as mybk_enrichment
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk import security as mybk_security
from hcmut_planner.mybk.enrichment import (
    _build_dkmh_workspace_course,
    _expand_sparse_search_prefixes,
)
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    _cookiejar_from_storage_state,
    _merge_cookiejar_into_storage_state,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    clear_shared_dkmh_cache,
)
from hcmut_planner.mybk.parsers import (
    extract_active_from_tkb_json,
    extract_dot_dk_code,
    parse_dkmh_dot_list_html,
    parse_dkmh_ketqua_html,
    parse_dkmh_schedule_window,
    parse_dkmh_sections_html,
    parse_dkmh_semester_map,
    parse_dkmh_term_courses_html,
    parse_dot_dk_key,
    parse_mybk_ctdt_tables,
    parse_mybk_tkb_tables,
    select_latest_dkmh_dot,
)
from hcmut_planner.mybk.scanner import (
    _quick_refresh_dkmh_via_http,
    ping_mybk_session_readonly,
    quick_fetch_extra_courses_via_http,
    scan_mybk_readonly,
)
from hcmut_planner.mybk.security import (
    ALLOWED_DKMH_POST,
    URL_DKMH,
    has_valid_mybk_cookies,
    is_request_allowed_readonly,
)
from hcmut_planner.mybk.tkb_paste_parser import (
    extract_tkb_rows_from_json,
    parse_bkalendar_paste,
)
from hcmut_planner.planner.calendar_ics import (
    build_calendar_export_bundle,
    build_dkmh_window_event,
    format_ical_calendar,
    safe_ics_filename,
)
from hcmut_planner.planner.eligibility import _prepare_solve_context
from hcmut_planner.planner.export import export_clusters_csv, export_plan_detail_csv
from hcmut_planner.planner.rubric import _grade_kind, score_plan_rubric
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    PLAN_RANKING_LABELS,
    PLAN_RANKING_WEIGHTS,
    WORKLOAD_RUBRIC,
    WORKLOAD_SCALE,
    assess_course,
    assess_tctd_warning,
    build_plan_ranking_rubric,
    check_tctl_gate,
    compute_transitive_unlocks,
    course_catalog_label,
    effective_plan_ranking_weights,
    evaluate_standing,
    focus_relevance,
    is_management_b23,
    is_project_course,
    is_retake_eligible_course,
    reconcile_earned_credits,
)
from hcmut_planner.rules.config import (
    is_japanese_language_course,
    load_local_khmt_enrichment,
    pe_part,
)
from hcmut_planner.rules.gpa import (
    HCMUT_GRADE_SCALE,
    build_gpa_workspace_summary,
    calculate_course_target,
    classify_gpa4,
    next_gpa_tier,
    round_score_1,
    score_to_grade,
    simulate_gpa_projection,
)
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


def _sample_hk262_workspace() -> WorkspaceData:
    courses = (
        WorkspaceCourse(code="CO2003", name="Cấu trúc Dữ liệu và Giải thuật", credits=4),
        WorkspaceCourse(code="CO2007", name="Kiến trúc Máy tính", credits=4),
        WorkspaceCourse(code="MT2013", name="Xác suất và Thống kê", credits=4),
        WorkspaceCourse(code="CO2011", name="Mô hình hóa Toán học", credits=3),
        WorkspaceCourse(code="CO2001", name="Kỹ năng Chuyên nghiệp cho Kỹ sư", credits=3),
        WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
        WorkspaceCourse(code="CO2039", name="Lập trình Nâng cao", credits=3),
        WorkspaceCourse(
            code="SP1033", name="Kinh tế Chính trị Mác - Lênin", credits=2, groups=("B.1",)
        ),
        WorkspaceCourse(code="LA2025", name="Tiếng Nhật - Kiến thức ngôn ngữ 4", credits=0),
        WorkspaceCourse(
            code="CO3029", name="Khai phá Dữ liệu", credits=3, groups=("F.1", "F.3", "F.5")
        ),
        WorkspaceCourse(
            code="CO3135",
            name="Lập trình cho Trí tuệ nhân tạo và Khoa học dữ liệu",
            credits=3,
            groups=("F.2", "F.3", "F.5"),
            rules=(
                Rule(kind="prerequisite", code="CO1027"),
                Rule(kind="prerequisite", code="CO2003"),
            ),
        ),
        WorkspaceCourse(
            code="CO3133",
            name="Học sâu và Ứng dụng",
            credits=3,
            groups=("F.3", "F.5"),
            rules=(Rule(kind="recommended", code="CO3061"),),
        ),
        WorkspaceCourse(
            code="CO3101", name="Đồ án Tổng hợp - hướng CNPM", credits=1, groups=("E.1",)
        ),
        WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, groups=("A",)),
        WorkspaceCourse(
            code="IM1023", name="Quản lý Sản xuất cho Kỹ sư", credits=3, groups=("B.2.3",)
        ),
        WorkspaceCourse(code="IM1013", name="Kinh tế học Đại cương", credits=3, groups=("B.2.3",)),
    )
    sections = (
        WorkspaceSection(
            code="CO2017",
            group="A01_A01",
            registered=24,
            capacity=40,
            slots=(
                WorkspaceSlot(day=2, start=8, end=12, room="C6-508", campus="CS1"),
                WorkspaceSlot(day=6, start=11, end=12, room="B1-301", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A01_A02",
            registered=25,
            capacity=40,
            slots=(
                WorkspaceSlot(day=4, start=5, end=6, room="B1-303", campus="CS1"),
                WorkspaceSlot(day=5, start=8, end=12, room="C6-508", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A01_A01",
            registered=23,
            capacity=40,
            slots=(
                WorkspaceSlot(day=3, start=8, end=12, room="C6-508", campus="CS1"),
                WorkspaceSlot(day=4, start=5, end=6, room="B1-303", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="SP1033",
            group="A02",
            registered=74,
            capacity=80,
            slots=(WorkspaceSlot(day=6, start=8, end=9, room="C6-401", campus="CS1"),),
        ),
        WorkspaceSection(
            code="LA2025",
            group="A02",
            registered=16,
            capacity=25,
            slots=(
                WorkspaceSlot(day=3, start=2, end=4, room="B10-205", campus="CS1"),
                WorkspaceSlot(day=4, start=2, end=4, room="B10-205", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="LA2025",
            group="A01",
            registered=24,
            capacity=47,
            slots=(
                WorkspaceSlot(day=3, start=8, end=10, room="B9-203", campus="CS1"),
                WorkspaceSlot(day=4, start=8, end=10, room="B9-203", campus="CS1"),
            ),
        ),
        WorkspaceSection(
            code="CO3029",
            group="A01",
            registered=9,
            capacity=80,
            slots=(WorkspaceSlot(day=5, start=8, end=9, room="C6-401", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CO3135",
            group="A01",
            registered=23,
            capacity=80,
            slots=(WorkspaceSlot(day=3, start=4, end=5, room="B6-306", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CO3133",
            group="A01",
            registered=35,
            capacity=70,
            slots=(WorkspaceSlot(day=6, start=7, end=8, room="B4-305", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CO3101",
            group="A01",
            registered=4,
            capacity=500,
            slots=(WorkspaceSlot(day=2, start=2, end=2, room="B4-101", campus="CS1"),),
        ),
        WorkspaceSection(
            code="MT1005",
            group="A01",
            registered=64,
            capacity=80,
            slots=(WorkspaceSlot(day=2, start=2, end=4, room="C4-501", campus="CS1"),),
        ),
        WorkspaceSection(
            code="MT1005",
            group="A02",
            registered=67,
            capacity=80,
            slots=(WorkspaceSlot(day=4, start=7, end=9, room="B6-301", campus="CS1"),),
        ),
        WorkspaceSection(
            code="IM1023",
            group="A02",
            registered=17,
            capacity=80,
            slots=(WorkspaceSlot(day=4, start=10, end=11, room="B4-501", campus="CS1"),),
        ),
        WorkspaceSection(
            code="IM1013",
            group="A01",
            registered=4,
            capacity=80,
            slots=(WorkspaceSlot(day=3, start=11, end=12, room="C5-503", campus="CS1"),),
        ),
    )
    return WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        active_term="HK261",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        detected_prefix="A",
        earned_credits=42,
        gpa_4=2.8,
        gpa_10=7.12,
        courses=courses,
        grades=(
            Grade(code="CO1027", letter="B+", score=8.0, attempted=True),
            Grade(code="MT1005", letter="C", score=6.0, attempted=True),
        ),
        active=("CO2003", "CO2007", "MT2013", "CO2011", "CO2001"),
        registered_d1={
            "CO2017": "A01_A01",
            "CO2039": "A01_A02",
            "SP1033": "A02",
            "LA2025": "A02",
        },
        sections=sections,
    )


def test_interactive_solver_data_light_retake_and_pairwise_conflict():
    ws = _sample_hk262_workspace()
    flt = InteractiveFilter(
        min_credits=14,
        max_credits=18,
        allowed_prefixes=("A",),
        focus_track="data",
        max_workload=3,
        exclude_projects=True,
        allow_retake=True,
        prefer_retake_over_hard_specialty=True,
        exclude_unmet_kn_specialty=True,
    )
    res = solve_interactive(ws, flt)
    assert res["status"] == "OPTIMAL"
    assert res["standing"]["year_level"] == "SV_N3"

    # CO3101 (project) and CO3133 (unmet KN CO3061) must be excluded.
    excluded_codes = {e["code"] for e in res["excluded"]}
    assert "CO3101" in excluded_codes
    assert "CO3133" in excluded_codes

    # Top clusters must reach 18 TC using Data Core (CO3029 or CO3135) + MT1005 retake + light IM.
    top_sets = [{c["code"] for c in cl["added_courses"]} for cl in res["clusters"][:2]]
    assert {"CO3029", "MT1005", "IM1023"} in top_sets
    assert {"CO3135", "MT1005", "IM1013"} in top_sets

    # Pairwise diagnostics must prove CO3029 x CO3135 conflict in Class A.
    pairs = {frozenset((cf["code_a"], cf["code_b"])) for cf in res["pairwise_conflicts"]}
    assert frozenset(("CO3029", "CO3135")) in pairs

    # Check safe D2 action ordering on the CO3029 plan: CO3029 must come AFTER CO2039 swap.
    p_co3029 = next(
        cl
        for cl in res["clusters"]
        if {c["code"] for c in cl["added_courses"]} == {"CO3029", "MT1005", "IM1023"}
    )
    step_codes = [s["code"] for s in p_co3029["steps"] if s["step"].startswith("Bước")]
    assert step_codes.index("CO2039") < step_codes.index("CO3029")
    assert step_codes.index("MT1005") < step_codes.index("CO2039")

    # Export CSVs must have UTF-8 BOM and full Vietnamese course names.
    plan_csv = export_plan_detail_csv(p_co3029, "HK262")
    assert plan_csv.startswith(b"\xef\xbb\xbf")
    text = plan_csv.decode("utf-8-sig")
    assert "Khai phá Dữ liệu" in text
    assert "Giải tích 2" in text

    cl_csv = export_clusters_csv(res)
    assert cl_csv.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(cl_csv.decode("utf-8-sig"))))
    assert len(rows) >= 3


def test_mybk_readonly_policy_blocks_all_mutations():
    assert is_request_allowed_readonly("POST", "https://sso.hcmut.edu.vn/cas/login")
    assert is_request_allowed_readonly(
        "GET", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"
    )
    for ep in ALLOWED_DKMH_POST:
        assert is_request_allowed_readonly("POST", f"https://mybk.hcmut.edu.vn{ep}")

    # Every mutation / unknown DKMH / non-HTTPS / write to MyBK SPA must be blocked!
    for method, url in [
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/xoaKetQuaDangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/hieuChinhDangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/doiNhomLop.action"),
        ("GET", "https://mybk.hcmut.edu.vn/dkmh/xoaKetQuaDangKy.action"),
        ("POST", "https://mybk.hcmut.edu.vn/api/dang-ky"),
        ("DELETE", "https://mybk.hcmut.edu.vn/app/sinh-vien/tkb"),
        ("GET", "http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action"),
    ]:
        assert not is_request_allowed_readonly(method, url), f"Should block {method} {url}"


def test_mybk_html_parsers_extract_real_hcmut_structures():
    sec_html = """
    <table class="gridTable">
      <tr>
        <td class="item_list">A01_A01</td>
        <td class="item_list">23/40</td>
        <td class="item_list">V</td>
        <td class="item_list">A01</td>
        <td class="item_list">GV</td>
        <td class="item_list">A01</td>
        <td class="item_list">GV2</td>
        <td class="item_list">80</td>
        <td class="item_list">Chọn</td>
      </tr>
      <tr>
        <td></td>
        <td colspan="7">
          <table class="table">
            <tr><th>Thứ</th><th>Tiết</th><th>Phòng</th><th>CS</th><th>BT</th><th>Tuần</th></tr>
            <tr><td>Thứ 3</td><td>- - - - - - - 8 9 10 11 12</td><td>C6-508</td><td>CS1</td><td></td><td>------7---1---5</td></tr>
            <tr><td>Thứ 4</td><td>- - - - 5 6</td><td>B1-303</td><td>CS1</td><td></td><td>123--6789</td></tr>
          </table>
        </td>
      </tr>
    </table>
    """
    secs = parse_dkmh_sections_html("CO2039", sec_html)
    assert len(secs) == 1
    assert secs[0].group == "A01_A01"
    assert secs[0].registered == 23 and secs[0].capacity == 40
    assert [(sl.day, sl.start, sl.end, sl.room, sl.campus) for sl in secs[0].slots] == [
        (3, 8, 12, "C6-508", "CS1"),
        (4, 5, 6, "B1-303", "CS1"),
    ]

    kq_html = """
    <div class="panel panel-default">
      <div class="panel-heading"><h4 class="panel-title">SP1033 - K/tế Chính Trị</h4></div>
      <div class="panel-body"><table><tr><th>Nhóm</th><th>DK</th></tr><tr><td>A02</td><td>74/80</td></tr></table></div>
    </div>
    """
    assert parse_dkmh_ketqua_html(kq_html) == {"SP1033": "A02"}

    ctdt = parse_mybk_ctdt_tables(
        "Ngành: Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024\n"
        "Số tín chỉ tích lũy: 42/113\nĐiểm TBTL hệ 10: 7.12/10\nĐiểm TBTL hệ 4: 2.8/4.0",
        [
            [
                ["1", "MT1005", "Giải tích 2", "6.0", "C", "4"],
                ["2", "LA1003", "Anh văn 1", "12", "--", "2"],
            ]
        ],
    )
    assert ctdt["program_name"] == "Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024"
    assert ctdt["earned_credits"] == 42
    assert ctdt["gpa_4"] == 2.8
    assert ctdt["gpa_10"] == 7.12
    assert ctdt["grades"]["MT1005"].letter == "C"
    assert ctdt["grades"]["LA1003"].letter == "MT"

    tkb = parse_mybk_tkb_tables(
        "20272 - Học kỳ 2\n20261 - Học kỳ 1 Năm học 2026 - 2027(Hiện hành)\n20252 - Học kỳ 2",
        [[["CO2007", "Kiến trúc Máy tính", "A01_A01"], ["CO2003", "CTDL & GT", "A01_A02"]]],
    )
    assert tkb["active_term"] == "20261"
    assert tkb["active"] == ["CO2007", "CO2003"]
    assert tkb["detected_prefix"] == "A"


def test_webapp_localhost_security_and_end_to_end_api(tmp_path):
    with pytest.raises(ValueError, match="127.0.0.1"):
        create_server(host="0.0.0.0", port=0, root_dir=tmp_path)

    server, _state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    assert server.allow_reuse_address is False
    port = server.server_address[1]
    # A second server requesting the same occupied port must automatically pick a different port.
    server2, _state2 = create_server(host="127.0.0.1", port=port, root_dir=tmp_path)
    try:
        assert server2.server_address[1] != port
    finally:
        server2.server_close()
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. GET / returns HTML with CSRF token and BKalendar studio + top ribbon structure
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)
        assert 'id="btnThemeToggle"' in html
        assert 'id="smartProfileStrip"' in html
        assert 'id="btnOpenSettings"' in html
        assert 'id="settingsDrawer"' in html
        assert 'id="drawerTier2Details"' in html
        assert 'id="drawerScheduleDetails"' in html
        assert 'id="drawerAdvancedDetails"' in html
        assert 'id="btnSmartSuggest"' not in html
        assert 'id="smartProfilePopover"' not in html
        assert 'id="filterControlsPanel"' not in html
        assert 'id="btnTabBkalendar"' in html
        assert 'id="viewBkalendar"' in html
        assert 'id="btnScanCurrentTkb"' in html
        assert 'id="bkalWeekGrid"' in html
        assert 'id="bkalPreviewViewSwitch"' in html
        assert 'id="bkalTimetableControls"' in html
        assert 'id="bkalUpstreamLink"' in html
        assert "https://github.com/bkalendar/bkalendar.github.io" in html
        assert 'id="planRosterGrid"' not in html
        assert 'id="calendarExportModal"' not in html
        assert "bkal-footer-credit" not in html

        # 2. POST without CSRF must be rejected (403)
        req_bad = Request(
            f"{base}/api/workspace/load",
            data=b'{"source":"demo"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req_bad)
        assert exc.value.code == 403

        # 3. POST /api/workspace/load with custom HK262 workspace + valid CSRF
        ws = _sample_hk262_workspace()
        req_load = Request(
            f"{base}/api/workspace/load",
            data=json.dumps({"source": "json", "workspace": ws.model_dump(mode="json")}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_load) as resp:
            loaded = json.loads(resp.read().decode("utf-8"))
        assert loaded["ok"] and len(loaded["result"]["clusters"]) >= 2

        # 4. POST /api/export/plan.csv returns UTF-8 BOM CSV
        req_csv = Request(
            f"{base}/api/export/plan.csv",
            data=json.dumps(
                {"rank": 1, "selection_id": loaded["result"]["clusters"][0]["selection_id"]}
            ).encode(),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_csv) as resp:
            csv_bytes = resp.read()
        assert csv_bytes.startswith(b"\xef\xbb\xbf")
        assert "Thứ tự bấm" in csv_bytes.decode("utf-8-sig")

        # 5. Static CSS / JS contract & offline safety checks
        with urlopen(f"{base}/static/styles.css") as resp:
            assert resp.status == 200
            css_text = resp.read().decode("utf-8")
        assert "font-style: italic" not in css_text
        assert "transition: all" not in css_text
        assert "http://" not in css_text and "https://" not in css_text
        assert "prefers-reduced-motion" in css_text
        assert "prefers-reduced-transparency" in css_text
        assert "scroll-padding-top" in css_text
        assert 'data-theme="dark"' in css_text

        with urlopen(f"{base}/static/app.js") as resp:
            assert resp.status == 200
            js_text = resp.read().decode("utf-8")
        assert "settingsDrawer" in js_text and "syncUrlHash" in js_text and "loginModal" in js_text

        # 6. Strict Request DTO validation rejects wrong types, extra fields, and invalid bounds
        for endpoint, raw_body in [
            (
                "/api/scan/start",
                b'{"mode":"credentials","username":"u","password":"p","headless":"false"}',
            ),
            (
                "/api/scan/start",
                b'{"mode":"credentials","username":"u","password":"p","extra_field":1}',
            ),
            ("/api/workspace/load", b'{"source":"json"}'),
            ("/api/export/plan.csv", b'{"rank":0}'),
            ("/api/solve", b'{"min_credits":20,"max_credits":14}'),
            ("/api/solve", b'{"allowed_prefixes":["CI"]}'),
        ]:
            req_inv = Request(
                f"{base}{endpoint}",
                data=raw_body,
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with pytest.raises(HTTPError) as exc_inv:
                urlopen(req_inv)
            assert exc_inv.value.code == 400

        # 7. GET /api/state exposes real HCMUT available_prefixes summary
        with urlopen(f"{base}/api/state") as resp:
            st_data = json.loads(resp.read().decode("utf-8"))
        avail = st_data["workspace_meta"]["available_prefixes"]
        assert any(p["code"] == "A" and p["count"] > 0 for p in avail)
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_solver_enforces_max_workload_without_retake_pref_and_no_double_count_active_retake():
    ws_base = _sample_hk262_workspace()
    # Add a heavy 4-TC course (CO3005 workload=5) and mark already-earned MT1005 inside active
    ws = ws_base.model_copy(
        update={
            "earned_credits": 42,
            "active": (*ws_base.active, "MT1005"),
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(code="CO3005", name="Nguyên lý Ngôn ngữ Lập trình", credits=4),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="CO3005",
                    group="A01",
                    registered=10,
                    capacity=80,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B4-201", campus="CS1"),),
                ),
            ),
        }
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            allowed_prefixes=("A",),
            max_workload=3,
            prefer_retake_over_hard_specialty=False,
            assume_current_term_passed=True,
        ),
    )
    # CO3005 (workload 5/5) must still be excluded even when prefer_retake_over_hard_specialty=False.
    excluded = {e["code"]: e["reason"] for e in res["excluded"]}
    assert "CO3005" in excluded and "vượt ngưỡng" in excluded["CO3005"]
    # MT1005 (4 TC, already earned with C) in active must NOT be double-counted into active_credits.
    # active non-earned = CO2003(4)+CO2007(4)+MT2013(4)+CO2011(3)+CO2001(3) = 18 TC (not 22 TC).
    assert res["standing"]["active_credits"] == 18


def test_workload_rubric_scoring_and_unified_two_tier_classification():
    assert len(WORKLOAD_RUBRIC) == 6
    assert [s["level"] for s in WORKLOAD_SCALE] == ["1/5", "2/5", "3/5", "4/5", "5/5"]

    a_im = assess_course(
        "IM1025",
        "Quản lý Dự án cho Kỹ sư",
        3,
        ("B.2.3",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_im.workload == 1 and a_im.tier == 2 and a_im.tier_label == "Tầng 2 · Tự chọn"
    assert a_im.workload_score <= 1 and len(a_im.workload_factors) >= 2

    a_sp = assess_course(
        "SP1035",
        "Chủ nghĩa Xã hội Khoa học",
        2,
        ("B.1",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        mandatory_term=4,
        target_semester=4,
    )
    assert a_sp.workload == 1 and a_sp.tier == 1 and a_sp.tier_label == "Tầng 1 · Bắt buộc"

    a_retake = assess_course(
        "MT1005",
        "Giải tích 2",
        4,
        ("A",),
        is_retake=True,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes={"MT1005"},
    )
    assert (
        a_retake.workload == 2
        and a_retake.tier == 2
        and a_retake.tier_label == "Tầng 2 · Cải thiện"
    )
    assert any("-2đ" in f for f in a_retake.workload_factors)

    a_data = assess_course(
        "CO3029",
        "Khai phá Dữ liệu",
        3,
        ("F.1", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_data.workload == 3 and a_data.tier == 2

    a_compiler = assess_course(
        "CO3005",
        "Nguyên lý Ngôn ngữ Lập trình",
        4,
        ("C",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_compiler.workload == 5 and a_compiler.tier == 1

    a_gap = assess_course(
        "CO3133",
        "Học sâu và Ứng dụng",
        3,
        ("F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=("CO3061",),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert a_gap.workload == 5
    assert any("+2đ" in f and "KN" in f for f in a_gap.workload_factors)


def test_tier2_flexible_modes_retake_threshold_and_max_retakes():
    ws_base = _sample_hk262_workspace()
    # Add one Tier-1 mandatory course (SP1035) alongside Tier-2 electives and MT1005 retake
    ws = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(
                    code="SP1035",
                    name="Chủ nghĩa Xã hội Khoa học",
                    credits=2,
                    groups=("B.1",),
                    mandatory_term=4,
                ),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="SP1035",
                    group="A03",
                    registered=50,
                    capacity=80,
                    slots=(WorkspaceSlot(day=5, start=2, end=3, room="C6-402", campus="CS1"),),
                ),
            ),
        }
    )

    # 1. new_only excludes MT1005 retake while returning rubric metadata
    r_new = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="new_only",
        ),
    )
    assert len(r_new["workload_rubric"]) == 6 and len(r_new["workload_scale"]) == 5
    assert all(c["code"] != "MT1005" for cl in r_new["clusters"] for c in cl["added_courses"])
    assert any(e["code"] == "MT1005" for e in r_new["excluded"])

    # 2. retake_only keeps Tier-1 mandatory (SP1035) and retake (MT1005), excludes Tier-2 electives
    r_ret = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=10,
            max_credits=16,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="retake_only",
        ),
    )
    cand_codes = {c["code"] for c in r_ret["candidates"]}
    assert "SP1035" in cand_codes and "MT1005" in cand_codes
    assert "CO3029" not in cand_codes and "IM1023" not in cand_codes

    # 3. prefer_new vs prefer_retake shifts top pick when choosing 1 Tier-2 course (d1=8TC, cap=12TC)
    r_pnew = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=11,
            max_credits=12,
            allowed_prefixes=("A",),
            max_workload=3,
            focus_track="all",
            tier2_mode="prefer_new",
            max_d1_edits=0,
        ),
    )
    r_pret = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=11,
            max_credits=12,
            allowed_prefixes=("A",),
            max_workload=3,
            focus_track="all",
            tier2_mode="prefer_retake",
            max_d1_edits=0,
        ),
    )
    assert r_pnew["clusters"][0]["added_courses"][0]["is_retake"] is False
    assert r_pret["clusters"][0]["added_courses"][0]["code"] == "MT1005"

    # 4. retake_min_grade="D+" filters out C-graded MT1005
    r_dplus = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
            retake_min_grade="D+",
        ),
    )
    assert all(c["code"] != "MT1005" for c in r_dplus["candidates"])

    # 5. max_retakes=0 caps retakes at 0 even in balanced mode
    r_zero = solve_interactive(
        ws_base,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
            max_retakes=0,
        ),
    )
    assert all(
        sum(1 for c in cl["added_courses"] if c["is_retake"]) == 0 for cl in r_zero["clusters"]
    )
    # Every added course exposes tier, workload_score, and workload_factors
    sample_c = r_zero["clusters"][0]["added_courses"][0]
    assert sample_c["tier"] in (1, 2)
    assert isinstance(sample_c["workload_score"], int)
    assert len(sample_c["workload_factors"]) >= 2


def test_pe_block_completion_and_zero_credit_anti_stuffing():
    # Detects PE parts from both J.1/J.2 groups and fallback code/name when catalog group is missing
    assert pe_part("PE1023", "Võ (Vovinam, Karate, Taewondo) (Học phần 1)", ()) == 1
    assert pe_part("PE1047", "Võ (Vovinam, Karate, Taewondo) (Học phần 2)", ()) == 2
    assert pe_part("PE1041", "Cầu lông (Học phần 2)", ("J.2",)) == 2
    assert pe_part("CO3029", "Khai phá Dữ liệu", ("F.1",)) is None

    ws_base = _sample_hk262_workspace()
    pe_courses = (
        WorkspaceCourse(code="PE1023", name="Võ (Học phần 1)", credits=0, groups=()),
        WorkspaceCourse(code="PE1041", name="Cầu lông (Học phần 2)", credits=0, groups=("J.2",)),
        WorkspaceCourse(code="PE1035", name="Bóng chuyền (Học phần 2)", credits=0, groups=("J.2",)),
        WorkspaceCourse(code="PE1039", name="Bóng rổ (Học phần 2)", credits=0, groups=("J.2",)),
        WorkspaceCourse(code="PE1047", name="Võ (Học phần 2)", credits=0, groups=()),
        WorkspaceCourse(code="SP1043", name="Văn hóa Nhật", credits=0, groups=()),
    )
    pe_sections = (
        WorkspaceSection(
            code="PE1035",
            group="CC03",
            registered=10,
            capacity=40,
            slots=(WorkspaceSlot(day=4, start=10, end=12, room="B12-SAN1", campus="CS1"),),
        ),
        WorkspaceSection(
            code="PE1039",
            group="CC02",
            registered=10,
            capacity=40,
            slots=(WorkspaceSlot(day=3, start=10, end=12, room="B12-SAN1", campus="CS1"),),
        ),
        WorkspaceSection(
            code="PE1047",
            group="CC02",
            registered=10,
            capacity=40,
            slots=(WorkspaceSlot(day=2, start=5, end=6, room="B12-SAN1", campus="CS1"),),
        ),
        WorkspaceSection(
            code="SP1043",
            group="A01",
            registered=7,
            capacity=60,
            slots=(WorkspaceSlot(day=6, start=2, end=3, room="A4-411", campus="CS1"),),
        ),
    )

    # Case A: Student already passed PE1023 (HP1) & PE1041 (HP2) -> all other PE HP2 must be excluded,
    # and 0-credit unpinned SP1043 must NOT be auto-stuffed into plans.
    ws_done = ws_base.model_copy(
        update={
            "courses": (*ws_base.courses, *pe_courses),
            "sections": (*ws_base.sections, *pe_sections),
            "grades": (
                *ws_base.grades,
                Grade(code="PE1023", letter="B", score=7.0, attempted=True),
                Grade(code="PE1041", letter="C", score=6.0, attempted=True),
            ),
        }
    )
    res_done = solve_interactive(
        ws_done,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            focus_track="data",
        ),
    )
    excl_map = {e["code"]: e["reason"] for e in res_done["excluded"]}
    for pe_code in ("PE1035", "PE1039", "PE1047"):
        assert pe_code in excl_map and "Học phần 2" in excl_map[pe_code]
    assert all(
        not c["code"].startswith("PE") for cl in res_done["clusters"] for c in cl["added_courses"]
    )
    # SP1043 (0 TC) stays selectable in candidates, but is not auto-stuffed when unpinned
    assert any(c["code"] == "SP1043" for c in res_done["candidates"])
    assert all(c["code"] != "SP1043" for cl in res_done["clusters"] for c in cl["added_courses"])
    # Pinning SP1043 explicitly still works!
    res_pin = solve_interactive(
        ws_done,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            pinned_codes=("SP1043",),
        ),
    )
    assert any(c["code"] == "SP1043" for c in res_pin["clusters"][0]["added_courses"])

    # Case B: Student has NOT passed PE Part 2 yet -> solver picks at most 1 PE Part 2 sport per plan
    ws_todo = ws_base.model_copy(
        update={
            "courses": (*ws_base.courses, *pe_courses),
            "sections": (*ws_base.sections, *pe_sections),
        }
    )
    res_todo = solve_interactive(
        ws_todo,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            focus_track="data",
        ),
    )
    for cl in res_todo["clusters"]:
        pe2_count = sum(
            1 for c in cl["added_courses"] if c["code"] in {"PE1035", "PE1039", "PE1047"}
        )
        assert pe2_count <= 1


def test_zero_credit_courses_never_evaluated_as_retake():
    assert not is_retake_eligible_course("PE1041", "Cầu lông (Học phần 2)", 0, ("J.2",))
    assert not is_retake_eligible_course("LA1053", "Tiếng Nhật 2", 0, ())
    assert not is_retake_eligible_course("MI1003", "Giáo dục Quốc phòng", 0, ("I",))
    assert not is_retake_eligible_course("SA4001", "Hoạt động sinh viên", 0, ("K",))
    assert is_retake_eligible_course("MT1005", "Giải tích 2", 4, ("A",))

    # Even if assess_course is called with is_retake=True on a 0-credit course, it refuses retake status
    a_zero = assess_course(
        "LA1053",
        "Tiếng Nhật 2",
        0,
        (),
        is_retake=True,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes={"LA1053"},
    )
    assert a_zero.is_retake is False
    assert a_zero.tier_label != "Tầng 2 · Cải thiện"

    # Interactive solver: 0-credit courses graded C never enter retake candidates, even in retake_only mode
    ws_base = _sample_hk262_workspace()
    ws = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0, groups=()),
                WorkspaceCourse(
                    code="PE1041", name="Cầu lông (Học phần 2)", credits=0, groups=("J.2",)
                ),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="LA1053",
                    group="A01",
                    registered=10,
                    capacity=30,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B9-203", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="PE1041",
                    group="CC01",
                    registered=10,
                    capacity=40,
                    slots=(WorkspaceSlot(day=3, start=10, end=12, room="B12-SAN1", campus="CS1"),),
                ),
            ),
            "grades": (
                *ws_base.grades,
                Grade(code="LA1053", letter="C", score=6.1, attempted=True),
                Grade(code="PE1041", letter="C", score=6.0, attempted=True),
            ),
        }
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=10,
            max_credits=16,
            allowed_prefixes=(),
            max_workload=3,
            tier2_mode="retake_only",
        ),
    )
    cand_codes = {c["code"] for c in res["candidates"]}
    assert "MT1005" in cand_codes
    assert "LA1053" not in cand_codes and "PE1041" not in cand_codes
    excl = {e["code"]: e["reason"] for e in res["excluded"]}
    assert "môn 0 TC không tính GPA" in excl["LA1053"]
    assert "môn 0 TC không tính GPA" in excl["PE1041"]

    # Production eligibility audit also blocks 0-credit courses from allow_retake=True
    ws_zero = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        courses=(
            WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4),
        ),
        grades=(
            Grade(code="LA1053", letter="C", score=6.1, attempted=True),
            Grade(code="MT1005", letter="C", score=6.0, attempted=True),
        ),
        sections=(
            WorkspaceSection(
                code="LA1053",
                group="L01",
                slots=(WorkspaceSlot(day=2, start=2, end=3, room="B4-101", campus="CS1"),),
            ),
            WorkspaceSection(
                code="MT1005",
                group="L01",
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
        ),
    )
    ctx_zero = _prepare_solve_context(
        ws_zero,
        InteractiveFilter(allowed_prefixes=("L",), allow_retake=True, enforce_tctl_gate=False),
    )
    assert "MT1005" in ctx_zero.eligible_new_codes
    assert "LA1053" not in ctx_zero.eligible_new_codes
    assert "0 TC" in ctx_zero.excluded_reasons["LA1053"]


def test_timetable_slots_expose_parsed_start_week():
    ws_base = _sample_hk262_workspace()
    # Attach real MyBK week masks to CO2017 (LT week 1, Lab week 11)
    updated_secs = []
    for sec in ws_base.sections:
        if sec.code == "CO2017" and sec.group == "A01_A01":
            sl0, sl1 = sec.slots[0], sec.slots[1]
            updated_secs.append(
                sec.model_copy(
                    update={
                        "slots": (
                            sl0.model_copy(
                                update={"weeks_raw": "----------1-3-5-7-------------", "weeks": ()}
                            ),
                            sl1.model_copy(
                                update={"weeks_raw": "123--6789-12345678------------", "weeks": ()}
                            ),
                        )
                    }
                )
            )
        else:
            updated_secs.append(sec)
    ws = ws_base.model_copy(update={"sections": tuple(updated_secs)})
    res = solve_interactive(
        ws,
        InteractiveFilter(min_credits=14, max_credits=18, allowed_prefixes=("A",), max_workload=3),
    )
    all_items = [
        it
        for day_list in res["clusters"][0]["day_schedule"].values()
        for it in day_list
        if it["code"] == "CO2017"
    ]
    start_weeks = sorted(it["start_week"] for it in all_items)
    assert start_weeks == [1, 11]
    lab_item = next(it for it in all_items if it["start_week"] == 11)
    assert lab_item["week_list"] == [11, 13, 15, 17]


def test_failed_zero_credit_course_prioritized_after_mandatory():
    ws_base = _sample_hk262_workspace()

    # Case 1: Failed 0-credit courses (LA1053 graded F, MI1003 graded KD) MUST be prioritized
    # as required re-registrations (Tier 1, is_failed_retake=True), even in new_only + max_retakes=0
    ws_fail = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0, groups=()),
                WorkspaceCourse(
                    code="MI1003", name="Giáo dục Quốc phòng", credits=0, groups=("I",)
                ),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="LA1053",
                    group="A01",
                    registered=10,
                    capacity=30,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B9-203", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="MI1003",
                    group="A01",
                    registered=10,
                    capacity=60,
                    slots=(WorkspaceSlot(day=6, start=2, end=3, room="A4-101", campus="CS1"),),
                ),
            ),
            "grades": (
                *ws_base.grades,
                Grade(code="LA1053", letter="F", score=2.5, attempted=True),
                Grade(code="MI1003", letter="KD", score=None, attempted=True),
            ),
        }
    )
    res_fail = solve_interactive(
        ws_fail,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=(),
            max_workload=3,
            tier2_mode="new_only",
            max_retakes=0,
        ),
    )
    top1_by_code = {c["code"]: c for c in res_fail["clusters"][0]["added_courses"]}
    assert "LA1053" in top1_by_code and "MI1003" in top1_by_code
    assert top1_by_code["LA1053"]["tier"] == 1
    assert top1_by_code["LA1053"]["is_failed_retake"] is True
    assert top1_by_code["LA1053"]["is_retake"] is False

    # Case 2: When a failed 0-credit course (LA1053 F) conflicts at the exact same slot with a
    # credit-bearing Tier-1 mandatory course (SP1035 2 TC), the credit-bearing mandatory wins!
    ws_clash = ws_base.model_copy(
        update={
            "courses": (
                *ws_base.courses,
                WorkspaceCourse(
                    code="SP1035",
                    name="Chủ nghĩa Xã hội Khoa học",
                    credits=2,
                    groups=("B.1",),
                    mandatory_term=4,
                ),
                WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0, groups=()),
            ),
            "sections": (
                *ws_base.sections,
                WorkspaceSection(
                    code="SP1035",
                    group="A01",
                    registered=10,
                    capacity=80,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="C6-402", campus="CS1"),),
                ),
                WorkspaceSection(
                    code="LA1053",
                    group="A01",
                    registered=10,
                    capacity=30,
                    slots=(WorkspaceSlot(day=2, start=5, end=6, room="B9-203", campus="CS1"),),
                ),
            ),
            "grades": (
                *ws_base.grades,
                Grade(code="LA1053", letter="F", score=2.5, attempted=True),
            ),
        }
    )
    res_clash = solve_interactive(
        ws_clash,
        InteractiveFilter(min_credits=13, max_credits=16, allowed_prefixes=(), max_workload=3),
    )
    clash_codes = {c["code"] for c in res_clash["clusters"][0]["added_courses"]}
    assert "SP1035" in clash_codes and "LA1053" not in clash_codes

    # Case 3: Production eligibility audit keeps failed 0-credit courses eligible to retake
    ws_fail_zero = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính (ĐHNB)",
        detected_prefix="A",
        courses=(WorkspaceCourse(code="LA1053", name="Tiếng Nhật 2", credits=0),),
        grades=(Grade(code="LA1053", letter="F", score=2.5, attempted=True),),
        sections=(
            WorkspaceSection(
                code="LA1053",
                group="A01",
                slots=(WorkspaceSlot(day=2, start=2, end=3, room="B4-101", campus="CS1"),),
            ),
        ),
    )
    ctx_fail_zero = _prepare_solve_context(
        ws_fail_zero,
        InteractiveFilter(allowed_prefixes=("A",), allow_retake=False, enforce_tctl_gate=False),
    )
    assert "LA1053" in ctx_fail_zero.failed_codes
    assert "LA1053" in ctx_fail_zero.eligible_new_codes


def test_dkmh_latest_dot_parsing_and_selection():
    # Chronological <semester>_<round> ordering across terms and phases
    ordered = [
        "HK262_D1",
        "HK262_D2",
        "HK262_HC",
        "HK262_BS",
        "HK263_D1",
        "HK271_D1",
        "HK271_D2",
    ]
    keys = [parse_dot_dk_key(x) for x in ordered]
    assert keys == sorted(keys) and len(set(keys)) == len(ordered)

    assert extract_dot_dk_code("Đợt đăng ký 262_D2 (Chính quy)") == ("HK262_D2", "HK262")
    assert extract_dot_dk_code("20262-D2 Đợt 2") == ("HK262_D2", "HK262")
    assert extract_dot_dk_code("HK271_HC Hiệu chỉnh") == ("HK271_HC", "HK271")

    # Multi-row HTML within HK262 (D1 listed first, D2 second) + newer term HK271_D1
    html_262 = """
    <table>
      <tr onclick="getLichDangKyByDotDKId(this, 101, 501, true, 'Đã đóng')">
        <td>HK262_D1</td><td>Đợt 1 HK262</td>
      </tr>
      <tr onclick="getLichDangKyByDotDKId(this, 102, 502, false, '')">
        <td>HK262_D2</td><td>Đợt 2 HK262</td>
      </tr>
    </table>
    """
    html_271 = """
    <table>
      <tr onclick="getLichDangKyByDotDKId(this, 201, 601, true, 'Chưa mở')">
        <td>HK271_D1</td><td>Đợt 1 HK271</td>
      </tr>
    </table>
    """
    dots_262 = parse_dkmh_dot_list_html("710", html_262)
    assert len(dots_262) == 2
    latest_262 = select_latest_dkmh_dot(dots_262)
    assert latest_262 is not None and latest_262["dot_code"] == "HK262_D2"
    assert latest_262["dot_id"] == "502"

    all_dots = dots_262 + parse_dkmh_dot_list_html("720", html_271)
    latest_all = select_latest_dkmh_dot(all_dots)
    assert latest_all is not None
    assert latest_all["dot_code"] == "HK271_D1" and latest_all["term_code"] == "HK271"

    # Explicit user hint overrides auto-latest cleanly
    picked_d1 = select_latest_dkmh_dot(all_dots, target_hint="HK262_D1")
    assert picked_d1 is not None and picked_d1["dot_code"] == "HK262_D1"

    # WorkspaceData accepts available_dots and remains backwards-compatible without it
    ws_old = WorkspaceData.model_validate({"term": "HK262", "dot_dk_name": "HK262_D2"})
    assert ws_old.available_dots == ()
    ws_new = WorkspaceData(
        term="HK271", dot_dk_name="HK271_D1", available_dots=("HK271_D1", "HK262_D2", "HK262_D1")
    )
    assert ws_new.available_dots[0] == "HK271_D1"


def test_webapp_health_and_public_demo_safety(tmp_path):
    # Default local mode still rejects 0.0.0.0
    with pytest.raises(ValueError, match="127.0.0.1"):
        create_server(host="0.0.0.0", port=0, root_dir=tmp_path, public_demo=False)

    # Explicit public_demo=True allows 0.0.0.0, preloads demo, exposes /health, and blocks /api/scan/start
    server, _state = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, public_demo=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/health") as resp:
            assert resp.status == 200
            h_data = json.loads(resp.read().decode("utf-8"))
        assert h_data["status"] == "ok"
        assert h_data["mode"] == "public_demo"
        assert h_data["has_workspace"] is True

        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        with opener.open(f"{base}/api/state") as resp:
            st_data = json.loads(resp.read().decode("utf-8"))
        assert st_data["public_demo"] is True
        assert st_data["has_workspace"] is True

        # MyBK credential scan must be blocked (403) in public_demo mode (with valid cookie + CSRF)
        req_scan = Request(
            f"{base}/api/scan/start",
            data=b'{"mode":"credentials","username":"u","password":"p"}',
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            opener.open(req_scan)
        assert exc.value.code == 403
        err_body = json.loads(exc.value.read().decode("utf-8"))
        assert "Demo công khai" in err_body["error"]
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_webapp_cloud_mode_multi_user_session_isolation(tmp_path):
    server, _state = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/health") as resp:
            assert resp.status == 200
            h_data = json.loads(resp.read().decode("utf-8"))
        assert h_data["status"] == "ok"
        assert h_data["mode"] == "cloud"
        assert h_data["has_workspace"] is False

        jar_a, jar_b = CookieJar(), CookieJar()
        client_a = build_opener(HTTPCookieProcessor(jar_a))
        client_b = build_opener(HTTPCookieProcessor(jar_b))

        with client_a.open(f"{base}/") as resp_a:
            set_cookie_a = resp_a.headers.get("Set-Cookie", "")
            html_a = resp_a.read().decode("utf-8")
        with client_b.open(f"{base}/") as resp_b:
            set_cookie_b = resp_b.headers.get("Set-Cookie", "")
            html_b = resp_b.read().decode("utf-8")

        assert "hcmut_sid=" in set_cookie_a and "HttpOnly" in set_cookie_a
        assert "hcmut_sid=" in set_cookie_b and "HttpOnly" in set_cookie_b
        assert set_cookie_a != set_cookie_b

        m_a = re.search(r'name="csrf-token" content="([^"]+)"', html_a)
        m_b = re.search(r'name="csrf-token" content="([^"]+)"', html_b)
        assert m_a is not None and m_b is not None
        csrf_a, csrf_b = m_a.group(1), m_b.group(1)
        assert csrf_a != csrf_b

        # User A loads custom HK262 workspace -> stays strictly in User A's RAM, zero disk cache, zero leak to User B
        ws_a = _sample_hk262_workspace().model_dump(mode="json")
        req_load_a = Request(
            f"{base}/api/workspace/load",
            data=json.dumps({"source": "json", "workspace": ws_a}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with client_a.open(req_load_a) as resp:
            assert resp.status == 200

        assert not (tmp_path / "data" / "cache" / "latest_workspace.json").exists()

        with client_a.open(f"{base}/api/state") as resp:
            st_a = json.loads(resp.read().decode("utf-8"))
        with client_b.open(f"{base}/api/state") as resp:
            st_b = json.loads(resp.read().decode("utf-8"))

        assert st_a["cloud_mode"] is True
        assert st_a["public_demo"] is False
        assert st_a["allow_interactive_browser"] is False
        assert st_a["has_cache"] is False
        assert st_a["has_workspace"] is True
        assert st_a["workspace_meta"]["term"] == "HK262"
        assert st_b["has_workspace"] is False
        assert st_b["workspace_meta"] is None

        # Interactive desktop Edge window must be rejected (400) in cloud mode
        req_inter = Request(
            f"{base}/api/scan/start",
            data=b'{"mode":"interactive"}',
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            client_a.open(req_inter)
        assert exc.value.code == 400

        # Clearing User A's session resets User A back to clean empty landing state (no demo)
        req_clear = Request(
            f"{base}/api/session/clear",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with client_a.open(req_clear) as resp:
            assert resp.status == 200
            clr_data = json.loads(resp.read().decode("utf-8"))
        assert clr_data["ok"] is True
        assert clr_data["csrf_token"] != csrf_a

        with client_a.open(f"{base}/api/state") as resp:
            st_a_after = json.loads(resp.read().decode("utf-8"))
        assert st_a_after["has_workspace"] is False
        assert st_a_after["workspace_meta"] is None
    finally:
        server.shutdown()
        th.join()
        server.server_close()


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


def test_dkmh_schedule_window_parsing_and_quick_seat_api(tmp_path):
    # 1. Standard MyBK getLichDangKy.action HTML with dd/mm/yyyy HH:MM
    lich_html = """
    <table>
      <tr><td>Đợt 2 HK262</td><td>12/12/2026 08:00:00</td><td>15/12/2026 17:00</td></tr>
    </table>
    """
    assert parse_dkmh_schedule_window(lich_html) == ("12/12/2026 08:00", "15/12/2026 17:00")

    # 2. Swapped HH:MM dd/mm/yyyy and date-only fallback
    assert parse_dkmh_schedule_window("Từ 08:30 12/12/2026 đến 17:00 15/12/2026") == (
        "12/12/2026 08:30",
        "15/12/2026 17:00",
    )
    assert parse_dkmh_schedule_window("12/12/2026 - 15/12/2026") == ("12/12/2026", "15/12/2026")

    # 3. ScanStartRequest normalizes & deduplicates only_codes cleanly
    req_q = ScanStartRequest(
        mode="credentials",
        username="sv.test",
        password="pw",
        only_codes=[" co2017 ", "sp1035", "CO2017"],
    )
    assert req_q.only_codes == ["CO2017", "SP1035"]

    # 4. /api/state exposes dot_start, dot_end, dot_is_open, dot_status_note
    ws = _sample_hk262_workspace().model_copy(
        update={
            "dot_start": "12/12/2026 08:00",
            "dot_end": "15/12/2026 17:00",
            "dot_is_open": False,
            "dot_status_note": "Chưa đến thời gian đăng ký",
        }
    )
    ws_path = tmp_path / "ws.json"
    ws_path.write_text(ws.model_dump_json(), encoding="utf-8")
    server, _st = create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path, preload_workspace=ws_path
    )
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/state") as resp:
            st_data = json.loads(resp.read().decode("utf-8"))
        meta = st_data["workspace_meta"]
        assert meta["dot_start"] == "12/12/2026 08:00"
        assert meta["dot_end"] == "15/12/2026 17:00"
        assert meta["dot_is_open"] is False
        assert meta["dot_status_note"] == "Chưa đến thời gian đăng ký"
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_single_login_ram_session_reuse_and_expiry_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # a) ScanStartRequest(mode="session", only_codes=["CO2017"]) validates without username/password
    req_sess = ScanStartRequest(mode="session", only_codes=["co2017"])
    assert req_sess.mode == "session"
    assert req_sess.only_codes == ["CO2017"]
    assert req_sess.username == ""
    assert req_sess.password == ""

    # b) & c) Local server: missing RAM session -> 400 SESSION_EXPIRED; RAM session never leaks to
    # /api/state, repr(), or latest_workspace.json; /api/session/clear wipes RAM session
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        with urlopen(f"{base}/api/state") as resp:
            st_initial = json.loads(resp.read().decode("utf-8"))
        assert st_initial["has_mybk_session"] is False

        req_no_sess = Request(
            f"{base}/api/scan/start",
            data=b'{"mode":"session","only_codes":["CO2017"]}',
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_no_sess:
            urlopen(req_no_sess)
        assert exc_no_sess.value.code == 400
        err_no_sess = json.loads(exc_no_sess.value.read().decode("utf-8"))
        assert "SESSION_EXPIRED" in err_no_sess["error"]

        st.mybk_storage_state = {
            "cookies": [{"name": "JSESSIONID", "value": "secret_cookie_val"}],
            "origins": [],
        }
        assert "secret_cookie_val" not in repr(st)

        # Save workspace to disk cache and ensure storage_state cookies never touch disk or /api/state
        ws_sample = _sample_hk262_workspace()
        req_load = Request(
            f"{base}/api/workspace/load",
            data=json.dumps(
                {"source": "json", "workspace": ws_sample.model_dump(mode="json")}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_load) as resp:
            assert resp.status == 200

        with urlopen(f"{base}/api/state") as resp:
            raw_state = resp.read().decode("utf-8")
        st_with_sess = json.loads(raw_state)
        assert st_with_sess["has_mybk_session"] is True
        assert "secret_cookie_val" not in raw_state

        cache_file = tmp_path / "data" / "cache" / "latest_workspace.json"
        assert cache_file.exists()
        assert "secret_cookie_val" not in cache_file.read_text(encoding="utf-8")

        req_clear = Request(
            f"{base}/api/session/clear",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_clear) as resp:
            assert resp.status == 200
        with urlopen(f"{base}/api/state") as resp:
            st_cleared = json.loads(resp.read().decode("utf-8"))
        assert st_cleared["has_mybk_session"] is False
        assert st.mybk_storage_state is None
    finally:
        server.shutdown()
        th.join()
        server.server_close()

    # d) Cloud mode Set-Cookie includes HttpOnly and Max-Age=1800
    cloud_srv, _cloud_st = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    cloud_base = f"http://127.0.0.1:{cloud_srv.server_address[1]}"
    cloud_th = threading.Thread(target=cloud_srv.serve_forever, daemon=True)
    cloud_th.start()
    try:
        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{cloud_base}/") as resp_c:
            set_cookie = resp_c.headers.get("Set-Cookie", "")
        assert "HttpOnly" in set_cookie
        assert "Max-Age=1800" in set_cookie
    finally:
        cloud_srv.shutdown()
        cloud_th.join()
        cloud_srv.server_close()

    # e) _default_local_root resolves repo dirs vs empty working directories
    repo_dir = tmp_path / "repo_dir"
    repo_dir.mkdir()
    (repo_dir / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    assert _default_local_root(repo_dir) == repo_dir.resolve()
    assert _default_local_root(empty_dir) == Path.home() / ".hcmut_planner"

    # f) Monkeypatch webapp.scan_mybk_readonly to test session capture, reuse, and expiry wipe
    calls: list[dict[str, object]] = []
    ws_mock = _sample_hk262_workspace()
    captured_cookies = {
        "cookies": [{"name": "JSESSIONID", "value": "ram_only_token_1"}],
        "origins": [],
    }
    refreshed_cookies = {
        "cookies": [{"name": "JSESSIONID", "value": "ram_only_token_2"}],
        "origins": [],
    }
    fail_expired = {"flag": False}

    def _fake_scan(**kwargs):
        calls.append(kwargs)
        if fail_expired["flag"]:
            raise ValueError("SESSION_EXPIRED: Phiên MyBK đã hết hạn, vui lòng đăng nhập lại.")
        sess_out = kwargs.get("session_out")
        if isinstance(sess_out, dict):
            sess_out.clear()
            if kwargs.get("mode") == "credentials":
                sess_out.update(captured_cookies)
            else:
                sess_out.update(refreshed_cookies)
        return ws_mock

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan)
    app_st = app_state.AppState(root_dir=tmp_path / "scan_state")

    def _wait_done() -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with app_st.lock:
                if app_st.scan_status in {"done", "error"}:
                    return
            time.sleep(0.01)
        raise AssertionError("Background scan thread did not finish in time.")

    # Step 1: credentials login populates st.mybk_storage_state via session_out
    app_st.start_scan(mode="credentials", username="sv.demo", password="pw", headless=True)
    _wait_done()
    assert app_st.scan_status == "done"
    assert app_st.mybk_storage_state == captured_cookies
    assert app_st.has_mybk_session() is True
    assert calls[-1]["storage_state"] is None

    # Step 2: subsequent session quick-refresh passes exact saved storage_state back in
    app_st.start_scan(mode="session", only_codes=("CO2017",))
    _wait_done()
    assert app_st.scan_status == "done"
    assert calls[-1]["mode"] == "session"
    assert calls[-1]["storage_state"] == captured_cookies
    assert app_st.mybk_storage_state == refreshed_cookies

    # Step 3: SESSION_EXPIRED wipes st.mybk_storage_state to None and sets scan_status == "error"
    fail_expired["flag"] = True
    app_st.start_scan(mode="session", only_codes=("CO2017",))
    _wait_done()
    assert app_st.scan_status == "error"
    assert "SESSION_EXPIRED" in app_st.scan_error
    assert app_st.mybk_storage_state is None
    assert app_st.has_mybk_session() is False


def test_plan_ranking_rubric_modes_and_meaningful_ordering():
    valid_modes = (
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
    expected_keys = [
        "credits_progress",
        "roadmap_timing",
        "zero_credit_compliance",
        "capstone_runway",
        "curriculum_unlock",
        "block_quota_fit",
        "weekly_rhythm",
        "schedule_quality",
        "workload_balance",
        "academic_fit",
        "d1_stability",
        "seat_safety",
    ]
    valid_grades = {"Rất đẹp", "Tốt", "Khá", "Cân nhắc"}

    # e) InteractiveFilter accepts all 8 rank_mode values and rejects invalid values
    for mode in valid_modes:
        assert sum(PLAN_RANKING_WEIGHTS[mode].values()) == 100
        assert PLAN_RANKING_LABELS.get(mode)
        rubric = build_plan_ranking_rubric(mode)
        assert [item["key"] for item in rubric] == expected_keys
        assert sum(item["max_score"] for item in rubric) == 100
        assert all(item["active"] is True for item in rubric)
        flt_ok = InteractiveFilter(rank_mode=mode)
        assert flt_ok.rank_mode == mode

    with pytest.raises(ValidationError):
        InteractiveFilter.model_validate({"rank_mode": "invalid_mode"})

    # a) Every returned cluster has valid 8-criterion rubric metadata & whole-term metrics across all 6 modes
    ws = _sample_hk262_workspace()
    for mode in valid_modes:
        res = solve_interactive(
            ws,
            InteractiveFilter(
                min_credits=14,
                max_credits=18,
                allowed_prefixes=("A",),
                focus_track="data",
                max_workload=3,
                rank_mode=mode,
            ),
        )
        assert res["rank_mode"] == mode
        assert [item["key"] for item in res["plan_ranking_rubric"]] == expected_keys
        assert sum(item["max_score"] for item in res["plan_ranking_rubric"]) == 100
        assert res["plan_ranking_modes"] == [
            {"id": k, "label": v} for k, v in PLAN_RANKING_LABELS.items()
        ]
        assert len(res["clusters"]) >= 2

        for cand in res["candidates"]:
            assert isinstance(cand["unlocks_codes"], list)

        prev_score = 101.0
        for idx, cl in enumerate(res["clusters"], start=1):
            assert cl["rank"] == idx
            assert 0.0 <= cl["rubric_score"] <= 100.0
            assert cl["rubric_score"] <= prev_score + 1e-9
            prev_score = cl["rubric_score"]
            assert cl["rubric_grade"] in valid_grades
            assert isinstance(cl["rubric_summary"], str) and cl["rubric_summary"].strip()
            bd = cl["rubric_breakdown"]
            assert [b["key"] for b in bd] == expected_keys
            assert all(0.0 <= b["score"] <= b["max_score"] for b in bd)
            assert abs(sum(b["score"] for b in bd) - cl["rubric_score"]) <= 0.1 + 1e-9
            assert isinstance(cl["term_avg_workload"], float)
            assert isinstance(cl["heavy_btl_count"], int) and cl["heavy_btl_count"] >= 2
            assert isinstance(cl["study_days"], int) and cl["study_days"] >= 1
            assert isinstance(cl["free_weekdays"], int) and 0 <= cl["free_weekdays"] <= 5
            assert isinstance(cl["max_daily_periods"], int)
            assert isinstance(cl["has_saturday"], bool)
            assert isinstance(cl["early_late_count"], int)
            assert isinstance(cl["unlocks_total"], int)
            assert isinstance(cl["gpa_leverage_points"], float)
            for c_item in cl["added_courses"]:
                assert isinstance(c_item["unlocks_codes"], list)
            for day_list in cl["day_schedule"].values():
                for slot in day_list:
                    assert isinstance(slot["unlocks_codes"], list)

    # b) Under balanced and keep_d1, a 0-D1-swap / 0-tight plan strictly beats a 1-D1-swap / 3-tight plan
    base_cluster = {
        "total_credits": 18,
        "d1_edits_count": 0,
        "avg_workload": 2.0,
        "max_workload": 3,
        "term_avg_workload": 2.3,
        "heavy_btl_count": 2,
        "study_days": 4,
        "free_weekdays": 1,
        "max_daily_periods": 6,
        "has_saturday": False,
        "early_late_count": 0,
        "unlocks_total": 1,
        "gpa_leverage_points": 0.0,
        "specialty": "F.1/F.3/F.5",
        "focus_hits": 1,
        "has_retake": False,
        "kn_warnings": [],
        "tight_warnings": [],
        "lunch_tips": [],
        "campus_switches": 0,
        "idle_periods": 4,
        "added_courses": [
            {
                "code": "CO3029",
                "credits": 3,
                "tier": 2,
                "workload": 3,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 3,
                "specialty_groups": ["F.1", "F.3", "F.5"],
                "unlocks_codes": ["CO4029"],
            },
            {
                "code": "IM1023",
                "credits": 3,
                "tier": 2,
                "workload": 1,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 0,
                "specialty_groups": [],
                "unlocks_codes": [],
            },
        ],
    }
    risky_cluster = {
        **base_cluster,
        "d1_edits_count": 1,
        "tight_warnings": [
            "CO3029 A01 sát chỗ (75/80)",
            "IM1023 A02 sát chỗ (76/80)",
            "CO2039 A01_A01 sát chỗ (35/40)",
        ],
    }
    for mode in ("balanced", "keep_d1"):
        flt_mode = InteractiveFilter(min_credits=14, max_credits=18, rank_mode=mode)
        s_clean, g_clean, bd_clean, _ = score_plan_rubric(
            base_cluster, flt_mode, has_d1=True, max_possible_credits=18
        )
        s_risky, _g_risky, bd_risky, _ = score_plan_rubric(
            risky_cluster, flt_mode, has_d1=True, max_possible_credits=18
        )
        assert s_clean > s_risky
        assert g_clean == "Rất đẹp"
        bd_c_map = {b["key"]: b["score"] for b in bd_clean}
        bd_r_map = {b["key"]: b["score"] for b in bd_risky}
        assert bd_c_map["d1_stability"] > bd_r_map["d1_stability"]
        assert bd_c_map["seat_safety"] > bd_r_map["seat_safety"]

    # End-to-end keep_d1 check: 0-swap/open-seat 15 TC plan beats 1-swap/tight-seat 15 TC plan
    ws_keep = _sample_hk262_workspace().model_copy(
        update={
            "sections": tuple(
                s.model_copy(update={"registered": 78, "capacity": 80})
                if s.code in {"CO3029", "CO3135"}
                else s
                for s in _sample_hk262_workspace().sections
            )
        }
    )
    res_keep = solve_interactive(
        ws_keep,
        InteractiveFilter(
            min_credits=14,
            max_credits=15,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="keep_d1",
        ),
    )
    assert res_keep["clusters"][0]["d1_edits_count"] == 0
    assert len(res_keep["clusters"][0]["tight_warnings"]) == 0

    # c) Under max_credits, higher-credit feasible clusters rank ahead of lower-credit clusters
    res_max = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="max_credits",
        ),
    )
    top_tc = res_max["clusters"][0]["total_credits"]
    assert top_tc == 18
    lower_tc_clusters = [cl for cl in res_max["clusters"] if cl["total_credits"] < top_tc]
    assert lower_tc_clusters
    assert res_max["clusters"][0]["rubric_score"] > lower_tc_clusters[0]["rubric_score"]

    # d) Under light_load, lower-workload / cleaner-schedule plans score higher on workload_balance & schedule_quality
    flt_light = InteractiveFilter(
        min_credits=14, max_credits=18, max_workload=4, rank_mode="light_load"
    )
    light_clean = {
        **base_cluster,
        "avg_workload": 1.5,
        "max_workload": 2,
        "term_avg_workload": 2.1,
        "heavy_btl_count": 2,
        "campus_switches": 0,
        "lunch_tips": [],
        "idle_periods": 2,
        "added_courses": [
            {
                "code": "CO3135",
                "credits": 3,
                "tier": 2,
                "workload": 2,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 3,
            },
            {
                "code": "IM1023",
                "credits": 3,
                "tier": 2,
                "workload": 1,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 0,
            },
        ],
    }
    heavy_messy = {
        **base_cluster,
        "avg_workload": 3.5,
        "max_workload": 4,
        "term_avg_workload": 3.5,
        "heavy_btl_count": 3,
        "campus_switches": 1,
        "lunch_tips": ["Thứ 4 học liền qua trưa (Tiết 6 → Tiết 7)."],
        "idle_periods": 10,
        "added_courses": [
            {
                "code": "CO3057",
                "credits": 3,
                "tier": 2,
                "workload": 4,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 2,
            },
            {
                "code": "CO3029",
                "credits": 3,
                "tier": 2,
                "workload": 3,
                "is_retake": False,
                "is_failed_retake": False,
                "focus_score": 3,
            },
        ],
    }
    s_light, _, bd_light, _ = score_plan_rubric(
        light_clean, flt_light, has_d1=True, max_possible_credits=18
    )
    s_heavy, _, bd_heavy, _ = score_plan_rubric(
        heavy_messy, flt_light, has_d1=True, max_possible_credits=18
    )
    bd_l_map = {b["key"]: b["score"] for b in bd_light}
    bd_h_map = {b["key"]: b["score"] for b in bd_heavy}
    assert s_light > s_heavy
    assert bd_l_map["workload_balance"] > bd_h_map["workload_balance"]
    assert bd_l_map["schedule_quality"] > bd_h_map["schedule_quality"]

    # f) Whole-term heavy BTL stacking (heavy_btl_count including D1) penalizes workload_balance
    flt_bal = InteractiveFilter(
        min_credits=14, max_credits=18, max_workload=4, rank_mode="balanced"
    )
    btl_safe = {**base_cluster, "term_avg_workload": 2.5, "heavy_btl_count": 2}
    btl_stacked = {**base_cluster, "term_avg_workload": 2.5, "heavy_btl_count": 4}
    _, _, bd_safe, _ = score_plan_rubric(btl_safe, flt_bal, has_d1=True, max_possible_credits=18)
    _, _, bd_stacked, _ = score_plan_rubric(
        btl_stacked, flt_bal, has_d1=True, max_possible_credits=18
    )
    w_safe = next(b for b in bd_safe if b["key"] == "workload_balance")
    w_stacked = next(b for b in bd_stacked if b["key"] == "workload_balance")
    assert w_safe["score"] > w_stacked["score"]
    assert "2 môn nặng BTL (Đ1+Đ2)" in w_safe["detail"]
    assert "4 môn nặng BTL (Đ1+Đ2)" in w_stacked["detail"]

    # g) weekly_rhythm favors 4-day free-weekday schedule over 6-day Saturday marathon
    flt_free = InteractiveFilter(min_credits=14, max_credits=18, rank_mode="free_days")
    rhythm_compact = {
        **base_cluster,
        "study_days": 4,
        "free_weekdays": 1,
        "max_daily_periods": 6,
        "has_saturday": False,
        "early_late_count": 0,
    }
    rhythm_marathon = {
        **base_cluster,
        "study_days": 6,
        "free_weekdays": 0,
        "max_daily_periods": 10,
        "has_saturday": True,
        "early_late_count": 2,
    }
    s_comp, _, bd_comp, _ = score_plan_rubric(
        rhythm_compact, flt_free, has_d1=True, max_possible_credits=18
    )
    s_mar, _, bd_mar, _ = score_plan_rubric(
        rhythm_marathon, flt_free, has_d1=True, max_possible_credits=18
    )
    r_comp = next(b for b in bd_comp if b["key"] == "weekly_rhythm")
    r_mar = next(b for b in bd_mar if b["key"] == "weekly_rhythm")
    assert s_comp > s_mar
    assert r_comp["score"] > r_mar["score"]
    assert "không học T7" in r_comp["detail"]
    assert "có học T7" in r_mar["detail"]

    # h) curriculum_unlock rewards downstream unlocks & cohesive F-specialty over "Liên chuyên ngành"
    unlock_good = {
        **base_cluster,
        "unlocks_total": 2,
        "specialty": "F.1/F.3/F.5",
    }
    unlock_scattered = {
        **base_cluster,
        "unlocks_total": 0,
        "specialty": "Liên chuyên ngành",
    }
    _, _, bd_ug, _ = score_plan_rubric(unlock_good, flt_bal, has_d1=True, max_possible_credits=18)
    _, _, bd_us, _ = score_plan_rubric(
        unlock_scattered, flt_bal, has_d1=True, max_possible_credits=18
    )
    u_good = next(b for b in bd_ug if b["key"] == "curriculum_unlock")
    u_scat = next(b for b in bd_us if b["key"] == "curriculum_unlock")
    assert u_good["score"] > u_scat["score"]
    assert "Mở khóa 2 môn" in u_good["detail"]
    assert "Liên chuyên ngành" in u_scat["detail"]

    # i) gpa_boost rewards 4-TC C/D retake leverage (8.0) over 2-TC C+ (3.0)
    flt_gpa = InteractiveFilter(min_credits=14, max_credits=18, rank_mode="gpa_boost")
    gpa_high = {
        **base_cluster,
        "has_retake": True,
        "gpa_leverage_points": 8.0,
    }
    gpa_low = {
        **base_cluster,
        "has_retake": True,
        "gpa_leverage_points": 3.0,
    }
    s_gh, _, bd_gh, _ = score_plan_rubric(gpa_high, flt_gpa, has_d1=True, max_possible_credits=18)
    s_gl, _, bd_gl, _ = score_plan_rubric(gpa_low, flt_gpa, has_d1=True, max_possible_credits=18)
    f_gh = next(b for b in bd_gh if b["key"] == "academic_fit")
    f_gl = next(b for b in bd_gl if b["key"] == "academic_fit")
    assert s_gh > s_gl
    assert f_gh["score"] > f_gl["score"]

    # j) focus_track="data" scores CO3029/CO3135 at 3 vs CO3027 at 1
    a_co3029 = assess_course(
        "CO3029",
        "Khai phá Dữ liệu",
        3,
        ("F.1", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    a_co3135 = assess_course(
        "CO3135",
        "Lập trình cho Trí tuệ nhân tạo và Khoa học dữ liệu",
        3,
        ("F.2", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    a_co3027 = assess_course(
        "CO3027",
        "Thương mại điện tử",
        3,
        ("F.1", "F.3"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert focus_relevance(a_co3029, "data") == 3
    assert focus_relevance(a_co3135, "data") == 3
    assert focus_relevance(a_co3027, "data") == 1
    # Math retakes and B.2.3 management must not spoof specialty focus_score=2 under Data & AI
    a_mt = assess_course(
        "MT1005",
        "Giải tích 2",
        4,
        ("A",),
        is_retake=True,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes={"MT1005"},
    )
    a_im25 = assess_course(
        "IM1025",
        "Quản lý Dự án cho Kỹ sư",
        3,
        ("B.2.3",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
    )
    assert focus_relevance(a_mt, "data") == 0
    assert focus_relevance(a_im25, "data") == 0

    # k) assess_course(..., weekly_periods=6) triggers the +2đ weekly-periods rule cleanly
    a_periods = assess_course(
        "CO3029",
        "Khai phá Dữ liệu",
        3,
        ("F.1", "F.3", "F.5"),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        weekly_periods=6,
    )
    assert a_periods.workload_score == a_co3029.workload_score + 1
    assert any("6 tiết/tuần (+2đ)" in f for f in a_periods.workload_factors)

    # l) End-to-end solver verifies gpa_boost leverage (8.0 for 4-TC C), unlock propagation, and free_days speed
    res_gpa = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="gpa_boost",
        ),
    )
    assert res_gpa["clusters"][0]["has_retake"] is True
    assert res_gpa["clusters"][0]["gpa_leverage_points"] == 8.0
    sp1033_slots = [
        sl
        for day_list in res_gpa["clusters"][0]["day_schedule"].values()
        for sl in day_list
        if sl["code"] == "SP1033"
    ]
    assert sp1033_slots and "SP1035" in sp1033_slots[0]["unlocks_codes"]

    t0 = time.monotonic()
    # Add an alternate non-Monday section for CO2017 so free_days can free Monday via 1 safe D1 swap
    ws_free = ws.model_copy(
        update={
            "sections": (
                *ws.sections,
                WorkspaceSection(
                    code="CO2017",
                    group="A01_A02",
                    registered=30,
                    capacity=40,
                    slots=(
                        WorkspaceSlot(day=3, start=8, end=12, room="C6-508", campus="CS1"),
                        WorkspaceSlot(day=6, start=11, end=12, room="B1-301", campus="CS1"),
                    ),
                ),
            )
        }
    )
    res_free = solve_interactive(
        ws_free,
        InteractiveFilter(
            min_credits=14,
            max_credits=18,
            allowed_prefixes=("A",),
            focus_track="data",
            max_workload=3,
            rank_mode="free_days",
        ),
    )
    assert (time.monotonic() - t0) < 2.0
    assert res_free["clusters"]
    assert res_free["clusters"][0]["free_weekdays"] >= 1
    assert res_free["clusters"][0]["study_days"] <= 4


def test_course_catalog_extraction_and_timetable_badge():
    # 1. MyBK CTĐT section header rows map cleanly onto WorkspaceCourse.catalog
    ctdt = parse_mybk_ctdt_tables(
        "Ngành: Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024\nSố tín chỉ tích lũy: 42",
        [
            [
                ["Stt", "Mã môn học", "Tên môn học", "Điểm số", "Điểm chữ", "Tín chỉ"],
                ["Kỹ năng bổ trợ", "", "", "Khối kiến thức Bắt buộc"],
                ["1", "SP1041", "Kỹ năng mềm", "--", "--", "0"],
                ["Tiếng Nhật", "", "", "Khối kiến thức Bắt buộc"],
                ["1", "LA1045", "Tiếng Nhật 1", "--", "--", "0"],
                ["Văn hóa Nhật", "", "", "Khối kiến thức Bắt buộc"],
                ["1", "SP1043", "Văn hóa Nhật", "--", "--", "0"],
                ["Toán", "15/22", "", "Khối kiến thức Bắt buộc"],
                ["1", "MT1005", "Giải tích 2", "6", "C", "4"],
                ["Kinh tế - Chính trị - Xã hội - Luật", "5/13", "", "Khối kiến thức Bắt buộc"],
                ["1", "SP1035", "Chủ nghĩa Xã hội Khoa học", "--", "--", "2"],
            ]
        ],
    )
    assert ctdt["courses"]["SP1041"].catalog == "Kỹ năng bổ trợ"
    assert ctdt["courses"]["LA1045"].catalog == "Tiếng Nhật"
    assert ctdt["courses"]["SP1043"].catalog == "Văn hóa Nhật"
    assert ctdt["courses"]["MT1005"].catalog == "Toán"
    assert ctdt["courses"]["SP1035"].catalog == "Kinh tế - Chính trị - Xã hội - Luật"

    # 2. Short badge normalization works for both live scraped headers and fallback codes
    assert course_catalog_label("SP1041", "Kỹ năng mềm", (), "Kỹ năng bổ trợ")[0] == "Kỹ năng"
    assert course_catalog_label("LA2025", "Tiếng Nhật - Kiến thức ngôn ngữ 4")[0] == "Tiếng Nhật"
    assert course_catalog_label("SP1043", "Văn hóa Nhật")[0] == "Văn hóa Nhật"
    assert course_catalog_label("MT1005", "Giải tích 2")[0] == "Toán"
    assert course_catalog_label("SP1035", "CNXHKH", ("B.1",))[0] == "Chính trị · XH"
    assert course_catalog_label("IM1025", "Quản lý Dự án cho Kỹ sư", ("B.2.3",))[0] == "Quản lý"
    assert course_catalog_label("CO2017", "Hệ điều hành")[0] == "Bắt buộc ngành"
    assert course_catalog_label("CO2039", "Lập trình Nâng cao")[0] == "Cơ sở ngành"
    assert course_catalog_label("CO3029", "Khai phá Dữ liệu", ("F.1",))[0] == "CN F.1"

    # 3. solve_interactive emits catalog & catalog_full on day_schedule, added_courses, and candidates
    ws = _sample_hk262_workspace()
    res = solve_interactive(ws, InteractiveFilter(min_credits=10, max_credits=18))
    assert res["clusters"]
    top = res["clusters"][0]
    for day_list in top["day_schedule"].values():
        for slot in day_list:
            assert slot["catalog"]
            assert slot["catalog_full"]
    for c in top["added_courses"]:
        assert c["catalog"] and c["catalog_full"]
    for cand in res["candidates"]:
        assert cand["catalog"] and cand["catalog_full"]


def test_gpa_scale_rounding_and_classification():
    assert [row["letter"] for row in HCMUT_GRADE_SCALE] == [
        "A+",
        "A",
        "B+",
        "B",
        "C+",
        "C",
        "D+",
        "D",
        "F",
    ]
    assert round_score_1(8.45) == 8.5
    assert round_score_1(8.44) == 8.4
    assert round_score_1(9.45) == 9.5
    assert round_score_1(3.95) == 4.0
    assert round_score_1(3.94) == 3.9
    assert round_score_1(-2.5) == 0.0
    assert round_score_1(11.2) == 10.0

    assert score_to_grade(9.45)["letter"] == "A+"
    assert score_to_grade(8.45)["letter"] == "A"
    assert score_to_grade(8.45)["gpa4"] == 4.0
    assert score_to_grade(8.44)["letter"] == "B+"
    assert score_to_grade(7.95)["letter"] == "B+"
    assert score_to_grade(6.95)["letter"] == "B"
    assert score_to_grade(3.95)["letter"] == "D"
    assert score_to_grade(3.94)["letter"] == "F"

    assert classify_gpa4(3.60) == "Xuất sắc"
    assert classify_gpa4(3.20) == "Giỏi"
    assert classify_gpa4(2.84) == "Khá"
    assert classify_gpa4(2.00) == "Trung bình"
    assert classify_gpa4(1.99) == "Yếu / Cảnh báo"

    assert next_gpa_tier(1.80) == ("Trung bình", 2.0)
    assert next_gpa_tier(2.20) == ("Khá", 2.5)
    assert next_gpa_tier(2.84) == ("Giỏi", 3.2)
    assert next_gpa_tier(3.25) == ("Xuất sắc", 3.6)
    assert next_gpa_tier(3.70) == (None, None)


def test_gpa_course_target_flexible_components():
    # 1. Default 3 components (20/30/50) with Final unscored
    default_3 = [
        {"name": "BTL / Bài tập", "weight": 20, "score": 8.0},
        {"name": "Giữa kỳ", "weight": 30, "score": 8.2},
        {"name": "Cuối kỳ", "weight": 50, "score": None},
    ]
    res_a = calculate_course_target(default_3, target_letter="A")
    assert res_a["weight_valid"] is True
    assert res_a["remaining_weight"] == 50.0
    assert res_a["remaining_names"] == ["Cuối kỳ"]
    assert res_a["required_avg"] == 8.78
    assert res_a["status"] == "stretch"
    assert res_a["max_possible_score"] == 9.1
    assert res_a["max_possible_letter"] == "A"
    matrix_map = {m["letter"]: m for m in res_a["targets_matrix"]}
    assert [m["letter"] for m in res_a["targets_matrix"]] == ["D", "C", "C+", "B", "B+", "A", "A+"]
    assert matrix_map["D"]["status"] == "guaranteed" and matrix_map["D"]["required_avg"] == 0.0
    assert matrix_map["B+"]["status"] == "feasible" and matrix_map["B+"]["required_avg"] == 7.78
    assert matrix_map["A+"]["status"] == "impossible" and matrix_map["A+"]["required_avg"] == 10.78

    # 2. Flexible add (+1 -> 4 components) and remove (-2 -> 2 components, and 1 component)
    four_comps = [
        {"name": "Chuyên cần", "weight": 10, "score": 10.0},
        {"name": "BTL", "weight": 20, "score": 8.0},
        {"name": "Giữa kỳ", "weight": 20, "score": None},
        {"name": "Cuối kỳ", "weight": 50, "score": None},
    ]
    res_4 = calculate_course_target(four_comps, target_letter="B+")
    assert res_4["weight_valid"] is True
    assert res_4["remaining_weight"] == 70.0
    assert res_4["remaining_names"] == ["Giữa kỳ", "Cuối kỳ"]
    assert res_4["required_avg"] == 7.65
    assert res_4["status"] == "feasible"

    two_comps = [
        {"name": "Giữa kỳ", "weight": 30, "score": 5.0},
        {"name": "Cuối kỳ", "weight": 70, "score": None},
    ]
    res_2_imp = calculate_course_target(two_comps, target_letter="A+")
    assert res_2_imp["status"] == "impossible"
    assert res_2_imp["required_avg"] == 11.36
    assert res_2_imp["max_possible_score"] == 8.5
    assert res_2_imp["max_possible_letter"] == "A"

    one_comp = [{"name": "Cuối kỳ", "weight": 100, "score": 8.45}]
    res_1_done = calculate_course_target(one_comp, target_letter="A")
    assert res_1_done["status"] == "completed"
    assert res_1_done["completed_score"] == 8.5
    assert res_1_done["completed_letter"] == "A"
    assert res_1_done["completed_gpa4"] == 4.0

    # 3. Max 10 components accepted; 11 components rejected
    ten_comps = [{"name": f"TP {i}", "weight": 10, "score": 8.0} for i in range(1, 10)] + [
        {"name": "TP 10", "weight": 10, "score": None}
    ]
    res_10 = calculate_course_target(ten_comps, target_letter="B+")
    assert res_10["weight_valid"] is True and res_10["required_avg"] == 7.5

    with pytest.raises(ValueError, match="10"):
        calculate_course_target(
            [{"name": f"TP {i}", "weight": 9, "score": None} for i in range(11)],
            target_letter="B+",
        )

    # 4. Invalid weight sum (!= 100) and negative weights
    bad_sum = calculate_course_target(
        [
            {"name": "BTL", "weight": 20, "score": 8.0},
            {"name": "GK", "weight": 30, "score": 7.0},
            {"name": "CK", "weight": 40, "score": None},
        ],
        target_letter="B+",
    )
    assert bad_sum["weight_valid"] is False
    assert bad_sum["weight_sum"] == 90.0
    assert bad_sum["status"] == "invalid_weights"

    bad_neg = calculate_course_target(
        [
            {"name": "BTL", "weight": -10, "score": 8.0},
            {"name": "CK", "weight": 110, "score": None},
        ],
        target_letter="B+",
    )
    assert bad_neg["weight_valid"] is False and bad_neg["status"] == "invalid_weights"

    # 5. Out-of-range score rejected
    with pytest.raises(ValueError, match=r"\[0, 10\]"):
        calculate_course_target([{"name": "CK", "weight": 100, "score": 10.5}], target_letter="A")


def test_gpa_workspace_summary_mybk_parity_and_retake_ranking():
    ws = WorkspaceData(
        term="HK262",
        earned_credits=60,  # deliberately doubled (actual earned = 30) to verify reconciliation
        gpa_4=2.45,
        gpa_10=6.45,
        courses=(
            WorkspaceCourse(code="CO1007", name="Cấu trúc Rời rạc", credits=4, groups=("A",)),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, groups=("A",)),
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4, groups=("A",)),
            WorkspaceCourse(code="CO1023", name="Hệ thống số", credits=3, groups=("C",)),
            WorkspaceCourse(code="MT1007", name="Đại số Tuyến tính", credits=3, groups=("A",)),
            WorkspaceCourse(code="SP1031", name="Triết học", credits=3, groups=("B.1",)),
            WorkspaceCourse(code="CO1027", name="Kỹ thuật Lập trình", credits=3, groups=("C",)),
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, groups=("A",)),
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, groups=("B.3",)),
            WorkspaceCourse(code="LA1005", name="Anh văn 2", credits=2, groups=("B.3",)),
            WorkspaceCourse(code="MI1003", name="Quốc phòng", credits=0, groups=("I",)),
            WorkspaceCourse(code="PE1041", name="Cầu lông", credits=0, groups=("J.2",)),
            WorkspaceCourse(code="SA0002", name="Sinh hoạt SV", credits=0, groups=("K",)),
            WorkspaceCourse(code="CO2003", name="CTDL & GT", credits=4, groups=("C",)),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, groups=("C",)),
            WorkspaceCourse(code="LA2025", name="Tiếng Nhật 4", credits=0, groups=()),
        ),
        grades=(
            Grade(code="CO1007", letter="F", score=3.2),
            Grade(code="MT1005", letter="C", score=6.0),
            Grade(code="PH1003", letter="C", score=5.6),
            Grade(code="CO1023", letter="D", score=4.4),
            Grade(code="MT1007", letter="C", score=5.8),
            Grade(code="SP1031", letter="C+", score=6.6),
            Grade(code="CO1027", letter="B", score=7.2),
            Grade(code="MT1003", letter="A", score=8.9),
            Grade(code="LA1003", letter="MT", score=None),
            Grade(code="LA1005", letter="DT", score=None),
            Grade(code="MI1003", letter="DT", score=None),
            Grade(code="PE1041", letter="C", score=6.0),
        ),
        active=("SA0002", "CO2003", "CO2003", "MT1005", "LA2025"),
        registered_d1={"CO2017": "A01", "CO2003": "A01", "LA2025": "A02"},
        sections=(
            WorkspaceSection(
                code="MT1005",
                group="A01",
                registered=30,
                capacity=80,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="C4-501", campus="CS1"),),
            ),
        ),
    )
    summary = build_gpa_workspace_summary(ws)
    cur = summary["current"]
    # Earned = passed non-F non-K: MT1005(4)+PH1003(4)+CO1023(3)+MT1007(3)+SP1031(3)+CO1027(3)+MT1003(4)+LA1003(2)+LA1005(2) = 28
    # Note: header earned_credits=60 vs computed 28 -> reconciled to 28!
    assert cur["earned_credits"] == 28
    # Exempt = LA1003(2)+LA1005(2)+MI1003(0) = 4; excluded from gpa_credits
    assert cur["exempt_credits"] == 4
    # GPA credits = CO1007(4,F)+MT1005(4)+PH1003(4)+CO1023(3)+MT1007(3)+SP1031(3)+CO1027(3)+MT1003(4) = 28 (PE1041 0cr excluded)
    assert cur["gpa_credits"] == 28
    assert cur["active_credits"] == 8  # CO2003(4) + MT1005(4), deduped & 0-TC excluded

    graded_by_code = {g["code"]: g for g in summary["graded_courses"]}
    assert (
        graded_by_code["LA1003"]["is_exempt"] is True
        and not graded_by_code["LA1003"]["counted_in_gpa"]
    )
    assert (
        graded_by_code["LA1005"]["is_exempt"] is True
        and not graded_by_code["LA1005"]["counted_in_gpa"]
    )
    assert graded_by_code["PE1041"]["counted_in_gpa"] is False

    # Retake ranking: F first ("must"), then highest leverage, then lowest current_score
    retakes = summary["retake_candidates"]
    assert [r["code"] for r in retakes[:4]] == ["CO1007", "CO1023", "PH1003", "MT1005"]
    assert retakes[0]["priority"] == "must" and retakes[0]["priority_label"] == "Bắt buộc học lại"
    assert retakes[1]["priority"] == "high"  # D -> high (leverage 3*3.0=9.0)
    assert retakes[2]["priority"] == "high" and retakes[2]["leverage"] == 8.0  # PH1003 4cr C 5.6
    assert (
        retakes[3]["priority"] == "high" and retakes[3]["open_in_term"] is True
    )  # MT1005 4cr C 6.0
    mt1007 = next(r for r in retakes if r["code"] == "MT1007")
    assert mt1007["priority"] == "medium"  # C 3cr -> medium
    co1027 = next(r for r in retakes if r["code"] == "CO1027")
    assert co1027["priority"] == "optional"
    assert list(co1027["projections"].keys()) == ["B+", "A", "A+"]  # strictly higher than B
    assert all(r["code"] != "MT1003" for r in retakes)  # A is not a retake candidate

    # Active & D1 extra lists: deduped, credit-bearing, MT1005 flagged as active retake
    assert [c["code"] for c in summary["active_courses"]] == ["CO2003", "MT1005"]
    assert summary["active_courses"][1]["is_retake"] is True
    assert summary["active_courses"][1]["prior_gpa4"] == 2.0
    assert len(summary["active_courses"][0]["default_components"]) == 3
    assert [c["code"] for c in summary["d1_extra_courses"]] == ["CO2017"]
    assert summary["d1_extra_courses"][0]["source"] == "d1"

    # Real cached workspace parity check (when local cache exists)
    cache_path = Path(__file__).resolve().parents[1] / "data" / "cache" / "latest_workspace.json"
    if cache_path.exists():
        real_ws = WorkspaceData.model_validate_json(cache_path.read_text(encoding="utf-8-sig"))
        real_sum = build_gpa_workspace_summary(real_ws)
        rc = real_sum["current"]
        assert rc["earned_credits"] == 42
        assert rc["gpa_credits"] == 34
        assert rc["exempt_credits"] == 8
        assert rc["active_credits"] == 18
        assert rc["computed_gpa_4"] == 2.84
        assert rc["mybk_gpa_4"] == 2.8
        assert rc["computed_gpa_10"] == 7.12
        assert rc["mybk_gpa_10"] == 7.12
        assert rc["classification"] == "Khá"
        assert rc["next_tier_label"] == "Giỏi"
        assert rc["next_tier_gpa4"] == 3.2


def test_gpa_projection_dedupe_and_reverse_solver():
    summary = {
        "current": {
            "gpa_credits": 34,
            "total_points_4": 96.5,
            "total_points_10": 242.2,
            "computed_gpa_4": 2.84,
            "computed_gpa_10": 7.12,
        },
        "graded_courses": [
            {
                "code": "MT1005",
                "credits": 4,
                "score": 6.0,
                "letter": "C",
                "gpa4": 2.0,
                "counted_in_gpa": True,
            },
            {
                "code": "PH1003",
                "credits": 4,
                "score": 5.6,
                "letter": "C",
                "gpa4": 2.0,
                "counted_in_gpa": True,
            },
        ],
        "active_courses": [
            {"code": "CO2003", "credits": 4},
            {"code": "CO2007", "credits": 4},
            {"code": "MT2013", "credits": 4},
            {"code": "CO2011", "credits": 3},
            {"code": "CO2001", "credits": 3},
        ],
        "d1_extra_courses": [],
    }

    # 1. Standalone retake replaces points without changing credit denominator
    proj_retake = simulate_gpa_projection(
        summary,
        retakes=[{"code": "MT1005", "target_letter": "A"}],
        active_targets=[],
        target_cum_gpa4=3.2,
    )
    assert proj_retake["projected_credits"] == 34
    assert proj_retake["projected_gpa4"] == 3.07
    assert proj_retake["delta_gpa4"] == 0.24
    assert proj_retake["required_term_avg_gpa4"] is None
    assert proj_retake["target_status"] == "impossible"

    # 2. Active + Retake dedupe: MT1005 in BOTH active_targets and retakes must NEVER double-count credits
    #    and active entry (target B+ = 3.5) takes precedence over retakes entry (target A = 4.0)
    proj_dedupe = simulate_gpa_projection(
        summary,
        retakes=[{"code": "MT1005", "target_letter": "A"}],
        active_targets=[
            {"code": "MT1005", "credits": 4, "target_letter": "B+"},
            {"code": "CO2003", "credits": 4, "target_letter": "A"},
        ],
        target_cum_gpa4=3.2,
    )
    # Denominator = 34 + 4 (CO2003 only; MT1005 already in 34!) = 38
    assert proj_dedupe["projected_credits"] == 38
    # pts4 = 96.5 + 4*(3.5 - 2.0) + 4*4.0 = 96.5 + 6.0 + 16.0 = 118.5 -> 118.5/38 = 3.12
    assert proj_dedupe["projected_gpa4"] == 3.12

    # 3. Reverse solver: feasible vs impossible vs already_met
    active_18 = [
        {"code": "CO2003", "credits": 4, "target_letter": "B+"},
        {"code": "CO2007", "credits": 4, "target_letter": "B+"},
        {"code": "MT2013", "credits": 4, "target_letter": "B+"},
        {"code": "CO2011", "credits": 3, "target_letter": "B+"},
        {"code": "CO2001", "credits": 3, "target_letter": "B+"},
    ]
    proj_feas = simulate_gpa_projection(
        summary,
        retakes=[{"code": "MT1005", "target_letter": "A"}],
        active_targets=active_18,
        target_cum_gpa4=3.2,
    )
    assert proj_feas["projected_credits"] == 52
    assert proj_feas["projected_gpa4"] == 3.22
    assert proj_feas["projected_classification"] == "Giỏi"
    assert proj_feas["required_term_avg_gpa4"] == 3.44
    assert proj_feas["max_achievable_gpa4"] == 3.39
    assert proj_feas["target_status"] == "feasible"

    proj_imp = simulate_gpa_projection(
        summary,
        retakes=[],
        active_targets=active_18,
        target_cum_gpa4=3.6,
    )
    assert proj_imp["target_status"] == "impossible"
    assert proj_imp["max_achievable_gpa4"] == 3.24
    assert proj_imp["required_term_avg_gpa4"] == 5.04

    # Completed active courses lock points & shrink pending_credits
    active_with_completed = [
        {"code": "CO2003", "credits": 4, "completed_score": 9.0},
        {"code": "CO2007", "credits": 4, "target_letter": "B"},
    ]
    proj_met = simulate_gpa_projection(
        summary,
        retakes=[
            {"code": "MT1005", "target_letter": "A"},
            {"code": "PH1003", "target_letter": "A"},
        ],
        active_targets=active_with_completed,
        target_cum_gpa4=3.0,
    )
    # base 96.5 + 8 + 8 + 16(completed CO2003) = 128.5; final_cr = 42; target 3.0*42 = 126.0 <= 128.5 -> already_met!
    assert proj_met["pending_credits"] == 4
    assert proj_met["required_term_avg_gpa4"] == 0.0
    assert proj_met["target_status"] == "already_met"


def test_gpa_summary_exposed_via_solve_and_webapp_api(tmp_path):
    ws = _sample_hk262_workspace()
    res = solve_interactive(ws, InteractiveFilter(min_credits=10, max_credits=18))
    assert "gpa_summary" in res
    gs = res["gpa_summary"]
    assert len(gs["scale"]) == 9
    assert set(gs["current"].keys()) >= {
        "earned_credits",
        "gpa_credits",
        "exempt_credits",
        "active_credits",
        "computed_gpa_4",
        "computed_gpa_10",
        "classification",
        "next_tier_label",
        "next_tier_gpa4",
    }
    assert len(gs["active_courses"]) >= 1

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

        req_load = Request(
            f"{base}/api/workspace/load",
            data=json.dumps({"source": "json", "workspace": ws.model_dump(mode="json")}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_load) as resp:
            loaded = json.loads(resp.read().decode("utf-8"))
        assert loaded["ok"] is True
        assert "gpa_summary" in loaded["result"]
        assert loaded["result"]["gpa_summary"]["current"]["active_credits"] == 18

        req_solve = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {"min_credits": 10, "max_credits": 18, "allowed_prefixes": ["A"]}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_solve) as resp:
            solved = json.loads(resp.read().decode("utf-8"))
        assert solved["ok"] is True
        assert "gpa_summary" in solved["result"]
        assert len(solved["result"]["gpa_summary"]["scale"]) == 9
    finally:
        server.shutdown()
        server.server_close()


def test_has_valid_mybk_cookies_and_cookiejar_merge_edge_cases():
    now = 1_750_000_000.0
    assert has_valid_mybk_cookies(None, now=now) is False
    assert has_valid_mybk_cookies({}, now=now) is False
    assert has_valid_mybk_cookies({"cookies": [], "origins": []}, now=now) is False
    assert has_valid_mybk_cookies({"cookies": "bad"}, now=now) is False
    assert has_valid_mybk_cookies({"cookies": [{"name": "", "value": "x"}]}, now=now) is False
    assert (
        has_valid_mybk_cookies({"cookies": [{"name": "JSESSIONID", "value": " "}]}, now=now)
        is False
    )

    # Session cookies (-1, 0, omitted) and future expiry are valid; past expiry is invalid
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": now - 10}]}, now=now
        )
        is False
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": now}]}, now=now
        )
        is False
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": -1}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": 0}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": now + 600}]}, now=now
        )
        is True
    )
    # Boolean expires must not be treated as numeric epoch=1
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "expires": True}]}, now=now
        )
        is True
    )

    # Domain checks: omitted/empty accepted for compat; HCMUT domains accepted; foreign domains rejected
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "secret_cookie_val"}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "domain": ""}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "JSESSIONID", "value": "v1", "domain": "mybk.hcmut.edu.vn"}]},
            now=now,
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "TGC", "value": "t1", "domain": ".hcmut.edu.vn"}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "TGC", "value": "t1", "domain": "sso.hcmut.edu.vn"}]}, now=now
        )
        is True
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "SID", "value": "v1", "domain": "example.com"}]}, now=now
        )
        is False
    )
    assert (
        has_valid_mybk_cookies(
            {"cookies": [{"name": "SID", "value": "v1", "domain": "evilhcmut.edu.vn"}]}, now=now
        )
        is False
    )

    # CookieJar round-trip filters expired cookies and preserves origins
    base_state = {
        "cookies": [
            {
                "name": "TGC",
                "value": "tgc_live",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "expires": now + 3600,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Strict",
            },
            {
                "name": "OLD",
                "value": "expired_val",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "expires": now - 5,
            },
        ],
        "origins": [{"origin": "https://mybk.hcmut.edu.vn", "localStorage": []}],
    }
    jar = _cookiejar_from_storage_state(base_state, now=now)
    assert [c.name for c in jar] == ["TGC"]
    merged = _merge_cookiejar_into_storage_state(base_state, jar, now=now)
    assert merged["origins"] == base_state["origins"]
    assert [c["name"] for c in merged["cookies"]] == ["TGC"]
    assert merged["cookies"][0]["sameSite"] == "Strict"
    assert merged["cookies"][0]["httpOnly"] is True


def test_readonly_redirect_handler_and_http_client_security_gates():
    prog = ScanProgress()
    handler = _ReadOnlyRedirectHandler(prog=prog)
    base_req = Request(URL_DKMH, method="GET")
    empty_headers = HTTPMessage()
    fp = io.BytesIO(b"")

    # 1. Blocks HTTPS -> HTTP downgrade
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_req,
            fp,
            302,
            "Found",
            empty_headers,
            "http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
        )
    assert prog.blocked_requests == 1

    # 2. Blocks mutation / unlisted DKMH endpoint (both GET and POST 307)
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_req,
            fp,
            302,
            "Found",
            empty_headers,
            "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action",
        )
    post_req = Request(
        "https://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action", data=b"msmh=CO20", method="POST"
    )
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            post_req,
            fp,
            307,
            "Temporary Redirect",
            empty_headers,
            "https://mybk.hcmut.edu.vn/dkmh/huyDangKy.action",
        )
    assert prog.blocked_requests == 3

    # 3. Blocks third-party host (even static asset extension)
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_req,
            fp,
            302,
            "Found",
            empty_headers,
            "https://evil.example.com/leak.css",
        )
    assert prog.blocked_requests == 4

    # 4. Allows exact CAS 302 round-trip: URL_DKMH -> /cas/login -> URL_DKMH?ticket=ST-1 -> URL_DKMH
    r1 = handler.redirect_request(
        base_req,
        fp,
        302,
        "Found",
        empty_headers,
        "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
    )
    assert r1 is not None and r1.get_method() == "GET"

    r2 = handler.redirect_request(
        r1,
        fp,
        302,
        "Found",
        empty_headers,
        f"{URL_DKMH}?ticket=ST-12345",
    )
    assert r2 is not None and r2.full_url.startswith(URL_DKMH)
    assert prog.allowed_requests == 1

    r3 = handler.redirect_request(r2, fp, 302, "Found", empty_headers, URL_DKMH)
    assert r3 is not None and r3.full_url == URL_DKMH
    assert prog.allowed_requests == 2

    # 5. Initial request guard on _ReadOnlyHttpClient blocks unlisted POST & HTTP downgrade
    client_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "JSESSIONID", "value": "ok"}], "origins": []}, prog=client_prog
    )
    with pytest.raises(ValueError, match="chỉ đọc"):
        client.post_dkmh("dangKyMonHoc.action", {"monHocId": "1"})
    with pytest.raises(ValueError, match="chỉ đọc"):
        client.get("http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action")
    assert client_prog.blocked_requests == 2


def _make_fake_mybk_opener(
    jar: CookieJar,
    prog: ScanProgress,
    *,
    valid_jsess: set[str],
    valid_tgc: set[str],
    next_jsess_seq: list[str],
    fail_search_once: bool = False,
    fail_search_always: bool = False,
    calls_log: list[tuple[str, str]],
):
    """Build a real urllib OpenerDirector backed by an in-memory MyBK + CAS HTTPS stub."""
    search_hits = {"n": 0}
    form_html = (
        "<table>"
        "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 700)'><td>Học kỳ 1 (HK261)</td></tr>"
        "</table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    lich_html = "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>"
    ketqua_html = (
        '<div class="panel"><div class="panel-title">CO2017 - Hệ điều hành</div>'
        "<table><tr><td>A01</td><td>3</td></tr></table></div>"
    )
    search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO3029</td><td>DM</td></tr>"
        "</table>"
    )
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>39/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    sec_co3029 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>77/80</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>H6-302</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    cas_login_html = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input name="username"/><input name="password" type="password"/></form>'
    )

    def _resp(url: str, status: int, body: str, extra_headers: list[tuple[str, str]] | None = None):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else ("Found" if status == 302 else "Error")
        return r

    def _parse_cookies(req: Request) -> dict[str, str]:
        raw = req.get_header("Cookie") or ""
        out: dict[str, str] = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    class _FakeHttpsHandler(HTTPSHandler):
        def https_open(self, req: Request):
            url = req.full_url
            method = req.get_method().upper()
            parts = urlsplit(url)
            calls_log.append((method, parts.path))
            ck = _parse_cookies(req)

            if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                if ck.get("TGC") in valid_tgc:
                    return _resp(
                        url,
                        302,
                        "",
                        [("Location", f"{URL_DKMH}?ticket=ST-MOCK-99")],
                    )
                return _resp(url, 200, cas_login_html)

            if (
                parts.netloc == "mybk.hcmut.edu.vn"
                and parts.path == "/dkmh/dangKyMonHocForm.action"
            ):
                if "ticket=ST-MOCK-99" in parts.query:
                    minted = next_jsess_seq.pop(0)
                    valid_jsess.add(minted)
                    return _resp(
                        url,
                        302,
                        "",
                        [
                            (
                                "Set-Cookie",
                                f"JSESSIONID={minted}; Path=/; HttpOnly; Secure",
                            ),
                            ("Location", URL_DKMH),
                        ],
                    )
                if ck.get("JSESSIONID") not in valid_jsess:
                    return _resp(
                        url,
                        302,
                        "",
                        [
                            (
                                "Location",
                                "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
                            )
                        ],
                    )
                return _resp(url, 200, form_html)

            # All POST /dkmh/*.action require valid JSESSIONID
            if ck.get("JSESSIONID") not in valid_jsess:
                return _resp(
                    url,
                    302,
                    "",
                    [("Location", "https://sso.hcmut.edu.vn/cas/login?service=dkmh")],
                )

            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(url, 200, dot_html)
            if parts.path == "/dkmh/ketQuaDangKyView.action":
                return _resp(url, 200, "<div>ok</div>")
            if parts.path == "/dkmh/getLichDangKy.action":
                return _resp(url, 200, lich_html)
            if parts.path == "/dkmh/getDanhSachMonHocDangKy.action":
                return _resp(url, 200, "<div>ok</div>")
            if parts.path == "/dkmh/getKetQuaDangKy.action":
                return _resp(url, 200, ketqua_html)
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                search_hits["n"] += 1
                if fail_search_always or (fail_search_once and search_hits["n"] == 1):
                    valid_jsess.clear()
                    return _resp(
                        url,
                        302,
                        "",
                        [("Location", "https://sso.hcmut.edu.vn/cas/login?service=dkmh")],
                    )
                return _resp(url, 200, search_html)
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1001" in body_str:
                    return _resp(url, 200, sec_co2017)
                if "monHocId=1002" in body_str:
                    return _resp(url, 200, sec_co3029)
            return _resp(url, 404, "not found")

    return build_opener(
        HTTPCookieProcessor(jar), _ReadOnlyRedirectHandler(prog=prog), _FakeHttpsHandler()
    )


def test_quick_refresh_dkmh_via_http_zero_playwright_and_silent_cas_reauth(
    monkeypatch: pytest.MonkeyPatch,
):
    ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})

    # Fail loudly if Playwright is ever launched during HTTP quick refresh
    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched for session HTTP quick refresh")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    # Case 1: Valid JSESSIONID -> 0 Playwright launches, 1 getDanhSachDotDK call, updates seats
    calls1: list[tuple[str, str]] = []
    state1 = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_live_1",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            }
        ],
        "origins": [
            {"origin": "https://mybk.hcmut.edu.vn", "localStorage": [{"name": "k", "value": "v"}]}
        ],
    }

    def _patched_client_1(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = _ReadOnlyHttpClient(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_fake_mybk_opener(
            c.jar,
            prog or ScanProgress(),
            valid_jsess={"jsess_live_1"},
            valid_tgc=set(),
            next_jsess_seq=[],
            calls_log=calls1,
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client_1)
    sess_out1: dict[str, object] = {}
    ws1 = scan_mybk_readonly(
        mode="session",
        only_codes=("CO2017", "CO3029"),
        existing_workspace=ws,
        storage_state=state1,
        session_out=sess_out1,
    )
    dot_calls_1 = [p for _m, p in calls1 if p == "/dkmh/getDanhSachDotDK.action"]
    assert len(dot_calls_1) == 1
    assert ws1.scan_audit.source_mode == "mybk_quick_session"
    assert ws1.scan_audit.allowed_requests >= 7
    assert ws1.scan_audit.blocked_requests == 0
    sec_map1 = {(s.code, s.group): (s.registered, s.capacity) for s in ws1.sections}
    assert sec_map1[("CO2017", "A01")] == (39, 40)
    assert sec_map1[("CO3029", "A01")] == (77, 80)
    # Untouched courses from existing workspace are preserved
    assert any(s.code == "CO3135" for s in ws1.sections)
    assert sess_out1["origins"] == state1["origins"]

    # Case 2: Expired JSESSIONID + valid TGC -> silent CAS 302 mints fresh JSESSIONID
    calls2: list[tuple[str, str]] = []
    state2 = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_expired",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "secure": True,
                "expires": -1,
            },
            {
                "name": "TGC",
                "value": "tgc_valid_abc",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            },
        ],
        "origins": [{"origin": "https://mybk.hcmut.edu.vn", "localStorage": []}],
    }
    prog2 = ScanProgress()
    c2 = _ReadOnlyHttpClient(state2, prog=prog2)
    c2._opener = _make_fake_mybk_opener(
        c2.jar,
        prog2,
        valid_jsess=set(),
        valid_tgc={"tgc_valid_abc"},
        next_jsess_seq=["jsess_minted_2"],
        calls_log=calls2,
    )
    sess_out2: dict[str, object] = {}
    ws2 = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017",),
        existing_workspace=ws,
        storage_state=state2,
        session_out=sess_out2,
        prog=prog2,
        client=c2,
    )
    assert ("GET", "/cas/login") in calls2
    assert any(
        c["name"] == "JSESSIONID" and c["value"] == "jsess_minted_2"
        for c in sess_out2["cookies"]  # type: ignore[index]
    )
    assert sess_out2["origins"] == state2["origins"]
    assert ws2.scan_audit.blocked_requests == 0

    # Case 3: Expired JSESSIONID + expired TGC -> raises SESSION_EXPIRED immediately
    calls3: list[tuple[str, str]] = []
    prog3 = ScanProgress()
    c3 = _ReadOnlyHttpClient(state2, prog=prog3)
    c3._opener = _make_fake_mybk_opener(
        c3.jar,
        prog3,
        valid_jsess=set(),
        valid_tgc=set(),
        next_jsess_seq=[],
        calls_log=calls3,
    )
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017",),
            existing_workspace=ws,
            storage_state=state2,
            prog=prog3,
            client=c3,
        )

    # Case 4a: Mid-AJAX SSO redirect with valid TGC -> 1 silent GET URL_DKMH re-auth retry succeeds
    clear_shared_dkmh_cache()
    calls4a: list[tuple[str, str]] = []
    prog4a = ScanProgress()
    state4 = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_initial_4",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "secure": True,
                "expires": -1,
            },
            {
                "name": "TGC",
                "value": "tgc_valid_4",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "secure": True,
                "expires": -1,
            },
        ],
        "origins": [],
    }
    c4a = _ReadOnlyHttpClient(state4, prog=prog4a)
    c4a._opener = _make_fake_mybk_opener(
        c4a.jar,
        prog4a,
        valid_jsess={"jsess_initial_4"},
        valid_tgc={"tgc_valid_4"},
        next_jsess_seq=["jsess_retried_4"],
        fail_search_once=True,
        calls_log=calls4a,
    )
    sess_out4a: dict[str, object] = {}
    _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017",),
        existing_workspace=ws,
        storage_state=state4,
        session_out=sess_out4a,
        prog=prog4a,
        client=c4a,
    )
    assert ("GET", "/cas/login") in calls4a
    assert any(
        c["name"] == "JSESSIONID" and c["value"] == "jsess_retried_4"
        for c in sess_out4a["cookies"]  # type: ignore[index]
    )

    # Case 4b: Mid-AJAX SSO redirect with expired TGC -> raises SESSION_EXPIRED
    clear_shared_dkmh_cache()
    calls4b: list[tuple[str, str]] = []
    prog4b = ScanProgress()
    c4b = _ReadOnlyHttpClient(state4, prog=prog4b)
    c4b._opener = _make_fake_mybk_opener(
        c4b.jar,
        prog4b,
        valid_jsess={"jsess_initial_4"},
        valid_tgc=set(),
        next_jsess_seq=[],
        fail_search_always=True,
        calls_log=calls4b,
    )
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017",),
            existing_workspace=ws,
            storage_state=state4,
            prog=prog4b,
            client=c4b,
        )

    # ping_mybk_session_readonly: alive, expired, transient_error
    ping_calls: list[tuple[str, str]] = []
    c_ping = _ReadOnlyHttpClient(state2)
    c_ping._opener = _make_fake_mybk_opener(
        c_ping.jar,
        ScanProgress(),
        valid_jsess=set(),
        valid_tgc={"tgc_valid_abc"},
        next_jsess_seq=["jsess_ping_ok"],
        calls_log=ping_calls,
    )
    p_status, p_merged = ping_mybk_session_readonly(state2, client=c_ping)
    assert p_status == "alive"
    assert p_merged is not None
    assert any(c["value"] == "jsess_ping_ok" for c in p_merged["cookies"])

    class _BoomOpener:
        def open(self, _req, timeout=10.0):
            raise TimeoutError("simulated timeout")

    c_err = _ReadOnlyHttpClient(state1, opener=_BoomOpener())
    err_status, err_state = ping_mybk_session_readonly(state1, client=c_err)
    assert err_status == "transient_error"
    assert err_state is state1


def test_session_ping_logout_cloud_sliding_cookie_and_single_instance_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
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

        # Load a workspace first so we can verify logout_mybk preserves it
        ws = _sample_hk262_workspace()
        st.load_workspace(ws, save_cache=False)

        # 1. POST /api/session/ping enforces CSRF (403) and extra="forbid" (400)
        with pytest.raises(HTTPError) as exc_csrf:
            urlopen(Request(f"{base}/api/session/ping", data=b"{}", method="POST"))
        assert exc_csrf.value.code == 403

        with pytest.raises(HTTPError) as exc_extra:
            urlopen(
                Request(
                    f"{base}/api/session/ping",
                    data=b'{"unexpected":1}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_extra.value.code == 400

        # 2. Seed valid RAM session and test alive / rate-limit / transient / running-skip / expired
        secret_tok = "ultra_secret_jsession_999"
        st.mybk_storage_state = {
            "cookies": [{"name": "JSESSIONID", "value": secret_tok, "domain": "mybk.hcmut.edu.vn"}],
            "origins": [],
        }
        assert secret_tok not in repr(st)

        ping_behavior = {"mode": "alive", "calls": 0}

        def _fake_ping(storage):
            ping_behavior["calls"] += 1
            if ping_behavior["mode"] == "alive":
                return (
                    "alive",
                    {
                        "cookies": [
                            {
                                "name": "JSESSIONID",
                                "value": "ultra_secret_jsession_refreshed",
                                "domain": "mybk.hcmut.edu.vn",
                            }
                        ],
                        "origins": [],
                    },
                )
            if ping_behavior["mode"] == "transient_error":
                return ("transient_error", storage)
            return ("expired", None)

        monkeypatch.setattr(app_session_runner, "ping_mybk_session_readonly", _fake_ping)

        # Empty body is accepted
        req_ping = Request(
            f"{base}/api/session/ping",
            data=b"",
            headers={"X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_ping) as resp:
            raw_ping = resp.read().decode("utf-8")
        assert secret_tok not in raw_ping
        assert "ultra_secret_jsession_refreshed" not in raw_ping
        p1 = json.loads(raw_ping)
        assert p1["ok"] is True
        assert p1["has_mybk_session"] is True
        assert p1["refreshed"] is True
        assert isinstance(p1["mybk_session_age_seconds"], int)
        assert ping_behavior["calls"] == 1

        # GET /api/state exposes mybk_session_age_seconds with zero secret leakage
        with urlopen(f"{base}/api/state") as resp:
            raw_state = resp.read().decode("utf-8")
        assert "ultra_secret_jsession_refreshed" not in raw_state
        st_json = json.loads(raw_state)
        assert st_json["has_mybk_session"] is True
        assert isinstance(st_json["mybk_session_age_seconds"], int)

        # Rate limit (<60s) skips network ping cleanly
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p2 = json.loads(resp.read().decode("utf-8"))
        assert p2["has_mybk_session"] is True
        assert p2["refreshed"] is False
        assert ping_behavior["calls"] == 1

        # Skip cleanly while scan_status == "running"
        st.last_ping_at -= 120.0
        st.scan_status = "running"
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p_run = json.loads(resp.read().decode("utf-8"))
        assert p_run["has_mybk_session"] is True
        assert p_run["refreshed"] is False
        assert ping_behavior["calls"] == 1
        st.scan_status = "idle"

        # Transient error preserves cookies
        ping_behavior["mode"] = "transient_error"
        st.last_ping_at -= 120.0
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p_tr = json.loads(resp.read().decode("utf-8"))
        assert p_tr["has_mybk_session"] is True
        assert p_tr["refreshed"] is False
        assert st.mybk_storage_state is not None
        assert ping_behavior["calls"] == 2

        # Expired wipes cookies
        ping_behavior["mode"] = "expired"
        st.last_ping_at -= 120.0
        with urlopen(
            Request(
                f"{base}/api/session/ping",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            p_exp = json.loads(resp.read().decode("utf-8"))
        assert p_exp["has_mybk_session"] is False
        assert p_exp["refreshed"] is False
        assert p_exp["mybk_session_age_seconds"] is None
        assert st.mybk_storage_state is None

        # 3. POST /api/session/logout_mybk clears ONLY MyBK session and preserves workspace
        st.mybk_storage_state = {
            "cookies": [{"name": "JSESSIONID", "value": "to_clear"}],
            "origins": [],
        }
        st.mybk_session_updated_at = time.monotonic()
        with pytest.raises(HTTPError) as exc_logout_bad:
            urlopen(
                Request(
                    f"{base}/api/session/logout_mybk",
                    data=b'{"bad":true}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_logout_bad.value.code == 400

        with urlopen(
            Request(
                f"{base}/api/session/logout_mybk",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            logout_res = json.loads(resp.read().decode("utf-8"))
        assert logout_res == {"ok": True, "has_mybk_session": False}
        assert st.mybk_storage_state is None
        assert st.mybk_session_updated_at is None
        assert st.workspace is not None
        assert st.last_result is not None

        # 4. run_web_server() single-instance probe reuses this running local server
        assert app_server._probe_existing_local_server("127.0.0.1", port) is True
        opened_urls: list[str] = []
        monkeypatch.setattr(app_server.webbrowser, "open", lambda u: opened_urls.append(u) or True)

        def _forbid_create_server(**_kwargs):
            raise AssertionError("create_server should not be called when local server is healthy")

        monkeypatch.setattr(app_server, "create_server", _forbid_create_server)
        app_server.run_web_server(host="127.0.0.1", port=port, open_browser=True)
        assert opened_urls == [f"http://127.0.0.1:{port}"]
    finally:
        server.shutdown()
        th.join()
        server.server_close()

    # 5. Cloud sliding Set-Cookie re-emission after >= 300s
    monkeypatch.undo()
    cloud_srv, _cloud_st = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    cloud_port = cloud_srv.server_address[1]
    cloud_base = f"http://127.0.0.1:{cloud_port}"
    cloud_th = threading.Thread(target=cloud_srv.serve_forever, daemon=True)
    cloud_th.start()
    try:
        # Local probe must reject cloud-mode server
        assert app_server._probe_existing_local_server("127.0.0.1", cloud_port) is False

        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{cloud_base}/") as r_init:
            sc_init = r_init.headers.get("Set-Cookie", "")
        assert "hcmut_sid=" in sc_init and "Max-Age=1800" in sc_init

        # Immediate follow-up (<300s) does NOT re-emit Set-Cookie
        with opener.open(f"{cloud_base}/api/state") as r_mid:
            assert r_mid.headers.get("Set-Cookie") is None

        # Age cookie_issued_at past 300s via clock advance -> Set-Cookie re-emits Max-Age=1800
        real_monotonic = time.monotonic
        monkeypatch.setattr(app_server, "monotonic", lambda: real_monotonic() + 305.0)
        monkeypatch.setattr(app_state, "monotonic", lambda: real_monotonic() + 305.0)
        with opener.open(f"{cloud_base}/api/state") as r_slide:
            sc_slide = r_slide.headers.get("Set-Cookie", "")
        assert "hcmut_sid=" in sc_slide
        assert "Max-Age=1800" in sc_slide
        assert "HttpOnly" in sc_slide
    finally:
        cloud_srv.shutdown()
        cloud_th.join()
        cloud_srv.server_close()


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


def test_bkalendar_iso_week_resolver_paste_parser_and_dkmh_window_ics():
    # 1. period_to_hm & parse_semester_number
    assert period_to_hm(2, 4) == ((7, 0), (9, 50))
    assert period_to_hm(10, 12) == ((15, 0), (17, 50))
    assert parse_semester_number("HK262") == 262
    assert parse_semester_number("20262") == 262
    assert parse_semester_number("262") == 262
    assert parse_semester_number("Học kỳ 2 Năm học 2025 - 2026") == 252

    # 2. HK1 year rollover (49 -> 03, semester 201)
    row_hk1 = TkbCalendarRow(
        semester="20201",
        code="MT1003",
        name="Giải tích 1",
        credits=4,
        group="L25",
        weekday=3,
        start_hm=(7, 0),
        end_hm=(9, 50),
        room="H1-304",
        campus="BK-DAn",
        weeks=parse_week_pipe_string("--|--|--|42|43|44|--|--|--|--|49|50|--|52|53|01|02|03|"),
    )
    mon_hk1 = resolve_start_monday_utc(201, [row_hk1])
    assert mon_hk1.strftime("%Y-%m-%d") == "2020-09-21"
    # Index 15 is ISO week 1 of 2021 (Tue 2021-01-05 07:00 GMT+7 = 00:00 UTC)
    dt_w1 = date_of_index(15, (7, 0), mon_hk1, 3)
    assert dt_w1.strftime("%Y-%m-%dT%H:%M:%SZ") == "2021-01-05T00:00:00Z"

    # 3. HK2 late (--|09|...|16|--|18|19|) -> holiday week 17 EXDATE; early HK2 (weekOfIndex0 >= 26)
    row_hk2_late = TkbCalendarRow(
        semester="20232",
        code="CH1003",
        name="Hóa đại cương",
        credits=3,
        group="L14",
        weekday=6,
        start_hm=(15, 0),
        end_hm=(17, 50),
        room="H2-301",
        campus="BK-CS2",
        weeks=parse_week_pipe_string("--|09|10|11|12|13|14|15|16|--|18|19|"),
    )
    mon_hk2_late = resolve_start_monday_utc(232, [row_hk2_late])
    assert mon_hk2_late.strftime("%Y-%m-%d") == "2024-02-19"
    bundle_late = build_calendar_export_bundle(
        rows=[row_hk2_late],
        semester=232,
        include_dkmh_window=False,
    )
    assert bundle_late["excluded_holiday_weeks"] == 1
    ev_late = bundle_late["events"][0]
    assert any(
        r.startswith("RRULE:FREQ=WEEKLY;UNTIL=20240510T080000Z") for r in ev_late["recurrence"]
    )
    assert "EXDATE;TZID=Asia/Ho_Chi_Minh:20240426T150000" in ev_late["recurrence"]

    row_hk2_early = TkbCalendarRow(
        semester="20232",
        code="CO2003",
        name="CTDL & GT",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=(51, 52),
    )
    assert resolve_start_monday_utc(232, [row_hk2_early]).strftime("%Y-%m-%d") == "2023-12-18"

    # HK3 & synthetic 1..15 fallback
    row_hk3 = TkbCalendarRow(
        semester="20253",
        code="MT1005",
        name="Giải tích 2",
        weekday=4,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=(25, 26, 27),
    )
    assert resolve_start_monday_utc(253, [row_hk3]).strftime("%Y-%m-%d") == "2026-06-15"

    row_synth_hk1 = TkbCalendarRow(
        semester="HK261",
        code="CO2017",
        name="Hệ điều hành",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        weeks=tuple(range(1, 16)),
    )
    assert resolve_start_monday_utc(261, [row_synth_hk1]).strftime("%Y-%m-%d") == "2026-08-31"

    # Single-week event produces NO RRULE and NO EXDATE
    row_single = TkbCalendarRow(
        semester="20232",
        code="CO2017",
        name="Thực hành 1 buổi",
        weekday=3,
        start_hm=(13, 0),
        end_hm=(15, 50),
        weeks=(None, None, 10, None),
    )
    bundle_single = build_calendar_export_bundle(
        rows=[row_single], semester=232, include_dkmh_window=False
    )
    assert bundle_single["events"][0]["recurrence"] == []
    assert bundle_single["excluded_holiday_weeks"] == 0

    # 4. parse_bkalendar_paste (Student 2024+ 12-col with CN -> 8, '--' skip row, holiday EXDATE)
    paste_2024 = (
        "20232 - Học kỳ 2 Năm học 2023 - 2024(Hiện hành)\n"
        "HỌC KỲ\tMÃ MH\tTÊN MÔN HỌC\tTÍN CHỈ\tTC HỌC PHÍ\tNHÓM - TỔ\tTHỨ\tTIẾT\tGIỜ HỌC\tPHÒNG\tCƠ SỞ\tTUẦN HỌC\n"
        "20232\tSA0001\tSinh hoạt Sinh viên\t0\t0\tL45\t--\t--\t--\tCS-DiAn\tBK-DAn\t02|03|--|05|\n"
        "20232\tCH1003\tHóa đại cương\t3\t3\tL14\t6\t10 - 12\t15:00 - 17:50\tH2-301\tBK-CS2\t--|09|10|11|--|13|\n"
        "20232\tPE1033\tBóng đá\t0\t0\tL10\tCN\t2 - 4\t7:00 - 9:50\tSAN1\tBK-DAn\t--|09|10|\n"
        "Trình bày từ dòng 1 đến 3 / 3 dòng"
    )
    sem_p, rows_p = parse_bkalendar_paste(paste_2024)
    assert sem_p == 232
    assert len(rows_p) == 2
    assert rows_p[0].code == "CH1003" and rows_p[0].weekday == 6
    assert rows_p[0].weeks == (None, 9, 10, 11, None, 13)
    assert rows_p[1].code == "PE1033" and rows_p[1].weekday == 8

    # parse_mybk_tkb_tables populates tkb_rows + extract_tkb_rows_from_json supplements JSON rows
    dom_tbl = [
        [
            "HỌC KỲ",
            "MÃ MH",
            "TÊN MÔN HỌC",
            "TÍN CHỈ",
            "TC HỌC PHÍ",
            "NHÓM - TỔ",
            "THỨ",
            "TIẾT",
            "GIỜ HỌC",
            "PHÒNG",
            "CƠ SỞ",
            "TUẦN HỌC",
        ],
        [
            "20252",
            "CO2017",
            "Hệ điều hành",
            "3",
            "3",
            "L01",
            "2",
            "2 - 4",
            "7:00 - 9:50",
            "H6-201",
            "BK-CS2",
            "02|03|04|--|06|",
        ],
    ]
    parsed_dom = parse_mybk_tkb_tables("20252 - Học kỳ 2 Năm học 2025 - 2026(Hiện hành)", [dom_tbl])
    assert len(parsed_dom["tkb_rows"]) == 1
    assert parsed_dom["tkb_rows"][0].code == "CO2017"
    assert parsed_dom["tkb_rows"][0].weeks == (2, 3, 4, None, 6)

    json_rows = extract_tkb_rows_from_json(
        [
            {
                "hocKy": "20252",
                "maMonHoc": "CO3029",
                "tenMonHoc": "Khai phá dữ liệu",
                "soTinChi": 3,
                "nhomTo": "A01",
                "thu": "4",
                "tiet": "7-9",
                "phong": "H6-302",
                "coSo": "CS2",
                "tuanHoc": "02|03|--|05|",
            }
        ],
        "20252",
    )
    assert len(json_rows) == 1
    assert json_rows[0].code == "CO3029" and json_rows[0].start_hm == (12, 0)

    # 5. build_dkmh_window_event -> 3 VALARM triggers, Google Calendar URL, RFC 5545 \r\n .ics
    dkmh_ev = build_dkmh_window_event(
        "HK262_D2",
        "08/12/2026 10:00",
        "10/12/2026 15:00",
        plan={"steps": [{"code": "CO3029", "group": "A01", "action_label": "Đăng ký mới"}]},
        term="HK262",
    )
    assert dkmh_ev is not None
    assert dkmh_ev["summary"] == "Mở ĐKMH HK262_D2 — BK Plan"
    assert dkmh_ev["alarm_minutes"] == [1440, 60, 15]
    assert dkmh_ev["google_url"].startswith(
        "https://calendar.google.com/calendar/render?action=TEMPLATE"
    )
    assert "20261208T030000Z%2F20261208T040000Z" in dkmh_ev["google_url"]
    assert dkmh_ev["end_label"] == "10/12/2026 15:00"
    assert "10/12/2026 15:00" in dkmh_ev["description"]
    assert "CO3029" in dkmh_ev["description"]
    ics_bytes = format_ical_calendar([dkmh_ev], calendar_name="Nhắc ĐKMH HK262")
    ics_text = ics_bytes.decode("utf-8")
    assert "\r\n" in ics_text
    assert "BEGIN:VTIMEZONE\r\nTZID:Asia/Ho_Chi_Minh" in ics_text
    assert "DTSTART;TZID=Asia/Ho_Chi_Minh:20261208T100000" in ics_text
    assert "DTEND;TZID=Asia/Ho_Chi_Minh:20261208T110000" in ics_text
    assert "TRIGGER:-P1D" in ics_text
    assert "TRIGGER:-PT1H" in ics_text
    assert "TRIGGER:-PT15M" in ics_text
    assert safe_ics_filename("Nhắc ĐKMH HK262") == "BKPlan_Nhac_DKMH_HK262.ics"
    assert safe_ics_filename("đợt đăng ký") == "BKPlan_dot_dang_ky.ics"

    # Same-day short window (<= 6h) preserves exact end clock time
    dkmh_short = build_dkmh_window_event(
        "HK262_D2",
        "08/12/2026 10:00",
        "08/12/2026 12:00",
        term="HK262",
    )
    assert dkmh_short is not None
    assert dkmh_short["end_iso"] == "2026-12-08T12:00:00+07:00"
    ics_short = format_ical_calendar([dkmh_short], calendar_name="Nhắc ĐKMH").decode("utf-8")
    assert "DTEND;TZID=Asia/Ho_Chi_Minh:20261208T120000" in ics_short


def test_webapp_calendar_preview_export_ics_and_state_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HCMUT_GOOGLE_CLIENT_ID", "test-client-123.apps.googleusercontent.com")
    tkb_row = TkbCalendarRow(
        semester="20252",
        code="CO2017",
        name="Hệ điều hành",
        credits=3,
        group="L01",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(9, 50),
        periods="2-4",
        room="H6-201",
        campus="BK-CS2",
        weeks=(None, 9, 10, 11, None, 13),
    )
    ws = _sample_hk262_workspace().model_copy(
        update={
            "active_term": "20252",
            "dot_dk_name": "HK262_D2",
            "dot_start": "08/12/2026 10:00",
            "dot_end": "10/12/2026 15:00",
            "current_tkb_rows": (tkb_row,),
        }
    )
    ws_file = tmp_path / "ws_cal.json"
    ws_file.write_text(ws.model_dump_json(), encoding="utf-8")

    srv, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, preload_workspace=ws_file)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as r:
            m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', r.read().decode("utf-8"))
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        # 1. GET /api/state exposes calendar & Google Client ID fields
        with urlopen(f"{base}/api/state") as r_st:
            st_data = json.loads(r_st.read().decode("utf-8"))
        assert st_data["has_current_tkb"] is True
        selection_id = st_data["result"]["clusters"][0]["selection_id"]
        assert st_data["current_tkb_count"] == 1
        assert st_data["active_term"] == "20252"
        assert st_data["google_client_id"] == "test-client-123.apps.googleusercontent.com"
        assert st_data["dkmh_google_url"].startswith(
            "https://calendar.google.com/calendar/render?action=TEMPLATE"
        )

        # When HCMUT_GOOGLE_CLIENT_ID is unset, /api/state falls back to DEFAULT_GOOGLE_OAUTH_CLIENT_ID
        monkeypatch.delenv("HCMUT_GOOGLE_CLIENT_ID", raising=False)
        with urlopen(f"{base}/api/state") as r_st_def:
            st_default = json.loads(r_st_def.read().decode("utf-8"))
        assert st_default["google_client_id"] == app_errors.DEFAULT_GOOGLE_OAUTH_CLIENT_ID

        # 2. CSRF (403) and extra="forbid" (400) enforced on calendar endpoints
        with pytest.raises(HTTPError) as exc_csrf:
            urlopen(Request(f"{base}/api/calendar/preview", data=b"{}", method="POST"))
        assert exc_csrf.value.code == 403

        with pytest.raises(HTTPError) as exc_extra:
            urlopen(
                Request(
                    f"{base}/api/calendar/preview",
                    data=b'{"source":"current_tkb","bogus_field":1}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_extra.value.code == 400

        # 3. Preview all 4 sources: current_tkb, plan, paste, dkmh_window
        paste_sample = (
            "20232 - Học kỳ 2 Năm học 2023 - 2024\n"
            "HỌC KỲ\tMÃ MH\tTÊN MÔN HỌC\tTÍN CHỈ\tTC HỌC PHÍ\tNHÓM - TỔ\tTHỨ\tTIẾT\tGIỜ HỌC\tPHÒNG\tCƠ SỞ\tTUẦN HỌC\n"
            "20232\tCH1003\tHóa đại cương\t3\t3\tL14\t6\t10 - 12\t15:00 - 17:50\tH2-301\tBK-CS2\t--|09|10|--|12|\n"
        )
        for payload in (
            {"source": "current_tkb", "include_dkmh_window": True, "color_mode": "rainbow"},
            {"source": "plan", "rank": 1, "include_dkmh_window": False, "color_mode": "mono"},
            {"source": "paste", "raw_paste": paste_sample, "include_dkmh_window": False},
            {
                "source": "dkmh_window",
                "custom_dkmh_start": "08/12/2026 10:00",
                "custom_dkmh_end": "10/12/2026 15:00",
            },
        ):
            if payload["source"] in ("plan", "dkmh_window"):
                payload["selection_id"] = selection_id
            with urlopen(
                Request(
                    f"{base}/api/calendar/preview",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            ) as resp:
                prev = json.loads(resp.read().decode("utf-8"))
            assert prev["ok"] is True
            assert prev["event_count"] == len(prev["events"]) >= 1
            assert prev["start_monday"]
            ev0 = prev["events"][0]
            assert set(ev0.keys()) == {
                "summary",
                "location",
                "description",
                "start_iso",
                "end_iso",
                "recurrence",
                "colorId",
                "is_dkmh_reminder",
                "is_custom_block",
                "custom_block_id",
                "custom_kind",
                "google_url",
                "gapi_event",
                "code",
                "name",
                "group",
                "room",
                "campus",
                "weekday",
                "start_period",
                "end_period",
                "periods",
                "weeks_count",
            }
            if not ev0["is_dkmh_reminder"]:
                assert ev0["weekday"] in range(2, 9)
                assert isinstance(ev0["start_period"], int)
                assert isinstance(ev0["end_period"], int)
                assert 1 <= ev0["start_period"] <= ev0["end_period"] <= 16
                assert ev0["code"]
                assert ev0["weeks_count"] >= 1

        # 4. POST /api/export/calendar.ics returns RFC 5545 text/calendar with VTIMEZONE, RRULE, EXDATE, VALARM
        with urlopen(
            Request(
                f"{base}/api/export/calendar.ics",
                data=json.dumps(
                    {
                        "source": "current_tkb",
                        "include_dkmh_window": True,
                        "reminder_minutes": 15,
                        "calendar_name": "TKB HK252",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_ics:
            ctype = resp_ics.headers.get("Content-Type", "")
            disp = resp_ics.headers.get("Content-Disposition", "")
            ics_raw = resp_ics.read().decode("utf-8")
        assert ctype.startswith("text/calendar")
        assert 'filename="BKPlan_' in disp and disp.endswith('.ics"')
        assert "\r\n" in ics_raw
        assert "BEGIN:VTIMEZONE" in ics_raw
        assert "RRULE:FREQ=WEEKLY;UNTIL=" in ics_raw
        assert "EXDATE;TZID=Asia/Ho_Chi_Minh:" in ics_raw
        assert "BEGIN:VALARM" in ics_raw
        assert "TRIGGER:-P1D" in ics_raw
        assert "TRIGGER:-PT1H" in ics_raw
        assert "TRIGGER:-PT15M" in ics_raw

        # 5. source="plan" defaults to plan_scope="current_week" (1-week preview, 0 RRULE),
        #    while plan_scope="full_semester" restores RRULE and current_tkb stays full semester.
        with urlopen(
            Request(
                f"{base}/api/calendar/preview",
                data=json.dumps(
                    {
                        "source": "plan",
                        "rank": 1,
                        "selection_id": selection_id,
                        "include_dkmh_window": False,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_plan_wk:
            prev_plan_wk = json.loads(resp_plan_wk.read().decode("utf-8"))
        assert prev_plan_wk["single_week_current"] is True
        assert prev_plan_wk["week_range_label"]
        assert prev_plan_wk["excluded_holiday_weeks"] == 0
        wk_start = time.strptime(prev_plan_wk["start_monday"], "%Y-%m-%d")
        assert wk_start.tm_wday == 0  # Monday
        for ev in prev_plan_wk["events"]:
            assert ev["recurrence"] == []
            assert ev["weeks_count"] == 1
            assert "Xem thử 1 tuần" in ev["description"]
            ev_date = ev["start_iso"][:10]
            assert prev_plan_wk["start_monday"] <= ev_date

        with urlopen(
            Request(
                f"{base}/api/export/calendar.ics",
                data=json.dumps(
                    {
                        "source": "plan",
                        "rank": 1,
                        "selection_id": selection_id,
                        "include_dkmh_window": False,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_plan_ics:
            plan_wk_ics = resp_plan_ics.read().decode("utf-8")
        assert "RRULE:" not in plan_wk_ics

        with urlopen(
            Request(
                f"{base}/api/calendar/preview",
                data=json.dumps(
                    {
                        "source": "plan",
                        "rank": 1,
                        "selection_id": selection_id,
                        "include_dkmh_window": False,
                        "plan_scope": "full_semester",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_plan_full:
            prev_plan_full = json.loads(resp_plan_full.read().decode("utf-8"))
        assert prev_plan_full["single_week_current"] is False
        assert prev_plan_full["week_range_label"] == ""
        assert any(
            any(r.startswith("RRULE:") for r in ev["recurrence"]) for ev in prev_plan_full["events"]
        )

        with urlopen(
            Request(
                f"{base}/api/calendar/preview",
                data=json.dumps(
                    {
                        "source": "current_tkb",
                        "include_dkmh_window": False,
                        "plan_scope": "current_week",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp_tkb_prev:
            prev_tkb = json.loads(resp_tkb_prev.read().decode("utf-8"))
        assert prev_tkb["single_week_current"] is False
        assert prev_tkb["week_range_label"] == ""
    finally:
        srv.shutdown()
        th.join()
        srv.server_close()


def test_semester_inference_no_false_hk6_tre_ky_chuan() -> None:
    """Verify CTĐT edition year `_2024` never triggers false HK 6 / Trễ kỳ chuẩn."""
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program
    from hcmut_planner.domain.text import (
        infer_intake_year,
        infer_student_intake_year,
        infer_target_semester_for_intake,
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


def test_tkb_only_scan_request_and_app_state_preserves_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify tkb_only=True validates and merges TKB rows without wiping sections or grades."""
    req = app_schemas.ScanStartRequest(mode="session", tkb_only=True)
    assert req.mode == "session"
    assert req.tkb_only is True

    ws_existing = _sample_hk262_workspace()
    orig_sections = ws_existing.sections
    orig_grades = ws_existing.grades
    assert len(orig_sections) > 0
    assert len(orig_grades) > 0

    st = app_state.AppState(root_dir=tmp_path)
    st.load_workspace(ws_existing, expected_auth_gen=st.session_runner._auth_generation)
    st.mybk_storage_state = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "valid-tkb-session",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "expires": -1,
            }
        ],
        "origins": [],
    }

    scanned_row = TkbCalendarRow(
        semester="20261",
        code="CO2003",
        name="Cấu trúc dữ liệu và giải thuật",
        credits=4,
        group="A01",
        weekday=3,
        start_hm=(7, 0),
        end_hm=(9, 50),
        periods="2-4",
        room="B4-301",
        campus="CS1",
        weeks=(35, 36, 37, None, 39),
    )
    captured: dict[str, object] = {}

    def _fake_scan_mybk_readonly(**kwargs):
        captured.update(kwargs)
        existing_ws = kwargs["existing_workspace"]
        assert existing_ws is not None
        assert kwargs["tkb_only"] is True
        return existing_ws.model_copy(
            update={
                "current_tkb_rows": (scanned_row,),
                "active_term": "20261",
            }
        )

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan_mybk_readonly)

    st.start_scan(mode="session", tkb_only=True)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        with st.lock:
            if st.scan_status != "running":
                break
        time.sleep(0.02)

    with st.lock:
        assert st.scan_status == "done"
        assert st.scan_error == ""
        assert st.workspace is not None
        assert st.workspace.current_tkb_rows == (scanned_row,)
        assert st.workspace.active_term == "20261"
        assert st.workspace.sections == orig_sections
        assert st.workspace.grades == orig_grades
    assert captured.get("tkb_only") is True
    assert captured.get("mode") == "session"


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


def test_retake_min_grade_supports_b_and_b_plus_thresholds():
    # 1. Unit tests for _grade_kind across letter grades B, B+, A
    g_b = Grade(code="MT1003", letter="B", score=7.5, attempted=True)
    g_bp = Grade(code="MT1005", letter="B+", score=8.2, attempted=True)
    g_a = Grade(code="PH1003", letter="A", score=8.6, attempted=True)

    # Default "C+": B, B+, A are all passed
    assert _grade_kind(g_b, "C+") == ("passed", 0)
    assert _grade_kind(g_bp, "C+") == ("passed", 0)
    assert _grade_kind(g_a, "C+") == ("passed", 0)

    # "B": B is improvable (bonus 8), B+ and A are passed
    assert _grade_kind(g_b, "B") == ("improvable", 8)
    assert _grade_kind(g_bp, "B") == ("passed", 0)
    assert _grade_kind(g_a, "B") == ("passed", 0)

    # "B+": B (bonus 8) and B+ (bonus 4) are improvable, A is passed
    assert _grade_kind(g_b, "B+") == ("improvable", 8)
    assert _grade_kind(g_bp, "B+") == ("improvable", 4)
    assert _grade_kind(g_a, "B+") == ("passed", 0)

    # Numeric-only grades (letter=None) follow score ceilings 7.0 / 8.0 / 8.5
    n_b = Grade(code="MT1003", letter=None, score=7.5, attempted=True)
    n_bp = Grade(code="MT1005", letter=None, score=8.2, attempted=True)
    n_a = Grade(code="PH1003", letter=None, score=8.6, attempted=True)

    assert _grade_kind(n_b, "C+") == ("passed", 0)
    assert _grade_kind(n_bp, "C+") == ("passed", 0)
    assert _grade_kind(n_a, "C+") == ("passed", 0)

    kind_nb_b, bonus_nb_b = _grade_kind(n_b, "B")
    assert kind_nb_b == "improvable" and bonus_nb_b >= 4
    assert _grade_kind(n_bp, "B") == ("passed", 0)
    assert _grade_kind(n_a, "B") == ("passed", 0)

    kind_nb_bp, bonus_nb_bp = _grade_kind(n_b, "B+")
    kind_nbp_bp, bonus_nbp_bp = _grade_kind(n_bp, "B+")
    assert kind_nb_bp == "improvable" and bonus_nb_bp >= 4
    assert kind_nbp_bp == "improvable" and bonus_nbp_bp >= 4
    assert _grade_kind(n_a, "B+") == ("passed", 0)

    # 2. End-to-end solve_interactive() with B, B+, and A graded courses
    def _sl(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="H6-201", campus="CS2")

    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        courses=(
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, mandatory_term=1),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, mandatory_term=2),
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4, mandatory_term=1),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        grades=(g_b, g_bp, g_a),
        sections=(
            WorkspaceSection(
                code="MT1003", group="A01", registered=15, capacity=60, slots=(_sl(2, 2, 4),)
            ),
            WorkspaceSection(
                code="MT1005", group="A01", registered=15, capacity=60, slots=(_sl(3, 2, 4),)
            ),
            WorkspaceSection(
                code="PH1003", group="A01", registered=15, capacity=60, slots=(_sl(4, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2017", group="A01", registered=15, capacity=60, slots=(_sl(5, 2, 4),)
            ),
        ),
    )

    # Default "C+": excludes B, B+, A
    res_cp = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=15,
            allowed_prefixes=("A",),
            retake_min_grade="C+",
            max_workload=5,
        ),
    )
    cand_cp = {c["code"]: c for c in res_cp["candidates"]}
    excl_cp = {e["code"] for e in res_cp["excluded"]}
    assert "MT1003" in excl_cp and "MT1005" in excl_cp and "PH1003" in excl_cp
    assert "MT1003" not in cand_cp and "MT1005" not in cand_cp

    # "B": includes B (MT1003) as retake candidate, excludes B+ (MT1005) and A (PH1003)
    res_b = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=15,
            allowed_prefixes=("A",),
            retake_min_grade="B",
            max_workload=5,
        ),
    )
    cand_b = {c["code"]: c for c in res_b["candidates"]}
    excl_b = {e["code"] for e in res_b["excluded"]}
    assert "MT1003" in cand_b and cand_b["MT1003"]["is_retake"] is True
    assert "MT1005" in excl_b and "PH1003" in excl_b

    # "B+": includes both B (MT1003) and B+ (MT1005) as retake candidates, excludes A (PH1003)
    res_bp = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=15,
            allowed_prefixes=("A",),
            retake_min_grade="B+",
            max_workload=5,
        ),
    )
    cand_bp = {c["code"]: c for c in res_bp["candidates"]}
    excl_bp = {e["code"] for e in res_bp["excluded"]}
    assert "MT1003" in cand_bp and cand_bp["MT1003"]["is_retake"] is True
    assert "MT1005" in cand_bp and cand_bp["MT1005"]["is_retake"] is True
    assert "PH1003" in excl_bp and "PH1003" not in cand_bp


def test_day_schedule_exposes_seat_counts_and_seats_left():
    def _sl(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="H6-201", campus="CS2")

    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
            WorkspaceCourse(code="IM1023", name="Quản lý dự án", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017", group="A01", registered=15, capacity=40, slots=(_sl(2, 2, 4),)
            ),
            WorkspaceSection(
                code="CO2039", group="A01", registered=None, capacity=None, slots=(_sl(3, 2, 4),)
            ),
            WorkspaceSection(
                code="IM1023", group="A01", registered=45, capacity=40, slots=(_sl(4, 2, 4),)
            ),
        ),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=9,
            max_credits=9,
            allowed_prefixes=("A",),
            exclude_full=False,
            max_workload=5,
        ),
    )
    assert res["clusters"]
    slots_by_code = {
        it["code"]: it for items in res["clusters"][0]["day_schedule"].values() for it in items
    }
    assert slots_by_code["CO2017"]["registered"] == 15
    assert slots_by_code["CO2017"]["capacity"] == 40
    assert slots_by_code["CO2017"]["seats_left"] == 25

    assert slots_by_code["CO2039"]["registered"] is None
    assert slots_by_code["CO2039"]["capacity"] is None
    assert slots_by_code["CO2039"]["seats_left"] is None

    assert slots_by_code["IM1023"]["registered"] == 45
    assert slots_by_code["IM1023"]["capacity"] == 40
    assert slots_by_code["IM1023"]["seats_left"] == 0


def test_pure_http_allowlist_for_app_and_api_endpoints():
    """Exact positive read-only allowlist covers /app/, /api/, /dkmh/, and CAS login only."""
    check = mybk_http_client._is_http_client_request_allowed

    # Allowed exact /app/ GETs
    for path in mybk_security.ALLOWED_MYBK_APP_GET:
        assert check("GET", f"https://mybk.hcmut.edu.vn{path}") is True
        assert check("POST", f"https://mybk.hcmut.edu.vn{path}") is False
        assert check("GET", f"http://mybk.hcmut.edu.vn{path}") is False

    # Allowed exact /api/ GETs & POSTs
    for path in mybk_security.ALLOWED_MYBK_API_GET:
        assert check("GET", f"https://mybk.hcmut.edu.vn{path}?semesterYear=20261") is True
        assert check("POST", f"https://mybk.hcmut.edu.vn{path}") is False
        assert check("GET", f"http://mybk.hcmut.edu.vn{path}") is False

    for path in mybk_security.ALLOWED_MYBK_API_POST:
        assert check("POST", f"https://mybk.hcmut.edu.vn{path}") is True
        assert check("GET", f"https://mybk.hcmut.edu.vn{path}") is False
        assert check("POST", f"http://mybk.hcmut.edu.vn{path}") is False

    # Allowed CAS login GET & POST only
    assert (
        check(
            "GET",
            "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
        )
        is True
    )
    assert check("POST", "https://sso.hcmut.edu.vn/cas/login") is True
    assert check("POST", "https://sso.hcmut.edu.vn/cas/logout") is False
    assert check("POST", "http://sso.hcmut.edu.vn/cas/login") is False

    # Allowed /app/* read-only GETs (without mutation keywords); POST /app/* strictly blocked
    assert check("GET", "https://mybk.hcmut.edu.vn/app/home") is True
    assert check("GET", "https://mybk.hcmut.edu.vn/app/sinh-vien/thong-tin") is True

    # Blocked unlisted / mutation / refresh endpoints
    blocked_cases = [
        ("POST", "https://mybk.hcmut.edu.vn/api/share/ket-qua-hoc-tap/refreshGrades"),
        ("POST", "https://mybk.hcmut.edu.vn/api/share/ket-qua-hoc-tap/refreshCurriculum"),
        ("GET", "https://mybk.hcmut.edu.vn/api/v1/student/refreshGrades"),
        ("GET", "https://mybk.hcmut.edu.vn/api/v1/student/unlisted"),
        ("POST", "https://mybk.hcmut.edu.vn/api/v1/student/update"),
        ("GET", "https://mybk.hcmut.edu.vn/app/dang-ky"),
        ("POST", "https://mybk.hcmut.edu.vn/app/login"),
        ("POST", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action"),
        ("GET", "https://evil.example.com/api/v1/student/get-student-info"),
    ]
    prog = ScanProgress()
    client = _ReadOnlyHttpClient({"cookies": [], "origins": []}, prog=prog)
    try:
        for method, url in blocked_cases:
            assert check(method, url) is False, f"Expected blocked: {method} {url}"
            with pytest.raises(ValueError, match="chỉ đọc"):
                client.request(method, url)
        assert prog.blocked_requests == len(blocked_cases)
    finally:
        client.close()


def _make_full_pure_http_mybk_opener(
    jar: CookieJar,
    prog: ScanProgress,
    *,
    expected_user: str = "sv2510001",
    expected_pass: str = "secret_pw",
    include_hid_token: bool = True,
    ctdt_api_pending: bool = False,
    calls_log: list[tuple[str, str]],
):
    """Offline mocked HTTPS opener simulating CAS SSO + /app/ + /api/ + HTML fallback + /dkmh/."""
    valid_tgc: set[str] = {"TGC-LIVE-1"}
    valid_jsess: set[str] = {"JSESS-LIVE-1"}
    valid_app_sess: set[str] = {"APP-LIVE-1"}
    token_val = "jwt-mock-token-999"

    cas_form_html = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-123"/>'
        '<input type="hidden" name="execution" value="e1s1"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    cas_err_html = '<div id="msg" class="errors">Sai mật khẩu.</div>' + cas_form_html
    app_html_with_token = (
        f'<html><body><input type="hidden" id="hid_Token" value="{token_val}"/></body></html>'
    )
    app_html_no_token = "<html><body><div>MyBK Portal</div></body></html>"
    ctdt_html_fallback = (
        "<html><body>"
        "<p>Ngành: Khoa học Máy tính - DH_MT_7480101_2024</p>"
        "<p>Lớp sinh viên: MT24KH01</p>"
        "<p>Số tín chỉ tích lũy: 52</p>"
        "<p>Điểm TBTL hệ 4: 3.35</p>"
        "<p>Điểm TBTL hệ 10: 8.10</p>"
        "<table>"
        "<tr><th>Mã MH</th><th>Tên môn học</th><th>Điểm số</th><th>Điểm chữ</th><th>Số TC</th></tr>"
        "<tr><td>CO1005</td><td>Nhập môn điện toán</td><td>8.5</td><td>A</td><td>3</td></tr>"
        "<tr><td>CO2017</td><td>Hệ điều hành</td><td>6.0</td><td>C</td><td>3</td></tr>"
        "<tr><td>CO3029</td><td>Khai phá dữ liệu</td><td>--</td><td>--</td><td>3</td></tr>"
        "</table></body></html>"
    )
    tkb_html_fallback = (
        "<html><body>"
        "<p>20261 - Học kỳ 1 năm 2026-2027 (Hiện hành)</p>"
        "<p>Lớp sinh viên: MT24KH01</p>"
        "<table>"
        "<tr><th>Học kỳ</th><th>Mã MH</th><th>Tên môn học</th><th>Số TC</th><th>TC HP</th>"
        "<th>Nhóm-Tổ</th><th>Thứ</th><th>Tiết</th><th>Giờ học</th><th>Phòng</th><th>CS</th><th>Tuần học</th></tr>"
        "<tr><td>20261</td><td>CO2013</td><td>Hệ cơ sở dữ liệu</td><td>4</td><td>4</td>"
        "<td>A01</td><td>Thứ 3</td><td>2-4</td><td>07:00 - 09:50</td><td>H6-202</td><td>CS2</td>"
        "<td>1|2|3|4|5|6|7|8|9|10|11|12|13|14|15</td></tr>"
        "</table></body></html>"
    )
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    lich_html = "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>"
    ketqua_html = (
        '<div class="panel"><div class="panel-title">CO2017 - Hệ điều hành</div>'
        "<table><tr><td>A01</td><td>3</td></tr></table></div>"
    )
    search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO3029</td><td>Khai phá dữ liệu</td><td>3</td></tr>"
        "</table>"
    )
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>32/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    sec_co3029 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>50/80</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>H6-302</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else ("Found" if status == 302 else "Error")
        return r

    def _json_resp(url: str, payload: object):
        return _resp(
            url,
            200,
            json.dumps(payload, ensure_ascii=False),
            ctype="application/json; charset=utf-8",
        )

    def _parse_cookies(req: Request) -> dict[str, str]:
        raw = req.get_header("Cookie") or ""
        out: dict[str, str] = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out

    class _FakeFullHttpsHandler(HTTPSHandler):
        def https_open(self, req: Request):
            url = req.full_url
            method = req.get_method().upper()
            parts = urlsplit(url)
            calls_log.append((method, parts.path))
            ck = _parse_cookies(req)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""

            if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                if method == "POST":
                    if (
                        f"username={expected_user}" in body_str
                        and f"password={expected_pass}" in body_str
                        and "lt=LT-123" in body_str
                    ):
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "TGC=TGC-LIVE-1; Path=/cas; HttpOnly; Secure"),
                                ("Location", f"{URL_DKMH}?ticket=ST-CAS-1"),
                            ],
                        )
                    return _resp(url, 200, cas_err_html)
                if ck.get("TGC") in valid_tgc:
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[("Location", f"{URL_DKMH}?ticket=ST-CAS-1")],
                    )
                return _resp(url, 200, cas_form_html)

            if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/login":
                if ck.get("TGC") not in valid_tgc and ck.get("JSESSIONID") not in valid_jsess:
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[("Location", "https://sso.hcmut.edu.vn/cas/login")],
                    )
                return _resp(
                    url,
                    200,
                    app_html_with_token if include_hid_token else app_html_no_token,
                    extra_headers=[("Set-Cookie", "MYBK_APP=APP-LIVE-1; Path=/; HttpOnly; Secure")],
                )

            if parts.path == "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao":
                return _resp(url, 200, ctdt_html_fallback)

            if parts.path == "/app/he-thong-quan-ly/sinh-vien/tkb":
                return _resp(url, 200, tkb_html_fallback)

            if parts.path.startswith("/api/"):
                auth_hdr = req.get_header("Authorization") or ""
                if auth_hdr != f"Bearer {token_val}" or ck.get("MYBK_APP") not in valid_app_sess:
                    return _resp(url, 401, '{"code": "401"}', ctype="application/json")
                if parts.path == "/api/v1/student/get-student-info":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {"id": 9901, "code": "2510001", "classCode": "MT25KH01"},
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                "sotctl": "60/128",
                                "tbtlhe4": 3.45,
                                "tbtlhe10": 8.2,
                            },
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                    if ctdt_api_pending:
                        return _json_resp(url, {"code": "200", "data": [{"msg": "pending"}]})
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {
                                    "mamonhoc": "CO1005",
                                    "tenmonhoc": "Nhập môn điện toán",
                                    "sotc": 3,
                                    "diemchu": "A",
                                    "diemso": 8.6,
                                    "tenkhoikienthuc": "Cơ sở ngành",
                                    "khoikienthucbatbuoc": True,
                                },
                                {
                                    "mamonhoc": "CO2017",
                                    "tenmonhoc": "Hệ điều hành",
                                    "sotc": 3,
                                    "diemchu": "C",
                                    "diemso": 6.0,
                                    "tenkhoikienthuc": "Cơ sở ngành",
                                    "khoikienthucbatbuoc": True,
                                },
                                {
                                    "mamonhoc": "CO3029",
                                    "tenmonhoc": "Khai phá dữ liệu",
                                    "sotc": 3,
                                    "diemchu": "",
                                    "diemso": None,
                                    "tenkhoikienthuc": "Chuyên ngành",
                                    "khoikienthucbatbuoc": False,
                                },
                            ],
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {
                                    "maMonHoc": "MT1003",
                                    "tenMonHoc": "Giải tích 1",
                                    "soTinChi": 4,
                                    "diemChu": "B+",
                                    "diemSo": 8.1,
                                    "diemDat": True,
                                    "maHocKy": "20241",
                                }
                            ],
                        },
                    )
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {"semesterYear": "20252", "isCurrent": False},
                                {"semesterYear": "20261", "isCurrent": True},
                            ],
                        },
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {
                                    "subject": {
                                        "code": "CO2013",
                                        "nameVi": "Hệ cơ sở dữ liệu",
                                        "numOfCredits": 4,
                                    },
                                    "classGroup": "A01",
                                    "dayOfWeek": 3,
                                    "startTime": "07:00",
                                    "endTime": "09:50",
                                    "startLesson": 2,
                                    "numOfLesson": 3,
                                    "room": {
                                        "code": "H6-202",
                                        "building": {"campus": {"code": "CS2"}},
                                    },
                                    "weekSeriesDisplay": "1|2|3|4|5|6|7|8|9|10|11|12|13|14|15",
                                }
                            ],
                        },
                    )

            if parts.path == "/dkmh/dangKyMonHocForm.action":
                if "ticket=ST-CAS-1" in parts.query:
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            ("Set-Cookie", "JSESSIONID=JSESS-LIVE-1; Path=/; HttpOnly; Secure"),
                            ("Location", URL_DKMH),
                        ],
                    )
                if ck.get("JSESSIONID") not in valid_jsess:
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            (
                                "Location",
                                "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
                            )
                        ],
                    )
                return _resp(url, 200, form_html)

            if ck.get("JSESSIONID") not in valid_jsess:
                return _resp(
                    url,
                    302,
                    "",
                    extra_headers=[("Location", "https://sso.hcmut.edu.vn/cas/login")],
                )
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(url, 200, dot_html)
            if parts.path == "/dkmh/ketQuaDangKyView.action":
                return _resp(url, 200, "<div>ok</div>")
            if parts.path == "/dkmh/getLichDangKy.action":
                return _resp(url, 200, lich_html)
            if parts.path == "/dkmh/getDanhSachMonHocDangKy.action":
                return _resp(url, 200, "<div>ok</div>")
            if parts.path == "/dkmh/getKetQuaDangKy.action":
                return _resp(url, 200, ketqua_html)
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                return _resp(url, 200, search_html)
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1001" in body_str:
                    return _resp(url, 200, sec_co2017)
                if "monHocId=1002" in body_str:
                    return _resp(url, 200, sec_co3029)
            return _resp(url, 404, "not found")

    return build_opener(
        HTTPCookieProcessor(jar),
        _ReadOnlyRedirectHandler(prog=prog),
        _FakeFullHttpsHandler(),
    )


def test_pure_http_full_scan_credentials_session_and_tkb_only_zero_playwright(
    monkeypatch: pytest.MonkeyPatch,
):
    """Credentials, session, and tkb_only scans run 100% over pure HTTP with 0 Playwright."""

    def _forbid_playwright():
        raise AssertionError("Playwright must NEVER be launched for credentials/session HTTP scans")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    calls: list[tuple[str, str]] = []
    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_full_pure_http_mybk_opener(c.jar, prog or ScanProgress(), calls_log=calls)
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    # 1. Full credentials scan
    sess_out: dict[str, object] = {}
    ws_cred = scan_mybk_readonly(
        mode="credentials",
        username="sv2510001",
        password="secret_pw",
        session_out=sess_out,
    )
    assert ws_cred.scan_audit.source_mode == "mybk_live_credentials"
    assert ws_cred.scan_audit.read_only_verified is True
    assert ws_cred.scan_audit.blocked_requests == 0
    assert any("HTTP trực tiếp (0 Chromium)" in n for n in ws_cred.scan_audit.notes)
    assert ws_cred.student_class == "MT25KH01"
    assert ws_cred.gpa_4 == pytest.approx(3.45)
    assert ws_cred.gpa_10 == pytest.approx(8.2)
    assert ws_cred.active_term == "20261"
    assert "CO2013" in ws_cred.active
    assert len(ws_cred.current_tkb_rows) == 1
    assert ws_cred.current_tkb_rows[0].room == "H6-202"
    grades_by_code = {g.code: g for g in ws_cred.grades}
    assert grades_by_code["CO1005"].letter == "A"
    assert grades_by_code["MT1003"].letter == "B+"
    assert any(s.code == "CO2017" and s.registered == 32 for s in ws_cred.sections)
    assert any(s.code == "CO3029" and s.registered == 50 for s in ws_cred.sections)
    assert has_valid_mybk_cookies(sess_out)

    # 2. Full session scan reusing captured RAM cookies
    sess_out2: dict[str, object] = {}
    ws_sess = scan_mybk_readonly(
        mode="session",
        storage_state=sess_out,
        session_out=sess_out2,
    )
    assert ws_sess.scan_audit.source_mode == "mybk_live_session"
    assert ws_sess.student_class == "MT25KH01"
    assert len(ws_sess.current_tkb_rows) == 1
    assert any(s.code == "CO2017" for s in ws_sess.sections)

    # 3. TKB-only scan via pure HTTP
    ws_tkb = scan_mybk_readonly(
        mode="session",
        storage_state=sess_out,
        tkb_only=True,
    )
    assert ws_tkb.scan_audit.source_mode == "mybk_tkb_session"
    assert any("HTTP trực tiếp (0 Chromium)" in n for n in ws_tkb.scan_audit.notes)
    assert ws_tkb.active_term == "20261"
    assert len(ws_tkb.current_tkb_rows) == 1
    assert ws_tkb.current_tkb_rows[0].code == "CO2013"

    # 4. Bad credentials raises clear Vietnamese SSO error without leaking password
    with pytest.raises(ValueError, match="Sai mật khẩu"):
        scan_mybk_readonly(mode="credentials", username="sv2510001", password="wrong_password")


def test_pure_http_html_fallback_when_hid_token_missing_or_ctdt_api_pending(
    monkeypatch: pytest.MonkeyPatch,
):
    """Falls back cleanly to server-rendered HTML when hid_Token is absent or CTĐT API is pending."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched on HTML fallback")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)
    real_client_cls = _ReadOnlyHttpClient

    # Case A: hid_Token missing on /app/ -> falls back to GET URL_CTDT & GET URL_TKB
    calls_a: list[tuple[str, str]] = []

    def _patched_no_token(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_full_pure_http_mybk_opener(
            c.jar, prog or ScanProgress(), include_hid_token=False, calls_log=calls_a
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_no_token)
    ws_a = scan_mybk_readonly(mode="credentials", username="sv2510001", password="secret_pw")
    paths_a = [p for _m, p in calls_a]
    assert "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao" in paths_a
    assert "/app/he-thong-quan-ly/sinh-vien/tkb" in paths_a
    assert ws_a.student_class == "MT24KH01"
    assert any(g.code == "CO1005" and g.letter == "A" for g in ws_a.grades)
    assert len(ws_a.current_tkb_rows) == 1
    assert ws_a.current_tkb_rows[0].code == "CO2013"

    # Case B: hid_Token present, but CTĐT API returns [{"msg": "pending"}] -> triggers HTML CTĐT fallback
    calls_b: list[tuple[str, str]] = []

    def _patched_pending(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_full_pure_http_mybk_opener(
            c.jar,
            prog or ScanProgress(),
            include_hid_token=True,
            ctdt_api_pending=True,
            calls_log=calls_b,
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_pending)
    ws_b = scan_mybk_readonly(mode="credentials", username="sv2510001", password="secret_pw")
    paths_b = [p for _m, p in calls_b]
    assert "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2" in paths_b
    assert "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao" in paths_b
    # Layer B HTML merges CO1005 without wiping Layer A MT1003 or API GPA 3.45
    assert any(g.code == "CO1005" and g.letter == "A" for g in ws_b.grades)
    assert any(g.code == "MT1003" and g.letter == "B+" for g in ws_b.grades)
    assert ws_b.gpa_4 == pytest.approx(3.45)


def test_dkmh_reminder_sync_selected_rank_preview_and_ics(tmp_path: Path):
    """DKMH reminder preview and .ics export sync with the selected plan rank (rank #2 vs #1)."""
    ws = _sample_hk262_workspace().model_copy(
        update={
            "dot_dk_name": "HK262_D2",
            "dot_start": "12/12/2026 08:00",
            "dot_end": "15/12/2026 17:00",
        }
    )
    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    state.load_workspace(ws, save_cache=False)
    plan_1 = {
        "rank": 1,
        "total_credits": 12,
        "day_schedule": {
            "2": [
                {
                    "code": "CO2017",
                    "name": "Hệ điều hành",
                    "credits": 3,
                    "group": "A01",
                    "day": 2,
                    "start": 2,
                    "end": 4,
                    "room": "H6-201",
                    "campus": "CS2",
                    "weeks": "1|2|3",
                }
            ]
        },
        "steps": [{"action": "ĐĂNG KÝ MỚI", "code": "CO2017", "group": "A01", "note": "Ưu tiên 1"}],
    }
    plan_2 = {
        "rank": 2,
        "total_credits": 15,
        "day_schedule": {
            "4": [
                {
                    "code": "CO3029",
                    "name": "Khai phá dữ liệu",
                    "credits": 3,
                    "group": "A02",
                    "day": 4,
                    "start": 7,
                    "end": 9,
                    "room": "H6-302",
                    "campus": "CS2",
                    "weeks": "1|2|3",
                }
            ]
        },
        "steps": [
            {
                "action": "ĐĂNG KÝ MỚI",
                "code": "CO3029",
                "group": "A02",
                "note": "Phương án dự phòng",
            }
        ],
    }
    with state.lock:
        state.last_result = {"clusters": [plan_1, plan_2]}

    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:

        def _post(path: str, payload: dict[str, object]) -> bytes:
            assert state.last_result is not None
            payload["selection_id"] = next(
                p["selection_id"]
                for p in state.last_result["clusters"]
                if p["rank"] == payload["rank"]
            )
            req = Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-CSRF-Token": state.csrf_token,
                },
                method="POST",
            )
            with urlopen(req, timeout=5) as resp:
                return resp.read()

        # 1. source="dkmh_window" with rank=2 vs rank=1
        prev_r2 = json.loads(
            _post("/api/calendar/preview", {"source": "dkmh_window", "rank": 2}).decode("utf-8")
        )
        assert prev_r2["ok"] is True
        assert prev_r2["selected_rank"] == 2
        desc_r2 = prev_r2["dkmh_reminder"]["gapi_event"]["description"]
        assert "Phương án đang chọn: Phương án #2 (15 TC)" in desc_r2
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in desc_r2
        assert "CO2017 (A01)" not in desc_r2
        ev_r2 = next(ev for ev in prev_r2["events"] if ev["is_dkmh_reminder"])
        assert "Phương án đang chọn: Phương án #2 (15 TC)" in ev_r2["description"]

        prev_r1 = json.loads(
            _post("/api/calendar/preview", {"source": "dkmh_window", "rank": 1}).decode("utf-8")
        )
        assert prev_r1["selected_rank"] == 1
        desc_r1 = prev_r1["dkmh_reminder"]["gapi_event"]["description"]
        assert "Phương án đang chọn: Phương án #1 (12 TC)" in desc_r1
        assert "1. ĐĂNG KÝ MỚI: CO2017 (A01)" in desc_r1
        assert "CO3029 (A02)" not in desc_r1

        # 2. source="plan" with rank=2 and include_dkmh_window=True
        prev_plan_r2 = json.loads(
            _post(
                "/api/calendar/preview",
                {"source": "plan", "rank": 2, "include_dkmh_window": True},
            ).decode("utf-8")
        )
        assert prev_plan_r2["selected_rank"] == 2
        desc_plan_r2 = prev_plan_r2["dkmh_reminder"]["gapi_event"]["description"]
        assert "Phương án đang chọn: Phương án #2 (15 TC)" in desc_plan_r2
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in desc_plan_r2

        # 3. .ics export for both source="dkmh_window" and source="plan" with rank=2
        ics_dkmh = _post("/api/export/calendar.ics", {"source": "dkmh_window", "rank": 2}).decode(
            "utf-8"
        )
        unfolded_dkmh = ics_dkmh.replace("\r\n ", "")
        assert "Phương án #2 (15 TC)" in unfolded_dkmh
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in unfolded_dkmh
        assert "CO2017 (A01)" not in unfolded_dkmh

        ics_plan = _post(
            "/api/export/calendar.ics",
            {"source": "plan", "rank": 2, "include_dkmh_window": True},
        ).decode("utf-8")
        unfolded_plan = ics_plan.replace("\r\n ", "")
        assert "Phương án #2 (15 TC)" in unfolded_plan
        assert "1. ĐĂNG KÝ MỚI: CO3029 (A02)" in unfolded_plan
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_session_manager_defaults_max_concurrent_scans_to_two(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Cloud SessionManager defaults to 2 concurrent pure-HTTP scans (Render Free 0.1 vCPU tuned)."""
    monkeypatch.delenv("HCMUT_MAX_CONCURRENT_SCANS", raising=False)
    monkeypatch.delenv("HCMUT_MAX_SCAN_QUEUE", raising=False)
    monkeypatch.delenv("HCMUT_MAX_SESSIONS", raising=False)
    mgr = app_state.SessionManager(root_dir=tmp_path, cloud_mode=True, public_demo=False)
    assert mgr.max_sessions == 40
    assert mgr.scan_queue.stats()["max_concurrent_scans"] == 2
    assert mgr.scan_queue.stats()["max_queued_scans"] == 24
    acquired = [mgr.scan_semaphore.acquire(blocking=False) for _ in range(3)]
    try:
        assert acquired == [True, True, False]
    finally:
        for ok in acquired:
            if ok:
                mgr.scan_semaphore.release()


def test_redirect_handler_upgrades_mybk_app_http_to_https_while_blocking_dkmh_downgrade():
    """MyBK /app/ GET http:// redirects upgrade cleanly to https://; /dkmh/ & mutations stay blocked."""
    prog = ScanProgress()
    handler = _ReadOnlyRedirectHandler(prog=prog)
    empty_headers = HTTPMessage()
    fp = io.BytesIO(b"")
    base_app_req = Request(mybk_security.URL_APP_CAS_LOGIN, method="GET")

    # 1. http://mybk.hcmut.edu.vn/app/... GET redirects are upgraded to https:// with 0 blocks
    r1 = handler.redirect_request(
        base_app_req,
        fp,
        302,
        "Found",
        empty_headers,
        "http://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-APP-1",
    )
    assert r1 is not None
    assert r1.full_url == "https://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-APP-1"

    r2 = handler.redirect_request(
        r1,
        fp,
        302,
        "Found",
        empty_headers,
        "http://mybk.hcmut.edu.vn/app/",
    )
    assert r2 is not None
    assert r2.full_url == "https://mybk.hcmut.edu.vn/app/"
    assert prog.blocked_requests == 0

    # 2. http://mybk.hcmut.edu.vn/dkmh/... downgrade remains STRICTLY blocked
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            Request(URL_DKMH, method="GET"),
            fp,
            302,
            "Found",
            empty_headers,
            "http://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
        )

    # 3. /app/ mutation keyword and non-GET /app/ redirects remain STRICTLY blocked
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_app_req,
            fp,
            302,
            "Found",
            empty_headers,
            "http://mybk.hcmut.edu.vn/app/dang-ky",
        )
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            Request(mybk_security.URL_APP_CAS_LOGIN, data=b"a=1", method="POST"),
            fp,
            307,
            "Temporary Redirect",
            empty_headers,
            "http://mybk.hcmut.edu.vn/app/login",
        )
    with pytest.raises(ValueError, match="chỉ đọc"):
        handler.redirect_request(
            base_app_req,
            fp,
            302,
            "Found",
            empty_headers,
            "http://evil.example.com/app/",
        )
    assert prog.blocked_requests == 4


def test_pure_http_full_scan_handles_app_http_redirect_query_params_and_stage4_refresh(
    monkeypatch: pytest.MonkeyPatch,
):
    """Full scan upgrades /app/ http:// 302s, sends exact API query params + empty POST body, refreshes DKMH, probes dots sequentially."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched in pure-HTTP scan")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    trace: list[tuple[str, str, str, bytes, str]] = []
    probed_hk_order: list[str] = []
    token_val = "jwt-prod-token-777"

    cas_form_html = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-PROD"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    app_html = f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>'
    form_html = (
        "<table>"
        "<tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 709)'><td>Học kỳ 1 (HK261)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 708)'><td>Học kỳ 3 (HK253)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 707)'><td>Học kỳ 2 (HK252)</td></tr>"
        "<tr onclick='getDanhSachDotDK(this, 706)'><td>Học kỳ 1 (HK251)</td></tr>"
        "</table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    lich_html = "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>"
    ketqua_html = (
        '<div class="panel"><div class="panel-title">CO2017 - Hệ điều hành</div>'
        "<table><tr><td>A01</td><td>3</td></tr></table></div>"
    )
    search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr>"
        "</table>"
    )
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>25/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else ("Found" if status == 302 else "Error")
        return r

    def _json_resp(url: str, payload: object):
        return _resp(
            url,
            200,
            json.dumps(payload, ensure_ascii=False),
            ctype="application/json; charset=utf-8",
        )

    def _make_prod_opener(jar: CookieJar, prog: ScanProgress):
        class _ProdStubHandler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                assert parts.scheme == "https", f"Plaintext HTTP must never hit wire: {url}"
                raw_body = req.data if isinstance(req.data, bytes) else b""
                ctype_in = req.get_header("Content-type") or ""
                trace.append((method, parts.path, parts.query, raw_body, ctype_in))
                body_str = raw_body.decode("utf-8", errors="replace")

                if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                    if method == "POST":
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "TGC=TGC-PROD; Path=/cas; HttpOnly; Secure"),
                                ("Location", f"{URL_DKMH}?ticket=ST-DKMH-1"),
                            ],
                        )
                    return _resp(url, 200, cas_form_html)

                # Simulate MyBK Spring Boot reverse-proxy emitting http:// Location on /app/ redirects!
                if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/login":
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            ("Location", "http://mybk.hcmut.edu.vn/app/login/cas?ticket=ST-APP-1")
                        ],
                    )
                if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/login/cas":
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            ("Set-Cookie", "MYBK_APP=APP-PROD; Path=/; HttpOnly; Secure"),
                            ("Location", "http://mybk.hcmut.edu.vn/app/"),
                        ],
                    )
                if parts.netloc == "mybk.hcmut.edu.vn" and parts.path == "/app/":
                    return _resp(url, 200, app_html)

                if parts.path == "/api/v1/student/get-student-info":
                    return _json_resp(
                        url, {"code": "200", "data": {"id": 42, "classCode": "MT25KH01"}}
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                    assert "tuychon=VIEWONLINE" in parts.query
                    assert raw_body == b""
                    assert "application/json" not in ctype_in.lower()
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                "sotctl": "60/128",
                                "tbtlhe4": 3.5,
                                "tbtlhe10": 8.3,
                            },
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                    assert raw_body == b""
                    assert "application/json" not in ctype_in.lower()
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": [
                                {
                                    "mamonhoc": "CO2017",
                                    "tenmonhoc": "Hệ điều hành",
                                    "sotc": 3,
                                    "diemchu": "",
                                    "diemso": None,
                                }
                            ],
                        },
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                    assert (
                        "tuychon=BANGDIEM_MONHOC" in parts.query
                        or "tuychon=BANGDIEM_HOCKY" in parts.query
                    )
                    assert raw_body == b""
                    assert "application/json" not in ctype_in.lower()
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url, {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _json_resp(url, {"code": "200", "data": []})

                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    if "ticket=ST-DKMH-1" in parts.query:
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "JSESSIONID=JSESS-PROD; Path=/; HttpOnly; Secure"),
                                ("Location", URL_DKMH),
                            ],
                        )
                    return _resp(url, 200, form_html)

                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    m_hk = re.search(r"hocKyId=(\d+)", body_str)
                    hk_val = m_hk.group(1) if m_hk else ""
                    probed_hk_order.append(hk_val)
                    return _resp(url, 200, dot_html if hk_val == "710" else "<table></table>")
                if parts.path == "/dkmh/ketQuaDangKyView.action":
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, lich_html)
                if parts.path == "/dkmh/getDanhSachMonHocDangKy.action":
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getKetQuaDangKy.action":
                    return _resp(url, 200, ketqua_html)
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_co2017)
                return _resp(url, 404, "not found")

        return build_opener(
            HTTPCookieProcessor(jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _ProdStubHandler(),
        )

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        c._opener = _make_prod_opener(c.jar, prog or ScanProgress())
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(mode="credentials", username="sv_prod", password="pw_prod")
    assert ws.scan_audit.blocked_requests == 0
    assert ws.student_class == "MT25KH01"
    assert ws.gpa_4 == pytest.approx(3.5)
    assert ws.dot_dk_name == "HK262_D2"
    assert any(s.code == "CO2017" and s.registered == 25 for s in ws.sections)

    # Verify Stage 4 refreshes DKMH form (GET /dkmh/dangKyMonHocForm.action after Stage 2-3 /api/ calls)
    paths_only = [p for _m, p, _q, _b, _c in trace]
    last_api_idx = max(i for i, p in enumerate(paths_only) if p.startswith("/api/"))
    dkmh_get_indices = [
        i
        for i, (m, p, _q, _b, _c) in enumerate(trace)
        if m == "GET" and p == "/dkmh/dangKyMonHocForm.action"
    ]
    assert dkmh_get_indices
    assert any(i > last_api_idx for i in dkmh_get_indices)

    # Sequential probe in descending hk_id order stops immediately once newest open dot is found
    assert probed_hk_order == ["710"]


def test_webapp_scan_status_surfaces_final_blocked_counts_on_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Real scan_mybk_readonly error after blocked redirect surfaces final counts in /api/scan/status & /api/state."""
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )

    def _resp(url: str, status: int, body: str, extra_headers: list[tuple[str, str]] | None = None):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else ("Found" if status == 302 else "Error")
        return r

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _BlockingHandler(HTTPSHandler):
            def https_open(self, req: Request):
                parts = urlsplit(req.full_url)
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(req.full_url, 200, form_html)
                if parts.path == "/app/login":
                    return _resp(req.full_url, 200, "<html><body>portal</body></html>")
                if parts.path in {
                    "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao",
                    "/app/he-thong-quan-ly/sinh-vien/tkb",
                }:
                    return _resp(req.full_url, 200, "<html><body></body></html>")
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    # Trigger a blocked redirect right after the last _emit("dkmh", 56, ...)
                    return _resp(
                        req.full_url,
                        302,
                        "",
                        [("Location", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action")],
                    )
                return _resp(req.full_url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _BlockingHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = Request(
            f"http://127.0.0.1:{port}/api/scan/start",
            data=json.dumps(
                {"mode": "credentials", "username": "sv_err", "password": "pw_err"}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            assert resp.status == 202

        status_data: dict[str, object] = {}
        for _ in range(50):
            with urlopen(f"http://127.0.0.1:{port}/api/scan/status", timeout=5) as resp:
                status_data = json.loads(resp.read().decode("utf-8"))
            if status_data.get("status") == "error":
                break
            time.sleep(0.05)

        assert status_data["status"] == "error"
        assert int(str(status_data["allowed_requests"])) >= 2
        assert status_data["blocked_requests"] == 1
        assert status_data["blocked_urls"] == ["GET /dkmh/dangKyMonHoc.action"]

        with urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
            state_data = json.loads(resp.read().decode("utf-8"))
        assert int(str(state_data["scan"]["allowed_requests"])) >= 2
        assert state_data["scan"]["blocked_requests"] == 1
        assert state_data["scan"]["blocked_urls"] == ["GET /dkmh/dangKyMonHoc.action"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_app_cas_relogin_fallback_in_credentials_mode_and_diag_note(
    monkeypatch: pytest.MonkeyPatch,
):
    """When /app/login?type=cas lands on SSO login form in credentials mode, re-auths /app/ cleanly and scrubs creds."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    jwt_tok = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzdjEifQ.sig_part_123456"
    cas_posts: list[str] = []
    app_authed = {"ok": False}

    cas_form = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-APP"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    app_html_inline_js = f"<script>const headers = {{Authorization: 'Bearer {jwt_tok}'}};</script>"
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_html = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td><td>3</td></tr></table>"
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>20/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Found"
        return r

    def _json_resp(url: str, payload: object):
        return _resp(
            url,
            200,
            json.dumps(payload, ensure_ascii=False),
            ctype="application/json; charset=utf-8",
        )

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _Handler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""

                if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                    if method == "POST":
                        cas_posts.append(parts.query)
                        assert "username=sv_relogin" in body_str
                        assert "password=pw_relogin_secret" in body_str
                        if "app" in parts.query:
                            app_authed["ok"] = True
                            return _resp(
                                url,
                                302,
                                "",
                                extra_headers=[
                                    ("Set-Cookie", "SESSION=APP-SESS-2; Path=/; HttpOnly; Secure"),
                                    ("Location", "https://mybk.hcmut.edu.vn/app/"),
                                ],
                            )
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "JSESSIONID=DKMH-SESS-1; Path=/; HttpOnly; Secure"),
                                ("Location", URL_DKMH),
                            ],
                        )
                    return _resp(url, 200, cas_form)

                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    if not cas_posts:
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                (
                                    "Location",
                                    "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
                                )
                            ],
                        )
                    return _resp(url, 200, form_html)

                if parts.path == "/app/login":
                    if not app_authed["ok"]:
                        # Simulate TGC not auto-authenticating /app/ -> bounce to CAS login form
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                (
                                    "Location",
                                    "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fapp%2Flogin%3Ftype%3Dcas",
                                )
                            ],
                        )
                    return _resp(url, 200, app_html_inline_js)

                if parts.path == "/app/":
                    return _resp(url, 200, app_html_inline_js)

                if parts.path.startswith("/api/"):
                    assert (req.get_header("Authorization") or "") == f"Bearer {jwt_tok}"
                    if parts.path == "/api/v1/student/get-student-info":
                        return _json_resp(
                            url, {"code": "200", "data": {"id": 10, "classCode": "MT25KH02"}}
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": {
                                    "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                    "sotctl": "64/128",
                                    "tbtlhe4": 3.62,
                                    "tbtlhe10": 8.5,
                                },
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "mamonhoc": "CO2017",
                                        "tenmonhoc": "Hệ điều hành",
                                        "sotc": 3,
                                        "diemchu": "",
                                        "diemso": None,
                                    }
                                ],
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                        return _json_resp(url, {"code": "200", "data": []})
                    if parts.path == "/api/v1/semester-year/short":
                        return _json_resp(
                            url,
                            {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]},
                        )
                    if parts.path == "/api/v1/student/schedule":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "subject": {
                                            "code": "CO2013",
                                            "nameVi": "Hệ CSDL",
                                            "numOfCredits": 4,
                                        },
                                        "classGroup": "A01",
                                        "dayOfWeek": 2,
                                        "startTime": "07:00",
                                        "endTime": "09:50",
                                        "room": {
                                            "code": "H6-201",
                                            "building": {"campus": {"code": "CS2"}},
                                        },
                                        "weekSeriesDisplay": "1|2|3|4|5",
                                    }
                                ],
                            },
                        )

                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    return _resp(url, 200, dot_html)
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _Handler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="credentials",
        username="sv_relogin",
        password="pw_relogin_secret",
    )
    assert len(cas_posts) == 2
    assert ws.student_class == "MT25KH02"
    assert ws.gpa_4 == pytest.approx(3.62)
    assert len(ws.current_tkb_rows) == 1
    assert any("MyBK /app/: path=/app/, token=ok, info=ok" in n for n in ws.scan_audit.notes)
    # Zero PII/secret leakage in ScanAudit notes
    notes_joined = " ".join(ws.scan_audit.notes)
    assert "sv_relogin" not in notes_joined
    assert "pw_relogin_secret" not in notes_joined
    assert jwt_tok not in notes_joined


def test_app_cas_bounce_via_http_port80_my_homeso_and_app_login(
    monkeypatch: pytest.MonkeyPatch,
):
    """Handles http://mybk.hcmut.edu.vn:80/my/homeSSO.action -> /app/login -> /app/ bounce with 0 blocks."""
    prog = ScanProgress()
    handler = _ReadOnlyRedirectHandler(prog=prog)
    r_up = handler.redirect_request(
        Request(mybk_security.URL_APP_CAS_LOGIN, method="GET"),
        io.BytesIO(b""),
        302,
        "Found",
        HTTPMessage(),
        "http://mybk.hcmut.edu.vn:80/my/homeSSO.action?ticket=ST-9",
    )
    assert r_up is not None
    assert r_up.full_url == "https://mybk.hcmut.edu.vn/my/homeSSO.action?ticket=ST-9"
    assert prog.blocked_requests == 0

    # End-to-end bounce inside _fetch_ctdt_and_tkb_via_http
    bounce_step = {"app_login_hits": 0}
    token_val = "jwt-bounce-token-555"

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Found"
        return r

    c_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "TGC", "value": "ok"}], "origins": []}, prog=c_prog
    )

    class _BounceHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            assert parts.scheme == "https"
            if parts.path == "/app/login":
                bounce_step["app_login_hits"] += 1
                if bounce_step["app_login_hits"] == 1:
                    # 1st hit: 302 to http://mybk.hcmut.edu.vn:80/my/homeSSO.action (upgraded to https)
                    return _resp(
                        req.full_url,
                        302,
                        "",
                        extra_headers=[
                            ("Location", "http://mybk.hcmut.edu.vn:80/my/homeSSO.action")
                        ],
                    )
                # 2nd hit: lands on /app/login (un-redirected), triggering GET URL_APP_HOME
                return _resp(req.full_url, 200, "<html><body>Login shell</body></html>")
            if parts.path == "/my/homeSSO.action":
                return _resp(req.full_url, 200, "<html><body>Legacy home</body></html>")
            if parts.path == "/app/":
                return _resp(
                    req.full_url,
                    200,
                    f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>',
                )
            if parts.path == "/api/v1/student/get-student-info":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps({"code": "200", "data": {"id": 7, "classCode": "MT25KH03"}}),
                    ctype="application/json",
                )
            if parts.path == "/api/v1/semester-year/short":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    ),
                    ctype="application/json",
                )
            if parts.path == "/api/v1/student/schedule":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps({"code": "200", "data": []}),
                    ctype="application/json",
                )
            return _resp(
                req.full_url, 200, json.dumps({"code": "200", "data": []}), ctype="application/json"
            )

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=c_prog),
        _BounceHandler(),
    )
    try:
        ctdt_d, tkb_d, diag = mybk_scanner_mod._fetch_ctdt_and_tkb_via_http(
            client,
            mode="session",
            need_ctdt=True,
            need_tkb=True,
            emit=lambda _s, _p, _m: None,
        )
    finally:
        client.close()

    assert c_prog.blocked_requests == 0
    assert bounce_step["app_login_hits"] == 2
    assert ctdt_d["student_class"] == "MT25KH03"
    assert tkb_d["student_class"] == "MT25KH03"
    assert "token=ok" in diag
    assert "info=ok" in diag


def test_isolated_api_fault_tolerance_404_pending_and_bangdiem_hocky():
    """If ctdt_info returns 404 and ctdt_rows is pending, student_info + BANGDIEM_MONHOC + BANGDIEM_HOCKY still populate workspace."""
    token_val = "jwt-iso-token-333"

    def _resp(url: str, status: int, body: str, ctype: str = "application/json; charset=utf-8"):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Not Found"
        return r

    c_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "TGC", "value": "ok"}], "origins": []}, prog=c_prog
    )

    class _IsolatedFaultHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            if parts.path == "/app/login":
                return _resp(
                    req.full_url,
                    200,
                    f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>',
                    ctype="text/html; charset=utf-8",
                )
            if parts.path == "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao":
                return _resp(
                    req.full_url, 200, "<html><body>SPA shell</body></html>", ctype="text/html"
                )
            if parts.path == "/api/v1/student/get-student-info":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": {
                                "id": 11,
                                "classCode": "MT25KH01",
                                "majorName": "Khoa học Máy tính",
                            },
                        }
                    ),
                )
            if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                # 404 JSON envelope must return None without crashing or wiping sibling endpoints
                return _resp(req.full_url, 200, json.dumps({"code": "404", "msg": "not found"}))
            if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                return _resp(
                    req.full_url, 200, json.dumps({"code": "200", "data": [{"msg": "pending"}]})
                )
            if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                if "BANGDIEM_HOCKY" in parts.query:
                    return _resp(
                        req.full_url,
                        200,
                        json.dumps(
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "maNamHocHocKy": "20241",
                                        "soTCTLChung": 18,
                                        "diemTBTLChung": 7.9,
                                        "diemTBTLChungHe4": 3.2,
                                    },
                                    {
                                        "maNamHocHocKy": "20252",
                                        "soTCTLChung": 56,
                                        "diemTBTLChung": 8.45,
                                        "diemTBTLChungHe4": 3.52,
                                    },
                                ],
                            }
                        ),
                    )
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {
                                    "maMonHoc": "CO1005",
                                    "tenMonHoc": "Nhập môn điện toán",
                                    "soTinChi": 3,
                                    "diemChu": "A",
                                    "diemSo": 8.8,
                                    "diemDat": True,
                                    "maHocKy": "20241",
                                },
                                {
                                    "maMonHoc": "MT1003",
                                    "tenMonHoc": "Giải tích 1",
                                    "soTinChi": 4,
                                    "diemChu": "B+",
                                    "diemSo": 8.1,
                                    "diemDat": True,
                                    "maHocKy": "20241",
                                },
                            ],
                        }
                    ),
                )
            return _resp(req.full_url, 200, json.dumps({"code": "200", "data": []}))

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=c_prog),
        _IsolatedFaultHandler(),
    )
    try:
        ctdt_d, _tkb_d, diag = mybk_scanner_mod._fetch_ctdt_and_tkb_via_http(
            client,
            mode="session",
            need_ctdt=True,
            need_tkb=False,
            emit=lambda _s, _p, _m: None,
        )
    finally:
        client.close()

    assert ctdt_d["student_class"] == "MT25KH01"
    assert ctdt_d["program_name"] == "Khoa học Máy tính"
    assert ctdt_d["earned_credits"] == 56
    assert ctdt_d["gpa_10"] == pytest.approx(8.45)
    assert ctdt_d["gpa_4"] == pytest.approx(3.52)
    assert set(ctdt_d["grades"]) == {"CO1005", "MT1003"}
    assert "terms=2" in diag
    assert "grades=2" in diag


def test_post_mybk_api_json_retries_with_empty_json_on_415_and_400():
    """_post_mybk_api_json sends empty body first and retries once with {} JSON on HTTP 415/400 only."""
    for fail_code in (415, 400):
        seen_bodies: list[tuple[bytes, str]] = []
        client = _ReadOnlyHttpClient({"cookies": [], "origins": []})

        class _RetryHandler(HTTPSHandler):
            def https_open(self, req: Request, _fc: int = fail_code, _log=seen_bodies):
                raw = req.data if isinstance(req.data, bytes) else b""
                ctype = req.get_header("Content-type") or ""
                _log.append((raw, ctype))
                if len(_log) == 1:
                    raise HTTPError(req.full_url, _fc, "Unsupported/Bad", HTTPMessage(), None)
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "application/json; charset=utf-8"
                r = addinfourl(
                    io.BytesIO(json.dumps({"code": "200", "data": {"ok": _fc}}).encode("utf-8")),
                    hdrs,
                    req.full_url,
                    code=200,
                )
                r.msg = "OK"
                return r

        client._opener = build_opener(_RetryHandler())
        try:
            res = mybk_http_client._post_mybk_api_json(
                client, mybk_security.URL_API_CTDT_COURSES, bearer_token="tok"
            )
        finally:
            client.close()

        assert res == {"ok": fail_code}
        assert len(seen_bodies) == 2
        assert seen_bodies[0][0] == b""
        assert "application/json" not in seen_bodies[0][1].lower()
        assert seen_bodies[1][0] == b"{}"
        assert "application/json" in seen_bodies[1][1].lower()

    # With student_code: sends JSON-encoded MSSV first, then falls back to b"" and b"{}" on 400/415
    mssv_bodies: list[tuple[bytes, str]] = []
    client_mssv = _ReadOnlyHttpClient({"cookies": [], "origins": []})

    class _MssvFallbackHandler(HTTPSHandler):
        def https_open(self, req: Request):
            raw = req.data if isinstance(req.data, bytes) else b""
            ctype = req.get_header("Content-type") or ""
            mssv_bodies.append((raw, ctype))
            if len(mssv_bodies) < 3:
                raise HTTPError(req.full_url, 400, "Bad Request", HTTPMessage(), None)
            hdrs = HTTPMessage()
            hdrs["Content-Type"] = "application/json; charset=utf-8"
            r = addinfourl(
                io.BytesIO(json.dumps({"code": "200", "data": {"ok": "fallback"}}).encode("utf-8")),
                hdrs,
                req.full_url,
                code=200,
            )
            r.msg = "OK"
            return r

    client_mssv._opener = build_opener(_MssvFallbackHandler())
    try:
        res_m = mybk_http_client._post_mybk_api_json(
            client_mssv,
            mybk_security.URL_API_CTDT_COURSES,
            bearer_token="tok",
            student_code="2551926",
        )
    finally:
        client_mssv.close()
    assert res_m == {"ok": "fallback"}
    assert [b for b, _ in mssv_bodies] == [b'"2551926"', b"", b"{}"]
    assert "application/json" in mssv_bodies[0][1].lower()

    # Transient HTTP 500 retries ONCE with the SAME body (never switches to {})
    calls_500: list[bytes] = []
    client_500 = _ReadOnlyHttpClient({"cookies": [], "origins": []})

    class _Err500Handler(HTTPSHandler):
        def https_open(self, req: Request):
            calls_500.append(req.data if isinstance(req.data, bytes) else b"")
            raise HTTPError(req.full_url, 500, "Server Error", HTTPMessage(), None)

    client_500._opener = build_opener(_Err500Handler())
    try:
        with pytest.raises(HTTPError):
            mybk_http_client._post_mybk_api_json(
                client_500,
                mybk_security.URL_API_CTDT_COURSES,
                bearer_token="tok",
                student_code="2551926",
            )
    finally:
        client_500.close()
    assert calls_500 == [b'"2551926"', b'"2551926"']

    # HTTP 401/403 must NEVER retry and raises SESSION_EXPIRED immediately
    calls_401 = {"n": 0}
    client_401 = _ReadOnlyHttpClient({"cookies": [], "origins": []})

    class _Err401Handler(HTTPSHandler):
        def https_open(self, req: Request):
            calls_401["n"] += 1
            raise HTTPError(req.full_url, 401, "Unauthorized", HTTPMessage(), None)

    client_401._opener = build_opener(_Err401Handler())
    try:
        with pytest.raises(ValueError, match="SESSION_EXPIRED"):
            mybk_http_client._post_mybk_api_json(
                client_401,
                mybk_security.URL_API_CTDT_COURSES,
                bearer_token="tok",
                student_code="2551926",
            )
    finally:
        client_401.close()
    assert calls_401["n"] == 1


def test_tkb_only_credentials_authenticates_directly_via_app_with_zero_dkmh_requests(
    monkeypatch: pytest.MonkeyPatch,
):
    """tkb_only=True in credentials mode authenticates directly via URL_APP_CAS_LOGIN with 0 /dkmh/ calls."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched for tkb_only credentials scan")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    seen_paths: list[tuple[str, str]] = []
    token_val = "jwt-tkb-direct-444"
    cas_form = (
        '<form id="fm1" action="/cas/login" method="post">'
        '<input type="hidden" name="lt" value="LT-TKB"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input name="username"/><input name="password" type="password"/></form>'
    )
    app_html = f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>'

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
        extra_headers: list[tuple[str, str]] | None = None,
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else "Found"
        return r

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _TkbOnlyHandler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                seen_paths.append((method, parts.path))
                assert not parts.path.startswith("/dkmh/"), f"Unexpected /dkmh/ call: {url}"

                if parts.path == "/app/login":
                    return _resp(
                        url,
                        302,
                        "",
                        extra_headers=[
                            (
                                "Location",
                                "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fapp%2Flogin%3Ftype%3Dcas",
                            )
                        ],
                    )
                if parts.netloc == "sso.hcmut.edu.vn" and parts.path == "/cas/login":
                    if method == "POST":
                        return _resp(
                            url,
                            302,
                            "",
                            extra_headers=[
                                ("Set-Cookie", "SESSION=APP-TKB-1; Path=/; HttpOnly; Secure"),
                                ("Location", "https://mybk.hcmut.edu.vn/app/"),
                            ],
                        )
                    return _resp(url, 200, cas_form)
                if parts.path == "/app/":
                    return _resp(url, 200, app_html)
                if parts.path == "/api/v1/student/get-student-info":
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": {"id": 55, "classCode": "MT25KH01"}}),
                        ctype="application/json",
                    )
                if parts.path == "/api/v1/semester-year/short":
                    return _resp(
                        url,
                        200,
                        json.dumps(
                            {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                        ),
                        ctype="application/json",
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _resp(
                        url,
                        200,
                        json.dumps(
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "subject": {
                                            "code": "CO2013",
                                            "nameVi": "Hệ CSDL",
                                            "numOfCredits": 4,
                                        },
                                        "classGroup": "A01",
                                        "dayOfWeek": 2,
                                        "startTime": "07:00",
                                        "endTime": "09:50",
                                        "room": {
                                            "code": "H6-201",
                                            "building": {"campus": {"code": "CS2"}},
                                        },
                                        "weekSeriesDisplay": "1|2|3|4|5",
                                    }
                                ],
                            }
                        ),
                        ctype="application/json",
                    )
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _TkbOnlyHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="credentials",
        username="sv_tkb",
        password="pw_tkb",
        tkb_only=True,
    )
    assert ws.scan_audit.source_mode == "mybk_tkb_credentials"
    assert ws.active_term == "20261"
    assert len(ws.current_tkb_rows) == 1
    assert ws.current_tkb_rows[0].code == "CO2013"
    assert not any(p.startswith("/dkmh/") for _m, p in seen_paths)
    # No redundant GET /app/login after initial_app_response handoff
    assert sum(1 for m, p in seen_paths if m == "GET" and p == "/app/login") == 1
    assert any("MyBK /app/: path=/app/, token=ok, info=ok" in n for n in ws.scan_audit.notes)


def test_student_info_list_unwrap_and_tkb_previous_semester_fallback():
    """Unwraps 1-element list student_info and falls back to 2nd semester when isCurrent TKB is empty."""
    token_val = "jwt-list-sem-555"
    queried_sems: list[str] = []

    def _resp(url: str, status: int, body: str, ctype: str = "application/json; charset=utf-8"):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK"
        return r

    c_prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "TGC", "value": "ok"}], "origins": []}, prog=c_prog
    )

    class _ListAndSemHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            if parts.path == "/app/login":
                return _resp(
                    req.full_url,
                    200,
                    f'<html><body><input id="hid_Token" value="{token_val}"/></body></html>',
                    ctype="text/html; charset=utf-8",
                )
            if parts.path == "/api/v1/student/get-student-info":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {
                                    "id": 88,
                                    "classCode": "MT25KH09",
                                    "majorName": "Khoa học Máy tính",
                                }
                            ],
                        }
                    ),
                )
            if parts.path == "/api/v1/semester-year/short":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {"semesterYear": "20262", "isCurrent": True},
                                {"semesterYear": "20261", "isCurrent": False},
                                {"semesterYear": "20252", "isCurrent": False},
                            ],
                        }
                    ),
                )
            if parts.path == "/api/v1/student/schedule":
                m_sem = re.search(r"semesterYear=(\d+)", parts.query)
                sem = m_sem.group(1) if m_sem else ""
                queried_sems.append(sem)
                if sem == "20262":
                    return _resp(req.full_url, 200, json.dumps({"code": "200", "data": []}))
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {
                                    "subject": {
                                        "code": "CO2013",
                                        "nameVi": "Hệ cơ sở dữ liệu",
                                        "numOfCredits": 4,
                                    },
                                    "classGroup": "A01",
                                    "dayOfWeek": 3,
                                    "startTime": "07:00",
                                    "endTime": "09:50",
                                    "room": {
                                        "code": "H6-202",
                                        "building": {"campus": {"code": "CS2"}},
                                    },
                                    "weekSeriesDisplay": "1|2|3|4|5",
                                }
                            ],
                        }
                    ),
                )
            return _resp(req.full_url, 200, json.dumps({"code": "200", "data": []}))

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=c_prog),
        _ListAndSemHandler(),
    )
    try:
        ctdt_d, tkb_d, diag = mybk_scanner_mod._fetch_ctdt_and_tkb_via_http(
            client,
            mode="session",
            need_ctdt=False,
            need_tkb=True,
            emit=lambda _s, _p, _m: None,
        )
    finally:
        client.close()

    assert ctdt_d["student_class"] == "MT25KH09"
    assert tkb_d["student_class"] == "MT25KH09"
    assert tkb_d["active_term"] == "20261"
    assert len(tkb_d["tkb_rows"]) == 1
    assert queried_sems == ["20262", "20261"]
    assert "info=ok" in diag
    assert "tkb=1" in diag


def test_quick_refresh_dkmh_home_fallback_and_sequential_search_retry(
    monkeypatch: pytest.MonkeyPatch,
):
    """_quick_refresh_dkmh_via_http falls back to URL_DKMH_HOME for hocKyId and retries search sequentially on empty concurrent result."""
    ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})
    monkeypatch.setattr(mybk_http_client, "_dkmh_http_worker_count", lambda _http: 2)

    home_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_co20 = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>HĐH</td></tr></table>"
    search_co30 = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO3029</td><td>DM</td></tr></table>"
    sec_co2017 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>38/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    sec_co3029 = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>75/80</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>H6-302</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    state_hits = {"home": 0, "search_calls": 0}
    lock = threading.Lock()

    def _resp(url: str, body: str):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    prog = ScanProgress()
    storage_state = {"cookies": [{"name": "JSESSIONID", "value": "live"}], "origins": []}
    client = _ReadOnlyHttpClient(storage_state, prog=prog)

    class _QuickFallbackHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/dangKyMonHocForm.action":
                # Deliberately omit hocKyId to force GET /dkmh/home.action fallback
                return _resp(req.full_url, "<div>empty form shell</div>")
            if parts.path == "/dkmh/home.action":
                with lock:
                    state_hits["home"] += 1
                return _resp(req.full_url, home_html)
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(req.full_url, dot_html)
            if parts.path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _resp(req.full_url, "<div>ok</div>")
            if parts.path == "/dkmh/getLichDangKy.action":
                return _resp(req.full_url, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                with lock:
                    state_hits["search_calls"] += 1
                    n = state_hits["search_calls"]
                # First 2 concurrent calls return empty HTML (simulating Struts2 contention);
                # sequential retry calls 3 & 4 return real search rows!
                if n <= 2:
                    return _resp(req.full_url, "<table></table>")
                if "msmh=CO20" in body_str:
                    return _resp(req.full_url, search_co20)
                if "msmh=CO30" in body_str:
                    return _resp(req.full_url, search_co30)
                return _resp(req.full_url, "<table></table>")
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1001" in body_str:
                    return _resp(req.full_url, sec_co2017)
                if "monHocId=1002" in body_str:
                    return _resp(req.full_url, sec_co3029)
            return _resp(req.full_url, "")

    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=prog),
        _QuickFallbackHandler(),
    )
    try:
        ws_out = _quick_refresh_dkmh_via_http(
            quick_codes=("CO2017", "CO3029"),
            existing_workspace=ws,
            storage_state=storage_state,
            prog=prog,
            client=client,
        )
    finally:
        client.close()

    assert state_hits["home"] == 1
    assert state_hits["search_calls"] == 4
    sec_map = {(s.code, s.group): (s.registered, s.capacity) for s in ws_out.sections}
    assert sec_map[("CO2017", "A01")] == (38, 40)
    assert sec_map[("CO3029", "A01")] == (75, 80)


def test_ctdt_post_mssv_json_body_study_schema_and_zero_pii_notes(
    monkeypatch: pytest.MonkeyPatch,
):
    """All 4 CTĐT/grades POSTs send JSON-encoded MSSV bytes b'\"2551926\"', parse study.json schema, and emit zero-PII notes."""

    def _forbid_playwright():
        raise AssertionError("Playwright must not be launched")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    bearer_tok = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIyNTUxOTI2In0.mock_sig_987654"
    post_log: list[tuple[str, str, bytes, str, str]] = []

    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_html = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr></table>"
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>20/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    def _resp(
        url: str,
        status: int,
        body: str,
        *,
        ctype: str = "text/html; charset=utf-8",
    ):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK"
        return r

    def _json_resp(url: str, payload: object):
        return _resp(
            url,
            200,
            json.dumps(payload, ensure_ascii=False),
            ctype="application/json; charset=utf-8",
        )

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _StudyJsonHandler(HTTPSHandler):
            def https_open(self, req: Request):
                url = req.full_url
                method = req.get_method().upper()
                parts = urlsplit(url)
                raw_body = req.data if isinstance(req.data, bytes) else b""
                ctype_in = req.get_header("Content-type") or ""
                auth_in = req.get_header("Authorization") or ""

                if parts.path == "/app/login":
                    return _resp(
                        url,
                        200,
                        f'<html><body><input id="hid_Token" value="{bearer_tok}"/></body></html>',
                    )
                if parts.path == "/api/v1/student/get-student-info":
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "id": 12345,
                                "code": "2551926",
                                "classCode": "MT25VN01",
                                "fullName": "Nguyen Van Test",
                            },
                        },
                    )
                if parts.path.startswith("/api/share/ket-qua-hoc-tap/") and method == "POST":
                    post_log.append((parts.path, parts.query, raw_body, ctype_in, auth_in))
                    if parts.path == "/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": {
                                    "tenctdt": "Khoa học Máy tính - DH_MT_7480101_2024",
                                    "tenkhoa": "Khoa học và Kỹ thuật Máy tính",
                                    "namapdung": "2024",
                                    "mactdt": "DH_MT_7480101_2024",
                                    "sotctl": "50/132",
                                    "tbtlhe10": "7.30/10",
                                    "tbtlhe4": "--",
                                },
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    # Sentinel row without mamonhoc must be safely ignored
                                    {"msg": "processing"},
                                    {
                                        "mamonhoc": "CO1005",
                                        "tenmonhoc": "Nhập môn điện toán",
                                        "sotc": 3,
                                        "diemso": 13,
                                        "diemchu": "MT",
                                        "diemdat": "1",
                                        "hieuluc": "1",
                                        "tamdat": "0",
                                        "tenkhoikienthuc": "Cơ sở ngành",
                                        "khoikienthucbatbuoc": True,
                                    },
                                    {
                                        "mamonhoc": "PH1003",
                                        "tenmonhoc": "Vật lý 1",
                                        "sotc": 4,
                                        "diemso": 13,
                                        "diemchu": "",
                                        "diemdat": "-1",
                                    },
                                    {
                                        "mamonhoc": "MT1003",
                                        "tenmonhoc": "Giải tích 1",
                                        "sotc": 4,
                                        "diemso": 8.5,
                                        "diemchu": "A",
                                        "diemdat": "1",
                                    },
                                    {
                                        "mamonhoc": "CO2017",
                                        "tenmonhoc": "Hệ điều hành",
                                        "sotc": 3,
                                        "diemso": "--",
                                        "diemchu": "--",
                                        "diemdat": "0",
                                    },
                                ],
                            },
                        )
                    if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2":
                        if "BANGDIEM_HOCKY" in parts.query:
                            return _json_resp(
                                url,
                                {
                                    "code": "200",
                                    "data": [
                                        {
                                            "maNamHocHocKy": "20252",
                                            "namHocHocKyTen": "HK2 2025-2026",
                                            "diemTBTLHocKy": "7.80",
                                            "diemTBTLChung": "7.30",
                                            "soTCTLHocKy": 16,
                                            "soTCTLChung": 50,
                                        }
                                    ],
                                },
                            )
                        return _json_resp(
                            url,
                            {
                                "code": "200",
                                "data": [
                                    {
                                        "maHocKy": "20241",
                                        "maMonHoc": "MT1003",
                                        "tenMonHoc": "Giải tích 1",
                                        "soTinChi": 4,
                                        "diemSo": 8.5,
                                        "diemChu": "A",
                                        "diemDat": "1",
                                        "nhomTo": "L01",
                                    },
                                    {
                                        # Failed/unpassed row with diemDat="-1" must NOT overwrite passed A!
                                        "maHocKy": "20242",
                                        "maMonHoc": "MT1003",
                                        "tenMonHoc": "Giải tích 1",
                                        "soTinChi": 4,
                                        "diemSo": 17,
                                        "diemChu": "RT",
                                        "diemDat": "-1",
                                        "nhomTo": "L02",
                                    },
                                ],
                            },
                        )
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url, {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/app/he-thong-quan-ly/sinh-vien/tkb":
                    return _resp(url, 200, "<html><body></body></html>")
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(url, 200, form_html)
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    return _resp(url, 200, dot_html)
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _StudyJsonHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "TGC", "value": "live_tgc"}], "origins": []},
    )

    # 1. Verify all 4 POST /api/share/ket-qua-hoc-tap/.../v2 calls sent exact UTF-8 JSON MSSV bytes
    assert len(post_log) == 4
    expected_endpoints = [
        ("/api/share/ket-qua-hoc-tap/thong-tin-mo-ta-ctdt/v2", "tuychon=VIEWONLINE"),
        ("/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2", ""),
        ("/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2", "tuychon=BANGDIEM_MONHOC"),
        ("/api/share/ket-qua-hoc-tap/danh-sach-diem-hoc-ky-mon-hoc/v2", "tuychon=BANGDIEM_HOCKY"),
    ]
    for (p, q, raw_b, ct, auth), (exp_p, exp_q) in zip(post_log, expected_endpoints, strict=True):
        assert p == exp_p
        assert q == exp_q
        assert raw_b == b'"2551926"'
        assert "application/json" in ct.lower()
        assert "utf-8" in ct.lower()
        assert auth == f"Bearer {bearer_tok}"

    # 2. Verify study.json fields parsed faithfully (fraction strings, special scores >10, diemdat)
    assert ws.program_name == "Khoa học Máy tính - DH_MT_7480101_2024"
    assert ws.student_class == "MT25VN01"
    assert ws.earned_credits == 50
    assert ws.gpa_10 == pytest.approx(7.30)
    assert ws.gpa_4 is None
    grades_map = {g.code: g for g in ws.grades}
    assert grades_map["CO1005"].letter == "MT"
    assert grades_map["CO1005"].score is None
    assert grades_map["PH1003"].letter == "VT"
    assert grades_map["PH1003"].score is None
    assert grades_map["MT1003"].letter == "A"
    assert grades_map["MT1003"].score == pytest.approx(8.5)
    assert "CO2017" not in grades_map
    assert any(c.code == "CO2017" for c in ws.courses)

    # 3. Verify zero-PII diagnostic note in ScanAudit.notes
    notes_joined = " ".join(ws.scan_audit.notes)
    assert "mssv=ok" in notes_joined
    assert "ctdt_info=ok" in notes_joined
    assert "2551926" not in notes_joined
    assert "Nguyen Van Test" not in notes_joined
    assert "MT25VN01" not in notes_joined
    assert bearer_tok not in notes_joined

    # 4. Verify nested class.code and maSv extraction helper
    sid, scode, scls, smaj = mybk_scanner_mod._extract_student_profile_from_info(
        {"id": 9, "maSv": "2551999", "class": {"code": "mt25vn02"}, "major": {"nameVi": "KHMT"}}
    )
    assert (sid, scode, scls, smaj) == ("9", "2551999", "MT25VN02", "KHMT")


def test_extract_student_name_from_info_variants_and_sanitization():
    fn = mybk_scanner_mod._extract_student_name_from_info

    # lastName + firstName priority & whitespace normalization
    assert fn({"lastName": "Nguyễn   Văn", "firstName": "An"}) == "Nguyễn Văn An"
    assert fn({"lastName": "  Trần\tThị ", "firstName": "  Bình  "}) == "Trần Thị Bình"
    # Fallback fullName / hoVaTen / hoTen / studentName / name + HTML/control sanitization
    assert fn({"fullName": "<b>Trần</b> Thị\n\tBình"}) == "Trần Thị Bình"
    assert fn({"hoVaTen": "Phạm\x00Quốc\x1fDũng"}) == "Phạm Quốc Dũng"
    assert fn({"hoTen": "Lê Minh C"}) == "Lê Minh C"
    assert fn({"studentName": "Võ Thị D"}) == "Võ Thị D"
    assert fn({"name": "Hoàng E"}) == "Hoàng E"
    # Cap at 80 chars
    long_name = "A" * 120
    assert fn({"name": long_name}) == "A" * 80
    # Never fall back to MSSV, numeric string, or username
    assert fn({"code": "2551926"}) == ""
    assert fn({"code": "2551926", "name": "2551926"}) == ""
    assert fn({"maSv": "2551926", "fullName": "2551926"}) == ""
    assert fn({"username": "an.nguyen", "fullName": "an.nguyen"}) == ""
    assert fn({"userName": "AN.NGUYEN", "name": "an.nguyen"}) == ""
    assert fn({"fullName": "2551926"}) == ""
    assert fn({}) == ""


def test_early_student_name_streaming_before_ctdt_and_dkmh_zero_pii_notes(
    monkeypatch: pytest.MonkeyPatch,
):
    from urllib.parse import urlparse

    from hcmut_planner.mybk.http_client import _ReadOnlyHttpClient, _ReadOnlyRedirectHandler
    from hcmut_planner.mybk.scanner import scan_mybk_readonly

    bearer_tok = "eyJhbGciOiJIUzI1NiJ9.e30.early_name_test_sig"
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    search_html = "<table><tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr></table>"
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>20/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    timeline: list[tuple[str, str]] = []
    progress_events: list[tuple[str, int, str]] = []

    def _on_progress(pr: mybk_http_client.ScanProgress) -> None:
        progress_events.append((pr.stage, pr.percent, pr.student_name))
        if pr.stage == "profile" and pr.student_name:
            timeline.append(("progress_profile_name", pr.student_name))

    def _resp(url: str, status: int, body: bytes | str, content_type: str = "text/html") -> Any:
        raw = body.encode("utf-8") if isinstance(body, str) else body
        hdrs = HTTPMessage()
        hdrs.add_header("Content-Type", content_type)
        r = addinfourl(io.BytesIO(raw), hdrs, url, code=status)
        r.msg = "OK"
        return r

    def _json_resp(url: str, payload: Any) -> Any:
        return _resp(url, 200, json.dumps(payload), content_type="application/json; charset=utf-8")

    orig_cls = _ReadOnlyHttpClient

    def _patched_client(
        storage_state: dict[str, Any] | None = None,
        prog: Any = None,
        timeout: float = 20.0,
    ) -> Any:
        c = orig_cls(storage_state=storage_state, prog=prog, timeout=timeout)

        class _EarlyNameHandler(HTTPSHandler):
            def https_open(self, req: Any) -> Any:
                url = req.full_url
                parts = urlparse(url)
                method = (req.get_method() or "GET").upper()
                if parts.path == "/app/login":
                    return _resp(
                        url,
                        200,
                        f'<html><body><input id="hid_Token" value="{bearer_tok}"/></body></html>',
                    )
                if parts.path == "/api/v1/student/get-student-info":
                    timeline.append(("http_student_info", parts.path))
                    return _json_resp(
                        url,
                        {
                            "code": "200",
                            "data": {
                                "id": 123,
                                "code": "2551926",
                                "lastName": "Nguyễn Văn",
                                "firstName": "An",
                                "classCode": "MT25VN01",
                            },
                        },
                    )
                if method == "POST" and parts.path.startswith("/api/share/ket-qua-hoc-tap/"):
                    timeline.append(("http_ctdt_post", parts.path))
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/api/v1/semester-year/short":
                    return _json_resp(
                        url, {"code": "200", "data": [{"semesterYear": "20261", "isCurrent": True}]}
                    )
                if parts.path == "/api/v1/student/schedule":
                    return _json_resp(url, {"code": "200", "data": []})
                if parts.path == "/app/he-thong-quan-ly/sinh-vien/tkb":
                    return _resp(url, 200, "<html><body></body></html>")
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(url, 200, form_html)
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    timeline.append(("http_dkmh_dot", parts.path))
                    return _resp(url, 200, dot_html)
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, "<div>12/12/2026 08:00 đến 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    return _resp(url, 200, search_html)
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _EarlyNameHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "TGC", "value": "live_tgc"}], "origins": []},
        progress_cb=_on_progress,
    )

    # 1. Early profile progress callback emitted with student_name BEFORE any CTĐT POST & BEFORE DKMH
    idx_info = next(i for i, (k, _) in enumerate(timeline) if k == "http_student_info")
    idx_prog = next(
        i
        for i, (k, v) in enumerate(timeline)
        if k == "progress_profile_name" and v == "Nguyễn Văn An"
    )
    idx_first_ctdt = next(i for i, (k, _) in enumerate(timeline) if k == "http_ctdt_post")
    idx_dkmh = next(i for i, (k, _) in enumerate(timeline) if k == "http_dkmh_dot")
    assert idx_info < idx_prog < idx_first_ctdt < idx_dkmh

    # 2. student_name persists on subsequent progress callbacks through done
    done_events = [ev for ev in progress_events if ev[0] == "done"]
    assert done_events and done_events[-1][2] == "Nguyễn Văn An"
    assert any(
        st == "profile" and pct == 30 and nm == "Nguyễn Văn An" for st, pct, nm in progress_events
    )

    # 3. Zero PII in ScanAudit.notes
    notes_joined = " ".join(ws.scan_audit.notes)
    assert "Nguyễn Văn An" not in notes_joined
    assert "2551926" not in notes_joined


def test_webapp_student_name_ram_only_lifecycle_and_cloud_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):

    # --- Part A: Local server lifecycle (RAM-only, pre-seed, logout, SESSION_EXPIRED, clear) ---
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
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

        scan_behavior: dict[str, Any] = {"mode": "ok", "name": "Nguyễn Văn An", "gate": None}

        def _fake_scan(**kwargs: Any) -> WorkspaceData:
            cb = kwargs.get("progress_cb")
            if scan_behavior["mode"] == "expired":
                raise ValueError("SESSION_EXPIRED: Phiên MyBK đã hết hạn, vui lòng đăng nhập lại.")
            if cb is not None:
                cb(
                    mybk_http_client.ScanProgress(
                        stage="profile",
                        percent=30,
                        message="Đã nhận diện tài khoản MyBK — đang tải CTĐT & bảng điểm...",
                        student_name=scan_behavior["name"],
                    )
                )
            gate = scan_behavior.get("gate")
            if gate is not None:
                gate.wait(timeout=3.0)
            session_out = kwargs.get("session_out")
            if isinstance(session_out, dict):
                session_out.update(
                    {
                        "cookies": [
                            {
                                "name": "JSESSIONID",
                                "value": "ram_only_sid_val",
                                "domain": "mybk.hcmut.edu.vn",
                            }
                        ],
                        "origins": [],
                    }
                )
            if cb is not None:
                cb(
                    mybk_http_client.ScanProgress(
                        stage="done",
                        percent=100,
                        message="Hoàn tất!",
                        student_name=scan_behavior["name"],
                    )
                )
            return _sample_hk262_workspace()

        monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan)

        # 1. Start scan & wait for completion
        req_start = Request(
            f"{base}/api/scan/start",
            data=json.dumps(
                {"mode": "credentials", "username": "an.nguyen", "password": "pw"}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_start) as resp:
            assert resp.status == 202

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with urlopen(f"{base}/api/scan/status") as resp:
                s_stat = json.loads(resp.read().decode("utf-8"))
            if s_stat["status"] == "done":
                break
            time.sleep(0.02)

        assert s_stat["status"] == "done"
        assert s_stat["student_name"] == "Nguyễn Văn An"

        with urlopen(f"{base}/api/state") as resp:
            st_json = json.loads(resp.read().decode("utf-8"))
        assert st_json["student_name"] == "Nguyễn Văn An"
        assert st_json["scan"]["student_name"] == "Nguyễn Văn An"

        # 2. Strictly RAM-only: NOT in repr(st) and NOT in latest_workspace.json on disk
        assert "Nguyễn Văn An" not in repr(st)
        cache_path = tmp_path / "data" / "cache" / "latest_workspace.json"
        assert cache_path.exists()
        assert "Nguyễn Văn An" not in cache_path.read_text(encoding="utf-8")

        # 3. Repeat/quick scan pre-seeds scan_progress.student_name immediately at 0ms
        gate = threading.Event()
        scan_behavior["gate"] = gate
        scan_behavior["name"] = ""  # simulate quick scan before profile callback arrives
        req_quick = Request(
            f"{base}/api/scan/start",
            data=json.dumps({"mode": "session", "only_codes": ["CO2017"]}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_quick) as resp:
            assert resp.status == 202
        with urlopen(f"{base}/api/scan/status") as resp:
            quick_stat = json.loads(resp.read().decode("utf-8"))
        assert quick_stat["student_name"] == "Nguyễn Văn An"
        gate.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with urlopen(f"{base}/api/scan/status") as resp:
                quick_done = json.loads(resp.read().decode("utf-8"))
            if quick_done["status"] == "done":
                break
            time.sleep(0.02)
        assert quick_done["student_name"] == "Nguyễn Văn An"
        scan_behavior["gate"] = None

        # 4. POST /api/session/logout_mybk wipes student_name while preserving workspace
        with urlopen(
            Request(
                f"{base}/api/session/logout_mybk",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            assert resp.status == 200
        with urlopen(f"{base}/api/state") as resp:
            after_logout = json.loads(resp.read().decode("utf-8"))
        assert after_logout["student_name"] == ""
        assert after_logout["scan"]["student_name"] == ""
        assert after_logout["has_workspace"] is True
        with urlopen(f"{base}/api/scan/status") as resp:
            assert json.loads(resp.read().decode("utf-8"))["student_name"] == ""

        # 5. SESSION_EXPIRED error wipes student_name in both /api/state and /api/scan/status
        st.mybk_storage_state = {
            "cookies": [
                {"name": "JSESSIONID", "value": "stale_sid", "domain": "mybk.hcmut.edu.vn"}
            ],
            "origins": [],
        }
        st.student_name = "Nguyễn Văn An"
        scan_behavior["mode"] = "expired"
        with urlopen(
            Request(
                f"{base}/api/scan/start",
                data=json.dumps({"mode": "session"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            assert resp.status == 202
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with urlopen(f"{base}/api/scan/status") as resp:
                exp_stat = json.loads(resp.read().decode("utf-8"))
            if exp_stat["status"] == "error":
                break
            time.sleep(0.02)
        assert exp_stat["status"] == "error"
        assert exp_stat["student_name"] == ""
        with urlopen(f"{base}/api/state") as resp:
            after_exp = json.loads(resp.read().decode("utf-8"))
        assert after_exp["student_name"] == ""
        assert after_exp["scan"]["student_name"] == ""

        # 6. POST /api/session/clear wipes student_name
        st.student_name = "Nguyễn Văn An"
        with urlopen(
            Request(
                f"{base}/api/session/clear",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            assert resp.status == 200
        with urlopen(f"{base}/api/state") as resp:
            after_clear = json.loads(resp.read().decode("utf-8"))
        assert after_clear["student_name"] == ""
        assert after_clear["scan"]["student_name"] == ""
    finally:
        server.shutdown()
        server.server_close()

    # --- Part B: Cloud mode strict per-session student_name isolation ---
    c_server, _ = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    c_port = c_server.server_address[1]
    c_base = f"http://127.0.0.1:{c_port}"
    c_th = threading.Thread(target=c_server.serve_forever, daemon=True)
    c_th.start()
    try:
        jar_a, jar_b = CookieJar(), CookieJar()
        client_a = build_opener(HTTPCookieProcessor(jar_a))
        client_b = build_opener(HTTPCookieProcessor(jar_b))

        with client_a.open(f"{c_base}/") as resp_a:
            html_a = resp_a.read().decode("utf-8")
        with client_b.open(f"{c_base}/") as resp_b:
            html_b = resp_b.read().decode("utf-8")

        m_a = re.search(r'name="csrf-token" content="([^"]+)"', html_a)
        m_b = re.search(r'name="csrf-token" content="([^"]+)"', html_b)
        assert m_a is not None and m_b is not None
        csrf_a = m_a.group(1)

        def _fake_cloud_scan(**kwargs: Any) -> WorkspaceData:
            cb = kwargs.get("progress_cb")
            if cb is not None:
                cb(
                    mybk_http_client.ScanProgress(
                        stage="profile",
                        percent=30,
                        message="profile",
                        student_name="Trần Thị Cloud A",
                    )
                )
                cb(
                    mybk_http_client.ScanProgress(
                        stage="done",
                        percent=100,
                        message="done",
                        student_name="Trần Thị Cloud A",
                    )
                )
            return _sample_hk262_workspace()

        monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_cloud_scan)

        req_a = Request(
            f"{c_base}/api/scan/start",
            data=json.dumps({"mode": "credentials", "username": "a", "password": "pw"}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with client_a.open(req_a) as resp:
            assert resp.status == 202

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with client_a.open(f"{c_base}/api/scan/status") as resp:
                sa = json.loads(resp.read().decode("utf-8"))
            if sa["status"] == "done":
                break
            time.sleep(0.02)

        with client_a.open(f"{c_base}/api/state") as resp:
            state_a = json.loads(resp.read().decode("utf-8"))
        with client_b.open(f"{c_base}/api/state") as resp:
            state_b = json.loads(resp.read().decode("utf-8"))
        with client_b.open(f"{c_base}/api/scan/status") as resp:
            scan_b = json.loads(resp.read().decode("utf-8"))

        assert state_a["student_name"] == "Trần Thị Cloud A"
        assert state_a["scan"]["student_name"] == "Trần Thị Cloud A"
        assert state_b["student_name"] == ""
        assert state_b["scan"]["student_name"] == ""
        assert scan_b["student_name"] == ""
    finally:
        c_server.shutdown()
        c_server.server_close()


def test_excluded_categories_and_pairwise_conflict_details():
    valid_categories = {
        "user_hidden",
        "filtered",
        "no_section",
        "prereq_gate",
        "active",
        "completed",
        "grad_cond",
    }
    valid_kinds = {"direct_overlap", "d1_limit", "campus_gap", "schedule_conflict"}

    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        detected_prefix="A",
        earned_credits=60,
        courses=(
            # D1 course (can only stay at T5 P2-4)
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
            # 3 eligible 1xxx courses (0 prereq/TCTL gates) generating direct_overlap & campus_gap
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4),
            WorkspaceCourse(code="MT1007", name="Đại số tuyến tính", credits=3),
            WorkspaceCourse(code="CH1003", name="Hóa đại cương", credits=3),
            # 7 excluded categories:
            WorkspaceCourse(code="CO3045", name="Lập trình game", credits=3),  # user_hidden
            WorkspaceCourse(
                code="CO3098", name="Đồ án Tổng hợp thử nghiệm", credits=1
            ),  # filtered (project)
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4),  # no_section
            WorkspaceCourse(
                code="CO3051",
                name="Môn thiếu tiên quyết",
                credits=3,
                rules=(Rule(kind="prerequisite", code="CO9999"),),
            ),  # prereq_gate
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3),  # active
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4),  # completed
            WorkspaceCourse(
                code="ENG_GC",
                name="Điều kiện Ngoại ngữ tốt nghiệp",
                credits=0,
                canonical_category="grad_condition",
            ),  # grad_cond
        ),
        grades=(Grade(code="MT1003", letter="A", score=9.0, attempted=True),),
        active=("CO2039",),
        registered_d1={"CO2017": "A01"},
        sections=(
            # D1 CO2017: A01 at T5 P2-4 (CS2)
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            # PH1003: T3 P2-4 CS1 -> directly overlaps MT1007 (T3 P2-4 CS1) and campus-gaps CH1003 (T3 P5-7 CS2, gap=0)
            WorkspaceSection(
                code="PH1003",
                group="A01",
                registered=15,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B4-101", campus="CS1"),),
            ),
            # MT1007: T3 P2-4 CS1 (direct_overlap with PH1003)
            WorkspaceSection(
                code="MT1007",
                group="A01",
                registered=15,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B4-102", campus="CS1"),),
            ),
            # CH1003: T3 P5-7 CS2 (campus_gap with PH1003 & MT1007 because CS1->CS2 gap=0 < min_gap=2)
            WorkspaceSection(
                code="CH1003",
                group="A01",
                registered=15,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=5, end=7, room="H6-101", campus="CS2"),),
            ),
            # CO3045 & CO3098 have open sections so they hit user_hidden / filtered rather than no_section
            WorkspaceSection(
                code="CO3045",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=6, start=2, end=4, room="H6-102", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO3098",
                group="A01",
                registered=10,
                capacity=40,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="H6-103", campus="CS2"),),
            ),
        ),
    )

    flt = InteractiveFilter(
        allowed_prefixes=("A",),
        excluded_codes=("CO3045",),
        exclude_projects=True,
        exclude_unmet_kn_specialty=False,
        min_gap_periods=2,
        max_workload=5,
    )
    res = solve_interactive(ws, flt)

    ex_by_code = {item["code"]: item for item in res["excluded"]}
    assert ex_by_code, "Expected excluded courses"
    for item in res["excluded"]:
        assert {"code", "name", "credits", "reason", "category"} <= set(item.keys())
        assert item["category"] in valid_categories

    assert ex_by_code["CO3045"]["category"] == "user_hidden"
    assert ex_by_code["CO3098"]["category"] == "filtered"
    assert ex_by_code["MT1005"]["category"] == "no_section"
    assert ex_by_code["CO3051"]["category"] == "prereq_gate"
    assert ex_by_code["CO2039"]["category"] == "active"
    assert ex_by_code["MT1003"]["category"] == "completed"
    assert ex_by_code["ENG_GC"]["category"] == "grad_cond"

    # Verify pairwise_conflicts carry exact kind + concise detail alongside legacy keys
    cf_map = {tuple(sorted((cf["code_a"], cf["code_b"]))): cf for cf in res["pairwise_conflicts"]}
    assert ("MT1007", "PH1003") in cf_map
    assert ("CH1003", "PH1003") in cf_map
    for cf in res["pairwise_conflicts"]:
        assert {"code_a", "name_a", "code_b", "name_b", "reason", "kind", "detail"} <= set(
            cf.keys()
        )
        assert cf["kind"] in valid_kinds
        assert isinstance(cf["detail"], str) and len(cf["detail"].strip()) >= 4

    assert cf_map[("MT1007", "PH1003")]["kind"] == "direct_overlap"
    assert "T3" in cf_map[("MT1007", "PH1003")]["detail"]
    assert "2–4" in cf_map[("MT1007", "PH1003")]["detail"]
    assert cf_map[("CH1003", "PH1003")]["kind"] == "campus_gap"
    assert "CS1–CS2" in cf_map[("CH1003", "PH1003")]["detail"]

    # Also verify d1_limit kind when two mutually compatible courses compete for D1 slots
    ws_d1 = WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        detected_prefix="A",
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4),
            WorkspaceCourse(code="MT1007", name="Đại số tuyến tính", credits=3),
        ),
        registered_d1={"CO2017": "A01"},
        sections=(
            # D1 CO2017 can be at T2 P2-4 (A01) or T4 P2-4 (A02)
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02",
                registered=20,
                capacity=40,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            # PH1003 at T2 P2-4 and MT1007 at T4 P2-4: mutually compatible, but together leave CO2017 with 0 slots!
            WorkspaceSection(
                code="PH1003",
                group="A01",
                registered=15,
                capacity=40,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="MT1007",
                group="A01",
                registered=15,
                capacity=40,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-203", campus="CS2"),),
            ),
        ),
    )
    res_d1 = solve_interactive(
        ws_d1,
        InteractiveFilter(
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_d1_edits=1,
            exclude_unmet_kn_specialty=False,
        ),
    )
    assert len(res_d1["pairwise_conflicts"]) == 1
    assert res_d1["pairwise_conflicts"][0]["kind"] == "d1_limit"
    assert res_d1["pairwise_conflicts"][0]["detail"] == "Vượt giới hạn đổi Đ1"


def test_dkmh_search_prefixes_not_truncated_at_22_including_sp10(
    monkeypatch: pytest.MonkeyPatch,
):
    from urllib.parse import parse_qs, urlparse

    from hcmut_planner.mybk.http_client import _ReadOnlyHttpClient, _ReadOnlyRedirectHandler
    from hcmut_planner.mybk.scanner import scan_mybk_readonly

    # 26 distinct 4-char prefixes alphabetically from AA10..SP10 (old [:22] cap would drop SP10!)
    prefixes_26 = [
        "AA10",
        "AB10",
        "AC10",
        "AD10",
        "AE10",
        "AF10",
        "AG10",
        "AH10",
        "AI10",
        "AJ10",
        "AK10",
        "AL10",
        "AM10",
        "AN10",
        "AO10",
        "AP10",
        "AQ10",
        "AR10",
        "AS10",
        "AT10",
        "AU10",
        "AV10",
        "CH10",
        "PH10",
        "SK20",
        "SP10",
    ]
    ctdt_rows = [
        {
            "mamonhoc": f"{pref}03" if pref != "SP10" else "SP1035",
            "tenmonhoc": "Chủ nghĩa xã hội khoa học" if pref == "SP10" else f"Môn {pref}",
            "sotc": 3,
            "diemchu": "",
            "diemso": "",
        }
        for pref in prefixes_26
    ]
    bearer_tok = "eyJhbGciOiJIUzI1NiJ9.e30.prefix_cap_test"
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    sp_search_html = (
        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 2035)'>"
        "<td>1</td><td>SP1035</td><td>Chủ nghĩa xã hội khoa học</td><td>2</td></tr></table>"
    )
    sp_sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>25/60</td><td>2</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-8</td><td>H6-301</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    searched_msmh: list[str] = []

    def _resp(url: str, status: int, body: str, ctype: str = "text/html; charset=utf-8") -> Any:
        hdrs = HTTPMessage()
        hdrs.add_header("Content-Type", ctype)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK"
        return r

    orig_cls = _ReadOnlyHttpClient

    def _patched_client(
        storage_state: dict[str, Any] | None = None,
        prog: Any = None,
        timeout: float = 20.0,
    ) -> Any:
        c = orig_cls(storage_state=storage_state, prog=prog, timeout=timeout)

        class _PrefixCapHandler(HTTPSHandler):
            def https_open(self, req: Any) -> Any:
                url = req.full_url
                parts = urlparse(url)
                method = (req.get_method() or "GET").upper()
                body_str = req.data.decode("utf-8", errors="ignore") if req.data else ""
                if parts.path == "/app/login":
                    return _resp(
                        url,
                        200,
                        f'<html><body><input id="hid_Token" value="{bearer_tok}"/></body></html>',
                    )
                if parts.path == "/api/v1/student/get-student-info":
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": {"id": 1, "code": "2551926"}}),
                        "application/json; charset=utf-8",
                    )
                if (
                    method == "POST"
                    and parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2"
                ):
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": ctdt_rows}),
                        "application/json; charset=utf-8",
                    )
                if method == "POST" and parts.path.startswith("/api/share/ket-qua-hoc-tap/"):
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": []}),
                        "application/json; charset=utf-8",
                    )
                if parts.path in {"/api/v1/semester-year/short", "/api/v1/student/schedule"}:
                    return _resp(
                        url,
                        200,
                        json.dumps({"code": "200", "data": []}),
                        "application/json; charset=utf-8",
                    )
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(url, 200, form_html)
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    return _resp(url, 200, dot_html)
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(url, 200, "<div>ok</div>")
                if parts.path == "/dkmh/getLichDangKy.action":
                    return _resp(url, 200, "<div>12/12/2026 08:00 - 15/12/2026 17:00</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    msmh = parse_qs(body_str).get("msmh", [""])[0]
                    searched_msmh.append(msmh)
                    if msmh == "SP10":
                        return _resp(url, 200, sp_search_html)
                    return _resp(url, 200, "<table></table>")
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(url, 200, sp_sec_html)
                return _resp(url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _PrefixCapHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "TGC", "value": "live_tgc"}], "origins": []},
    )

    assert len(set(searched_msmh)) >= 26
    for pref in ("CH10", "PH10", "SK20", "SP10"):
        assert pref in searched_msmh
    assert any(s.code == "SP1035" for s in ws.sections)


def test_webapp_serves_sfx_js_and_index_sfx_wiring(tmp_path: Path):
    server, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/static/sfx.js") as resp:
            assert resp.status == 200
            ctype = resp.headers.get("Content-Type", "")
            assert "application/javascript" in ctype.lower()
            assert resp.headers.get("X-Content-Type-Options", "").lower() == "nosniff"
            sfx_body = resp.read().decode("utf-8")

        assert "BKPlanSFX" in sfx_body
        assert re.search(r"exponentialRampToValueAtTime\(\s*0(?:\.0+)?\s*,", sfx_body) is None
        assert "http://" not in sfx_body.lower()
        assert "https://" not in sfx_body.lower()

        with urlopen(f"{base}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")

        m_sfx = re.search(r'src="(/static/sfx\.js(?:\?[^"]*)?)"', html)
        m_app = re.search(r'src="(/static/app\.js(?:\?[^"]*)?)"', html)
        assert m_sfx is not None
        assert m_app is not None
        assert m_sfx.start() < m_app.start()
        assert 'id="btnSfxToggle"' in html

        # Also verify the exact cache-busted script URL serves HTTP 200
        with urlopen(f"{base}{m_sfx.group(1)}") as resp_v:
            assert resp_v.status == 200
            assert "application/javascript" in resp_v.headers.get("Content-Type", "").lower()
    finally:
        server.shutdown()
        server.server_close()


def test_single_flight_ttl_cache_coalescing_isolation_empty_and_expiry():
    cache = mybk_http_client._SingleFlightTTLCache(max_entries=3)

    # 1. 10 concurrent threads on the same key -> exactly 1 upstream fetch
    calls = 0
    calls_lock = threading.Lock()
    entered = threading.Event()
    release = threading.Event()

    def _fetch_slow() -> list[dict[str, int]]:
        nonlocal calls
        with calls_lock:
            calls += 1
        entered.set()
        release.wait(timeout=3.0)
        return [{"group": 1, "seats": 35}]

    results: list[tuple[list[dict[str, int]], bool]] = []
    res_lock = threading.Lock()
    barrier = threading.Barrier(10)

    def _runner() -> None:
        barrier.wait(timeout=3.0)
        val, hit = cache.get_or_fetch(("course", "901", "CO2017"), _fetch_slow, ttl_seconds=10.0)
        # Mutate returned copy to verify deep-copy isolation across callers
        val[0]["seats"] = 999
        with res_lock:
            results.append((val, hit))

    threads = [threading.Thread(target=_runner) for _ in range(10)]
    for t in threads:
        t.start()
    assert entered.wait(timeout=3.0)
    time.sleep(0.05)
    release.set()
    for t in threads:
        t.join(timeout=5.0)

    assert calls == 1
    assert len(results) == 10
    assert sum(1 for _, hit in results if not hit) == 1
    assert sum(1 for _, hit in results if hit) == 9
    # Cached copy was NOT mutated by callers!
    val_after, hit_after = cache.get_or_fetch(
        ("course", "901", "CO2017"), lambda: [{"group": 99}], ttl_seconds=10.0
    )
    assert hit_after is True
    assert val_after == [{"group": 1, "seats": 35}]

    # 2. Empty [] and exceptions are NEVER cached
    empty_calls = 0

    def _fetch_empty() -> list[object]:
        nonlocal empty_calls
        empty_calls += 1
        return []

    v_e1, h_e1 = cache.get_or_fetch(("course", "901", "EMPTY1"), _fetch_empty, ttl_seconds=10.0)
    v_e2, h_e2 = cache.get_or_fetch(("course", "901", "EMPTY1"), _fetch_empty, ttl_seconds=10.0)
    assert (v_e1, h_e1) == ([], False)
    assert (v_e2, h_e2) == ([], False)
    assert empty_calls == 2

    err_calls = 0

    def _fetch_err() -> list[int]:
        nonlocal err_calls
        err_calls += 1
        if err_calls == 1:
            raise RuntimeError("transient upstream 502")
        return [42]

    with pytest.raises(RuntimeError, match="transient"):
        cache.get_or_fetch(("course", "901", "ERR1"), _fetch_err, ttl_seconds=10.0)
    v_ok, h_ok = cache.get_or_fetch(("course", "901", "ERR1"), _fetch_err, ttl_seconds=10.0)
    assert (v_ok, h_ok) == ([42], False)
    assert err_calls == 2

    # 3. TTL expiry refetches cleanly
    ttl_calls = 0

    def _fetch_short() -> list[int]:
        nonlocal ttl_calls
        ttl_calls += 1
        return [ttl_calls]

    v_t1, h_t1 = cache.get_or_fetch(("course", "901", "TTL1"), _fetch_short, ttl_seconds=0.05)
    assert (v_t1, h_t1) == ([1], False)
    time.sleep(0.08)
    v_t2, h_t2 = cache.get_or_fetch(("course", "901", "TTL1"), _fetch_short, ttl_seconds=0.05)
    assert (v_t2, h_t2) == ([2], False)
    assert ttl_calls == 2


def test_fifo_scan_queue_order_live_updates_and_http_503_queue_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):

    # --- Part A: Strict FIFO order + live position/total/ETA callbacks ---
    q = app_queues.FifoScanQueue(max_concurrent=1, max_queued=3, initial_ema_seconds=6.0)
    t0, p0, tot0, eta0 = q.reserve()
    assert (p0, tot0, eta0) == (0, 0, 0)
    assert t0.granted is True

    updates_1: list[tuple[int, int, int]] = []
    updates_2: list[tuple[int, int, int]] = []
    updates_3: list[tuple[int, int, int]] = []
    t1, p1, tot1, eta1 = q.reserve(on_queue_update=lambda p, t, e: updates_1.append((p, t, e)))
    assert (p1, tot1) == (1, 1) and eta1 >= 1
    t2, p2, tot2, eta2 = q.reserve(on_queue_update=lambda p, t, e: updates_2.append((p, t, e)))
    assert (p2, tot2) == (2, 2) and eta2 >= eta1
    t3, p3, tot3, eta3 = q.reserve(on_queue_update=lambda p, t, e: updates_3.append((p, t, e)))
    assert (p3, tot3) == (3, 3) and eta3 >= eta2
    # Waiter 1 received total shifts (1/2 then 1/3)
    assert any(u[0] == 1 and u[1] == 3 for u in updates_1)
    # 4th queued caller immediately hits QueueFullError
    with pytest.raises(app_queues.QueueFullError):
        q.reserve()

    order: list[int] = []
    order_lock = threading.Lock()
    done_ev = [threading.Event(), threading.Event(), threading.Event()]

    def _wait_worker(idx: int, ticket: Any) -> None:
        q.wait_for_slot(ticket)
        with order_lock:
            order.append(idx)
        done_ev[idx - 1].set()

    ws_threads = [
        threading.Thread(target=_wait_worker, args=(1, t1)),
        threading.Thread(target=_wait_worker, args=(2, t2)),
        threading.Thread(target=_wait_worker, args=(3, t3)),
    ]
    for th in ws_threads:
        th.start()
    time.sleep(0.05)

    q.release(t0)
    assert done_ev[0].wait(timeout=3.0)
    assert any(u[0] == 1 and u[1] == 2 for u in updates_2)
    q.release(t1)
    assert done_ev[1].wait(timeout=3.0)
    assert any(u[0] == 1 and u[1] == 1 for u in updates_3)
    q.release(t2)
    assert done_ev[2].wait(timeout=3.0)
    q.release(t3)
    for th in ws_threads:
        th.join(timeout=3.0)
    assert order == [1, 2, 3]

    # --- Part B: HTTP 503 with code="QUEUE_FULL" in cloud mode ---
    monkeypatch.setenv("HCMUT_MAX_CONCURRENT_SCANS", "1")
    monkeypatch.setenv("HCMUT_MAX_SCAN_QUEUE", "1")
    server, _ = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    scan_release = threading.Event()
    scan_entered = threading.Event()
    scans_started = threading.Event()
    scan_workers: list[threading.Thread] = []

    def _blocked_scan(**kwargs: Any) -> WorkspaceData:
        scan_workers.append(threading.current_thread())
        if len(scan_workers) == 2:
            scans_started.set()
        scan_entered.set()
        assert scan_release.wait(timeout=5.0)
        return _sample_hk262_workspace()

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _blocked_scan)

    try:
        clients = []
        csrfs = []
        for _ in range(3):
            jar = CookieJar()
            op = build_opener(HTTPCookieProcessor(jar))
            with op.open(f"{base}/") as resp:
                html = resp.read().decode("utf-8")
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            assert m is not None
            clients.append(op)
            csrfs.append(m.group(1))

        def _post_scan(op: Any, csrf_tok: str) -> Any:
            return op.open(
                Request(
                    f"{base}/api/scan/start",
                    data=json.dumps(
                        {"mode": "credentials", "username": "u", "password": "p"}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_tok},
                    method="POST",
                )
            )

        # User 1 acquires the 1 active slot
        with _post_scan(clients[0], csrfs[0]) as r0:
            assert r0.status == 202
        assert scan_entered.wait(timeout=3.0)

        # User 2 takes the 1 queued slot -> /api/scan/status exposes queue_position=1, queue_total=1
        with _post_scan(clients[1], csrfs[1]) as r1:
            assert r1.status == 202
        with clients[1].open(f"{base}/api/scan/status") as rs1:
            st1 = json.loads(rs1.read().decode("utf-8"))
        assert st1["stage"] == "queued"
        assert st1["queue_position"] == 1
        assert st1["queue_total"] == 1
        assert st1["queue_eta_seconds"] >= 1

        # User 3 exceeds max_queued=1 -> immediate HTTP 503 with code="QUEUE_FULL"
        with pytest.raises(HTTPError) as exc_503:
            _post_scan(clients[2], csrfs[2])
        assert exc_503.value.code == 503
        err_payload = json.loads(exc_503.value.read().decode("utf-8"))
        assert err_payload["code"] == "QUEUE_FULL"
        assert err_payload["error"]

        # The queue slot is released before solving. Drain both accepted scans
        # before the next test installs a process-wide solver probe.
        scan_release.set()
        assert scans_started.wait(timeout=5.0)
        for worker in scan_workers:
            worker.join(timeout=10.0)
            assert not worker.is_alive()
    finally:
        scan_release.set()
        server.shutdown()
        server.server_close()
        th.join(timeout=3.0)


def test_fifo_solve_gate_and_per_session_memoization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):

    # 1. FifoSolveGate(max_concurrent=1) keeps peak_active == 1 across concurrent callers
    gate = app_queues.FifoSolveGate(max_concurrent=1, timeout_seconds=5.0)
    active = 0
    peak_active = 0
    stat_lock = threading.Lock()
    barrier = threading.Barrier(6)

    def _worker() -> None:
        nonlocal active, peak_active
        barrier.wait(timeout=3.0)
        with gate.slot():
            with stat_lock:
                active += 1
                peak_active = max(peak_active, active)
            time.sleep(0.02)
            with stat_lock:
                active -= 1

    threads = [threading.Thread(target=_worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert peak_active == 1
    assert gate.stats()["active_solves"] == 0

    # 2. Per-session 4-entry LRU solve memo hits with 0 extra solve_interactive calls + deep copy safety
    solve_calls = 0
    orig_solve = app_workspace_store.solve_interactive

    def _counting_solve(ws: WorkspaceData, flt: InteractiveFilter, **kwargs: Any) -> dict[str, Any]:
        nonlocal solve_calls
        solve_calls += 1
        return orig_solve(ws, flt, **kwargs)

    monkeypatch.setattr(app_workspace_store, "solve_interactive", _counting_solve)

    st = app_state.AppState(root_dir=tmp_path, cloud_mode=True, solve_gate=gate)
    st.load_workspace(_sample_hk262_workspace(), save_cache=False)
    assert solve_calls == 1

    flt_a = InteractiveFilter(allowed_prefixes=("A",), max_workload=3)
    r1 = st.run_solve(flt_a)
    assert solve_calls == 2
    r1["status"] = "MUTATED_BY_CALLER"

    r2 = st.run_solve(flt_a)
    assert solve_calls == 2  # memo hit!
    assert r2["status"] != "MUTATED_BY_CALLER"

    # Loading a new workspace clears the memo cleanly
    st.load_workspace(_sample_hk262_workspace(), save_cache=False)
    assert solve_calls == 3
    st.run_solve(flt_a)
    assert solve_calls == 4


def test_health_capacity_stats_and_scan_status_queue_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HCMUT_MAX_CONCURRENT_SCANS", "2")
    monkeypatch.setenv("HCMUT_MAX_SCAN_QUEUE", "24")
    mybk_http_client._SHARED_DKMH_CACHE.get_or_fetch(
        ("course", "901", "CO2017"), lambda: ["dummy_section"], ttl_seconds=60.0
    )

    server, _ = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/health") as resp:
            assert resp.status == 200
            h = json.loads(resp.read().decode("utf-8"))
        assert h["status"] == "ok"
        assert h["active_scans"] == 0
        assert h["queued_scans"] == 0
        assert h["max_concurrent_scans"] == 2
        assert h["active_solves"] == 0
        assert h["dkmh_cache_entries"] == 1
        assert "student_name" not in h

        jar = CookieJar()
        op = build_opener(HTTPCookieProcessor(jar))
        with op.open(f"{base}/api/scan/status") as resp:
            ss = json.loads(resp.read().decode("utf-8"))
        assert ss["queue_position"] == 0
        assert ss["queue_total"] == 0
        assert ss["queue_eta_seconds"] == 0

        with op.open(f"{base}/api/state") as resp:
            st_json = json.loads(resp.read().decode("utf-8"))
        assert st_json["scan"]["queue_position"] == 0
        assert st_json["scan"]["queue_total"] == 0
        assert st_json["scan"]["queue_eta_seconds"] == 0
    finally:
        server.shutdown()
        server.server_close()


def _make_variants_workspace() -> WorkspaceData:
    return WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        detected_prefix="A",
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="SP1033", name="Kinh tế chính trị Mác - Lênin", credits=2),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
            WorkspaceCourse(code="CH1003", name="Hóa đại cương", credits=3),
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4),
        ),
        registered_d1={"SP1033": "A04", "CO2017": "A01"},
        sections=(
            # SP1033 has 4 open A-sections across T2 (A04 D1 orig), T6 (A01, A02), and T4 (A05)
            WorkspaceSection(
                code="SP1033",
                group="A04",
                registered=70,
                capacity=80,
                slots=(WorkspaceSlot(day=2, start=4, end=5, room="B1-308", campus="CS1"),),
            ),
            WorkspaceSection(
                code="SP1033",
                group="A01",
                registered=76,
                capacity=80,
                slots=(WorkspaceSlot(day=6, start=5, end=6, room="C5-502", campus="CS1"),),
            ),
            WorkspaceSection(
                code="SP1033",
                group="A02",
                registered=74,
                capacity=80,
                slots=(WorkspaceSlot(day=6, start=8, end=9, room="C6-401", campus="CS1"),),
            ),
            WorkspaceSection(
                code="SP1033",
                group="A05",
                registered=66,
                capacity=80,
                slots=(WorkspaceSlot(day=4, start=8, end=9, room="C6-402", campus="CS1"),),
            ),
            # D1 CO2017 on T3 P2-4
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=25,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            # Eligible non-D1 CH1003 with two open sections (A01 T5, A02 T4 P2-4)
            WorkspaceSection(
                code="CH1003",
                group="A01",
                registered=20,
                capacity=35,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CH1003",
                group="A02",
                registered=18,
                capacity=35,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-102", campus="CS2"),),
            ),
            # Eligible non-D1 PH1003 on T5 P7-10
            WorkspaceSection(
                code="PH1003",
                group="A01",
                registered=30,
                capacity=50,
                slots=(WorkspaceSlot(day=5, start=7, end=10, room="H6-301", campus="CS2"),),
            ),
        ),
    )


def test_enumerate_cluster_variants_sp1033_t6_and_t4_diff_labels_and_steps():
    from hcmut_planner.planner.variants import enumerate_cluster_variants

    ws = _make_variants_workspace()
    flt = InteractiveFilter(
        allowed_prefixes=("A",),
        min_credits=8,
        max_credits=12,
        allow_d1_edits=True,
        max_d1_edits=1,
        max_workload=5,
    )
    res = solve_interactive(ws, flt)
    assert res["status"] == "OPTIMAL"
    cl0 = res["clusters"][0]
    assert cl0["variant_count"] >= 4

    variants = enumerate_cluster_variants(ws, flt, cl0, max_variants=24)
    assert len(variants) >= 4
    assert variants[0]["variant_index"] == 1
    assert variants[0]["variant_total"] == len(variants)
    assert variants[0]["diff_label"].startswith("Phương án gốc")
    assert variants[0]["swapped_courses"] == []

    sp_groups = {}
    for v in variants:
        sp_step = next(st for st in v["steps"] if st["code"] == "SP1033")
        sp_groups[sp_step["to_group"]] = (v, sp_step)

    # Discovers Thứ 6 (A01, A02) and Thứ 4 (A05) swap variants alongside D1 original A04!
    for grp, expected_day in (("A01", "T6"), ("A02", "T6"), ("A05", "T4")):
        assert grp in sp_groups
        v_item, sp_step = sp_groups[grp]
        assert f"SP1033 → {grp} ({expected_day})" in v_item["diff_label"]
        assert "SP1033" in v_item["swapped_courses"]
        assert sp_step["action"] == "ĐỔI NHÓM Đ1"
        assert sp_step["from_group"] == "A04"
        assert sp_step["to_group"] == grp
        assert v_item["d1_edits_count"] >= 1


def test_locked_groups_d1_override_at_zero_edits_and_non_d1_auto_pin():
    ws = _make_variants_workspace()

    # 1. Lock D1 SP1033 -> A01 (Thứ 6) EVEN when allow_d1_edits=False and max_d1_edits=0!
    flt_d1_lock = InteractiveFilter(
        allowed_prefixes=("A",),
        min_credits=5,
        max_credits=12,
        allow_d1_edits=False,
        max_d1_edits=0,
        max_workload=5,
        locked_groups={"sp1033": "a01"},
    )
    assert flt_d1_lock.locked_groups == {"SP1033": "A01"}
    res_d1 = solve_interactive(ws, flt_d1_lock)
    assert res_d1["status"] == "OPTIMAL"
    assert res_d1["clusters"]
    for cl in res_d1["clusters"]:
        sp_step = next(st for st in cl["steps"] if st["code"] == "SP1033")
        assert sp_step["to_group"] == "A01"
        assert sp_step["action"] == "ĐỔI NHÓM Đ1"

    # 2. Lock eligible non-D1 CH1003 -> A02 (auto-pins CH1003 and restricts to A02 across all clusters)
    flt_non_d1 = InteractiveFilter(
        allowed_prefixes=("A",),
        min_credits=8,
        max_credits=12,
        max_workload=5,
        locked_groups={"ch1003": "a02"},
    )
    res_non_d1 = solve_interactive(ws, flt_non_d1)
    assert res_non_d1["status"] == "OPTIMAL"
    assert res_non_d1["clusters"]
    for cl in res_non_d1["clusters"]:
        ch_added = [c for c in cl["added_courses"] if c["code"] == "CH1003"]
        assert len(ch_added) == 1
        assert ch_added[0]["group"] == "A02"


def test_solve_interactive_emits_variant_counts_estimate_and_course_sections():
    ws = _make_variants_workspace()
    flt = InteractiveFilter(
        allowed_prefixes=("A",),
        min_credits=8,
        max_credits=12,
        max_workload=5,
    )
    assert flt.max_clusters == 80
    res = solve_interactive(ws, flt)
    assert res["clusters"]
    assert all(
        isinstance(cl["variant_count"], int) and cl["variant_count"] >= 1 for cl in res["clusters"]
    )
    assert res["total_variants_estimate"] == sum(cl["variant_count"] for cl in res["clusters"])
    assert res["total_variants_estimate"] >= len(res["clusters"])

    cs = res["course_sections"]
    assert {"SP1033", "CO2017", "CH1003", "PH1003"} <= set(cs.keys())
    sp_list = cs["SP1033"]
    assert len(sp_list) == 4
    assert sp_list[0]["group"] == "A04"
    assert sp_list[0]["is_d1_original"] is True
    for sec_obj in sp_list:
        assert {
            "group",
            "is_d1_original",
            "days",
            "day_labels",
            "periods_label",
            "room",
            "campus",
            "registered",
            "capacity",
            "remaining",
            "tight",
            "slots",
        } <= set(sec_obj.keys())
        assert sec_obj["slots"]


def test_api_plan_variants_endpoint_200_404_and_400_plus_locked_groups_solve(tmp_path: Path):
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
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

        # 1. Before workspace loaded -> HTTP 400
        with pytest.raises(HTTPError) as exc_400:
            urlopen(
                Request(
                    f"{base}/api/plan/variants",
                    data=json.dumps(
                        {"rank": 1, "base_selection_id": "unknown", "max_variants": 24}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_400.value.code == 400

        # 2. Load workspace & solve with min_credits=8
        st.load_workspace(_make_variants_workspace(), save_cache=False)
        solve_req = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {
                    "allowed_prefixes": ["A"],
                    "min_credits": 8,
                    "max_credits": 12,
                    "max_workload": 5,
                    "allow_d1_edits": True,
                    "max_d1_edits": 1,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(solve_req) as resp:
            assert resp.status == 200
            solved = json.loads(resp.read().decode("utf-8"))
        assert solved["result"]["total_variants_estimate"] >= 4
        assert "SP1033" in solved["result"]["course_sections"]

        # 3. POST /api/plan/variants for rank=1 -> HTTP 200 with drop-in cluster variants
        var_req = Request(
            f"{base}/api/plan/variants",
            data=json.dumps(
                {
                    "rank": 1,
                    "base_selection_id": solved["result"]["clusters"][0]["selection_id"],
                    "max_variants": 24,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(var_req) as resp:
            assert resp.status == 200
            var_data = json.loads(resp.read().decode("utf-8"))
        assert var_data["rank"] == 1
        assert var_data["variant_count"] == len(var_data["variants"]) >= 4
        first_v = var_data["variants"][0]
        assert {
            "rank",
            "cluster_id",
            "day_schedule",
            "steps",
            "rubric_score",
            "rubric_breakdown",
            "variant_index",
            "variant_total",
            "diff_label",
            "swapped_courses",
        } <= set(first_v.keys())

        # 4. Invalid rank -> HTTP 404
        with pytest.raises(HTTPError) as exc_404:
            urlopen(
                Request(
                    f"{base}/api/plan/variants",
                    data=json.dumps(
                        {
                            "rank": 499,
                            "base_selection_id": solved["result"]["clusters"][0]["selection_id"],
                            "max_variants": 24,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
            )
        assert exc_404.value.code == 404

        # 5. POST /api/solve with locked_groups={"SP1033": "A01"} succeeds even with max_d1_edits=0
        lock_req = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {
                    "allowed_prefixes": ["A"],
                    "min_credits": 8,
                    "max_credits": 12,
                    "max_workload": 5,
                    "allow_d1_edits": False,
                    "max_d1_edits": 0,
                    "locked_groups": {"sp1033": "a01"},
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(lock_req) as resp:
            assert resp.status == 200
            locked_solved = json.loads(resp.read().decode("utf-8"))
        assert locked_solved["filter"]["locked_groups"] == {"SP1033": "A01"}
        assert locked_solved["result"]["clusters"]
        sp_step = next(
            s for s in locked_solved["result"]["clusters"][0]["steps"] if s["code"] == "SP1033"
        )
        assert sp_step["to_group"] == "A01"

        # 6. clear_workspace resets locked_groups cleanly
        st.clear_workspace()
        assert st.last_filter.locked_groups == {}
    finally:
        server.shutdown()
        server.server_close()


def test_webapp_serves_readonly_tampermonkey_highlighter_and_ui_wiring(tmp_path: Path):
    server, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/static/bkplan-dkmh-highlighter.user.js") as resp:
            assert resp.status == 200
            ctype = resp.headers.get("Content-Type", "")
            assert "application/javascript" in ctype.lower()
            assert resp.headers.get("X-Content-Type-Options", "").lower() == "nosniff"
            body = resp.read().decode("utf-8")

        assert "// ==UserScript==" in body
        assert re.search(r"@version\s+1\.2\.7\b", body) is not None
        assert 'SCRIPT_VERSION = "1.2.7"' in body
        assert "@updateURL" in body and "@downloadURL" in body
        assert (
            re.search(
                r"@namespace\s+https://github\.com/minhtri-bi/HCMUT-forbigdick\b",
                body,
            )
            is not None
        )
        assert "*.up.railway.app" not in body
        for match_pat in (
            "https://mybk.hcmut.edu.vn/dkmh/*",
            "https://bk-app.up.railway.app/*",
            "http://127.0.0.1:*/*",
            "http://localhost:*/*",
        ):
            assert re.search(rf"@match\s+{re.escape(match_pat)}", body) is not None, (
                f"Missing @match {match_pat!r}"
            )
        for grant_name in ("GM_setValue", "GM_getValue", "GM_addValueChangeListener"):
            assert re.search(rf"@grant\s+{re.escape(grant_name)}\b", body) is not None, (
                f"Missing @grant {grant_name!r}"
            )
        assert "bk-plan-dkmh-highlighter" in body

        forbidden_tokens = (
            "GM_xmlhttpRequest",
            "GM.xmlHttpRequest",
            "GM_openInTab",
            "GM_download",
            "unsafeWindow",
            ".submit(",
            "dispatchEvent(",
            "fetch(",
            "XMLHttpRequest",
            "sendBeacon",
            "eval(",
            "new Function",
            ".innerHTML",
            "dangKy.action",
            "huyKetQuaDangKy",
        )
        for tok in forbidden_tokens:
            assert tok not in body, f"Forbidden token {tok!r} found in read-only userscript"

        m_header = re.search(r"// ==UserScript==[\s\S]*?// ==/UserScript==", body)
        assert m_header is not None
        assert "onrender.com" not in m_header.group(0), (
            "Legacy onrender.com must not appear in userscript metadata header"
        )
        m_hosts = re.search(r"ALLOWED_BKPLAN_HOSTS\s*=\s*new Set\([^\)]+\)", body)
        assert m_hosts is not None
        assert "onrender.com" not in m_hosts.group(0), (
            "Legacy onrender.com must not be an allowed BK Plan host"
        )
        assert re.search(r"https?://[^\s\"']*onrender\.com", body) is None

        # Strict single-gate read-only interaction contract for safeReadOnlyInteract
        assert body.count(".click(") == 1
        fn_marker = "function safeReadOnlyInteract("
        assert fn_marker in body
        fn_start = body.index(fn_marker)
        brace_start = body.index("{", fn_start)
        depth = 0
        fn_end = -1
        for idx in range(brace_start, len(body)):
            ch = body[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    fn_end = idx
                    break
        assert fn_end > brace_start
        click_pos = body.index(".click(")
        assert fn_start < click_pos < fn_end, (
            "The sole .click( call must reside strictly inside safeReadOnlyInteract()"
        )
        safe_fn_body = body[fn_start : fn_end + 1]
        safe_fn_low = safe_fn_body.lower()
        for guard_tok in (".gridTable", ".panel", "td:last-child"):
            assert guard_tok in safe_fn_body, (
                f"Missing DOM guard {guard_tok!r} in safeReadOnlyInteract"
            )
        for write_kw in ("dangky", "huy", "chon", "hieuchinh"):
            assert write_kw in safe_fn_low, (
                f"Missing write-action keyword guard {write_kw!r} in safeReadOnlyInteract"
            )
        for screen1_tok in (
            "open_screen1_dot_nav",
            "SCREEN1_DOT_ONCLICK_RE",
            "SCREEN1_DOT_LOCK_RE",
            "SCREEN1_NAV_COOLDOWN_MS",
            "autoClickedScreen1Keys",
            "getScreen1DotLockInfo",
            "findScreen1DotClickTarget",
            "DOT_CODE_TEST_RE",
        ):
            assert screen1_tok in body, f"Missing Screen 1 safeguard {screen1_tok!r} in userscript"
        assert "open_screen1_dot_nav" in safe_fn_body
        assert "SCREEN1_DOT_ONCLICK_RE" in safe_fn_body
        assert "DOT_CODE_TEST_RE" in safe_fn_body
        assert "getScreen1DotLockInfo" in safe_fn_body

        for screen2_tok in (
            "open_screen3_nav",
            "getDanhSachMonHocDangKy",
            "getClientRects",
            "autoClickedScreen2Keys",
            "isScreen2D1TableVisible",
        ):
            assert screen2_tok in body, f"Missing Screen 2 safeguard {screen2_tok!r} in userscript"
        assert "open_screen3_nav" in safe_fn_body
        assert "SCREEN2_CTA_ONCLICK_RE" in safe_fn_body

        for screen3_tok in (
            "scrollToSearchArea",
            "pendingScrollToSearch",
            "bkplan-tm-drop-btn",
        ):
            assert screen3_tok in body, f"Missing Screen 3 scroll safeguard {screen3_tok!r}"

        with urlopen(f"{base}/static/app.js") as resp:
            assert resp.status == 200
            app_js = resp.read().decode("utf-8")
        assert 'TM_EXPECTED_VERSION = "1.2.7"' in app_js

        with urlopen(f"{base}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")

        for marker in (
            "tmHelperBar",
            "tmInstallState",
            "tmSetupStrip",
            "btnCopyExtUrl",
            "shareTmSetupStrip",
            "btnShareCopyExtUrl",
            "btnLaunchMybkHighlight",
            "btnOpenLocalCachedDkmh",
            "btnInstallTmExtension",
            "chromewebstore.google.com/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo",
            "btnInstallTampermonkey",
            "btnCopyTampermonkey",
            "btnDownloadTampermonkey",
            "slotContextMenu",
            "customBlockModal",
            "btnAddCustomBlock",
            "btnShareSchedule",
            "shareScheduleModal",
            "friendMatchBar",
            "btnComparePlans",
            "comparePlansModal",
            "btnTabRoadmap",
            "viewRoadmap",
            "btnOpenExportPng",
            "exportPngModal",
            "backupModeBar",
            "btnMybkHealthPill",
            "mybkMonitorPopover",
            "/static/bkplan-dkmh-highlighter.user.js",
        ):
            assert marker in html
        assert re.search(r"/static/styles\.css\?v=\w+", html) is not None
        assert re.search(r"/static/app\.js\?v=\w+", html) is not None
    finally:
        server.shutdown()
        server.server_close()


def test_tampermonkey_v123_screen1_autonav_and_screen3_drop_scroll_behavior():
    """Execute the real userscript in a synthetic MyBK DOM via Node to verify v1.2.3 behavior."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    script_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "hcmut_planner"
        / "web"
        / "bkplan-dkmh-highlighter.user.js"
    )
    assert script_path.is_file()

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const scriptPath = process.argv[1];
const source = fs.readFileSync(scriptPath, "utf8");

function createDomEnv(initialPayload, opts = {}) {
  let nowMs = 1770000000000;
  let nextTimerId = 1;
  const timers = new Map();
  const clicks = [];
  const scrolls = [];
  const observers = [];
  const gmStore = new Map();
  const lsStore = new Map();

  if (initialPayload) {
    gmStore.set("bkplan_dkmh_targets_v1", JSON.stringify(initialPayload));
  }

  class TextNode {
    constructor(val) {
      this.nodeType = 3;
      this.nodeValue = String(val);
      this.parentElement = null;
    }
    get textContent() {
      return this.nodeValue;
    }
  }

  function parseSimpleSelector(part) {
    let rem = part.trim();
    const spec = { tag: null, id: null, classes: [], attrs: [], lastChild: false };
    if (rem.endsWith(":last-child")) {
      spec.lastChild = true;
      rem = rem.slice(0, -":last-child".length);
    }
    const attrRe = /\[([^\]]+)\]/g;
    let m;
    while ((m = attrRe.exec(rem)) !== null) {
      const raw = m[1].trim();
      const starEq = /^([a-zA-Z0-9_-]+)\*\s*=\s*["']([^"']*)["'](?:\s+([iI]))?$/.exec(raw);
      if (starEq) {
        spec.attrs.push({
          name: starEq[1],
          op: "*=",
          val: starEq[2],
          ci: Boolean(starEq[3]),
        });
        continue;
      }
      const eq = /^([a-zA-Z0-9_-]+)\s*=\s*["']([^"']*)["'](?:\s+([iI]))?$/.exec(raw);
      if (eq) {
        spec.attrs.push({ name: eq[1], op: "=", val: eq[2], ci: Boolean(eq[3]) });
        continue;
      }
      spec.attrs.push({ name: raw, op: "exists", val: "", ci: false });
    }
    rem = rem.replace(/\[[^\]]+\]/g, "");
    const idMatch = /#([A-Za-z0-9_-]+)/.exec(rem);
    if (idMatch) {
      spec.id = idMatch[1];
      rem = rem.replace(/#[A-Za-z0-9_-]+/, "");
    }
    const clsMatches = rem.match(/\.([A-Za-z0-9_-]+)/g) || [];
    for (const cm of clsMatches) spec.classes.push(cm.slice(1));
    rem = rem.replace(/\.[A-Za-z0-9_-]+/g, "").trim();
    if (rem && rem !== "*") spec.tag = rem.toUpperCase();
    return spec;
  }

  function matchesSimple(el, spec) {
    if (!el || el.nodeType !== 1) return false;
    if (spec.tag && el.tagName !== spec.tag) return false;
    if (spec.id && el.id !== spec.id) return false;
    for (const c of spec.classes) {
      if (!el.classList.contains(c)) return false;
    }
    for (const a of spec.attrs) {
      const v = el.getAttribute(a.name);
      if (a.op === "exists") {
        if (v === null) return false;
      } else if (v === null) {
        return false;
      } else {
        const lv = a.ci ? v.toLowerCase() : v;
        const rv = a.ci ? a.val.toLowerCase() : a.val;
        if (a.op === "=" && lv !== rv) return false;
        if (a.op === "*=" && !lv.includes(rv)) return false;
      }
    }
    if (spec.lastChild) {
      if (!el.parentElement) return false;
      const sibs = el.parentElement.children;
      if (!sibs.length || sibs[sibs.length - 1] !== el) return false;
    }
    return true;
  }

  function splitSelectorParts(sel) {
    const parts = [];
    let cur = "";
    let bracketDepth = 0;
    for (let i = 0; i < sel.length; i++) {
      const ch = sel[i];
      if (ch === "[") bracketDepth += 1;
      else if (ch === "]" && bracketDepth > 0) bracketDepth -= 1;
      if (/\s/.test(ch) && bracketDepth === 0) {
        if (cur) {
          parts.push(cur);
          cur = "";
        }
      } else {
        cur += ch;
      }
    }
    if (cur) parts.push(cur);
    return parts;
  }

  function matchesSingleSelector(el, sel) {
    const parts = splitSelectorParts(sel.trim());
    if (!parts.length) return false;
    if (!matchesSimple(el, parseSimpleSelector(parts[parts.length - 1]))) return false;
    let cur = el.parentElement;
    for (let i = parts.length - 2; i >= 0; i--) {
      const spec = parseSimpleSelector(parts[i]);
      let found = false;
      while (cur) {
        if (matchesSimple(cur, spec)) {
          found = true;
          cur = cur.parentElement;
          break;
        }
        cur = cur.parentElement;
      }
      if (!found) return false;
    }
    return true;
  }

  function matchesSelectorList(el, selector) {
    const groups = String(selector || "").split(",");
    for (const g of groups) {
      if (g.trim() && matchesSingleSelector(el, g)) return true;
    }
    return false;
  }

  class Element {
    constructor(tag, attrs = {}, text = null) {
      this.nodeType = 1;
      this.tagName = String(tag).toUpperCase();
      this._attrs = new Map();
      this._classes = new Set();
      this.childNodes = [];
      this.parentElement = null;
      this.hidden = false;
      this.disabled = false;
      this.value = "";
      this.checked = false;
      this.style = {};
      this.dataset = {};
      this._listeners = new Map();
      this._rect = { top: 20, bottom: 60, left: 0, right: 200, width: 200, height: 40 };
      this._clickCount = 0;
      this._onClickHook = null;
      this.classList = {
        add: (...cls) => cls.forEach((c) => c && this._classes.add(c)),
        remove: (...cls) => cls.forEach((c) => this._classes.delete(c)),
        contains: (c) => this._classes.has(c),
        toggle: (c, force) => {
          const on = force === undefined ? !this._classes.has(c) : Boolean(force);
          if (on) this._classes.add(c);
          else this._classes.delete(c);
          return on;
        },
      };
      for (const [k, v] of Object.entries(attrs)) {
        if (k === "class") this.className = v;
        else if (k === "id") this.id = v;
        else if (k === "disabled") this.disabled = Boolean(v);
        else if (k === "value") this.value = String(v);
        else this.setAttribute(k, v);
      }
      if (text !== null && text !== undefined) this.textContent = text;
    }

    get id() {
      return this._attrs.get("id") || "";
    }
    set id(v) {
      if (v) this._attrs.set("id", String(v));
      else this._attrs.delete("id");
    }
    get className() {
      return Array.from(this._classes).join(" ");
    }
    set className(v) {
      this._classes = new Set(String(v || "").split(/\s+/).filter(Boolean));
    }
    get children() {
      return this.childNodes.filter((n) => n.nodeType === 1);
    }
    get firstChild() {
      return this.childNodes[0] || null;
    }
    get nextSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.childNodes.indexOf(this);
      return idx >= 0 && idx + 1 < this.parentElement.childNodes.length
        ? this.parentElement.childNodes[idx + 1]
        : null;
    }
    get previousElementSibling() {
      if (!this.parentElement) return null;
      const kids = this.parentElement.children;
      const idx = kids.indexOf(this);
      return idx > 0 ? kids[idx - 1] : null;
    }
    get isConnected() {
      let cur = this;
      while (cur) {
        if (cur === doc.documentElement) return true;
        cur = cur.parentElement;
      }
      return false;
    }
    get textContent() {
      return this.childNodes.map((n) => (n.nodeType === 3 ? n.nodeValue : n.textContent)).join("");
    }
    set textContent(v) {
      this.childNodes = [];
      const s = String(v === undefined || v === null ? "" : v);
      if (s) {
        const t = new TextNode(s);
        t.parentElement = this;
        this.childNodes.push(t);
      }
    }
    getAttribute(k) {
      const key = String(k).toLowerCase();
      if (key === "class") return this.className || null;
      return this._attrs.has(key) ? this._attrs.get(key) : null;
    }
    setAttribute(k, v) {
      const key = String(k).toLowerCase();
      if (key === "class") {
        this.className = v;
        return;
      }
      this._attrs.set(key, String(v));
    }
    appendChild(child) {
      if (child.parentElement) child.parentElement.removeChild(child);
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    }
    insertBefore(child, ref) {
      if (child.parentElement) child.parentElement.removeChild(child);
      child.parentElement = this;
      if (!ref) {
        this.childNodes.push(child);
        return child;
      }
      const idx = this.childNodes.indexOf(ref);
      if (idx === -1) this.childNodes.push(child);
      else this.childNodes.splice(idx, 0, child);
      return child;
    }
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx !== -1) {
        this.childNodes.splice(idx, 1);
        child.parentElement = null;
      }
      return child;
    }
    remove() {
      if (this.parentElement) this.parentElement.removeChild(this);
    }
    contains(node) {
      let cur = node;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentElement;
      }
      return false;
    }
    matches(sel) {
      return matchesSelectorList(this, sel);
    }
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelectorList(cur, sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
    _walkElements(out) {
      for (const ch of this.children) {
        out.push(ch);
        ch._walkElements(out);
      }
    }
    querySelectorAll(sel) {
      const all = [];
      this._walkElements(all);
      return all.filter((el) => matchesSelectorList(el, sel));
    }
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    }
    addEventListener(evt, fn) {
      if (!this._listeners.has(evt)) this._listeners.set(evt, []);
      this._listeners.get(evt).push(fn);
    }
    click() {
      this._clickCount += 1;
      clicks.push({
        el: this,
        tag: this.tagName,
        id: this.id,
        onclick: this.getAttribute("onclick") || "",
        text: this.textContent.trim(),
      });
      const fns = this._listeners.get("click") || [];
      for (const fn of fns) fn({ target: this });
      if (typeof this._onClickHook === "function") this._onClickHook(this);
    }
    scrollIntoView(scrollOpts) {
      scrolls.push({
        el: this,
        id: this.id,
        className: this.className,
        text: this.textContent.trim(),
        opts: scrollOpts || {},
      });
    }
    getClientRects() {
      return this._rect.width > 0 && this._rect.height > 0 ? [this._rect] : [];
    }
    getBoundingClientRect() {
      return this._rect;
    }
  }

  const docEl = new Element("html");
  docEl.clientHeight = 800;
  const head = new Element("head");
  const body = new Element("body");
  docEl.appendChild(head);
  docEl.appendChild(body);

  const doc = {
    readyState: "complete",
    documentElement: docEl,
    head,
    body,
    createElement: (tag) => new Element(tag),
    getElementById: (id) => docEl.querySelector("#" + id),
    querySelector: (sel) => docEl.querySelector(sel),
    querySelectorAll: (sel) => docEl.querySelectorAll(sel),
    addEventListener: () => {},
  };

  function FakeDate(...args) {
    if (args.length === 0) return new Date(nowMs);
    return new Date(...args);
  }
  FakeDate.now = () => nowMs;
  FakeDate.parse = Date.parse;
  FakeDate.UTC = Date.UTC;
  FakeDate.prototype = Date.prototype;

  const setTimeoutFn = (fn, delay = 0) => {
    const id = nextTimerId++;
    timers.set(id, { id, fn, at: nowMs + Math.max(0, Number(delay) || 0) });
    return id;
  };
  const clearTimeoutFn = (id) => timers.delete(id);

  function advanceTimers(ms) {
    const target = nowMs + ms;
    for (let guard = 0; guard < 200; guard++) {
      let next = null;
      for (const t of timers.values()) {
        if (t.at <= target && (!next || t.at < next.at || (t.at === next.at && t.id < next.id))) {
          next = t;
        }
      }
      if (!next) break;
      timers.delete(next.id);
      nowMs = next.at;
      next.fn();
    }
    nowMs = target;
  }

  class FakeMutationObserver {
    constructor(cb) {
      this._cb = cb;
    }
    observe() {
      observers.push(this);
    }
    disconnect() {}
  }

  function triggerMutation(target, addedNodes = [], removedNodes = []) {
    for (const obs of observers) {
      obs._cb([{ target, addedNodes, removedNodes }]);
    }
  }

  const win = {
    location: {
      hostname: opts.hostname || "mybk.hcmut.edu.vn",
      pathname: opts.pathname || "/dkmh/dangKyMonHocForm.action",
      search: "",
      hash: "",
      origin: "https://mybk.hcmut.edu.vn",
    },
    innerHeight: 800,
    getComputedStyle: (el) => ({
      display: el.style.display || "block",
      visibility: el.style.visibility || "visible",
      opacity: el.style.opacity || "1",
    }),
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
    postMessage: () => {},
    history: { replaceState: () => {} },
    document: doc,
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
  };

  const sandbox = {
    window: win,
    document: doc,
    navigator: {},
    localStorage: {
      getItem: (k) => (lsStore.has(k) ? lsStore.get(k) : null),
      setItem: (k, v) => lsStore.set(k, String(v)),
      removeItem: (k) => lsStore.delete(k),
    },
    MutationObserver: FakeMutationObserver,
    GM_getValue: (k, fb) => (gmStore.has(k) ? gmStore.get(k) : fb),
    GM_setValue: (k, v) => gmStore.set(k, v),
    GM_addValueChangeListener: () => {},
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
    Date: FakeDate,
    WeakSet,
    Set,
    Map,
    Array,
    Object,
    String,
    Number,
    Boolean,
    RegExp,
    JSON,
    Math,
    Uint8Array,
    TextDecoder,
    atob,
    decodeURIComponent,
    console,
  };
  win.window = win;

  return {
    Element,
    doc,
    body,
    clicks,
    scrolls,
    advanceTimers,
    triggerMutation,
    boot: () => vm.runInNewContext(source, sandbox, { filename: scriptPath }),
  };
}

// 1. Screen 1 fast read-only auto-click on HK262_D2 ONCE, no loop, closed dot ignored
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    plan_label: "Phương án #1",
    dot_code: "HK262_D2",
    dot_label: "HK262_D2",
    updated_at: 1770000000000,
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, clicks, advanceTimers, triggerMutation } = env;
  const panel = new Element("div", { class: "panel" });
  const heading = new Element("div", { class: "panel-heading" });
  heading.appendChild(new Element("h3", { class: "panel-title" }, "Danh sách đợt đăng ký"));
  panel.appendChild(heading);

  const tbl = new Element("table");
  const tr1 = new Element("tr", {
    id: "dot-d1",
    onclick: "getLichDangKyByDotDKId(this, 101, 501, true, 'Đã đóng')",
  });
  tr1.appendChild(new Element("td", {}, "1"));
  tr1.appendChild(new Element("td", {}, "HK262_D1"));
  tr1.appendChild(new Element("td", {}, "Đợt 1 HK262"));

  const tr2 = new Element("tr", {
    id: "dot-d2",
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  tr2.appendChild(new Element("td", {}, "2"));
  tr2.appendChild(new Element("td", {}, "HK262_D2"));
  tr2.appendChild(new Element("td", {}, "Đăng ký môn học Đợt 2 HK262"));

  const tr3 = new Element("tr", {
    id: "dot-hc",
    onclick: "getLichDangKyByDotDKId(this, 103, 503, false, '')",
  });
  tr3.appendChild(new Element("td", {}, "3"));
  tr3.appendChild(new Element("td", {}, "HK262_HC"));
  tr3.appendChild(new Element("td", {}, "Hiệu chỉnh HK262"));

  tbl.appendChild(tr1);
  tbl.appendChild(tr2);
  tbl.appendChild(tr3);
  panel.appendChild(tbl);
  body.appendChild(panel);

  env.boot();
  assert.strictEqual(tr2.classList.contains("bkplan-tm-dot-target"), true);
  assert.ok(tr2.textContent.includes("Đang mở đợt HK262_D2 (Chỉ đọc)"), tr2.textContent);
  assert.strictEqual(clicks.length, 0, "Should wait briefly before firing read-only nav click");

  advanceTimers(300);
  assert.strictEqual(tr2._clickCount, 1, "Target HK262_D2 dot row must be clicked ONCE");
  assert.strictEqual(tr1._clickCount, 0);
  assert.strictEqual(tr3._clickCount, 0);

  // MutationObserver updates even past cooldown must NOT re-click the same row
  const noise = new Element("div", {}, "clock");
  body.appendChild(noise);
  triggerMutation(body, [noise], []);
  advanceTimers(5000);
  assert.strictEqual(tr2._clickCount, 1, "Must never loop/re-click already opened Screen 1 dot");
  assert.ok(tr2.textContent.includes("ĐỢT BK PLAN · BẤM VÀO ĐÂY"), tr2.textContent);
}

// 2. Screen 1 closed/locked dot (khong_dk=true) is highlighted but NEVER auto-clicked
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, advanceTimers } = env;
  const tbl = new Element("table");
  const trClosed = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 102, 502, true, 'Chưa mở')",
  });
  trClosed.appendChild(new Element("td", {}, "HK262_D2"));
  trClosed.appendChild(new Element("td", {}, "Đợt 2 HK262"));
  tbl.appendChild(trClosed);
  body.appendChild(tbl);

  env.boot();
  advanceTimers(1000);
  assert.strictEqual(trClosed.classList.contains("bkplan-tm-dot-target"), true);
  assert.strictEqual(trClosed._clickCount, 0, "Closed/locked Screen 1 dot must NOT be auto-clicked");
  assert.ok(trClosed.textContent.includes("Chưa mở"), trClosed.textContent);
}

// 3. Screen 1 must NOT click when already on Screen 2 or Screen 3
{
  const env2 = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, advanceTimers } = env2;
  const tbl = new Element("table");
  const trDot = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  trDot.appendChild(new Element("td", {}, "HK262_D2"));
  tbl.appendChild(trDot);
  body.appendChild(tbl);
  const s2Btn = new Element(
    "button",
    { onclick: "getDanhSachMonHocDangKy(this)" },
    "ĐĂNG KÝ/ HIỆU CHỈNH"
  );
  body.appendChild(s2Btn);

  env2.boot();
  advanceTimers(1000);
  assert.strictEqual(trDot._clickCount, 0, "Screen 1 dot must not click when Screen 2 is visible");
  assert.strictEqual(s2Btn._clickCount, 1, "Screen 2 read-only CTA should click once");

  const env3 = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const tbl3 = new env3.Element("table");
  const trDot3 = new env3.Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  trDot3.appendChild(new env3.Element("td", {}, "HK262_D2"));
  tbl3.appendChild(trDot3);
  env3.body.appendChild(tbl3);
  const ig = new env3.Element("div", { class: "input-group" });
  ig.appendChild(new env3.Element("input", { id: "msmh", name: "msmh" }));
  env3.body.appendChild(ig);

  env3.boot();
  env3.advanceTimers(1000);
  assert.strictEqual(trDot3._clickCount, 0, "Screen 1 dot must not click when Screen 3 is visible");
}

// 4. Security rejection: write keywords, write fns, gridTable, td:last-child, registered panel
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, clicks, advanceTimers } = env;

  const badTable = new Element("table");
  const trChon = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 2, false, '')",
  });
  trChon.appendChild(new Element("td", {}, "HK262_D2"));
  trChon.appendChild(new Element("td", {}, "Chọn"));

  const trDoi = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 3, false, '')",
  });
  trDoi.appendChild(new Element("td", {}, "HK262_D2"));
  trDoi.appendChild(new Element("td", {}, "Đổi nhóm"));

  const trLastCell = new Element("tr");
  trLastCell.appendChild(new Element("td", {}, "HK262_D2"));
  const tdLast = new Element("td");
  const badLink = new Element("a", { onclick: "getLichDangKyByDotDKId(this, 1, 4, false, '')" }, "Mở");
  tdLast.appendChild(badLink);
  trLastCell.appendChild(tdLast);

  badTable.appendChild(trChon);
  badTable.appendChild(trDoi);
  badTable.appendChild(trLastCell);
  body.appendChild(badTable);

  const gridTbl = new Element("table", { class: "gridTable" });
  const trGrid = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 5, false, '')",
  });
  trGrid.appendChild(new Element("td", {}, "HK262_D2"));
  gridTbl.appendChild(trGrid);
  body.appendChild(gridTbl);

  const regPanel = new Element("div", { class: "panel" });
  regPanel.appendChild(new Element("div", { class: "panel-title" }, "CO2003 - Cấu trúc dữ liệu"));
  const regTbl = new Element("table");
  const trReg = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 6, false, '')",
  });
  trReg.appendChild(new Element("td", {}, "HK262_D2"));
  regTbl.appendChild(trReg);
  regPanel.appendChild(regTbl);
  body.appendChild(regPanel);

  env.boot();
  advanceTimers(1000);
  assert.strictEqual(clicks.length, 0, "Zero clicks allowed on write/unsafe Screen 1 candidates");
}

// 5. Screen 3 drop_d1 scroll-down -> HUD ↓ button -> manual delete -> immediate jump-up to search & hard-stop before Chọn
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [
      { step: "Bước 1", action: "drop_d1", code: "CO1005", from_group: "L01", to_group: "" },
      { step: "Bước 2", action: "new", code: "SP1033", to_group: "A01" },
    ],
  });
  const { Element, doc, body, scrolls, advanceTimers, triggerMutation } = env;

  const searchWrapper = new Element("div", { id: "search-section" });
  const inputGroup = new Element("div", { class: "input-group" });
  // Simulate search bar scrolled off-screen above viewport after scrolling down to drop panel
  inputGroup._rect = { top: -420, bottom: -380, left: 0, right: 300, width: 300, height: 40 };
  const searchInput = new Element("input", { id: "msmh", name: "msmh" });
  const searchBtn = new Element("button", { onclick: "searchMonHoc()" }, "Tìm");
  inputGroup.appendChild(searchInput);
  inputGroup.appendChild(searchBtn);
  searchWrapper.appendChild(inputGroup);

  const resultsTbl = new Element("table", { id: "search-results" });
  searchWrapper.appendChild(resultsTbl);
  body.appendChild(searchWrapper);

  // Registered panel at bottom of page (CO1005 to be manually dropped)
  const dropPanel = new Element("div", { class: "panel", id: "reg-co1005" });
  dropPanel.appendChild(new Element("div", { class: "panel-title" }, "CO1005 - Nhập môn điện toán"));
  const dropTbl = new Element("table");
  const dropTr = new Element("tr");
  dropTr.appendChild(new Element("td", {}, "L01"));
  const dropActionTd = new Element("td");
  const huyBtn = new Element("button", { onclick: "huyMon(1)" }, "Hủy");
  dropActionTd.appendChild(huyBtn);
  dropTr.appendChild(dropActionTd);
  dropTbl.appendChild(dropTr);
  dropPanel.appendChild(dropTbl);
  body.appendChild(dropPanel);

  let chonBtn = null;
  searchBtn._onClickHook = () => {
    if (searchInput.value === "SP1033") {
      const courseTr = new Element("tr", {
        id: "course-sp1033",
        onclick: "getThongTinNhomLopMonHoc(this, 777)",
      });
      courseTr.appendChild(new Element("td", {}, "1"));
      courseTr.appendChild(new Element("td", {}, "SP1033"));
      courseTr.appendChild(new Element("td", {}, "Kinh tế chính trị"));
      courseTr._onClickHook = () => {
        const hostTr = new Element("tr");
        const hostTd = new Element("td");
        const grid = new Element("table", { class: "gridTable" });
        const secTr = new Element("tr");
        for (const txt of ["A01", "10/50", "CN", "C1", "GV", "Lý thuyết", "CS1", "T2"]) {
          secTr.appendChild(new Element("td", {}, txt));
        }
        const chonTd = new Element("td");
        chonBtn = new Element("button", { onclick: "chonNhom(777)" }, "Chọn");
        chonTd.appendChild(chonBtn);
        secTr.appendChild(chonTd);
        grid.appendChild(secTr);
        hostTd.appendChild(grid);
        hostTr.appendChild(hostTd);
        resultsTbl.appendChild(hostTr);
        triggerMutation(resultsTbl, [hostTr], []);
      };
      resultsTbl.appendChild(courseTr);
      triggerMutation(resultsTbl, [courseTr], []);
    }
  };

  env.boot();
  advanceTimers(100);

  // Step 1: drop_d1 scrolled down to CO1005 panel, NEVER clicked Hủy, NEVER submitted search yet
  assert.ok(
    scrolls.some((s) => s.el === dropPanel),
    "Expected automatic scroll down to CO1005 drop_d1 panel"
  );
  assert.strictEqual(huyBtn._clickCount, 0, "Must NEVER auto-click Hủy");
  assert.strictEqual(searchBtn._clickCount, 0, "Must not search next course before drop completes");

  // HUD quick ↓ drop button exists and scrolls to CO1005 panel on click
  const hudDropBtn = doc.querySelector(".bkplan-tm-drop-btn");
  assert.ok(hudDropBtn, "Expected quick ↓ button on drop_d1 row in HUD checklist");
  assert.strictEqual(hudDropBtn.textContent.trim(), "↓");
  const prevScrollCount = scrolls.length;
  hudDropBtn.click();
  assert.strictEqual(scrolls.length, prevScrollCount + 1);
  assert.strictEqual(scrolls[scrolls.length - 1].el, dropPanel);

  // Simulate user manually clicking Hủy -> MyBK removes CO1005 panel
  scrolls.length = 0;
  dropPanel.remove();
  triggerMutation(body, [], [dropPanel]);

  // Advance past debounce (120ms) + settle (400ms), BEFORE search results expand
  const origHook = searchBtn._onClickHook;
  let searchResultInjected = false;
  searchBtn._onClickHook = () => {
    // Capture scroll state right when search fires (before any gridTable exists!)
    const guideEl = doc.getElementById("bkplan-tm-search-guide");
    assert.ok(
      scrolls.some((s) => s.el === guideEl || s.el === inputGroup),
      "Expected immediate scroll-up to #bkplan-tm-search-guide right after drop_d1 completion"
    );
    searchResultInjected = true;
    origHook();
  };

  advanceTimers(700);
  assert.strictEqual(searchInput.value, "SP1033");
  assert.strictEqual(searchBtn._clickCount, 1);
  assert.strictEqual(searchResultInjected, true);

  // Let debounce + expand_course_row + highlightExpandedGridTables settle
  advanceTimers(400);
  assert.ok(chonBtn, "Expected expanded gridTable with Chọn button");
  assert.strictEqual(chonBtn._clickCount, 0, "Must HARD-STOP before Chọn button (0 clicks)");
  const highlightedSec = doc.querySelector("tr.bkplan-tm-sec-target");
  assert.ok(highlightedSec, "Expected target section A01 to be highlighted");
}

console.log("ALL_V123_BEHAVIOR_CHECKS_PASSED");
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(script_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "ALL_V123_BEHAVIOR_CHECKS_PASSED" in proc.stdout


def test_local_open_dkmh_highlighter_endpoint_guards_and_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. sanitize_playwright_storage_state normalizes cookies & filters unsafe/expired entries
    future_exp = time.time() + 3600
    sanitized = mybk_security.sanitize_playwright_storage_state(
        {
            "cookies": [
                {
                    "name": "JSESSIONID",
                    "value": "sess-abc",
                    "expires": None,
                    "sameSite": "Bogus",
                },
                {
                    "name": "TGC",
                    "value": "tgt-xyz",
                    "domain": "sso.hcmut.edu.vn",
                    "path": "/cas",
                    "expires": future_exp,
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Strict",
                },
                {
                    "name": "EVIL",
                    "value": "bad",
                    "domain": "evil.example.com",
                },
                {
                    "name": "EXPIRED",
                    "value": "old",
                    "domain": "mybk.hcmut.edu.vn",
                    "expires": 100.0,
                },
                {"name": "", "value": "no-name"},
            ],
            "origins": [{"origin": "https://mybk.hcmut.edu.vn", "localStorage": []}],
        }
    )
    assert len(sanitized["cookies"]) == 2
    ck0, ck1 = sanitized["cookies"]
    assert ck0["name"] == "JSESSIONID"
    assert ck0["domain"] == "mybk.hcmut.edu.vn"
    assert ck0["path"] == "/"
    assert ck0["expires"] == -1
    assert ck0["sameSite"] == "Lax"
    assert ck0["httpOnly"] is False
    assert ck0["secure"] is False
    assert ck1["name"] == "TGC"
    assert ck1["domain"] == "sso.hcmut.edu.vn"
    assert ck1["path"] == "/cas"
    assert ck1["expires"] == pytest.approx(future_exp)
    assert ck1["sameSite"] == "Strict"
    assert ck1["httpOnly"] is True
    assert ck1["secure"] is True
    assert len(sanitized["origins"]) == 1

    sample_payload = {
        "app": "bk-plan-dkmh-highlighter",
        "version": 1,
        "plan_label": "P" * 240,
        "dot_code": "  hk262_d2  ",
        "dot_label": "  HK262_D2 — Đợt 2  ",
        "updated_at": 1733550000123,
        "targets": [
            {
                "step": i + 1,
                "action": "swap_d1" if i == 0 else "unknown_action",
                "code": f"co{1000 + i}",
                "name": "Mon hoc " * 30,
                "from_group": "L01",
                "to_group": "L02",
                "tight": i == 0,
                "schedule": "T2 (2-4)",
            }
            for i in range(65)
        ],
    }

    def _open_with_csrf(base: str):
        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        return opener, m_csrf.group(1)

    # 2. PUBLIC_DEMO mode -> allow_local_dkmh_browser is False and POST returns 403 PUBLIC_DEMO
    demo_srv, _ = create_server(
        host="0.0.0.0", port=0, root_dir=tmp_path / "demo", public_demo=True
    )
    demo_base = f"http://127.0.0.1:{demo_srv.server_address[1]}"
    demo_th = threading.Thread(target=demo_srv.serve_forever, daemon=True)
    demo_th.start()
    try:
        opener, csrf = _open_with_csrf(demo_base)
        with opener.open(f"{demo_base}/api/state") as resp:
            demo_state = json.loads(resp.read().decode("utf-8"))
        assert demo_state["allow_local_dkmh_browser"] is False

        req_demo = Request(
            f"{demo_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_demo:
            opener.open(req_demo)
        assert exc_demo.value.code == 403
        err_demo = json.loads(exc_demo.value.read().decode("utf-8"))
        assert err_demo["code"] == "PUBLIC_DEMO"
    finally:
        demo_srv.shutdown()
        demo_th.join()
        demo_srv.server_close()

    # 3. CLOUD_MODE -> allow_local_dkmh_browser is False and POST returns 400 LOCAL_ONLY
    cloud_srv, _ = create_server(
        host="0.0.0.0", port=0, root_dir=tmp_path / "cloud", cloud_mode=True
    )
    cloud_base = f"http://127.0.0.1:{cloud_srv.server_address[1]}"
    cloud_th = threading.Thread(target=cloud_srv.serve_forever, daemon=True)
    cloud_th.start()
    try:
        opener, csrf = _open_with_csrf(cloud_base)
        with opener.open(f"{cloud_base}/api/state") as resp:
            cloud_state = json.loads(resp.read().decode("utf-8"))
        assert cloud_state["allow_local_dkmh_browser"] is False

        req_cloud = Request(
            f"{cloud_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_cloud:
            opener.open(req_cloud)
        assert exc_cloud.value.code == 400
        err_cloud = json.loads(exc_cloud.value.read().decode("utf-8"))
        assert err_cloud["code"] == "LOCAL_ONLY"
    finally:
        cloud_srv.shutdown()
        cloud_th.join()
        cloud_srv.server_close()

    # 4. Local server: missing session -> 400 NO_MYBK_SESSION; with session -> 200 sanitized
    local_srv, local_st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path / "local")
    local_base = f"http://127.0.0.1:{local_srv.server_address[1]}"
    local_th = threading.Thread(target=local_srv.serve_forever, daemon=True)
    local_th.start()
    try:
        with urlopen(f"{local_base}/api/state") as resp:
            local_state = json.loads(resp.read().decode("utf-8"))
        assert local_state["allow_local_dkmh_browser"] is True

        req_no_sess = Request(
            f"{local_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": local_st.csrf_token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_no_sess:
            urlopen(req_no_sess)
        assert exc_no_sess.value.code == 400
        err_no_sess = json.loads(exc_no_sess.value.read().decode("utf-8"))
        assert err_no_sess["code"] == "NO_MYBK_SESSION"

        # Seed valid RAM MyBK cookies & monkeypatch browser launcher
        local_st.mybk_storage_state = {
            "cookies": [
                {
                    "name": "JSESSIONID",
                    "value": "cached-jsid-123",
                    "domain": "mybk.hcmut.edu.vn",
                    "path": "/dkmh",
                }
            ],
            "origins": [],
        }

        # Invalid payload app -> 400
        req_bad = Request(
            f"{local_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": {"app": "wrong", "version": 1, "targets": []}}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": local_st.csrf_token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_bad:
            urlopen(req_bad)
        assert exc_bad.value.code == 400

        captured_call: dict[str, object] = {}

        def _fake_open_browser(
            storage_state, payload, userscript_source, target_url=mybk_security.URL_DKMH
        ):
            captured_call["storage_state"] = storage_state
            captured_call["payload"] = payload
            captured_call["userscript_source"] = userscript_source
            captured_call["target_url"] = target_url
            return {
                "ok": True,
                "reused": False,
                "url": target_url,
                "targets_count": len(payload["targets"]),
            }

        monkeypatch.setattr(
            app_routes_workspace, "open_dkmh_with_cached_session_browser", _fake_open_browser
        )

        req_ok = Request(
            f"{local_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": local_st.csrf_token},
            method="POST",
        )
        with urlopen(req_ok) as resp:
            assert resp.status == 200
            ok_data = json.loads(resp.read().decode("utf-8"))

        assert ok_data["ok"] is True
        assert ok_data["reused"] is False
        assert ok_data["url"] == mybk_security.URL_DKMH
        assert ok_data["targets_count"] == 60

        clean_p = captured_call["payload"]
        assert isinstance(clean_p, dict)
        assert clean_p["app"] == "bk-plan-dkmh-highlighter"
        assert clean_p["version"] == 1
        assert len(clean_p["plan_label"]) == 200
        assert clean_p["dot_code"] == "HK262_D2"
        assert clean_p["dot_label"] == "HK262_D2 — Đợt 2"
        assert clean_p["updated_at"] == 1733550000123

        capped_dot = app_schemas._sanitize_dkmh_highlighter_payload(
            {
                "app": "bk-plan-dkmh-highlighter",
                "version": 1,
                "dot_code": "d" * 60,
                "dot_label": "L" * 160,
                "targets": [],
            }
        )
        assert capped_dot["dot_code"] == "D" * 40
        assert capped_dot["dot_label"] == "L" * 120
        assert len(clean_p["targets"]) == 60
        assert clean_p["targets"][0]["code"] == "CO1000"
        assert clean_p["targets"][0]["action"] == "swap_d1"
        assert clean_p["targets"][0]["tight"] is True
        assert clean_p["targets"][1]["action"] == "new"
        assert len(clean_p["targets"][0]["name"]) <= 140
        assert "// ==UserScript==" in str(captured_call["userscript_source"])
    finally:
        local_srv.shutdown()
        local_th.join()
        local_srv.server_close()


def test_sso_login_password_preservation_username_normalization_and_diagnostics():
    # 1. ScanStartRequest preserves leading/trailing spaces in password while trimming other fields
    req = ScanStartRequest(
        mode="  credentials  ",  # type: ignore[arg-type]
        username="  ten.nguyen@HCMUT.EDU.VN  ",
        password="  Sec ret!  ",
        target_dot_hint="  HK252  ",
        only_codes=["  co2017 ", "CO2017", "  mt1003  "],
    )
    assert req.mode == "credentials"
    assert req.username == "ten.nguyen@HCMUT.EDU.VN"
    assert req.password == "  Sec ret!  "
    assert req.target_dot_hint == "HK252"
    assert req.only_codes == ["CO2017", "MT1003"]

    # 2. _normalize_hcmut_username strips @hcmut.edu.vn (any case) and rejects external emails
    assert (
        mybk_http_client._normalize_hcmut_username("  ten.nguyen123@HCMUT.EDU.VN  ")
        == "ten.nguyen123"
    )
    assert (
        mybk_http_client._normalize_hcmut_username("ten.nguyen123@hcmut.edu.vn") == "ten.nguyen123"
    )
    assert mybk_http_client._normalize_hcmut_username("  ten.nguyen123 ") == "ten.nguyen123"
    with pytest.raises(RuntimeError, match="BKNetID"):
        mybk_http_client._normalize_hcmut_username("student@gmail.com")

    # Explicit :443 port is allowed on allowlisted HTTPS URLs; non-443 ports stay blocked
    assert mybk_security.is_request_allowed_readonly(
        "GET", "https://mybk.hcmut.edu.vn:443/dkmh/dangKyMonHocForm.action"
    )
    assert mybk_http_client._is_http_client_request_allowed(
        "POST", "https://sso.hcmut.edu.vn:443/cas/login"
    )
    assert not mybk_security.is_request_allowed_readonly(
        "GET", "https://mybk.hcmut.edu.vn:8443/dkmh/dangKyMonHocForm.action"
    )

    cas_form_html = (
        '<form id="fm1" action="/cas/login;jsessionid=CAS1?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action" method="post">'
        '<input type="text" name="username" value=""/>'
        '<input type="password" name="password" value=""/>'
        '<input type="checkbox" name="warn" value="true"/>'
        '<input type="hidden" name="lt" value="LT-123"/>'
        '<input type="hidden" name="execution" value="e1s1"/>'
        '<input type="hidden" name="_eventId" value="submit"/>'
        '<input type="submit" name="submit" value="Login"/>'
        '<input type="reset" name="reset" value="Clear"/>'
        "</form>"
    )

    def _make_mock_client(handler_fn):
        class _MockOpener:
            def open(self, req_obj, timeout=15.0):
                return handler_fn(req_obj)

        return mybk_http_client._ReadOnlyHttpClient(None, opener=_MockOpener())

    # 3. Browser-faithful headers (Chrome UA, Origin, Content-Type without charset) & verbatim password
    seen_post: dict[str, object] = {}

    def _happy_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
                code=200,
            )
        seen_post["headers"] = {k.lower(): v for k, v in req_obj.header_items()}
        seen_post["body"] = req_obj.data.decode("utf-8") if req_obj.data else ""
        return addinfourl(
            io.BytesIO(b"<html>DKMH OK</html>"),
            hdrs,
            mybk_security.URL_DKMH,
            code=200,
        )

    st, final_url, body = mybk_http_client._cas_login_via_http(
        _make_mock_client(_happy_handler),
        username="ten.nguyen@HCMUT.edu.vn",
        password="  pw 123  ",
        service_url=mybk_security.URL_DKMH,
    )
    assert st == 200
    assert final_url == mybk_security.URL_DKMH
    assert "DKMH OK" in body
    post_hdrs = seen_post["headers"]
    assert isinstance(post_hdrs, dict)
    assert "Chrome/" in post_hdrs["user-agent"]
    assert "HCMUT-DKMH-Planner" not in post_hdrs["user-agent"]
    assert post_hdrs["origin"] == "https://sso.hcmut.edu.vn"
    assert post_hdrs["content-type"] == "application/x-www-form-urlencoded"
    assert "charset" not in post_hdrs["content-type"].lower()
    post_body = str(seen_post["body"])
    assert "username=ten.nguyen&" in post_body
    assert "password=++pw+123++&" in post_body

    # 4a. HTTP 401 HTTPError parses #msg.errors + appends MSSV hint for numeric username
    def _err_401_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        err_html = b'<div id="msg" class="errors">The credentials you provided cannot be determined to be authentic.</div>'
        raise HTTPError(
            req_obj.full_url,
            401,
            "Unauthorized",
            hdrs,
            io.BytesIO(err_html),
        )

    with pytest.raises(ValueError) as exc_401:
        mybk_http_client._cas_login_via_http(
            _make_mock_client(_err_401_handler),
            username="2312345",
            password="wrong",
            service_url=mybk_security.URL_DKMH,
        )
    msg_401 = str(exc_401.value)
    assert "HTTP 401" in msg_401
    assert "cannot be determined to be authentic" in msg_401
    assert "MSSV" in msg_401

    # 4b. HTTP 403 clearly reports HTTP 403 & Edge hint
    def _err_403_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        raise HTTPError(
            req_obj.full_url,
            403,
            "Forbidden",
            hdrs,
            io.BytesIO(b"<html>403 Forbidden</html>"),
        )

    with pytest.raises(ValueError) as exc_403:
        mybk_http_client._cas_login_via_http(
            _make_mock_client(_err_403_handler),
            username="ten.nguyen",
            password="pw",
            service_url=mybk_security.URL_DKMH,
        )
    assert "HTTP 403" in str(exc_403.value)
    assert "Edge" in str(exc_403.value)

    # 4c. Silent 200 WebFlow reset retries once automatically and succeeds on attempt 2
    post_attempts = {"n": 0}

    def _webflow_retry_ok_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "GET":
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        post_attempts["n"] += 1
        if post_attempts["n"] == 1:
            return addinfourl(
                io.BytesIO(cas_form_html.encode("utf-8")),
                hdrs,
                "https://sso.hcmut.edu.vn/cas/login",
                code=200,
            )
        return addinfourl(
            io.BytesIO(b"<html>DKMH RETRY OK</html>"),
            hdrs,
            mybk_security.URL_DKMH,
            code=200,
        )

    st_r, url_r, body_r = mybk_http_client._cas_login_via_http(
        _make_mock_client(_webflow_retry_ok_handler),
        username="ten.nguyen",
        password="pw",
        service_url=mybk_security.URL_DKMH,
    )
    assert post_attempts["n"] == 2
    assert st_r == 200
    assert url_r == mybk_security.URL_DKMH
    assert "RETRY OK" in body_r

    # 4d. Persistent silent 200 WebFlow reset raises clear diagnostic error after 1 retry
    persist_attempts = {"n": 0}

    def _webflow_always_blank_handler(req_obj):
        hdrs = HTTPMessage()
        if req_obj.get_method() == "POST":
            persist_attempts["n"] += 1
        return addinfourl(
            io.BytesIO(cas_form_html.encode("utf-8")),
            hdrs,
            "https://sso.hcmut.edu.vn/cas/login",
            code=200,
        )

    with pytest.raises(ValueError, match="HTTP 200 không kèm thông báo lỗi"):
        mybk_http_client._cas_login_via_http(
            _make_mock_client(_webflow_always_blank_handler),
            username="ten.nguyen",
            password="pw",
            service_url=mybk_security.URL_DKMH,
        )
    assert persist_attempts["n"] == 2


def test_railway_config_and_dockerfile_deployment_contract():
    repo_root = Path(__file__).resolve().parent.parent
    railway_path = repo_root / "railway.json"
    render_path = repo_root / "render.yaml"
    dockerfile_path = repo_root / "Dockerfile"

    assert railway_path.is_file()
    assert not render_path.exists()
    assert dockerfile_path.is_file()

    cfg = json.loads(railway_path.read_text(encoding="utf-8"))
    assert cfg["$schema"] == "https://railway.com/railway.schema.json"
    assert cfg["build"]["builder"] == "DOCKERFILE"
    assert cfg["build"]["dockerfilePath"] == "Dockerfile"
    assert cfg["deploy"]["healthcheckPath"] == "/health"
    assert cfg["deploy"]["healthcheckTimeout"] == 60
    assert cfg["deploy"]["restartPolicyType"] == "ON_FAILURE"
    assert cfg["deploy"]["restartPolicyMaxRetries"] == 10

    dockerfile_text = dockerfile_path.read_text(encoding="utf-8")
    for expected in (
        "HCMUT_CLOUD_MODE=1",
        "HCMUT_MAX_CONCURRENT_SCANS=4",
        "HCMUT_MAX_SCAN_QUEUE=32",
        "HCMUT_MAX_CONCURRENT_SOLVES=2",
        "HCMUT_DKMH_HTTP_WORKERS=4",
        "HCMUT_MAX_SESSIONS=80",
        "USER appuser",
        "HEALTHCHECK",
        "/health",
        '"--cloud"',
    ):
        assert expected in dockerfile_text, f"Missing {expected!r} in Dockerfile"
    assert "playwright" not in dockerfile_text.lower()


def test_custom_busy_slots_in_solve_and_variants(tmp_path: Path):
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        courses=(
            WorkspaceCourse(code="SP1033", name="Kinh tế chính trị", credits=2, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO3065", name="CNPM nâng cao", credits=3, mandatory_term=4),
            WorkspaceCourse(code="MT2013", name="Xác suất thống kê", credits=4, mandatory_term=4),
        ),
        registered_d1={"SP1033": "A01"},
        sections=(
            WorkspaceSection(
                code="SP1033",
                group="A01",
                registered=30,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=3, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A03",
                registered=18,
                capacity=60,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="H6-203", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO3065",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-301", campus="CS2"),),
            ),
            WorkspaceSection(
                code="MT2013",
                group="A01",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=5, room="H2-101", campus="CS2"),),
            ),
        ),
    )

    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(ws, save_cache=False)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. Invalid busy slot (end_period < start_period) -> HTTP 400
        bad_req = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {
                    "allowed_prefixes": ["A"],
                    "min_credits": 5,
                    "max_credits": 12,
                    "max_workload": 5,
                    "custom_busy_slots": [{"day": 2, "start_period": 5, "end_period": 3}],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_bad:
            urlopen(bad_req)
        assert exc_bad.value.code == 400

        # 2. Solve with busy slot Day 2 Tiết 3..5 avoids CO2017 A01 and excludes CO3065 (time_conflict)
        busy_filter = {
            "allowed_prefixes": ["A"],
            "min_credits": 5,
            "max_credits": 12,
            "max_workload": 5,
            "enforce_tctl_gate": False,
            "exclude_unmet_kn_specialty": False,
            "custom_busy_slots": [{"day": 2, "start_period": 3, "end_period": 5}],
        }
        solve_req = Request(
            f"{base}/api/solve",
            data=json.dumps(busy_filter).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(solve_req) as resp:
            assert resp.status == 200
            solved = json.loads(resp.read().decode("utf-8"))

        res = solved["result"]
        assert res["clusters"]
        excl_map = {item["code"]: item for item in res["excluded"]}
        assert "CO3065" in excl_map
        assert excl_map["CO3065"]["category"] == "time_conflict"
        assert "trùng giờ bận tự đánh dấu" in excl_map["CO3065"]["reason"]
        # UI slot picker still retains CO3065 open sections for manual override
        assert "CO3065" in res["course_sections"]
        assert len(res["course_sections"]["CO3065"]) == 1

        for cl in res["clusters"]:
            for step in cl["steps"]:
                if step["code"] == "CO2017":
                    assert step["to_group"] != "A01"
                assert step["code"] != "CO3065"

        # 3. /api/plan/variants also strictly respects custom_busy_slots
        var_req = Request(
            f"{base}/api/plan/variants",
            data=json.dumps(
                {
                    "rank": 1,
                    "base_selection_id": res["clusters"][0]["selection_id"],
                    "filter": busy_filter,
                    "max_variants": 12,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(var_req) as resp:
            assert resp.status == 200
            var_data = json.loads(resp.read().decode("utf-8"))
        assert var_data["variant_count"] >= 1
        for variant in var_data["variants"]:
            for step in variant["steps"]:
                if step["code"] == "CO2017":
                    assert step["to_group"] in {"A02", "A03"}

        # 4. Explicit locked_groups overrides busy slot cleanly
        override_filter = {
            **busy_filter,
            "pinned_codes": ["CO3065"],
            "locked_groups": {"CO3065": "A01"},
        }
        override_req = Request(
            f"{base}/api/solve",
            data=json.dumps(override_filter).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(override_req) as resp:
            assert resp.status == 200
            ov_solved = json.loads(resp.read().decode("utf-8"))
        assert ov_solved["result"]["clusters"]
        ov_steps = {s["code"]: s["to_group"] for s in ov_solved["result"]["clusters"][0]["steps"]}
        assert ov_steps.get("CO3065") == "A01"
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_custom_blocks_in_calendar_preview_and_ics_export(tmp_path: Path):
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(app_state._load_demo_workspace(), save_cache=False)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # Run solve first so rank=1 plan exists
        solve_req = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {
                    "allowed_prefixes": [],
                    "min_credits": 6,
                    "max_credits": 22,
                    "max_workload": 5,
                    "enforce_tctl_gate": False,
                    "exclude_unmet_kn_specialty": False,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(solve_req) as resp:
            assert resp.status == 200
            solved_demo = json.loads(resp.read().decode("utf-8"))
        assert solved_demo["result"]["clusters"]

        cal_payload = {
            "source": "plan",
            "rank": 1,
            "selection_id": solved_demo["result"]["clusters"][0]["selection_id"],
            "plan_scope": "full_semester",
            "include_dkmh_window": False,
            "reminder_minutes": 15,
            "custom_blocks": [
                {
                    "id": "cb_clb_1",
                    "title": "Sinh hoạt CLB AI",
                    "code": "clb",
                    "day": 6,
                    "start_period": 4,
                    "end_period": 5,
                    "room": "H6-201",
                    "note": "Mang laptop",
                    "color": "violet",
                    "kind": "custom",
                },
                {
                    "id": "cb_busy_2",
                    "title": "Đi làm thêm",
                    "day": 3,
                    "start_period": 7,
                    "end_period": 8,
                    "color": "slate",
                    "kind": "busy",
                },
            ],
        }

        # 1. Invalid custom block period range -> HTTP 400
        bad_cal = Request(
            f"{base}/api/calendar/preview",
            data=json.dumps(
                {
                    "source": "plan",
                    "rank": 1,
                    "custom_blocks": [
                        {"title": "Bad", "day": 2, "start_period": 6, "end_period": 4}
                    ],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_bad:
            urlopen(bad_cal)
        assert exc_bad.value.code == 400

        # 2. POST /api/calendar/preview includes both custom blocks with accurate times & gapi_event
        prev_req = Request(
            f"{base}/api/calendar/preview",
            data=json.dumps(cal_payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(prev_req) as resp:
            assert resp.status == 200
            preview = json.loads(resp.read().decode("utf-8"))

        custom_evs = [ev for ev in preview["events"] if ev.get("is_custom_block")]
        assert len(custom_evs) == 2
        ev_clb = next(ev for ev in custom_evs if ev["custom_block_id"] == "cb_clb_1")
        ev_busy = next(ev for ev in custom_evs if ev["custom_block_id"] == "cb_busy_2")

        assert ev_clb["summary"] == "[CLB] Sinh hoạt CLB AI"
        assert ev_clb["location"] == "H6-201"
        assert ev_clb["colorId"] == "3"
        assert ev_clb["custom_kind"] == "custom"
        assert ev_clb["weekday"] == 6
        assert ev_clb["start_period"] == 4 and ev_clb["end_period"] == 5
        assert "T09:00:00+07:00" in ev_clb["start_iso"]
        assert "T10:50:00+07:00" in ev_clb["end_iso"]
        assert ev_clb["gapi_event"]["summary"] == "[CLB] Sinh hoạt CLB AI"
        assert ev_clb["gapi_event"]["colorId"] == "3"
        assert any(r.startswith("RRULE:FREQ=WEEKLY;") for r in ev_clb["recurrence"])

        assert ev_busy["summary"] == "Đi làm thêm"
        assert ev_busy["colorId"] == "8"
        assert ev_busy["custom_kind"] == "busy"
        assert "T12:00:00+07:00" in ev_busy["start_iso"]
        assert "T13:50:00+07:00" in ev_busy["end_iso"]

        # 3. POST /api/export/calendar.ics embeds valid VEVENT entries for custom blocks
        ics_req = Request(
            f"{base}/api/export/calendar.ics",
            data=json.dumps(cal_payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(ics_req) as resp:
            assert resp.status == 200
            assert "text/calendar" in resp.headers.get("Content-Type", "").lower()
            ics_text = resp.read().decode("utf-8")

        assert "BEGIN:VEVENT" in ics_text
        assert "SUMMARY:[CLB] Sinh hoạt CLB AI" in ics_text
        assert "LOCATION:H6-201" in ics_text
        assert "SUMMARY:Đi làm thêm" in ics_text
        assert "T090000" in ics_text and "T105000" in ics_text
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_drop_d1_course_via_excluded_codes_frees_credits_slots_and_emits_drop_step(
    tmp_path: Path,
):
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        courses=(
            WorkspaceCourse(code="SP1033", name="Kinh tế chính trị", credits=2, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="MT2013", name="Xác suất thống kê", credits=4, mandatory_term=4),
        ),
        registered_d1={"SP1033": "A01"},
        sections=(
            WorkspaceSection(
                code="SP1033",
                group="A01",
                registered=30,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=3, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="MT2013",
                group="A01",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=5, room="H2-101", campus="CS2"),),
            ),
        ),
    )

    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(ws, save_cache=False)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. Drop registered D1 course SP1033 via excluded_codes (even with allow_d1_edits=False)
        drop_filter = {
            "allowed_prefixes": ["A"],
            "min_credits": 3,
            "max_credits": 10,
            "max_workload": 5,
            "allow_d1_edits": False,
            "max_d1_edits": 0,
            "enforce_tctl_gate": False,
            "exclude_unmet_kn_specialty": False,
            "excluded_codes": ["SP1033"],
            "pinned_codes": ["CO2017"],
            "locked_groups": {"CO2017": "A01"},
        }
        req_drop = Request(
            f"{base}/api/solve",
            data=json.dumps(drop_filter).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req_drop) as resp:
            assert resp.status == 200
            solved = json.loads(resp.read().decode("utf-8"))

        res = solved["result"]
        assert res["summary"]["d1_count"] == 0
        assert res["summary"]["d1_credits"] == 0
        assert res["d1_courses"] == []
        assert res["d1_dropped"] == [
            {"code": "SP1033", "name": "Kinh tế chính trị", "credits": 2, "group": "A01"}
        ]
        excl_map = {item["code"]: item for item in res["excluded"]}
        assert excl_map["SP1033"]["category"] == "user_excluded"
        assert "hủy môn Đ1" in excl_map["SP1033"]["reason"]

        assert res["clusters"]
        top = res["clusters"][0]
        # SP1033 freed its slot so CO2017 A01 fits cleanly and SP1033 is absent from timetable
        day_codes = {it["code"] for items in top["day_schedule"].values() for it in items}
        assert "SP1033" not in day_codes
        assert "CO2017" in day_codes

        # Safe step order: HỦY MÔN Đ1 (SP1033) MUST come BEFORE ĐĂNG KÝ MỚI Đ2 (CO2017 A01)
        steps = top["steps"]
        drop_idx = next(
            i for i, s in enumerate(steps) if s["code"] == "SP1033" and s["action"] == "HỦY MÔN Đ1"
        )
        co_idx = next(
            i
            for i, s in enumerate(steps)
            if s["code"] == "CO2017" and s["action"] == "ĐĂNG KÝ MỚI Đ2"
        )
        assert drop_idx < co_idx
        assert steps[drop_idx]["from_group"] == "A01"
        assert steps[drop_idx]["to_group"] == ""
        assert steps[drop_idx]["name"] == "Kinh tế chính trị"
        assert steps[drop_idx]["credits"] == 2

        # 2. /api/plan/variants respects dropped D1 course and preserves HỦY MÔN Đ1 step
        var_req = Request(
            f"{base}/api/plan/variants",
            data=json.dumps(
                {
                    "rank": 1,
                    "base_selection_id": top["selection_id"],
                    "filter": drop_filter,
                    "max_variants": 8,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(var_req) as resp:
            assert resp.status == 200
            var_data = json.loads(resp.read().decode("utf-8"))
        assert var_data["variant_count"] >= 1
        for variant in var_data["variants"]:
            v_codes = {it["code"] for items in variant["day_schedule"].values() for it in items}
            assert "SP1033" not in v_codes
            assert any(
                s["code"] == "SP1033" and s["action"] == "HỦY MÔN Đ1" for s in variant["steps"]
            )

        # 3. Removing SP1033 from excluded_codes restores it as an active D1 course
        restore_filter = {
            "allowed_prefixes": ["A"],
            "min_credits": 3,
            "max_credits": 10,
            "max_workload": 5,
            "allow_d1_edits": False,
            "max_d1_edits": 0,
            "enforce_tctl_gate": False,
            "exclude_unmet_kn_specialty": False,
            "excluded_codes": [],
        }
        req_restore = Request(
            f"{base}/api/solve",
            data=json.dumps(restore_filter).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req_restore) as resp:
            assert resp.status == 200
            restored = json.loads(resp.read().decode("utf-8"))
        r_res = restored["result"]
        assert r_res["summary"]["d1_count"] == 1
        assert r_res["summary"]["d1_credits"] == 2
        assert r_res["d1_dropped"] == []
        assert any(d["code"] == "SP1033" for d in r_res["d1_courses"])

        # 4. _sanitize_dkmh_highlighter_payload preserves action == "drop_d1"
        sanitized = app_schemas._sanitize_dkmh_highlighter_payload(
            {
                "app": "bk-plan-dkmh-highlighter",
                "version": 1,
                "targets": [
                    {
                        "step": "Bước 1",
                        "action": "drop_d1",
                        "code": "SP1033",
                        "from_group": "A01",
                        "to_group": "",
                    }
                ],
            }
        )
        assert sanitized["targets"][0]["action"] == "drop_d1"
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_friend_match_solver_modes_and_variants(tmp_path: Path):
    from hcmut_planner.domain.text import norm_group_key as _norm_group_key

    assert _norm_group_key(" a01-a01 ") == "A01_A01"
    assert _norm_group_key("A01/A01") == "A01_A01"
    assert _norm_group_key("A01_A01") == "A01_A01"

    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        courses=(
            WorkspaceCourse(code="SP1033", name="Kinh tế chính trị", credits=2, mandatory_term=4),
            WorkspaceCourse(
                code="MT2013",
                name="Xác suất thống kê",
                credits=3,
                mandatory_term=3,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2017",
                name="Hệ điều hành",
                credits=3,
                mandatory_term=4,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="IM1023",
                name="Quản lý sản xuất",
                credits=3,
                mandatory_term=None,
                is_mandatory=False,
                canonical_category="free_elective",
            ),
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
        ),
        grades=(Grade(code="LA1003", letter="A", score=9.0, attempted=True),),
        registered_d1={"SP1033": "A01"},
        sections=(
            WorkspaceSection(
                code="SP1033",
                group="A01",
                registered=30,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=3, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="MT2013",
                group="A01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H2-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=10,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1023",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H3-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="LA1003",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=6, start=2, end=3, room="H1-202", campus="CS2"),),
            ),
        ),
    )

    friend_targets = [
        {"code": "co2017", "group": "a02"},
        {"code": "IM1023", "group": "A01"},
        {"code": "LA1003", "group": "A01"},  # already passed -> ineligible
        {"code": "XX9999", "group": "L01"},  # not in workspace -> ignored cleanly
    ]

    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(ws, save_cache=False)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        base_filter = {
            "allowed_prefixes": ["A"],
            "min_credits": 5,
            "max_credits": 8,
            "max_workload": 5,
            "allow_d1_edits": False,
            "max_d1_edits": 0,
            "enforce_tctl_gate": False,
            "exclude_unmet_kn_specialty": False,
        }

        def _post_json(path: str, payload: dict):
            req = Request(
                f"{base}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
                method="POST",
            )
            with urlopen(req) as resp:
                assert resp.status == 200
                return json.loads(resp.read().decode("utf-8"))

        # 1. Mode "off" does not attach friend_match and works cleanly
        off_res = _post_json(
            "/api/solve",
            {**base_filter, "friend_targets": friend_targets, "friend_match_mode": "off"},
        )["result"]
        assert off_res["clusters"]
        assert "friend_match" not in off_res["clusters"][0]

        # 2. Invalid friend_match_mode -> HTTP 400
        with pytest.raises(HTTPError) as exc_bad:
            urlopen(
                Request(
                    f"{base}/api/solve",
                    data=json.dumps({**base_filter, "friend_match_mode": "bogus"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
                    method="POST",
                )
            )
        assert exc_bad.value.code == 400

        # 3. important_first preserves mandatory overdue MT2013 over clashing elective IM1023,
        #    while still picking friend's exact group CO2017 A02!
        imp_res = _post_json(
            "/api/solve",
            {
                **base_filter,
                "friend_targets": friend_targets,
                "friend_match_mode": "important_first",
            },
        )["result"]
        imp_top = imp_res["clusters"][0]
        imp_steps = {s["code"]: s["to_group"] for s in imp_top["steps"]}
        assert "MT2013" in imp_steps
        assert "IM1023" not in imp_steps
        assert imp_steps.get("CO2017") == "A02"
        fm_imp = imp_top["friend_match"]
        assert fm_imp["mode"] == "important_first"
        assert fm_imp["total_targets"] == 4
        assert fm_imp["eligible_targets"] == 2
        assert fm_imp["matched_courses"] == 1
        assert fm_imp["matched_exact_groups"] == 1
        assert fm_imp["exact_group_codes"] == ["CO2017"]

        # 4. balanced returns accurate friend_match stats and matches CO2017 A02 cleanly
        bal_res = _post_json(
            "/api/solve",
            {
                **base_filter,
                "friend_targets": friend_targets,
                "friend_match_mode": "balanced",
            },
        )["result"]
        bal_top = bal_res["clusters"][0]
        bal_steps = {s["code"]: s["to_group"] for s in bal_top["steps"]}
        assert bal_steps.get("CO2017") == "A02"
        assert bal_top["friend_match"]["mode"] == "balanced"
        assert bal_top["friend_match"]["eligible_targets"] == 2
        assert bal_top["friend_match"]["matched_exact_groups"] >= 1

        # 5. max_match pulls in BOTH eligible friend courses & exact groups (CO2017 A02 + IM1023 A01)
        max_res = _post_json(
            "/api/solve",
            {
                **base_filter,
                "friend_targets": friend_targets,
                "friend_match_mode": "max_match",
            },
        )["result"]
        max_top = max_res["clusters"][0]
        max_steps = {s["code"]: s["to_group"] for s in max_top["steps"]}
        assert max_steps.get("CO2017") == "A02"
        assert max_steps.get("IM1023") == "A01"
        assert "LA1003" not in max_steps
        fm_max = max_top["friend_match"]
        assert fm_max["mode"] == "max_match"
        assert fm_max["matched_courses"] == 2
        assert fm_max["matched_exact_groups"] == 2
        assert set(fm_max["exact_group_codes"]) == {"CO2017", "IM1023"}

        # 6. /api/plan/variants ranks exact friend-group variant first and populates friend_match
        #    Solve with mode="off" first so primary rank=1 has CO2017 A01 (more open seats),
        #    then query variants with friend_targets=[CO2017 A02] -> variant #1 MUST be A02!
        prior = _post_json("/api/solve", {**base_filter, "friend_match_mode": "off"})["result"][
            "clusters"
        ][0]
        var_data = _post_json(
            "/api/plan/variants",
            {
                "rank": 1,
                "base_selection_id": prior["selection_id"],
                "filter": {
                    **base_filter,
                    "friend_targets": [{"code": "CO2017", "group": "A02"}],
                    "friend_match_mode": "balanced",
                },
                "max_variants": 12,
            },
        )
        assert var_data["variant_count"] >= 2
        v0 = var_data["variants"][0]
        v0_steps = {s["code"]: s["to_group"] for s in v0["steps"]}
        assert v0_steps.get("CO2017") == "A02"
        assert v0["friend_match"]["matched_exact_groups"] == 1
        assert all("friend_match" in v for v in var_data["variants"])
        for variant in var_data["variants"][:2]:
            calendar = _post_json(
                "/api/calendar/preview",
                {
                    "source": "plan",
                    "selection_id": variant["selection_id"],
                    "rank": 1,
                    "plan_scope": "full_semester",
                    "include_dkmh_window": False,
                },
            )
            expected = {
                (s["code"], s["group"]) for day in variant["day_schedule"].values() for s in day
            }
            assert {(e["code"], e["group"]) for e in calendar["events"]} == expected
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_shared_dkmh_cache_negative_swr_and_monhoc_id_skip(monkeypatch: pytest.MonkeyPatch):
    """Verify negative empty caching, SWR async single-flight refresh, and monhoc_id prefix skip."""
    cache = mybk_http_client._SingleFlightTTLCache(max_entries=32)

    # 1. Negative empty caching avoids repeated fetches for unoffered 0-section courses
    empty_calls = 0

    def _fetch_empty() -> list[str]:
        nonlocal empty_calls
        empty_calls += 1
        return []

    v1, hit1 = cache.get_or_fetch(
        ("course", "901", "CO9999"),
        _fetch_empty,
        ttl_seconds=90.0,
        negative_ttl_seconds=60.0,
    )
    v2, hit2 = cache.get_or_fetch(
        ("course", "901", "CO9999"),
        _fetch_empty,
        ttl_seconds=90.0,
        negative_ttl_seconds=60.0,
    )
    assert v1 == [] and hit1 is False
    assert v2 == [] and hit2 is True
    assert empty_calls == 1
    assert cache.stats()["negative_entries"] == 1

    # 2. SWR: stale hit served immediately + single-flight background refresh updates cache
    swr_calls = 0
    bg_started = threading.Event()
    bg_release = threading.Event()

    def _fetch_swr() -> list[str]:
        nonlocal swr_calls
        swr_calls += 1
        if swr_calls == 1:
            return ["v1_section"]
        bg_started.set()
        bg_release.wait(timeout=3.0)
        return ["v2_refreshed_section"]

    first_val, first_hit = cache.get_or_fetch(
        ("course", "901", "CO2017"),
        _fetch_swr,
        ttl_seconds=0.03,
        stale_ttl_seconds=30.0,
    )
    assert first_val == ["v1_section"] and first_hit is False
    time.sleep(0.05)

    # Two concurrent callers during stale window BOTH get stale immediately and trigger ONLY 1 bg refresh
    s1, sh1 = cache.get_or_fetch(
        ("course", "901", "CO2017"),
        _fetch_swr,
        ttl_seconds=60.0,
        stale_ttl_seconds=300.0,
    )
    assert bg_started.wait(timeout=2.0)
    s2, sh2 = cache.get_or_fetch(
        ("course", "901", "CO2017"),
        _fetch_swr,
        ttl_seconds=60.0,
        stale_ttl_seconds=300.0,
    )
    assert s1 == ["v1_section"] and sh1 is True
    assert s2 == ["v1_section"] and sh2 is True
    assert swr_calls == 2  # Single-flight: only 1 background refresh spawned!
    bg_release.set()

    deadline = time.monotonic() + 2.0
    refreshed_val = s1
    while time.monotonic() < deadline:
        refreshed_val, _ = cache.get_or_fetch(
            ("course", "901", "CO2017"),
            _fetch_swr,
            ttl_seconds=60.0,
            stale_ttl_seconds=300.0,
        )
        if refreshed_val == ["v2_refreshed_section"]:
            break
        time.sleep(0.02)
    assert refreshed_val == ["v2_refreshed_section"]
    assert cache.stats()["stale_hits"] >= 2

    # 3. Shared _SHARED_MONHOC_ID_CACHE skips searchMonHocDangKy.action on subsequent scans
    clear_shared_dkmh_cache()
    mybk_http_client._SHARED_MONHOC_ID_CACHE.put(
        ("monhoc_id", "555", "CO2017"), ("1001", "Hệ điều hành", 3), ttl_seconds=1800.0
    )
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )
    dot_html = (
        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
        "<td>HK262_D2 Đợt 2</td><td>12/12/2026 08:00 - 15/12/2026 17:00</td></tr></table>"
    )
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>18/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    search_calls: list[str] = []
    sec_calls: list[str] = []

    def _resp(url: str, body: str) -> Any:
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    class _MonHocSkipHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            parts = urlsplit(req.full_url)
            if parts.path == "/dkmh/dangKyMonHocForm.action":
                return _resp(req.full_url, form_html)
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(req.full_url, dot_html)
            if parts.path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _resp(req.full_url, "<div>ok</div>")
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                search_calls.append(req.data.decode("utf-8") if isinstance(req.data, bytes) else "")
                return _resp(req.full_url, "<table></table>")
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                sec_calls.append(req.data.decode("utf-8") if isinstance(req.data, bytes) else "")
                return _resp(req.full_url, sec_html)
            return _resp(req.full_url, "")

    ws_base = WorkspaceData(term="HK262", dot_dk_name="HK262_D2")
    prog = ScanProgress()
    state_ok = {"cookies": [{"name": "JSESSIONID", "value": "sid_ok"}], "origins": []}
    client = _ReadOnlyHttpClient(state_ok, prog=prog)
    client._opener = build_opener(
        HTTPCookieProcessor(client.jar),
        _ReadOnlyRedirectHandler(prog=prog),
        _MonHocSkipHandler(),
    )
    ws_refreshed = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017",),
        existing_workspace=ws_base,
        storage_state=state_ok,
        prog=prog,
        client=client,
    )
    assert search_calls == []  # Skipped completely via _SHARED_MONHOC_ID_CACHE!
    assert len(sec_calls) == 1 and "monHocId=1001" in sec_calls[0]
    assert any(s.code == "CO2017" and s.registered == 18 for s in ws_refreshed.sections)


def test_adaptive_3char_prefix_set_cover_and_4char_fallback(monkeypatch: pytest.MonkeyPatch):
    """Adaptive 3-char prefix merges >=2 distinct 4-char prefixes sharing code[:3] and falls back to 4-char if >=40 rows miss a code."""
    prefixes, expected = mybk_enrichment._build_adaptive_search_prefixes(
        ["CO2017", "CO2101", "CO2039", "SP1035", "MT1003", "MT1101", "PH1003", "PH1007"]
    )
    assert "CO2" in prefixes
    assert "MT1" in prefixes
    assert "SP10" in prefixes  # Only 1 code with SP1 -> stays 4-char!
    assert (
        "PH10" in prefixes
    )  # PH1003 & PH1007 share identical PH10 -> stays 4-char (same 1 req, zero noise)!
    assert sorted(expected["CO2"]) == ["CO2017", "CO2039", "CO2101"]

    # End-to-end truncated 3-char response (>=40 rows, missing CO2101) -> automatic CO21 4-char fallback!
    clear_shared_dkmh_cache()
    ctdt_rows = [
        {"mamonhoc": code, "tenmonhoc": f"Môn {code}", "sotc": 3, "diemchu": "", "diemso": ""}
        for code in ("CO2017", "CO2101", "SP1035", "AA1001", "AB1001", "AC1001", "AD1001", "AE1001")
    ]
    truncated_co2_rows = "".join(
        f"<tr onclick='getThongTinNhomLopMonHoc(this, {2000 + i})'><td>{i}</td>"
        f"<td>CO20{10 + i:02d}</td><td>Môn giả {i}</td><td>3</td></tr>"
        for i in range(42)
    )
    truncated_co2_html = f"<table>{truncated_co2_rows}</table>"
    fallback_co21_html = (
        "<table><tr onclick='getThongTinNhomLopMonHoc(this, 3101)'>"
        "<td>1</td><td>CO2101</td><td>Môn CO2101</td><td>3</td></tr></table>"
    )
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>12/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 3</td><td>2-4</td><td>H6-102</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    searched_msmh: list[str] = []

    def _resp(url: str, body: str, ctype: str = "text/html; charset=utf-8") -> Any:
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    orig_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state=None, *, prog=None, timeout=15.0, opener=None):
        c = orig_cls(storage_state=storage_state, prog=prog, timeout=timeout)

        class _TruncHandler(HTTPSHandler):
            def https_open(self, req: Request) -> Any:
                parts = urlsplit(req.full_url)
                body_str = (
                    req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
                )
                if parts.path == "/app/login":
                    return _resp(req.full_url, '<html><input id="hid_Token" value="tok"/></html>')
                if parts.path == "/api/v1/student/get-student-info":
                    return _resp(
                        req.full_url,
                        json.dumps({"code": "200", "data": {"id": 1, "code": "2550001"}}),
                        "application/json",
                    )
                if parts.path == "/api/share/ket-qua-hoc-tap/danh-sach-mon-hoc-ctdt/v2":
                    return _resp(
                        req.full_url,
                        json.dumps({"code": "200", "data": ctdt_rows}),
                        "application/json",
                    )
                if parts.path.startswith("/api/"):
                    return _resp(
                        req.full_url, json.dumps({"code": "200", "data": []}), "application/json"
                    )
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(
                        req.full_url,
                        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>HK262</td></tr></table>",
                    )
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    return _resp(
                        req.full_url,
                        "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\">"
                        "<td>HK262_D2</td></tr></table>",
                    )
                if parts.path in {
                    "/dkmh/ketQuaDangKyView.action",
                    "/dkmh/getLichDangKy.action",
                    "/dkmh/getDanhSachMonHocDangKy.action",
                    "/dkmh/getKetQuaDangKy.action",
                }:
                    return _resp(req.full_url, "<div>ok</div>")
                if parts.path == "/dkmh/searchMonHocDangKy.action":
                    msmh = parse_qs(body_str).get("msmh", [""])[0]
                    searched_msmh.append(msmh)
                    if msmh == "CO2":
                        return _resp(req.full_url, truncated_co2_html)
                    if msmh == "CO21":
                        return _resp(req.full_url, fallback_co21_html)
                    return _resp(req.full_url, "<table></table>")
                if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                    return _resp(req.full_url, sec_html)
                return _resp(req.full_url, "")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _TruncHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)
    ws = scan_mybk_readonly(
        mode="session",
        storage_state={"cookies": [{"name": "JSESSIONID", "value": "sid"}], "origins": []},
    )
    assert "CO2" in searched_msmh
    assert "CO21" in searched_msmh  # Triggered automatically by >=40-row truncation fallback!
    assert any(s.code == "CO2101" for s in ws.sections)
    assert any(s.code == "CO2017" for s in ws.sections)


def test_safe_pre_scrape_pruning_rules():
    """Pre-scrape pruning removes unsatisfied TQ/HT, locked 3xxx, and capstone <90 TCTL, never coreq/D1/only_codes."""
    courses = {
        "ZZ1005": WorkspaceCourse(code="ZZ1005", name="Nhập môn Chuyên ngành", credits=3),
        "ZZ2003": WorkspaceCourse(
            code="ZZ2003",
            name="Cấu trúc dữ liệu",
            credits=4,
            rules=(Rule(kind="prerequisite", code="ZZ1005"),),
        ),
        "ZZ2017": WorkspaceCourse(
            code="ZZ2017",
            name="Hệ điều hành",
            credits=3,
            rules=(Rule(kind="prior", code="ZZ2003"),),  # Unsatisfied prior -> MUST prune!
        ),
        "ZZ2039": WorkspaceCourse(
            code="ZZ2039",
            name="Lập trình nâng cao",
            credits=3,
            rules=(Rule(kind="corequisite", code="ZZ2003"),),  # Corequisite -> NEVER prune!
        ),
        "ZZ3005": WorkspaceCourse(
            code="ZZ3005",
            name="Nguyên lý ngôn ngữ lập trình",
            credits=4,  # 3xxx with projected_tctl < 50 -> MUST prune!
        ),
        "ZZ3093": WorkspaceCourse(
            code="ZZ3093",
            name="Mạng máy tính",
            credits=3,  # In registered_d1 -> NEVER prune even if 3xxx locked!
        ),
        "ZZ3099": WorkspaceCourse(
            code="ZZ3099",
            name="Môn đặc biệt",
            credits=3,
            rules=(
                Rule(kind="prerequisite", code="ZZ2003"),
            ),  # In protected only_codes -> NEVER prune!
        ),
        "ZZ2099": WorkspaceCourse(
            code="ZZ2099",
            name="Đồ án tốt nghiệp (ĐATN)",
            credits=4,  # Capstone with projected_tctl < 90 -> MUST prune!
        ),
    }
    ctdt_data = {
        "program_name": "Synthetic Test Program",
        "student_class": "ZZ2501",
        "earned_credits": 20,
        "gpa_4": 3.2,
        "gpa_10": 8.0,
        "courses": courses,
        "grades": {"ZZ1005": Grade(code="ZZ1005", letter="A", score=9.0)},
    }
    tkb_data = {
        "active_term": "HK261",
        "student_class": "ZZ2501",
        "active": ["ZZ1005"],
        "active_courses": {},
        "detected_prefix": "A",
        "tkb_rows": [],
    }
    enriched = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_data,
        tkb_data=tkb_data,
        registered_d1={"ZZ3093": "A01"},
        enrichment={},
        protected_codes=("ZZ3099",),
    )
    wanted = enriched["wanted_codes"]
    assert "ZZ2003" in wanted  # Prereq ZZ1005 is earned -> kept
    assert "ZZ2017" not in wanted  # Unsatisfied prior ZZ2003 -> pruned
    assert "ZZ2039" in wanted  # Corequisite -> NEVER pruned!
    assert "ZZ3005" not in wanted  # 3xxx locked (<50 TCTL) -> pruned
    assert "ZZ3093" in wanted  # In registered_d1 -> NEVER pruned!
    assert "ZZ3099" in wanted  # In protected only_codes -> NEVER pruned!
    assert "ZZ2099" not in wanted  # Capstone/ĐATN (<90 TCTL) -> pruned
    assert enriched["pruned_count"] >= 3


def test_aimd_controller_transient_429_503_retry_and_partial_degradation(
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify AIMD backoff/recovery, _post_with_retry on 429/503, and Stage-5 graceful partial degradation."""
    # 1. AIMD controller halves limit on congestion and recovers +1 after consecutive successes
    slept: list[float] = []
    aimd = mybk_http_client._AimdConcurrencyController(
        initial_limit=4,
        min_limit=1,
        max_limit=4,
        recover_after=3,
        base_cooldown=0.0,
        sleep_fn=slept.append,
    )
    assert aimd.current_limit == 4
    assert aimd.on_congestion(cooldown_seconds=0.0) == 2
    assert aimd.congestion_count == 1
    assert aimd.on_congestion(cooldown_seconds=0.0) == 1
    for _ in range(3):
        aimd.on_success()
    assert aimd.current_limit == 2
    for _ in range(3):
        aimd.on_success()
    assert aimd.current_limit == 3

    # 2. _post_with_retry retries transient 429 & 503 with jittered backoff and succeeds
    attempts = 0
    retry_sleeps: list[float] = []
    state_ok = {"cookies": [{"name": "JSESSIONID", "value": "sid"}], "origins": []}
    client = _ReadOnlyHttpClient(state_ok)

    class _TransientHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise HTTPError(req.full_url, 429, "Too Many Requests", HTTPMessage(), None)
            if attempts == 2:
                raise HTTPError(req.full_url, 503, "Service Unavailable", HTTPMessage(), None)
            hdrs = HTTPMessage()
            hdrs["Content-Type"] = "text/html; charset=utf-8"
            r = addinfourl(
                io.BytesIO(b"<table>ok_after_retry</table>"), hdrs, req.full_url, code=200
            )
            r.msg = "OK"
            return r

    client._opener = build_opener(HTTPCookieProcessor(client.jar), _TransientHandler())
    aimd2 = mybk_http_client._AimdConcurrencyController(
        initial_limit=4, min_limit=1, max_limit=4, base_cooldown=0.0, sleep_fn=retry_sleeps.append
    )
    _, post_retry = mybk_http_client._make_dkmh_http_caller(
        client,
        {"hk_id": "710", "dot_id": "901"},
        aimd=aimd2,
        max_transient_retries=2,
        backoff_base=0.01,
        sleep_fn=retry_sleeps.append,
    )
    html_ok = post_retry("searchMonHocDangKy.action", {"msmh": "CO20"})
    assert "ok_after_retry" in html_ok
    assert attempts == 3
    assert len(retry_sleeps) == 2
    assert aimd2.congestion_count == 2
    assert aimd2.current_limit == 1

    # 3. Stage 5 graceful partial degradation: 1 slow/503 course recorded in partial_failed_codes, scan succeeds!
    clear_shared_dkmh_cache()
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    sec_html = (
        '<table class="gridTable">'
        "<tr><td>A01</td><td>10/40</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 2</td><td>2-4</td><td>H6-201</td><td>CS2</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1001)'><td>1</td><td>CO2017</td><td>Hệ điều hành</td><td>3</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1002)'><td>2</td><td>CO2039</td><td>Lập trình nâng cao</td><td>3</td></tr>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1003)'><td>3</td><td>CO2013</td><td>Hệ CSDL</td><td>4</td></tr>"
        "</table>"
    )

    def _resp(url: str, body: str) -> Any:
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=200)
        r.msg = "OK"
        return r

    class _PartialFailHandler(HTTPSHandler):
        def https_open(self, req: Request) -> Any:
            parts = urlsplit(req.full_url)
            body_str = (
                req.data.decode("utf-8", errors="ignore") if isinstance(req.data, bytes) else ""
            )
            if parts.path == "/dkmh/dangKyMonHocForm.action":
                return _resp(
                    req.full_url,
                    "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>HK262</td></tr></table>",
                )
            if parts.path == "/dkmh/getDanhSachDotDK.action":
                return _resp(
                    req.full_url,
                    "<table><tr onclick=\"getLichDangKyByDotDKId(this, 901, 555, false, '')\"><td>HK262_D2</td></tr></table>",
                )
            if parts.path in {
                "/dkmh/ketQuaDangKyView.action",
                "/dkmh/getLichDangKy.action",
                "/dkmh/getDanhSachMonHocDangKy.action",
                "/dkmh/getKetQuaDangKy.action",
            }:
                return _resp(req.full_url, "<div>ok</div>")
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                return _resp(req.full_url, search_html)
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=1002" in body_str:
                    raise HTTPError(req.full_url, 503, "Slow course", HTTPMessage(), None)
                return _resp(req.full_url, sec_html)
            return _resp(req.full_url, "")

    prog_p = ScanProgress()
    c_partial = _ReadOnlyHttpClient(state_ok, prog=prog_p)
    c_partial._opener = build_opener(
        HTTPCookieProcessor(c_partial.jar),
        _ReadOnlyRedirectHandler(prog=prog_p),
        _PartialFailHandler(),
    )
    ws_part = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017", "CO2039", "CO2013"),
        existing_workspace=WorkspaceData(term="HK262", dot_dk_name="HK262_D2"),
        storage_state=state_ok,
        prog=prog_p,
        client=c_partial,
    )
    assert prog_p.partial_failed_codes == ["CO2039"]
    codes_refreshed = {s.code for s in ws_part.sections}
    assert {"CO2017", "CO2013"} <= codes_refreshed
    assert "CO2039" not in codes_refreshed
    assert any("CO2039" in note for note in ws_part.scan_audit.notes)


def test_webapp_queue_decoupled_before_solve_busy_slots_and_sse_events(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Verify FifoScanQueue releases before CP-SAT solve, custom_busy_slots applied, and SSE /api/scan/events streams."""
    solve_entered = threading.Event()
    solve_release = threading.Event()
    queue_active_during_solve: list[int] = []

    orig_solve = app_workspace_store.solve_interactive

    def _slow_solve(ws: WorkspaceData, flt: InteractiveFilter, **kwargs: Any) -> dict[str, Any]:
        if st.scan_queue is not None:
            queue_active_during_solve.append(st.scan_queue.stats()["active_scans"])
        solve_entered.set()
        solve_release.wait(timeout=5.0)
        return orig_solve(ws, flt, **kwargs)

    def _fast_scan(**kwargs: Any) -> WorkspaceData:
        cb = kwargs.get("progress_cb")
        if cb is not None:
            cb(
                ScanProgress(
                    stage="dkmh_sections",
                    percent=80,
                    message="Đang quét lớp...",
                    partial_failed_codes=["CO9999"],
                )
            )
        return _sample_hk262_workspace()

    monkeypatch.setattr(app_workspace_store, "solve_interactive", _slow_solve)
    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fast_scan)

    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.scan_queue = app_queues.FifoScanQueue(max_concurrent=1, max_queued=4)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        # 1. Idle SSE returns headers + immediate event: status JSON and closes cleanly
        with urlopen(f"{base}/api/scan/events", timeout=5) as resp_idle:
            ct = resp_idle.headers.get("Content-Type", "")
            xab = resp_idle.headers.get("X-Accel-Buffering", "")
            cc = resp_idle.headers.get("Cache-Control", "")
            body_idle = resp_idle.read().decode("utf-8")
        assert "text/event-stream" in ct
        assert xab == "no"
        assert "no-cache" in cc
        assert "event: status" in body_idle
        data_line = next(ln for ln in body_idle.splitlines() if ln.startswith("data: "))
        idle_ev = json.loads(data_line.removeprefix("data: "))
        assert idle_ev["scan"]["status"] == "idle"
        assert idle_ev["scan"]["partial_failed_codes"] == []

        # 2. Start scan with custom_busy_slots -> queue releases BEFORE CP-SAT solve!
        req_start = Request(
            f"{base}/api/scan/start",
            data=json.dumps(
                {
                    "mode": "credentials",
                    "username": "sv_sse",
                    "password": "pw_sse",
                    "custom_busy_slots": [{"day": 2, "start_period": 2, "end_period": 4}],
                }
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-CSRF-Token": st.csrf_token,
            },
            method="POST",
        )
        with urlopen(req_start, timeout=5) as resp_start:
            assert resp_start.status == 202

        assert solve_entered.wait(timeout=5.0)
        # Queue slot MUST already be released (active_scans == 0) while CP-SAT solve is running!
        assert queue_active_during_solve == [0]
        assert st.scan_queue.stats()["active_scans"] == 0

        # 3. Connect to SSE while solving, then release solve -> receives live solving + done events!
        sse_events: list[dict[str, Any]] = []

        def _consume_sse() -> None:
            with urlopen(f"{base}/api/scan/events", timeout=8) as resp_ev:
                assert "text/event-stream" in resp_ev.headers.get("Content-Type", "")
                assert resp_ev.headers.get("X-Accel-Buffering") == "no"
                for raw_ln in resp_ev:
                    ln = raw_ln.decode("utf-8").strip()
                    if ln.startswith("data: "):
                        sse_events.append(json.loads(ln.removeprefix("data: ")))

        sse_thread = threading.Thread(target=_consume_sse, daemon=True)
        sse_thread.start()
        time.sleep(0.08)
        solve_release.set()
        sse_thread.join(timeout=5.0)

        assert not sse_thread.is_alive()
        assert sse_events
        assert sse_events[-1]["scan"]["status"] == "done"
        assert sse_events[-1]["scan"]["partial_failed_codes"] == ["CO9999"]
        assert sse_events[-1]["has_workspace"] is True

        # 4. Verify custom_busy_slots from POST /api/scan/start was applied to initial InteractiveFilter!
        with st.lock:
            applied_busy = st.last_filter.custom_busy_slots
        assert len(applied_busy) == 1
        assert (applied_busy[0].day, applied_busy[0].start_period, applied_busy[0].end_period) == (
            2,
            2,
            4,
        )
    finally:
        solve_release.set()
        server.shutdown()
        th.join()
        server.server_close()


def test_webapp_per_session_ctdt_tkb_ram_cache_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Per-session CTĐT/TKB RAM cache reuses on warm rescan for same user and invalidates on logout or user switch."""
    seen_cached_args: list[object] = []

    def _stub_scan(**kwargs: Any) -> WorkspaceData:
        seen_cached_args.append(kwargs.get("cached_ctdt_tkb"))
        out_box = kwargs.get("ctdt_tkb_out")
        if isinstance(out_box, dict) and kwargs.get("cached_ctdt_tkb") is None:
            out_box["ctdt_data"] = {
                "courses": {"CO2017": WorkspaceCourse(code="CO2017", name="OS", credits=3)},
                "grades": {},
            }
            out_box["tkb_data"] = {
                "tkb_rows": [],
                "active": [],
                "active_term": "HK261",
                "active_courses": {},
            }
            out_box["diag_note"] = "fresh"
        sess_out = kwargs.get("session_out")
        if isinstance(sess_out, dict):
            sess_out["cookies"] = [{"name": "JSESSIONID", "value": "sid_1"}]
            sess_out["origins"] = []
        return _sample_hk262_workspace()

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _stub_scan)

    st = app_state.AppState(root_dir=tmp_path)

    def _wait_done() -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with st.lock:
                if st.scan_status in {"done", "error"}:
                    assert st.scan_status == "done", st.scan_error
                    return
            time.sleep(0.02)
        raise AssertionError("scan did not finish in time")

    # 1. Cold credentials scan for alice -> cache miss, populates private per-session RAM cache
    st.start_scan(mode="credentials", username="alice@hcmut.edu.vn", password="pw")
    _wait_done()
    assert seen_cached_args[-1] is None

    # 2. Warm session rescan for same user -> cache HIT!
    st.start_scan(mode="session")
    _wait_done()
    assert seen_cached_args[-1] is not None

    # 3. Switch user to bob -> cache invalidated immediately!
    st.start_scan(mode="credentials", username="bob", password="pw")
    _wait_done()
    assert seen_cached_args[-1] is None

    # 4. Logout clears private RAM cache
    st.logout_mybk()
    st.start_scan(mode="credentials", username="bob", password="pw")
    _wait_done()
    assert seen_cached_args[-1] is None


def test_seat_loss_backup_blocked_sections_and_min_diff_anchor(tmp_path: Path):
    """Seat-loss backup excludes blocked (code, group), overrides stale lock, and ranks min-diff #1 on solve & variants."""
    courses = (
        WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
        WorkspaceCourse(code="MT2013", name="Xác suất thống kê", credits=4, mandatory_term=4),
        WorkspaceCourse(code="IM1023", name="Quản lý sản xuất", credits=3, mandatory_term=4),
    )
    sections = (
        # D1 course CO2017 has A01 (original D1) and A02 (alternate)
        WorkspaceSection(
            code="CO2017",
            group="A01",
            registered=38,
            capacity=40,
            slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
        ),
        WorkspaceSection(
            code="CO2017",
            group="A02",
            registered=15,
            capacity=40,
            slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-202", campus="CS2"),),
        ),
        # CO2039 has A01 (becomes full/blocked!) and A02 (open backup) and A03 (open alt)
        WorkspaceSection(
            code="CO2039",
            group="A01",
            registered=39,
            capacity=40,
            slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-301", campus="CS2"),),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A02",
            registered=10,
            capacity=40,
            slots=(WorkspaceSlot(day=4, start=7, end=9, room="H6-302", campus="CS2"),),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A03",
            registered=8,
            capacity=40,
            slots=(WorkspaceSlot(day=6, start=2, end=4, room="H6-303", campus="CS2"),),
        ),
        # MT2013 has A01 (anchored exact group!) and A02 (different day)
        WorkspaceSection(
            code="MT2013",
            group="A01",
            registered=20,
            capacity=60,
            slots=(WorkspaceSlot(day=5, start=2, end=5, room="H1-101", campus="CS2"),),
        ),
        WorkspaceSection(
            code="MT2013",
            group="A02",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=6, start=7, end=10, room="H1-102", campus="CS2"),),
        ),
        # IM1023 has A01 (alternative non-anchor course)
        WorkspaceSection(
            code="IM1023",
            group="A01",
            registered=12,
            capacity=50,
            slots=(WorkspaceSlot(day=7, start=2, end=4, room="H2-201", campus="CS2"),),
        ),
    )
    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        program_name="Khoa học Máy tính",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=courses,
        registered_d1={"CO2017": "A01"},
        sections=sections,
    )

    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(ws, save_cache=False)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _post_json(path: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = Request(
            f"{base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req, timeout=10) as resp:
            assert resp.status == 200
            return json.loads(resp.read().decode("utf-8"))

    try:
        # Anchor original plan: CO2017 A01 + CO2039 A01 + MT2013 A01 (10 credits)
        anchor = [
            {"code": "CO2017", "group": "A01"},
            {"code": "CO2039", "group": "A01"},
            {"code": "MT2013", "group": "A01"},
        ]
        # CO2039 A01 just filled up! Even if CO2039 was previously locked to A01, blocking (CO2039, A01)
        # MUST ignore that stale lock, pick CO2039 A02/A03, and keep CO2017 A01 + MT2013 A01 intact (diff_count == 1)!
        backup_flt = {
            "min_credits": 9,
            "max_credits": 10,
            "allowed_prefixes": ["A"],
            "allow_d1_edits": True,
            "max_d1_edits": 1,
            "max_workload": 5,
            "exclude_projects": False,
            "locked_groups": {"CO2039": "A01"},
            "blocked_sections": [{"code": "CO2039", "group": "A01"}],
            "anchor_plan_courses": anchor,
        }
        solve_res = _post_json("/api/solve", backup_flt)["result"]
        assert solve_res["clusters"]
        top = solve_res["clusters"][0]
        top_steps = {s["code"]: s["to_group"] for s in top["steps"] if s["action"] != "HỦY MÔN Đ1"}
        assert top_steps.get("CO2017") == "A01"
        assert top_steps.get("MT2013") == "A01"
        assert top_steps.get("CO2039") in {"A02", "A03"}
        assert top_steps.get("CO2039") != "A01"

        ad = top["anchor_diff"]
        assert ad["anchor_total"] == 3
        assert ad["kept_courses"] == 3
        assert ad["kept_exact_groups"] == 2
        assert ad["diff_count"] == 1
        assert ad["dropped_courses"] == []
        assert ad["replaced_courses"] == []
        assert len(ad["swapped_groups"]) == 1
        assert ad["swapped_groups"][0]["code"] == "CO2039"
        assert ad["swapped_groups"][0]["from_group"] == "A01"
        assert ad["swapped_groups"][0]["to_group"] in {"A02", "A03"}

        # Clusters must be sorted with min diff_count first
        diffs_order = [cl["anchor_diff"]["diff_count"] for cl in solve_res["clusters"]]
        assert diffs_order[0] == min(diffs_order)

        # /api/plan/variants also populates anchor_diff and ranks minimum-diff variant #1 (keeping MT2013 A01!)
        var_data = _post_json(
            "/api/plan/variants",
            {
                "rank": 1,
                "base_selection_id": top["selection_id"],
                "filter": backup_flt,
                "max_variants": 12,
            },
        )
        assert var_data["variant_count"] >= 2
        v0 = var_data["variants"][0]
        assert "anchor_diff" in v0
        assert v0["anchor_diff"]["diff_count"] == 1
        assert v0["anchor_diff"]["kept_exact_groups"] == 2
        v0_steps = {s["code"]: s["to_group"] for s in v0["steps"] if s["action"] != "HỦY MÔN Đ1"}
        assert v0_steps.get("MT2013") == "A01"
        assert all("anchor_diff" in v for v in var_data["variants"])

        # Also verify blocking a D1 original group (CO2017 A01) swaps cleanly to CO2017 A02 even when allow_d1_edits=False!
        d1_block_res = _post_json(
            "/api/solve",
            {
                **backup_flt,
                "allow_d1_edits": False,
                "locked_groups": {},
                "blocked_sections": [{"code": "CO2017", "group": "A01"}],
            },
        )["result"]
        assert d1_block_res["clusters"]
        d1_top_steps = {
            s["code"]: s["to_group"]
            for s in d1_block_res["clusters"][0]["steps"]
            if s["action"] != "HỦY MÔN Đ1"
        }
        assert d1_top_steps.get("CO2017") == "A02"
    finally:
        server.shutdown()
        th.join()
        server.server_close()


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


def test_mybk_monitor_health_states_and_challenge_backoff():
    """Verify all 5 MyBK monitor states (UP, SLOW, DKMH_OK_SSO_DOWN, DOWN, CHALLENGE) and backoff."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DEFAULT_PEAK_END,
        DEFAULT_PEAK_START,
        DKMH_PROBE_URL,
        VN_TZ,
        ProbeResult,
        classify_body,
        compute_next_interval_seconds,
        parse_vn_datetime,
        run_two_stage_probe,
    )

    assert classify_body("<html>cf-turnstile challenge</html>") == "CHALLENGE"
    assert classify_body("<html>503 Service Unavailable</html>") == "SERVER_ERROR"
    assert classify_body("<html>OK</html>") == "CLEAN"

    sso_loc = "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action"

    # 1. UP (DKMH 302->SSO + SSO 200 <= 5000ms)
    ev_up = run_two_stage_probe(
        probe_fn=lambda url, _t: (
            ProbeResult(True, 302, 180, location=sso_loc)
            if url == DKMH_PROBE_URL
            else ProbeResult(True, 200, 240)
        )
    )
    assert ev_up.status == "UP"
    assert ev_up.latency_ms == 240
    assert ev_up.dkmh["ok"] is True and ev_up.sso["ok"] is True

    # 2. SLOW (both clean, max latency > 5000ms)
    ev_slow = run_two_stage_probe(
        probe_fn=lambda url, _t: (
            ProbeResult(True, 302, 5400, location=sso_loc)
            if url == DKMH_PROBE_URL
            else ProbeResult(True, 200, 420)
        )
    )
    assert ev_slow.status == "SLOW"
    assert ev_slow.latency_ms == 5400

    # 3. DKMH_OK_SSO_DOWN (DKMH clean 302, SSO 503)
    ev_sso_down = run_two_stage_probe(
        probe_fn=lambda url, _t: (
            ProbeResult(True, 302, 210, location=sso_loc)
            if url == DKMH_PROBE_URL
            else ProbeResult(True, 503, 900, body_class="SERVER_ERROR")
        )
    )
    assert ev_sso_down.status == "DKMH_OK_SSO_DOWN"
    assert ev_sso_down.dkmh["ok"] is True and ev_sso_down.sso["ok"] is False

    # 4. DOWN (DKMH timeout, 502, or maintenance redirect)
    ev_down_to = run_two_stage_probe(
        probe_fn=lambda _url, _t: ProbeResult(
            False, 0, 10000, body_class="ERROR", error="Timeout after 10s"
        )
    )
    assert ev_down_to.status == "DOWN"
    assert ev_down_to.dkmh["ok"] is False

    ev_down_maint = run_two_stage_probe(
        probe_fn=lambda _url, _t: ProbeResult(
            True, 302, 120, location="https://mybk.hcmut.edu.vn/maintenance.html"
        )
    )
    assert ev_down_maint.status == "DOWN"

    # 5. CHALLENGE (HTTP 429 or Turnstile signature) + exponential backoff capped at 240s
    ev_chal = run_two_stage_probe(
        probe_fn=lambda _url, _t: ProbeResult(True, 429, 150, body_class="CHALLENGE")
    )
    assert ev_chal.status == "CHALLENGE"

    p_start = parse_vn_datetime(DEFAULT_PEAK_START, DEFAULT_PEAK_START)
    p_end = parse_vn_datetime(DEFAULT_PEAK_END, DEFAULT_PEAK_END)
    now_peak = datetime(2026, 12, 8, 10, 5, 0, tzinfo=VN_TZ)
    d1, m1 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 1, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    d2, m2 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 2, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    d3, m3 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 3, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    d5, m5 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 5, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    assert (d1, m1) == (30.0, "backoff")
    assert (d2, m2) == (60.0, "backoff")
    assert (d3, m3) == (120.0, "backoff")
    assert (d5, m5) == (240.0, "backoff")


def test_mybk_monitor_utc7_schedule_cadence_and_peak_wake():
    """Verify baseline 120-180s clamped cleanly to 09:00:00+07:00 peak_start and peak 15-25s inside window."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DEFAULT_PEAK_END,
        DEFAULT_PEAK_START,
        VN_TZ,
        compute_next_interval_seconds,
        parse_vn_datetime,
    )

    p_start = parse_vn_datetime(DEFAULT_PEAK_START, DEFAULT_PEAK_START)
    p_end = parse_vn_datetime(DEFAULT_PEAK_END, DEFAULT_PEAK_END)

    # Far before peak -> baseline 120..180s
    d_early, m_early = compute_next_interval_seconds(
        datetime(2026, 12, 7, 23, 0, 0, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda lo, hi: (lo + hi) / 2.0,
    )
    assert m_early == "baseline" and 120.0 <= d_early <= 180.0

    # 45 seconds before peak_start (08:59:15+07:00) -> clamped to wake right at 09:00:00+07:00!
    d_clamp, m_clamp = compute_next_interval_seconds(
        datetime(2026, 12, 8, 8, 59, 15, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda _lo, hi: hi,
    )
    assert m_clamp == "baseline"
    assert d_clamp == pytest.approx(45.0)

    # Inside peak window (09:00..15/12 15:00) -> peak 15..25s (hard floor >= 10s)
    d_peak, m_peak = compute_next_interval_seconds(
        datetime(2026, 12, 8, 9, 0, 0, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda lo, hi: (lo + hi) / 2.0,
    )
    assert m_peak == "peak" and 15.0 <= d_peak <= 25.0

    # After peak_end -> baseline 120..180s
    d_after, m_after = compute_next_interval_seconds(
        datetime(2026, 12, 16, 10, 0, 0, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda lo, _hi: lo,
    )
    assert m_after == "baseline" and d_after == 120.0


def test_mybk_monitor_check_now_cooldown_single_inflight_and_discord_antispam():
    """Verify 12s check-now cooldown, single-in-flight mutex, Discord transition-only anti-spam, zero secret leak."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DKMH_PROBE_URL,
        VN_TZ,
        ProbeResult,
    )
    from hcmut_planner.mybk.monitor import MybkHealthMonitor

    fake_mono = [100.0]
    probe_state = ["UP"]
    probe_entered = threading.Event()
    probe_release = threading.Event()
    block_probe = [False]
    probe_calls = [0]
    discord_sent: list[tuple[str, dict[str, Any]]] = []
    secret_hook = "https://discord.com/api/webhooks/123456789012345678/SecretTokenABC987654321"

    def _fake_probe(url: str, _timeout: float) -> ProbeResult:
        if url == DKMH_PROBE_URL:
            probe_calls[0] += 1
            if block_probe[0]:
                probe_entered.set()
                probe_release.wait(timeout=3.0)
            if probe_state[0] == "DOWN":
                return ProbeResult(False, 0, 10000, body_class="ERROR", error="Timeout")
            return ProbeResult(
                True,
                302,
                160,
                location="https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
            )
        return ProbeResult(True, 200, 190)

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        discord_webhook_url=secret_hook,
        discord_mention="@here",
        probe_fn=_fake_probe,
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: discord_sent.append((url, payload)) or True,
    )

    # 1. Initial check-now succeeds: INIT -> UP fires Discord WITH mention; zero webhook leak in snapshot!
    ok1, retry1, snap1 = mon.trigger_check_now()
    assert ok1 is True and retry1 == 0
    assert snap1["status"] == "UP"
    assert snap1["discord_configured"] is True
    assert "SecretTokenABC" not in json.dumps(snap1)
    assert len(discord_sent) == 1
    assert discord_sent[0][1].get("content") == "@here"

    # 2. Immediate repeat within 12s cooldown is rejected cleanly without running a probe
    fake_mono[0] += 5.0
    ok2, retry2, _snap2 = mon.trigger_check_now()
    assert ok2 is False and retry2 == 7
    assert probe_calls[0] == 1

    # 3. After 12s, UP -> UP does NOT spam Discord!
    fake_mono[0] += 10.0
    ok3, retry3, _snap3 = mon.trigger_check_now()
    assert ok3 is True and retry3 == 0
    assert probe_calls[0] == 2
    assert len(discord_sent) == 1  # Anti-spam: no duplicate UP embed!

    # 4. Transition UP -> DOWN sends Discord WITHOUT mention; DOWN -> UP recovery sends WITH mention!
    fake_mono[0] += 15.0
    probe_state[0] = "DOWN"
    ok4, _, snap4 = mon.trigger_check_now()
    assert ok4 is True and snap4["status"] == "DOWN"
    assert len(discord_sent) == 2
    assert "content" not in discord_sent[1][1]

    fake_mono[0] += 15.0
    probe_state[0] = "UP"
    ok5, _, snap5 = mon.trigger_check_now()
    assert ok5 is True and snap5["status"] == "UP"
    assert len(discord_sent) == 3
    assert discord_sent[2][1].get("content") == "@here"

    # 5. Concurrent single-in-flight protection: 2nd caller while 1st is blocked coalesces cleanly!
    fake_mono[0] += 15.0
    block_probe[0] = True
    t1_res: list[tuple[bool, int]] = []

    def _run_t1() -> None:
        a, r, _ = mon.trigger_check_now()
        t1_res.append((a, r))

    t1 = threading.Thread(target=_run_t1, daemon=True)
    t1.start()
    assert probe_entered.wait(timeout=2.0)
    ok_conc, retry_conc, snap_conc = mon.trigger_check_now()
    assert ok_conc is False and retry_conc >= 1
    assert snap_conc["probe_in_flight"] is True
    probe_release.set()
    t1.join(timeout=2.0)
    assert t1_res == [(True, 0)]


def test_webapp_monitor_http_status_check_now_and_sse_events(tmp_path: Path):
    """Verify GET /api/monitor/status, POST /api/monitor/check-now, and SSE GET /api/monitor/events."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DKMH_PROBE_URL,
        VN_TZ,
        ProbeResult,
    )
    from hcmut_planner.mybk.monitor import MybkHealthMonitor

    secret_hook = "https://discord.com/api/webhooks/999888777666555444/SuperSecretTokenXYZ"

    def _fast_probe(url: str, _t: float) -> ProbeResult:
        if url == DKMH_PROBE_URL:
            return ProbeResult(
                True,
                302,
                210,
                location="https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
            )
        return ProbeResult(True, 200, 185)

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        discord_webhook_url=secret_hook,
        probe_fn=_fast_probe,
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        discord_sender=lambda _u, _p: True,
    )

    server, st = create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        monitor=mon,
        start_monitor=False,
    )
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        # 1. GET /api/monitor/status (public, no-store, zero secret leak)
        with urlopen(f"{base}/api/monitor/status", timeout=5) as resp:
            assert resp.status == 200
            assert "no-store" in (resp.headers.get("Cache-Control") or "")
            raw_text = resp.read().decode("utf-8")
        assert "SuperSecretTokenXYZ" not in raw_text
        data_st = json.loads(raw_text)
        assert data_st["ok"] is True
        assert data_st["monitor"]["status"] == "INIT"
        assert data_st["monitor"]["discord_configured"] is True

        # 2. POST /api/monitor/check-now triggers immediate check; repeat hits 12s cooldown
        req_check = Request(
            f"{base}/api/monitor/check-now",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req_check, timeout=5) as resp:
            assert resp.status == 200
            d1 = json.loads(resp.read().decode("utf-8"))
        assert d1["ok"] is True and d1["accepted"] is True and d1["retry_after_s"] == 0
        assert d1["monitor"]["status"] == "UP"
        assert d1["monitor"]["latency_ms"] == 210
        assert len(d1["monitor"]["history"]) == 1

        req_check2 = Request(
            f"{base}/api/monitor/check-now",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req_check2, timeout=5) as resp:
            d2 = json.loads(resp.read().decode("utf-8"))
        assert d2["ok"] is True and d2["accepted"] is False and d2["retry_after_s"] >= 1

        # 3. GET /api/monitor/events returns SSE headers + immediate event: monitor JSON payload
        with urlopen(f"{base}/api/monitor/events", timeout=5) as resp_ev:
            assert resp_ev.status == 200
            assert "text/event-stream" in (resp_ev.headers.get("Content-Type") or "")
            assert resp_ev.headers.get("X-Accel-Buffering") == "no"
            assert "no-cache" in (resp_ev.headers.get("Cache-Control") or "")
            sse_body = resp_ev.read().decode("utf-8")
        assert "event: monitor" in sse_body
        data_line = next(ln for ln in sse_body.splitlines() if ln.startswith("data: "))
        ev_payload = json.loads(data_line.removeprefix("data: "))
        assert ev_payload["status"] == "UP"
        assert "SuperSecretTokenXYZ" not in sse_body
    finally:
        mon.stop()
        server.shutdown()
        th.join()
        server.server_close()


def test_neutral_filter_defaults_and_ui_contract(tmp_path: Path):
    """Default filters stay neutral across majors (all tracks, workload <= 5, prefer_new)."""
    # 1. InteractiveFilter dataclass defaults
    flt_default = InteractiveFilter()
    assert flt_default.focus_track == "all"
    assert flt_default.max_workload == 5
    assert flt_default.tier2_mode == "prefer_new"

    # 2. Legacy allow_retake=False still behaves as new_only with default tier2_mode="prefer_new"
    ws_khmt = _sample_hk262_workspace()
    res_no_retake = solve_interactive(
        ws_khmt,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            allow_retake=False,
        ),
    )
    assert res_no_retake["clusters"]
    assert all(not cl["has_retake"] for cl in res_no_retake["clusters"])

    # 3. Loading KHMT workspace (with CO3029/CO3135) must NOT bias to Data & AI or workload 3
    st_khmt = app_state.AppState(root_dir=tmp_path / "khmt")
    res_khmt = st_khmt.load_workspace(ws_khmt, save_cache=False)
    assert st_khmt.last_filter.focus_track == "all"
    assert st_khmt.last_filter.max_workload == 5
    assert st_khmt.last_filter.tier2_mode == "prefer_new"
    assert res_khmt["term_policy"]["default_min_credits"] == st_khmt.last_filter.min_credits == 14
    assert res_khmt["term_policy"]["default_max_credits"] == st_khmt.last_filter.max_credits == 18
    assert res_khmt["clusters"]
    sp_khmt = res_khmt["student_profile"]
    assert sp_khmt["inferred_focus_track"] == "all"
    all_presets_khmt = [sp_khmt["recommended_preset"], *sp_khmt["alternative_presets"]]
    for preset in all_presets_khmt:
        if preset["id"] == "balanced_progress":
            assert preset["filter_patch"]["max_workload"] == 5
            assert preset["filter_patch"]["tier2_mode"] == "prefer_new"

    # 4. Demo & non-KHMT workspaces share the exact same neutral defaults
    for slug, ws_other in (
        ("demo", app_state._load_demo_workspace()),
        ("ck", build_demo_workspace_for_program("ck__ky_thuat_co_khi__2024", target_semester=4)),
    ):
        st_other = app_state.AppState(root_dir=tmp_path / slug)
        res_other = st_other.load_workspace(ws_other, save_cache=False)
        assert st_other.last_filter.focus_track == "all"
        assert st_other.last_filter.max_workload == 5
        assert st_other.last_filter.tier2_mode == "prefer_new"
        assert res_other["clusters"]

    # 5. Frontend HTML/JS default contracts match backend
    web_dir = Path(webapp.__file__).resolve().parent / "web"
    html = (web_dir / "index.html").read_text(encoding="utf-8")
    js = (web_dir / "app.js").read_text(encoding="utf-8")
    assert '<option value="5" selected>Mọi mức</option>' in html
    assert '<option value="3" selected>' not in html
    assert '<option value="prefer_new" selected>Ưu tiên môn tự chọn mới</option>' in html
    assert 'id="drawerTier2SummaryPill">Ưu tiên mới</span>' in html
    assert 'data-val="prefer_new" aria-pressed="true"' in html
    assert "const DEFAULT_MAX_WORKLOAD = 5;" in js
    assert 'const DEFAULT_TIER2_MODE = "prefer_new";' in js
    m_fn = re.search(r"function getDefaultFocusTrack\(\)\s*\{[^}]+\}", js, flags=re.DOTALL)
    assert m_fn is not None and '"data"' not in m_fn.group(0)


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


def test_scanner_english_pruning_extra_codes_quick_refresh_and_catalog_category(
    monkeypatch: pytest.MonkeyPatch,
):
    """CTĐT English & B/B+ survive pruning, extra_codes/quick_refresh append LA2001, LA* stays foreign_lang."""
    from hcmut_planner.catalog.matcher import build_program_enrichment
    from hcmut_planner.catalog.parser import classify_canonical_category

    # 1. _prepare_course_enrichment: CTĐT English retained even when MT/DT/A/B+ unless active; B/B+ retained
    courses = {
        "LA1003": WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, is_mandatory=True),
        "LA1005": WorkspaceCourse(
            code="LA1005",
            name="Anh văn 2",
            credits=2,
            is_mandatory=True,
            rules=(Rule(kind="prerequisite", code="LA1003"),),
        ),
        "LA1007": WorkspaceCourse(
            code="LA1007",
            name="Anh văn 3",
            credits=2,
            is_mandatory=True,
            rules=(Rule(kind="prerequisite", code="LA1005"),),
        ),
        "LA1009": WorkspaceCourse(
            code="LA1009",
            name="Anh văn 4",
            credits=2,
            is_mandatory=True,
            rules=(Rule(kind="prerequisite", code="LA1007"),),
        ),
        "CO1005": WorkspaceCourse(code="CO1005", name="Nhập môn điện toán", credits=3),
        "CO2017": WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
        "CO2039": WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3),
    }
    ctdt_data = {
        "program_name": "Synthetic English Pruning Program",
        "student_class": "ZZ2501",
        "earned_credits": 30,
        "gpa_4": 3.4,
        "gpa_10": 8.2,
        "courses": courses,
        "grades": {
            "LA1003": Grade(code="LA1003", letter="MT"),
            "LA1005": Grade(code="LA1005", letter="DT"),
            "LA1007": Grade(code="LA1007", letter="A", score=8.8),
            "LA1009": Grade(code="LA1009", letter="B+", score=8.0),
            "CO1005": Grade(code="CO1005", letter="A", score=9.0),
            "CO2017": Grade(code="CO2017", letter="B", score=7.5),
            "CO2039": Grade(code="CO2039", letter="B+", score=8.2),
        },
    }
    tkb_data = {
        "active_term": "HK261",
        "student_class": "ZZ2501",
        "active": [],
        "active_courses": {},
        "detected_prefix": "L",
        "tkb_rows": [],
    }
    enr_all = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_data,
        tkb_data=tkb_data,
        registered_d1={},
        enrichment={},
    )
    wanted_all = enr_all["wanted_codes"]
    assert {"LA1003", "LA1005", "LA1007", "LA1009"} <= wanted_all
    assert {"CO2017", "CO2039"} <= wanted_all  # B / B+ retained for retake alignment
    assert "CO1005" not in wanted_all  # Non-English A pruned
    for la_code in ("LA1003", "LA1005", "LA1007", "LA1009"):
        assert enr_all["courses_map"][la_code].canonical_category == "foreign_lang"

    # When LA1007 is in active_set, it IS skipped from wanted_codes
    tkb_active_la = {**tkb_data, "active": ["LA1007"]}
    enr_active = mybk_enrichment._prepare_course_enrichment(
        ctdt_data=ctdt_data,
        tkb_data=tkb_active_la,
        registered_d1={},
        enrichment={},
    )
    assert "LA1007" not in enr_active["wanted_codes"]
    assert {"LA1003", "LA1005", "LA1009"} <= enr_active["wanted_codes"]
    assert "LA10" in _expand_sparse_search_prefixes(set(), {}, set())

    # 2. Full HTTP scan with extra_codes + quick_refresh appending non-CTĐT LA2001
    la2001_search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 1099)'>"
        "<td>1</td><td>LA2001</td><td>Anh văn nâng cao</td><td>2</td></tr>"
        "</table>"
    )
    la2001_sec_html = (
        '<table class="gridTable">'
        "<tr><td>L01</td><td>12/35</td><td>2</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 5</td><td>2-3</td><td>B4-205</td><td>CS1</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    class _ExtraCourseOpener:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def open(self, req: Request, timeout: float = 15.0) -> Any:
            parts = urlsplit(req.full_url)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/searchMonHocDangKy.action" and "LA2" in body_str.upper():
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r: Any = addinfourl(
                    io.BytesIO(la2001_search_html.encode("utf-8")), hdrs, req.full_url, code=200
                )
                r.msg = "OK"
                return r
            if (
                parts.path == "/dkmh/getThongTinNhomLopMonHoc.action"
                and "monHocId=1099" in body_str
            ):
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r2: Any = addinfourl(
                    io.BytesIO(la2001_sec_html.encode("utf-8")), hdrs, req.full_url, code=200
                )
                r2.msg = "OK"
                return r2
            return self._inner.open(req, timeout=timeout)

    def _forbid_playwright() -> None:
        raise AssertionError("Playwright must not be launched during HTTP tests")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)
    real_client_cls = _ReadOnlyHttpClient

    def _full_client(
        storage_state: Any, *, prog: Any = None, timeout: float = 15.0, opener: Any = None
    ):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)
        base_op = _make_full_pure_http_mybk_opener(c.jar, prog or ScanProgress(), calls_log=[])
        c._opener = _ExtraCourseOpener(base_op)
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _full_client)
    ws_full = scan_mybk_readonly(
        mode="credentials",
        username="sv2510001",
        password="secret_pw",
        extra_codes=("la2001", "LA2001", "BAD!!"),
    )
    full_courses = {c.code: c for c in ws_full.courses}
    assert "LA2001" in full_courses
    assert full_courses["LA2001"].canonical_category == "foreign_lang"
    assert full_courses["LA2001"].credits == 2
    assert any(s.code == "LA2001" and s.group == "L01" for s in ws_full.sections)

    # Quick refresh via HTTP appends non-CTĐT LA2001 into existing_workspace.courses
    clear_shared_dkmh_cache()
    base_ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})
    assert all(c.code != "LA2001" for c in base_ws.courses)
    state_q = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_live_la",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            }
        ],
        "origins": [],
    }
    prog_q = ScanProgress()
    c_q = real_client_cls(state_q, prog=prog_q)
    c_q._opener = _ExtraCourseOpener(
        _make_fake_mybk_opener(
            c_q.jar,
            prog_q,
            valid_jsess={"jsess_live_la"},
            valid_tgc=set(),
            next_jsess_seq=[],
            calls_log=[],
        )
    )
    ws_quick = _quick_refresh_dkmh_via_http(
        quick_codes=("CO2017", "LA2001"),
        existing_workspace=base_ws,
        storage_state=state_q,
        prog=prog_q,
        client=c_q,
    )
    quick_courses = {c.code: c for c in ws_quick.courses}
    assert "LA2001" in quick_courses
    assert quick_courses["LA2001"].canonical_category == "foreign_lang"
    assert quick_courses["LA2001"].credits == 2
    assert any(s.code == "LA2001" and s.group == "L01" for s in ws_quick.sections)

    # 3. classify_canonical_category & build_program_enrichment preserve LA* as foreign_lang
    assert (
        classify_canonical_category(
            "LA1003", "Anh văn 1", "Điều kiện tốt nghiệp", parent_title="Chuẩn đầu ra"
        )
        == "foreign_lang"
    )
    assert (
        classify_canonical_category("ENG_B1", "Điều kiện tiếng Anh", "Điều kiện")
        == "grad_condition"
    )
    assert classify_canonical_category("SA0002", "Công tác xã hội", "Hoạt động") == "grad_condition"

    prog_real = get_program_by_id("as__co_ky_thuat__2021")
    assert prog_real is not None
    enr_real = build_program_enrichment(prog_real)
    la_real = {k: v for k, v in enr_real["courses"].items() if k.startswith("LA")}
    assert la_real and all(v["category"] == "foreign_lang" for v in la_real.values())

    enr_synth = build_program_enrichment(
        {
            "id": "synth__test__2026",
            "faculty_id": "mt",
            "faculty_name": "KH&KTMT",
            "name": "Test",
            "cohort": "2026",
            "courses": {
                "LA1003": {"cat": "grad_condition", "m": False, "t": 1, "g": ["B.2"], "r": []},
                "LA2025": {"cat": "grad_condition", "m": False, "t": None, "g": ["B.2"], "r": []},
            },
        }
    )
    assert enr_synth["courses"]["LA1003"]["category"] == "foreign_lang"
    assert enr_synth["courses"]["LA1003"]["mandatory"] is True
    assert enr_synth["courses"]["LA2025"]["category"] == "foreign_lang"


def test_solver_force_include_codes_and_excluded_has_sections():
    """force_include_codes unlocks passed/prereq-blocked/0-TC LA* courses while respecting excluded_codes."""

    def _sl(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="B4-201", campus="CS1")

    ws = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        earned_credits=24,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
            WorkspaceCourse(
                code="LA1005",
                name="Anh văn 2",
                credits=2,
                mandatory_term=2,
                rules=(Rule(kind="prerequisite", code="LA1015"),),
            ),
            WorkspaceCourse(code="LA1007", name="Anh văn 3", credits=2, mandatory_term=3),
            WorkspaceCourse(code="LA1009", name="Anh văn 4", credits=2, mandatory_term=4),
            WorkspaceCourse(
                code="LA1011", name="Anh văn chuyên ngành", credits=2, mandatory_term=4
            ),
            WorkspaceCourse(
                code="LA2001",
                name="Anh văn bổ trợ",
                credits=0,
                is_mandatory=False,
                canonical_category="foreign_lang",
            ),
        ),
        grades=(
            Grade(code="LA1003", letter="MT"),
            Grade(code="LA1007", letter="A", score=8.8),
            Grade(code="LA1009", letter="B", score=7.4),
            Grade(code="LA1011", letter="B", score=7.3),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017", group="L01", registered=15, capacity=60, slots=(_sl(2, 2, 4),)
            ),
            WorkspaceSection(
                code="LA1003", group="L01", registered=10, capacity=35, slots=(_sl(2, 7, 8),)
            ),
            WorkspaceSection(
                code="LA1005", group="L01", registered=10, capacity=35, slots=(_sl(3, 2, 3),)
            ),
            WorkspaceSection(
                code="LA1007", group="L01", registered=10, capacity=35, slots=(_sl(4, 2, 3),)
            ),
            WorkspaceSection(
                code="LA1011", group="L01", registered=10, capacity=35, slots=(_sl(5, 2, 3),)
            ),
            WorkspaceSection(
                code="LA2001", group="L01", registered=10, capacity=35, slots=(_sl(6, 2, 3),)
            ),
        ),
    )

    # 1. Default behavior unchanged when force_include_codes=()
    res_def = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=14,
            allowed_prefixes=("L",),
            tier2_mode="new_only",
            allow_retake=False,
            max_retakes=0,
        ),
    )
    assert res_def["status"] == "OPTIMAL"
    excl_def = {e["code"]: e for e in res_def["excluded"]}
    assert excl_def["LA1003"]["has_sections"] is True
    assert excl_def["LA1005"]["has_sections"] is True
    assert excl_def["LA1007"]["has_sections"] is True
    assert excl_def["LA1009"]["has_sections"] is False  # No sections in workspace
    cand_def = {c["code"] for c in res_def["candidates"]}
    assert not ({"LA1003", "LA1005", "LA1007", "LA1011"} & cand_def)
    # 0-TC Tier-2 LA2001 is not picked by default
    assert all(
        all(c["code"] != "LA2001" for c in cl["added_courses"]) for cl in res_def["clusters"]
    )

    # 2. Forcing MT (LA1003), prereq-blocked (LA1005), A (LA1007), B (LA1011), and 0-TC Tier-2 (LA2001)
    # works even under max_retakes=0 and tier2_mode="new_only"
    flt_force = InteractiveFilter(
        min_credits=3,
        max_credits=14,
        allowed_prefixes=("L",),
        tier2_mode="new_only",
        allow_retake=False,
        max_retakes=0,
        force_include_codes=("la1003", "LA1005", "LA1007", "LA1011", "LA2001"),
    )
    assert flt_force.force_include_codes == ("LA1003", "LA1005", "LA1007", "LA1011", "LA2001")
    res_force = solve_interactive(ws, flt_force)
    assert res_force["status"] == "OPTIMAL"
    cands_force = {c["code"]: c for c in res_force["candidates"]}
    for code in ("LA1003", "LA1005", "LA1007", "LA1011", "LA2001"):
        assert code in cands_force and cands_force[code]["force_included"] is True
    top_codes = {c["code"] for c in res_force["clusters"][0]["added_courses"]}
    assert {"LA1003", "LA1005", "LA1007", "LA1011"} <= top_codes
    assert any(
        {"LA1003", "LA1005", "LA1007", "LA1011", "LA2001"}
        <= {c["code"] for c in cl["added_courses"]}
        for cl in res_force["clusters"]
    )

    # 3. excluded_codes always takes precedence over force_include_codes
    res_excl = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=3,
            max_credits=14,
            allowed_prefixes=("L",),
            force_include_codes=("LA1003", "LA1005"),
            excluded_codes=("LA1003",),
        ),
    )
    assert res_excl["status"] == "OPTIMAL"
    excl_after = {e["code"]: e for e in res_excl["excluded"]}
    assert "LA1003" in excl_after and excl_after["LA1003"]["category"] == "user_hidden"
    assert all(c["code"] != "LA1003" for c in res_excl["candidates"])
    assert any(c["code"] == "LA1005" for c in res_excl["candidates"])


def test_solver_english_allowed_prefixes_fallback_vs_strict_dhnb_japanese():
    """English falls back when allowed_prefixes misses L01 (non-D1 & D1), while ĐHNB Japanese stays strict."""

    def _sl(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="B4-201", campus="CS1")

    # 1. Non-D1 LA1005 (only L01, unlocked via LA1003 MT) + ĐHNB Japanese LA2025 (L01/A03 only)
    ws_non_d1 = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        courses=(
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
            WorkspaceCourse(code="LA1005", name="Anh văn 2", credits=2, mandatory_term=2),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="LA2025", name="Tiếng Nhật 3", credits=3, mandatory_term=4),
        ),
        grades=(Grade(code="LA1003", letter="MT"),),
        sections=(
            WorkspaceSection(
                code="LA1005", group="L01", registered=12, capacity=35, slots=(_sl(3, 2, 3),)
            ),
            WorkspaceSection(
                code="CO2017", group="A01", registered=18, capacity=60, slots=(_sl(4, 2, 4),)
            ),
            # For KHMT ĐHNB, only A01/A02 are permitted; L01 & A03 must stay strictly disallowed!
            WorkspaceSection(
                code="LA2025", group="L01", registered=10, capacity=35, slots=(_sl(5, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A03", registered=10, capacity=35, slots=(_sl(6, 2, 4),)
            ),
        ),
    )

    res = solve_interactive(
        ws_non_d1,
        InteractiveFilter(
            min_credits=4,
            max_credits=14,
            allowed_prefixes=("A",),
        ),
    )
    assert res["status"] == "OPTIMAL"
    assert res["clusters"]
    # Non-D1 LA1005 falls back to L01 under allowed_prefixes=("A",)
    cand_map = {c["code"]: c for c in res["candidates"]}
    assert "LA1005" in cand_map
    assert [s["group"] for s in cand_map["LA1005"]["open_sections"]] == ["L01"]
    top = res["clusters"][0]
    la1005_pick = next(c for c in top["added_courses"] if c["code"] == "LA1005")
    assert la1005_pick["group"] == "L01"
    # ĐHNB Japanese LA2025 does NOT fall back to L01 or A03
    assert "LA2025" not in cand_map
    excl_map = {e["code"]: e for e in res["excluded"]}
    assert "LA2025" in excl_map

    # 2. D1 LA1003 registered at L01 with A02 open under allow_d1_edits=True, max_d1_edits=0
    ws_d1 = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=42,
        courses=(
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        registered_d1={"LA1003": "L01"},
        sections=(
            WorkspaceSection(
                code="LA1003", group="L01", registered=20, capacity=35, slots=(_sl(2, 2, 3),)
            ),
            WorkspaceSection(
                code="LA1003", group="A02", registered=15, capacity=35, slots=(_sl(2, 7, 8),)
            ),
            WorkspaceSection(
                code="CO2017", group="A01", registered=18, capacity=60, slots=(_sl(4, 2, 4),)
            ),
        ),
    )
    res_d1 = solve_interactive(
        ws_d1,
        InteractiveFilter(
            min_credits=4,
            max_credits=14,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_d1_edits=0,
        ),
    )
    assert res_d1["status"] == "OPTIMAL"
    assert res_d1["clusters"]
    la1003_step = next(st for st in res_d1["clusters"][0]["steps"] if st["code"] == "LA1003")
    assert la1003_step["action"] == "GIỮ NGUYÊN Đ1"
    assert la1003_step["to_group"] == "L01"

    # 3. When an A-prefix section exists for LA1005, non-D1 keeps only the matching prefix subset
    ws_with_a = ws_non_d1.model_copy(
        update={
            "sections": (
                *ws_non_d1.sections,
                WorkspaceSection(
                    code="LA1005", group="A01", registered=10, capacity=35, slots=(_sl(3, 7, 8),)
                ),
            )
        }
    )
    res_with_a = solve_interactive(
        ws_with_a,
        InteractiveFilter(
            min_credits=4,
            max_credits=14,
            allowed_prefixes=("A",),
        ),
    )
    la1005_secs = {
        s["group"]
        for c in res_with_a["candidates"]
        if c["code"] == "LA1005"
        for s in c["open_sections"]
    }
    assert la1005_secs == {"A01"}


def test_core_solver_and_rules_bug_fixes_d1_missing_sections_locked_groups_and_assess_tier():
    """Verify Bug A (D1 missing sections), Bug B (locked_groups prefix order & no silent drop), Bug C (assess_course Tier 1)."""
    from hcmut_planner.planner.variants import enumerate_cluster_variants

    def _sl(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="B4-201", campus="CS1")

    # Bug A: D1 English course with 0 sections in workspace.sections must not crash with KeyError
    ws_bug_a = WorkspaceData(
        term="HK262",
        earned_credits=24,
        courses=(
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        registered_d1={"LA1003": "L01"},
        sections=(
            WorkspaceSection(
                code="CO2017", group="A01", registered=15, capacity=60, slots=(_sl(2, 2, 4),)
            ),
        ),
    )
    for allow_edits in (True, False):
        flt_a = InteractiveFilter(
            min_credits=5,
            max_credits=12,
            allowed_prefixes=("A",),
            allow_d1_edits=allow_edits,
            max_d1_edits=1 if allow_edits else 0,
        )
        res_a = solve_interactive(ws_bug_a, flt_a)
        assert res_a["status"] == "OPTIMAL"
        assert res_a["summary"]["d1_credits"] == 2
        d1_la = next(d for d in res_a["d1_courses"] if d["code"] == "LA1003")
        assert d1_la["group"] == "L01" and d1_la["alternatives"] == 0
        top_a = res_a["clusters"][0]
        la_step = next(st for st in top_a["steps"] if st["code"] == "LA1003")
        assert la_step["action"] == "GIỮ NGUYÊN Đ1" and la_step["to_group"] == "L01"
        variants = enumerate_cluster_variants(ws_bug_a, flt_a, top_a)
        assert variants

    # Bug B: locked_groups resolves L01 before prefix filter drops it, and never silently drops invalid/excluded locks
    ws_bug_b = WorkspaceData(
        term="HK262",
        earned_credits=24,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CH1003", name="Hóa đại cương", credits=3, mandatory_term=2),
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, mandatory_term=1),
        ),
        grades=(Grade(code="MT1003", letter="A", score=9.0),),
        sections=(
            WorkspaceSection(
                code="CO2017", group="A01", registered=15, capacity=60, slots=(_sl(2, 2, 4),)
            ),
            WorkspaceSection(
                code="CH1003", group="L01", registered=15, capacity=60, slots=(_sl(3, 2, 4),)
            ),
            WorkspaceSection(
                code="MT1003", group="A01", registered=15, capacity=60, slots=(_sl(4, 2, 4),)
            ),
        ),
    )
    # B1: Non-D1 CH1003 has only L01 under allowed_prefixes=("A",); locking L01 succeeds
    res_b_ok = solve_interactive(
        ws_bug_b,
        InteractiveFilter(
            min_credits=3,
            max_credits=12,
            allowed_prefixes=("A",),
            locked_groups={"CH1003": "L01"},
        ),
    )
    assert res_b_ok["status"] == "OPTIMAL"
    assert res_b_ok["clusters"]
    for cl in res_b_ok["clusters"]:
        ch_pick = next(c for c in cl["added_courses"] if c["code"] == "CH1003")
        assert ch_pick["group"] == "L01"

    # B2: Locking an excluded course (completed MT1003) or unknown group must return INFEASIBLE + pin_errors
    for bad_lock in ({"MT1003": "A01"}, {"CH1003": "Z99"}):
        res_b_bad = solve_interactive(
            ws_bug_b,
            InteractiveFilter(
                min_credits=3,
                max_credits=12,
                allowed_prefixes=("A",),
                locked_groups=bad_lock,
            ),
        )
        assert res_b_bad["status"] == "INFEASIBLE"
        assert res_b_bad["pin_errors"]
        bad_code = next(iter(bad_lock))
        assert any(bad_code in err for err in res_b_bad["pin_errors"])

    # Bug C: assess_course treats unenriched LA* and non-elective B.2 as Tier 1 without promoting is_mandatory=False or IM1013
    a_la = assess_course(
        "LA1005",
        "Anh văn 2",
        2,
        (),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category="",
        is_mandatory_flag=None,
    )
    assert a_la.tier == 1

    a_b2 = assess_course(
        "SP1039",
        "Lịch sử Đảng",
        2,
        ("B.2",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category="",
        is_mandatory_flag=None,
    )
    assert a_b2.tier == 1

    a_opt_la = assess_course(
        "LA2001",
        "Anh văn bổ trợ",
        2,
        ("B.2",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category="",
        is_mandatory_flag=False,
    )
    assert a_opt_la.tier == 2

    a_im = assess_course(
        "IM1013",
        "Kinh tế học Đại cương",
        3,
        ("B.2",),
        is_retake=False,
        unmet_kn_codes=(),
        active_or_d1_codes=set(),
        earned_codes=set(),
        canonical_category="",
        is_mandatory_flag=None,
    )
    assert a_im.tier == 2


def test_webapp_extra_codes_force_include_api_and_html_js_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify /api/scan/start extra_codes, /api/state has_sections & force_include_codes, /api/solve, and UI hooks."""
    # 1. ScanStartRequest sanitizes extra_codes (uppercase, dedupe, drop invalid, cap at 20)
    many_codes = [f"LA{1000 + i}" for i in range(25)]
    req_dto = ScanStartRequest(
        mode="credentials",
        username="sv2510001",
        password="secret",
        extra_codes=[" la1003 ", "bad!", "LA1003", *many_codes],
    )
    assert len(req_dto.extra_codes) == 20
    assert req_dto.extra_codes[0] == "LA1003"
    assert "bad!" not in req_dto.extra_codes

    # 2. Live localhost HTTP server end-to-end checks
    captured_scan_kwargs: dict[str, Any] = {}
    scan_done = threading.Event()
    ws_english = WorkspaceData(
        term="HK262",
        detected_prefix="L",
        earned_credits=24,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2, mandatory_term=1),
            WorkspaceCourse(code="LA1009", name="Anh văn 4", credits=2, mandatory_term=4),
        ),
        grades=(
            Grade(code="LA1003", letter="MT"),
            Grade(code="LA1009", letter="MT"),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="L01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="B4-201", campus="CS1"),),
            ),
            WorkspaceSection(
                code="LA1003",
                group="L01",
                registered=12,
                capacity=35,
                slots=(WorkspaceSlot(day=3, start=2, end=3, room="B4-205", campus="CS1"),),
            ),
        ),
    )

    def _fake_scan(**kwargs: Any) -> WorkspaceData:
        captured_scan_kwargs.update(kwargs)
        scan_done.set()
        return ws_english

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan)

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        csrf = state.csrf_token

        # POST /api/scan/start forwards sanitized extra_codes
        req_scan = Request(
            f"{base}/api/scan/start",
            data=json.dumps(
                {
                    "mode": "credentials",
                    "username": "sv2510001",
                    "password": "secret",
                    "extra_codes": [" la1003 ", "INVALID", "la2001", "LA1003"],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_scan, timeout=5) as resp:
            assert resp.status == 202
        assert scan_done.wait(timeout=5.0)
        assert captured_scan_kwargs.get("extra_codes") == ("LA1003", "LA2001")

        # Wait briefly for scan worker thread to finish storing workspace/result
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with urlopen(f"{base}/api/state", timeout=5) as resp:
                st_data = json.loads(resp.read().decode("utf-8"))
            if st_data["scan"]["status"] == "done" and st_data["has_workspace"]:
                break
            time.sleep(0.05)

        assert st_data["scan"]["status"] == "done"
        assert st_data["filter"]["force_include_codes"] == []
        excl_map = {e["code"]: e for e in st_data["result"]["excluded"]}
        assert excl_map["LA1003"]["has_sections"] is True
        assert excl_map["LA1009"]["has_sections"] is False

        # POST /api/solve applies force_include_codes end-to-end
        req_solve = Request(
            f"{base}/api/solve",
            data=json.dumps(
                {
                    "min_credits": 3,
                    "max_credits": 14,
                    "allowed_prefixes": ["L"],
                    "force_include_codes": ["la1003"],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_solve, timeout=5) as resp:
            solved = json.loads(resp.read().decode("utf-8"))
        assert solved["ok"] is True
        res_s = solved["result"]
        assert res_s["status"] == "OPTIMAL"
        assert any(
            c["code"] == "LA1003" and c["force_included"] is True for c in res_s["candidates"]
        )
        assert any(
            any(c["code"] == "LA1003" for c in cl["added_courses"]) for cl in res_s["clusters"]
        )
        with urlopen(f"{base}/api/state", timeout=5) as resp:
            st_after = json.loads(resp.read().decode("utf-8"))
        assert st_after["filter"]["force_include_codes"] == ["LA1003"]

        # HTML & JS contract hooks
        with urlopen(f"{base}/", timeout=5) as resp:
            html_text = resp.read().decode("utf-8")
        assert 'id="inpScanExtraCodes"' in html_text
        assert 'id="inpLandingExtraCodes"' in html_text
        assert 'id="scanExtraCodesGroup"' in html_text

        with urlopen(f"{base}/static/app.js", timeout=5) as resp:
            js_text = resp.read().decode("utf-8")
        assert "data-force-include-code" in js_text
        assert "data-unforce-include-code" in js_text
        assert "force_include_codes" in js_text
        assert "parseExtraCourseCodesInput" in js_text
    finally:
        server.shutdown()
        th.join()
        server.server_close()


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


def test_scanner_outside_ctdt_tagging_and_quick_fetch_extra_courses(
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify _build_dkmh_workspace_course outside_ctdt tagging and quick_fetch_extra_courses_via_http preservation."""
    shared = catalog_store.load_shared_courses()

    # 1. _build_dkmh_workspace_course with outside_ctdt=True vs False
    c_im_out = _build_dkmh_workspace_course(
        "im1003", "Kinh tế học vi mô", 3, shared, outside_ctdt=True
    )
    assert c_im_out.code == "IM1003"
    assert c_im_out.canonical_category == "free_elective"
    assert c_im_out.is_mandatory is False
    assert c_im_out.mandatory_term is None
    assert c_im_out.outside_ctdt is True

    c_la_out = _build_dkmh_workspace_course(
        "la2001", "Anh văn nâng cao", 2, shared, outside_ctdt=True
    )
    assert c_la_out.code == "LA2001"
    assert c_la_out.canonical_category == "foreign_lang"
    assert c_la_out.is_mandatory is False
    assert c_la_out.mandatory_term is None
    assert c_la_out.outside_ctdt is True

    c_im_in = _build_dkmh_workspace_course(
        "IM1003", "Kinh tế học vi mô", 3, shared, outside_ctdt=False
    )
    assert c_im_in.outside_ctdt is False
    assert c_im_in.canonical_category == str(shared["IM1003"].get("cat") or "")

    # 2. quick_fetch_extra_courses_via_http input & session validation
    base_ws = _sample_hk262_workspace().model_copy(update={"dot_dk_name": "HK262_D2"})
    with pytest.raises(ValueError):
        quick_fetch_extra_courses_via_http(base_ws, ["BAD!", "123"])
    with pytest.raises(ValueError, match="SESSION_EXPIRED"):
        quick_fetch_extra_courses_via_http(base_ws, ["IM1003"])

    # 3. Mocked pure-HTTP quick_fetch_extra_courses_via_http preserves existing courses & non-refreshed sections
    def _forbid_playwright() -> None:
        raise AssertionError("Playwright must not be launched during pure-HTTP extra fetch")

    monkeypatch.setattr(mybk_scanner_mod, "sync_playwright", _forbid_playwright)

    im1003_search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2103)'>"
        "<td>1</td><td>IM1003</td><td>Kinh tế học vi mô</td><td>3</td></tr>"
        "</table>"
    )
    im1003_sec_html = (
        '<table class="gridTable">'
        "<tr><td>L01</td><td>18/60</td><td>3</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 4</td><td>7-9</td><td>C5-204</td><td>CS1</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )
    la2001_search_html = (
        "<table>"
        "<tr onclick='getThongTinNhomLopMonHoc(this, 2199)'>"
        "<td>1</td><td>LA2001</td><td>Anh văn nâng cao</td><td>2</td></tr>"
        "</table>"
    )
    la2001_sec_html = (
        '<table class="gridTable">'
        "<tr><td>L02</td><td>10/35</td><td>2</td><td>x</td><td>x</td><td>x</td><td>x</td><td>Mở</td></tr>"
        "<tr><td colspan='8'><table><tr><td>Thứ 6</td><td>2-3</td><td>B4-205</td><td>CS1</td><td>GV</td><td>1-15</td></tr></table></td></tr>"
        "</table>"
    )

    class _ExtraTctdOpener:
        def __init__(self, inner: Any, calls: list[str]) -> None:
            self._inner = inner
            self._calls = calls

        def open(self, req: Request, timeout: float = 15.0) -> Any:
            parts = urlsplit(req.full_url)
            self._calls.append(parts.path)
            body_str = (req.data or b"").decode("utf-8") if isinstance(req.data, bytes) else ""
            if parts.path == "/dkmh/searchMonHocDangKy.action":
                if "IM1" in body_str.upper():
                    html_resp = im1003_search_html
                elif "LA2" in body_str.upper():
                    html_resp = la2001_search_html
                else:
                    return self._inner.open(req, timeout=timeout)
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r: Any = addinfourl(io.BytesIO(html_resp.encode("utf-8")), hdrs, req.full_url, 200)
                r.msg = "OK"
                return r
            if parts.path == "/dkmh/getThongTinNhomLopMonHoc.action":
                if "monHocId=2103" in body_str:
                    sec_resp = im1003_sec_html
                elif "monHocId=2199" in body_str:
                    sec_resp = la2001_sec_html
                else:
                    return self._inner.open(req, timeout=timeout)
                hdrs = HTTPMessage()
                hdrs["Content-Type"] = "text/html; charset=utf-8"
                r2: Any = addinfourl(io.BytesIO(sec_resp.encode("utf-8")), hdrs, req.full_url, 200)
                r2.msg = "OK"
                return r2
            return self._inner.open(req, timeout=timeout)

    state_q = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "jsess_tctd_live",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "expires": -1,
            }
        ],
        "origins": [],
    }
    calls_log: list[str] = []
    prog_q = ScanProgress()
    client_q = _ReadOnlyHttpClient(state_q, prog=prog_q)
    client_q._opener = _ExtraTctdOpener(
        _make_fake_mybk_opener(
            client_q.jar,
            prog_q,
            valid_jsess={"jsess_tctd_live"},
            valid_tgc=set(),
            next_jsess_seq=[],
            calls_log=[],
        ),
        calls_log,
    )
    sess_out: dict[str, Any] = {}
    orig_courses = list(base_ws.courses)
    orig_sections = list(base_ws.sections)
    assert all(c.code not in {"IM1003", "LA2001"} for c in orig_courses)

    ws_out = quick_fetch_extra_courses_via_http(
        base_ws,
        [" im1003 ", "INVALID!", "la2001", "IM1003"],
        session=state_q,
        session_out=sess_out,
        client=client_q,
    )
    out_courses = {c.code: c for c in ws_out.courses}
    assert "IM1003" in out_courses and "LA2001" in out_courses
    assert out_courses["IM1003"].outside_ctdt is True
    assert out_courses["IM1003"].canonical_category == "free_elective"
    assert out_courses["IM1003"].is_mandatory is False
    assert out_courses["IM1003"].mandatory_term is None
    assert out_courses["LA2001"].outside_ctdt is True
    assert out_courses["LA2001"].canonical_category == "foreign_lang"
    assert out_courses["LA2001"].is_mandatory is False

    # Existing courses and non-refreshed sections are preserved verbatim
    orig_course_codes = {c.code for c in orig_courses}
    assert [c for c in ws_out.courses if c.code in orig_course_codes] == orig_courses
    assert [s for s in ws_out.sections if s.code not in {"IM1003", "LA2001"}] == orig_sections
    assert any(s.code == "IM1003" and s.group == "L01" for s in ws_out.sections)
    assert any(s.code == "LA2001" and s.group == "L02" for s in ws_out.sections)
    assert sess_out.get("cookies")
    # Pure DKMH quick-fetch never hits CTĐT or TKB endpoints
    assert all("/api/" not in p and "ctdt" not in p.lower() for p in calls_log)


def test_solver_and_rules_tctd_guardrails_prefix_fallback_and_force_include():
    """Verify assess_tctd_warning, outside_ctdt Tier-2/quota/prefix fallback, ĐHNB JP strictness, and overfill waiver."""

    def _sl(day: int, start: int, end: int) -> WorkspaceSlot:
        return WorkspaceSlot(day=day, start=start, end=end, room="B4-201", campus="CS1")

    # 1. assess_tctd_warning unit matrix
    assert assess_tctd_warning("MT1003", "Giải tích 1", outside_ctdt=False) is None
    assert (
        assess_tctd_warning(
            "IM1003",
            "Kinh tế học vi mô",
            outside_ctdt=False,
            program_id="im__quan_ly_cong_nghiep__2024",
        )
        is None
    )

    warning_cases: tuple[tuple[str, str, str, bool, str], ...] = (
        ("MT1003", "Giải tích 1", "", False, "math_science"),
        ("SP1031", "Triết học Mác - Lênin", "", False, "political_law"),
        ("LA1003", "Anh văn 1", "", False, "foreign_lang"),
        ("PE1003", "Giáo dục thể chất 1", "", False, "pe"),
        ("MI1003", "Giáo dục quốc phòng", "", False, "defense"),
        ("CO1005", "Nhập môn Điện toán", "", False, "intro"),
        ("CO4337", "Đồ án tốt nghiệp", "", False, "graduation"),
        ("IM1025", "Quản lý dự án cho kỹ sư", "", True, "management"),
        ("IM1003", "Kinh tế học vi mô", "im__quan_ly_cong_nghiep__2024", False, "major_foundation"),
        ("IM1003", "Kinh tế học vi mô", "qlcn__2024", False, ""),
    )
    for code, name, prog_id, b23_flag, home_cat in warning_cases:
        warn = assess_tctd_warning(
            code,
            name,
            outside_ctdt=True,
            program_id=prog_id,
            b23_done=b23_flag,
            home_category=home_cat,
        )
        assert warn is not None and warn["severity"] == "warning", (code, warn)

    # First B.2.3 (b23_done=False) does not trigger the 2nd-B.2.3 warning
    first_b23 = assess_tctd_warning(
        "IM1025",
        "Quản lý dự án cho kỹ sư",
        outside_ctdt=True,
        b23_done=False,
        home_category="management",
    )
    assert first_b23 is not None and first_b23["severity"] == "info"

    info_over = assess_tctd_warning(
        "IM1003",
        "Kinh tế học vi mô",
        outside_ctdt=True,
        program_id="cse__khoa_hoc_may_tinh__2024",
        free_elective_satisfied=True,
        home_category="major_foundation",
    )
    assert info_over is not None and info_over["severity"] == "info"
    assert "Đã đủ định mức TCTD" in info_over["message"]

    info_std = assess_tctd_warning(
        "IM1003",
        "Kinh tế học vi mô",
        outside_ctdt=True,
        program_id="cse__khoa_hoc_may_tinh__2024",
        free_elective_satisfied=False,
        home_category="major_foundation",
    )
    assert info_std is not None and info_std["severity"] == "info"
    assert "Ngoài CTĐT" in info_std["message"]

    # 2. solve_interactive: Tier 2, free_elective quota deduction, prefix fallback (non-D1 + D1 orig), strict ĐHNB JP
    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_DHNB_MT_NG_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(
                code="IM1013",
                name="Kinh tế học đại cương",
                credits=3,
                groups=("B.2.3",),
                canonical_category="management",
                is_mandatory=False,
            ),
            # Passed outside-CTĐT course deducts 3 TC from free_elective quota (9 -> 6)
            WorkspaceCourse(
                code="IM1007",
                name="Quản trị đại cương",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            # D1 outside-CTĐT course on L01 deducts 3 TC from free_elective quota (6 -> 3) & keeps L01 orig
            WorkspaceCourse(
                code="IM1009",
                name="Kinh tế học vĩ mô",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            # Candidate outside-CTĐT course stays Tier 2 even if caller passed mandatory_term/is_mandatory=True
            WorkspaceCourse(
                code="IM1003",
                name="Kinh tế học vi mô",
                credits=3,
                mandatory_term=4,
                canonical_category="",
                is_mandatory=True,
                outside_ctdt=True,
            ),
            # 2nd B.2.3 outside-CTĐT course surfaces "warning" because IM1013 is already passed
            WorkspaceCourse(
                code="IM1025",
                name="Quản lý dự án cho kỹ sư",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            # L01-only TCTD course must stay excluded as Ngoài khoa / nhóm under allowed_prefixes=("A",)
            WorkspaceCourse(
                code="IM1015",
                name="Quản trị nhân sự",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            # ĐHNB Japanese with only disallowed L01/A03 must stay strictly excluded
            WorkspaceCourse(
                code="LA2025",
                name="Tiếng Nhật 5",
                credits=3,
                mandatory_term=4,
                canonical_category="foreign_lang",
            ),
        ),
        grades=(
            Grade(code="IM1013", letter="B", score=7.5),
            Grade(code="IM1007", letter="B+", score=8.0),
        ),
        registered_d1={"IM1009": "L01"},
        sections=(
            WorkspaceSection(
                code="CO2017", group="A01", registered=15, capacity=60, slots=(_sl(2, 2, 4),)
            ),
            WorkspaceSection(
                code="IM1009", group="L01", registered=20, capacity=60, slots=(_sl(3, 2, 4),)
            ),
            WorkspaceSection(
                code="IM1009", group="L02", registered=15, capacity=60, slots=(_sl(3, 7, 9),)
            ),
            WorkspaceSection(
                code="IM1009", group="A02", registered=15, capacity=60, slots=(_sl(3, 10, 12),)
            ),
            WorkspaceSection(
                code="IM1003", group="A01", registered=18, capacity=60, slots=(_sl(4, 2, 4),)
            ),
            WorkspaceSection(
                code="IM1003", group="L01", registered=18, capacity=60, slots=(_sl(4, 7, 9),)
            ),
            WorkspaceSection(
                code="IM1025", group="A02", registered=18, capacity=60, slots=(_sl(5, 2, 4),)
            ),
            WorkspaceSection(
                code="IM1015", group="L01", registered=18, capacity=60, slots=(_sl(5, 7, 9),)
            ),
            WorkspaceSection(
                code="LA2025", group="L01", registered=10, capacity=35, slots=(_sl(6, 2, 4),)
            ),
            WorkspaceSection(
                code="LA2025", group="A03", registered=10, capacity=35, slots=(_sl(6, 7, 9),)
            ),
        ),
    )
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=9,
            max_credits=15,
            allowed_prefixes=("A",),
            allow_d1_edits=True,
            max_d1_edits=0,
        ),
    )
    assert res["status"] == "OPTIMAL"
    fe_summary = res["free_elective_summary"]
    assert {
        "quota": fe_summary["quota"],
        "done": fe_summary["done"],
        "remaining": fe_summary["remaining"],
        "tuition_flat_limit": fe_summary["tuition_flat_limit"],
    } == {
        "quota": 9,
        "done": 6,
        "remaining": 3,
        "tuition_flat_limit": 18,
    }
    assert fe_summary["status"] == "almost_done"
    assert fe_summary["breakdown"]["earned_direct"] == 3
    assert fe_summary["breakdown"]["d1"] == 3
    cand_map = {c["code"]: c for c in res["candidates"]}
    excl_map = {e["code"]: e for e in res["excluded"]}

    # IM1003 stays Tier 2 free_elective, filters strictly to A01 (no L01), and carries outside_ctdt + info warning
    assert "IM1003" in cand_map
    assert cand_map["IM1003"]["tier"] == 2
    assert cand_map["IM1003"]["outside_ctdt"] is True
    assert cand_map["IM1003"]["tctd_warning"] is not None
    assert cand_map["IM1003"]["tctd_warning"]["severity"] == "info"
    assert [s["group"] for s in cand_map["IM1003"]["open_sections"]] == ["A01"]

    # L01-only TCTD IM1015 is strictly excluded under allowed_prefixes=("A",)
    assert "IM1015" not in cand_map
    assert excl_map["IM1015"]["reason_tag"] == "Ngoài khoa / nhóm"

    # CO2017 is in-CTĐT -> outside_ctdt=False, tctd_warning=None
    assert cand_map["CO2017"]["outside_ctdt"] is False
    assert cand_map["CO2017"]["tctd_warning"] is None

    # 2nd B.2.3 outside-CTĐT course surfaces "warning"
    im1025_entry = cand_map.get("IM1025") or excl_map.get("IM1025")
    assert im1025_entry is not None
    assert im1025_entry["outside_ctdt"] is True
    assert im1025_entry["tctd_warning"] is not None
    assert im1025_entry["tctd_warning"]["severity"] == "warning"

    # D1 IM1009 keeps L01 orig and A02 open alternative (never cross-prefix L02) under allowed_prefixes=("A",)
    d1_im1009 = next(d for d in res["d1_courses"] if d["code"] == "IM1009")
    assert d1_im1009["group"] == "L01"
    assert d1_im1009["alternatives"] == 1
    top_plan = res["clusters"][0]
    im1009_step = next(st for st in top_plan["steps"] if st["code"] == "IM1009")
    assert im1009_step["action"] == "GIỮ NGUYÊN Đ1"
    assert im1009_step["to_group"] == "L01"
    assert any(c["code"] == "IM1003" and c["group"] == "A01" for c in top_plan["added_courses"])

    # ĐHNB Japanese LA2025 stays strictly disallowed despite outside_ctdt rules
    assert "LA2025" not in cand_map
    assert "LA2025" in excl_map

    # 3. force_include_codes waives -55 (balanced) and -110 (on_track) overfill penalty on satisfied elective block
    me_codes = ("ZZ3001", "ZZ3002", "ZZ3003", "ZZ3004", "ZZ3005")
    ws_overfill = WorkspaceData(
        term="HK262",
        program_id="cse__khoa_hoc_may_tinh__2024",
        detected_prefix="A",
        earned_credits=60,
        courses=(
            WorkspaceCourse(
                code="IM1007",
                name="Quản trị đại cương",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="IM1009",
                name="Kinh tế học vĩ mô",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="IM1011",
                name="Máy tính trong kinh doanh",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            WorkspaceCourse(
                code="ZZ3099",
                name="Tự chọn tự do ngoài ngành",
                credits=3,
                canonical_category="free_elective",
                is_mandatory=False,
                outside_ctdt=True,
            ),
            *(
                WorkspaceCourse(
                    code=c,
                    name=f"Chuyên đề tự chọn {idx}",
                    credits=3,
                    canonical_category="major_elective",
                    is_mandatory=False,
                    outside_ctdt=False,
                )
                for idx, c in enumerate(me_codes, 1)
            ),
        ),
        grades=(
            Grade(code="IM1007", letter="A", score=9.0),
            Grade(code="IM1009", letter="A", score=9.0),
            Grade(code="IM1011", letter="A", score=9.0),
        ),
        sections=(
            # Non-tight (0 tight penalty) vs 5 tight (-28 tight penalty) on identical time slot
            WorkspaceSection(
                code="ZZ3099", group="A01", registered=10, capacity=60, slots=(_sl(2, 2, 4),)
            ),
            *(
                WorkspaceSection(
                    code=c, group="A01", registered=58, capacity=60, slots=(_sl(2, 2, 4),)
                )
                for c in me_codes
            ),
        ),
    )
    for rank_mode in ("balanced", "on_track"):
        res_no_force = solve_interactive(
            ws_overfill,
            InteractiveFilter(
                min_credits=3,
                max_credits=3,
                allowed_prefixes=("A",),
                rank_mode=rank_mode,
                max_clusters=5,
            ),
        )
        fe_nf = res_no_force["free_elective_summary"]
        assert {
            "quota": fe_nf["quota"],
            "done": fe_nf["done"],
            "remaining": fe_nf["remaining"],
            "tuition_flat_limit": fe_nf["tuition_flat_limit"],
        } == {
            "quota": 9,
            "done": 9,
            "remaining": 0,
            "tuition_flat_limit": 18,
        }
        assert fe_nf["status"] == "satisfied"
        zz_excl = next(e for e in res_no_force["excluded"] if e["code"] == "ZZ3099")
        assert zz_excl["category"] == "completed"
        assert "9/9" in zz_excl["reason"]
        assert zz_excl["tctd_warning"] is not None
        assert zz_excl["tctd_warning"]["severity"] == "info"
        assert "Đã đủ định mức TCTD" in zz_excl["tctd_warning"]["message"]
        no_force_picks = {cl["added_courses"][0]["code"] for cl in res_no_force["clusters"]}
        # Without force_include, satisfied 9/9 TCTD quota excludes ZZ3099 cleanly
        assert "ZZ3099" not in no_force_picks

        # Force all 6 equally so _FORCE_INCLUDE_BONUS cancels; force_include overrides exclusion and ZZ3099 enters clusters
        res_all_forced = solve_interactive(
            ws_overfill,
            InteractiveFilter(
                min_credits=3,
                max_credits=3,
                allowed_prefixes=("A",),
                rank_mode=rank_mode,
                max_clusters=5,
                force_include_codes=("ZZ3099", *me_codes),
            ),
        )
        zz_forced_cand = next(c for c in res_all_forced["candidates"] if c["code"] == "ZZ3099")
        assert zz_forced_cand["tctd_warning"] is not None
        assert "Đã đủ định mức TCTD" in zz_forced_cand["tctd_warning"]["message"]
        forced_picks = {cl["added_courses"][0]["code"] for cl in res_all_forced["clusters"]}
        assert "ZZ3099" in forced_picks


def test_webapp_tctd_catalog_search_fetch_extra_courses_and_ui_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify /api/catalog/tctd-search, /api/workspace/fetch-extra-courses (demo/400/needs_login/live/expired), and HTML/JS contract."""
    # 1. DTO validation for FetchExtraCoursesRequest
    with pytest.raises(ValidationError):
        FetchExtraCoursesRequest(codes=[])
    with pytest.raises(ValidationError):
        FetchExtraCoursesRequest(codes=["BAD!", "123"])
    dto = FetchExtraCoursesRequest(
        codes=[" im1003 ", "IM1003", *(f"IM{2000 + i}" for i in range(15))],
        force_include=True,
    )
    assert len(dto.codes) == 10
    assert dto.codes[0] == "IM1003"
    assert dto.force_include is True

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        csrf = state.csrf_token
        # These POSTs solve the real demo, then assemble and serialize the workspace.
        solve_timeout = InteractiveFilter().time_limit_seconds + 5

        def _post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
            req = Request(
                f"{base}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with urlopen(req, timeout=solve_timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))

        def _get_json(path: str) -> dict[str, Any]:
            with urlopen(f"{base}{path}", timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # 2. Load KHMT 2024 demo workspace and test GET /api/catalog/tctd-search
        _post(
            "/api/workspace/load",
            {"source": "program_demo", "program_id": "cse__khoa_hoc_may_tinh__2024"},
        )
        st_demo = _get_json("/api/state")
        assert st_demo["is_demo"] is True
        assert st_demo["result"]["free_elective_summary"]["tuition_flat_limit"] == 18

        srch_def = _get_json("/api/catalog/tctd-search")
        assert srch_def["is_demo"] is True
        assert srch_def["has_live_session"] is False
        assert srch_def["is_qlcn_student"] is False
        assert srch_def["items"] and srch_def["items"][0]["prefix"] == "IM"
        # Existing workspace CTĐT code is filtered out even when queried directly
        assert _get_json("/api/catalog/tctd-search?q=CO2017")["items"] == []
        # Faculty filter works
        srch_me = _get_json("/api/catalog/tctd-search?faculty=ME")
        assert srch_me["items"] and all(it["prefix"] == "ME" for it in srch_me["items"])
        # Exact ineligible code (not in workspace) surfaces warning + Vietnamese QĐ 2928 note
        srch_warn = _get_json("/api/catalog/tctd-search?q=CI1001")
        assert len(srch_warn["items"]) == 1
        assert srch_warn["items"][0]["eligible"] is False
        assert srch_warn["items"][0]["tctd_status"] == "warning"
        assert "QĐ 2928" in srch_warn["items"][0]["tctd_note"]

        # 3. POST /api/workspace/fetch-extra-courses in Demo mode preserves existing courses/sections & updates state
        assert state.workspace is not None
        before_course_codes = {c.code for c in state.workspace.courses}
        before_sec_keys = {(s.code, s.group, s.subgroup) for s in state.workspace.sections}
        assert "IM1003" not in before_course_codes

        demo_res = _post(
            "/api/workspace/fetch-extra-courses",
            {"codes": [" im1003 ", "ZZ9999"], "force_include": True},
        )
        assert demo_res["ok"] is True
        assert demo_res["mode"] == "demo"
        assert demo_res["added_codes"] == ["IM1003"]
        assert demo_res["not_found_codes"] == ["ZZ9999"]
        after_course_codes = {c.code for c in state.workspace.courses}
        after_sec_keys = {(s.code, s.group, s.subgroup) for s in state.workspace.sections}
        assert before_course_codes < after_course_codes
        assert before_sec_keys < after_sec_keys
        assert len(after_course_codes) == len(before_course_codes) + 1
        assert len(after_sec_keys) == len(before_sec_keys) + 2

        st_after_demo = demo_res["state"]
        assert "IM1003" in st_after_demo["filter"]["force_include_codes"]
        im_cand = next(c for c in st_after_demo["result"]["candidates"] if c["code"] == "IM1003")
        assert im_cand["outside_ctdt"] is True
        assert im_cand["force_included"] is True
        assert im_cand["tier"] == 2
        assert im_cand["tctd_warning"] is not None
        assert im_cand["tctd_warning"]["severity"] == "info"

        # Repeating the same code does not duplicate courses or sections
        dup_res = _post("/api/workspace/fetch-extra-courses", {"codes": ["IM1003"]})
        assert dup_res["ok"] is True
        assert len(state.workspace.courses) == len(after_course_codes)
        assert len(state.workspace.sections) == len(after_sec_keys)

        # 4. Invalid / empty codes -> HTTP 400
        for bad_body in ({"codes": []}, {"codes": ["BAD!", "123"]}):
            req_bad = Request(
                f"{base}/api/workspace/fetch-extra-courses",
                data=json.dumps(bad_body).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with pytest.raises(HTTPError) as exc_info:
                urlopen(req_bad, timeout=5)
            assert exc_info.value.code == 400

        # 5. Non-demo workspace without live session -> needs_login=True
        live_ws = WorkspaceData(
            term="HK262",
            dot_dk_name="HK262_D2",
            program_id="cse__khoa_hoc_may_tinh__2024",
            detected_prefix="A",
            earned_credits=60,
            scan_audit=ScanAudit(source_mode="http_readonly"),
            courses=(
                WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            ),
            sections=(
                WorkspaceSection(
                    code="CO2017",
                    group="A01",
                    registered=15,
                    capacity=60,
                    slots=(WorkspaceSlot(day=2, start=2, end=4, room="B4-201", campus="CS1"),),
                ),
            ),
        )
        state.load_workspace(live_ws, save_cache=False)
        with state.lock:
            state.mybk_storage_state = None
            state.mybk_session_updated_at = None

        srch_nondemo = _get_json("/api/catalog/tctd-search?q=IM1003")
        assert srch_nondemo["is_demo"] is False
        assert srch_nondemo["has_live_session"] is False

        no_sess_res = _post("/api/workspace/fetch-extra-courses", {"codes": ["IM1003"]})
        assert no_sess_res["ok"] is False
        assert no_sess_res["needs_login"] is True
        assert no_sess_res["codes"] == ["IM1003"]

        # 6. Live session path -> mocked quick_fetch_extra_courses_via_http + SESSION_EXPIRED recovery
        valid_cookies = {
            "cookies": [
                {
                    "name": "JSESSIONID",
                    "value": "jsess_live_initial",
                    "domain": "mybk.hcmut.edu.vn",
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                    "expires": -1,
                }
            ],
            "origins": [],
        }
        refreshed_cookies = {
            "cookies": [
                {
                    "name": "JSESSIONID",
                    "value": "jsess_live_refreshed",
                    "domain": "mybk.hcmut.edu.vn",
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                    "expires": -1,
                }
            ],
            "origins": [],
        }
        with state.lock:
            state.mybk_storage_state = valid_cookies
            state.mybk_session_updated_at = time.monotonic()

        live_calls: list[tuple[str, ...]] = []

        def _fake_quick_fetch(
            existing_workspace: WorkspaceData,
            extra_codes: Any,
            *,
            storage_state: Any = None,
            target_dot_hint: str = "",
            session_out: dict[str, Any] | None = None,
        ) -> WorkspaceData:
            live_calls.append(tuple(extra_codes))
            if session_out is not None:
                session_out.update(refreshed_cookies)
            return existing_workspace.model_copy(
                update={
                    "courses": (
                        *existing_workspace.courses,
                        WorkspaceCourse(
                            code="IM1003",
                            name="Kinh tế học vi mô",
                            credits=3,
                            canonical_category="free_elective",
                            is_mandatory=False,
                            outside_ctdt=True,
                        ),
                    ),
                    "sections": (
                        *existing_workspace.sections,
                        WorkspaceSection(
                            code="IM1003",
                            group="A01",
                            registered=22,
                            capacity=60,
                            slots=(
                                WorkspaceSlot(day=4, start=7, end=9, room="C5-204", campus="CS1"),
                            ),
                        ),
                    ),
                }
            )

        monkeypatch.setattr(
            app_session_runner, "quick_fetch_extra_courses_via_http", _fake_quick_fetch
        )
        live_res = _post(
            "/api/workspace/fetch-extra-courses",
            {"codes": ["IM1003", "IM9999"], "force_include": True},
        )
        assert live_calls == [("IM1003", "IM9999")]
        assert live_res["ok"] is True
        assert live_res["mode"] == "live"
        assert live_res["added_codes"] == ["IM1003"]
        assert live_res["not_found_codes"] == ["IM9999"]
        assert state.mybk_storage_state == refreshed_cookies
        live_im = next(
            c for c in live_res["state"]["result"]["candidates"] if c["code"] == "IM1003"
        )
        assert live_im["outside_ctdt"] is True
        assert live_im["force_included"] is True
        assert live_im["tctd_warning"] is not None
        assert any(c.code == "CO2017" for c in state.workspace.courses)
        assert any(s.code == "CO2017" and s.group == "A01" for s in state.workspace.sections)

        # SESSION_EXPIRED clears session and returns needs_login=True
        def _expired_quick_fetch(*args: Any, **kwargs: Any) -> WorkspaceData:
            raise ValueError("SESSION_EXPIRED: Phiên MyBK đã hết hạn.")

        monkeypatch.setattr(
            app_session_runner, "quick_fetch_extra_courses_via_http", _expired_quick_fetch
        )
        exp_res = _post("/api/workspace/fetch-extra-courses", {"codes": ["IM1007"]})
        assert exp_res["ok"] is False
        assert exp_res["needs_login"] is True
        assert exp_res["codes"] == ["IM1007"]
        assert state.has_mybk_session() is False
        assert state.mybk_storage_state is None

        # 7. HTML/JS contract: required TCTD hooks present, zero unofficial rumor tabs/copy
        with urlopen(f"{base}/", timeout=5) as resp:
            html_text = resp.read().decode("utf-8")
        for dom_id in (
            "btnOpenTctdPicker",
            "tctdPickerModal",
            "inpTctdSearch",
            "tctdFacultyChips",
            "chkTctdIncludeIneligible",
            "stageTuitionHint",
        ):
            assert f'id="{dom_id}"' in html_text

        with urlopen(f"{base}/static/app.js", timeout=5) as resp:
            js_text = resp.read().decode("utf-8")
        for js_token in (
            "/api/catalog/tctd-search",
            "/api/workspace/fetch-extra-courses",
            "btnOpenTctdPicker",
            "tctdPickerModal",
            "inpTctdSearch",
            "tctdFacultyChips",
            "chkTctdIncludeIneligible",
            "stageTuitionHint",
            "free_elective_summary",
            "tctd_warning",
            "outside_ctdt",
            "needs_login",
        ):
            assert js_token in js_text

        html_low = html_text.lower()
        js_low = js_text.lower()
        for forbidden_rumor in ("môn dễ", "mon de", "tin đồn", "review môn", "rumor"):
            assert forbidden_rumor not in html_low
            assert forbidden_rumor not in js_low
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_audit_h3_variant_export_csv_calendar_and_strict_dto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _make_variants_workspace().model_copy(
        update={
            "dot_dk_name": "HK262_D2",
            "dot_start": "20/04/2026 08:00",
            "dot_end": "22/04/2026 17:00",
        }
    )
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(ws, save_cache=False)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _post_raw(path: str, payload: dict[str, Any]) -> tuple[int, bytes, Any]:
        req = Request(
            f"{base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req, timeout=10) as resp:
            return resp.status, resp.read(), resp.headers

    try:
        # 1. Solve with allow_d1_edits=True so rank=1 has >= 2 variants
        status, raw_solve, _ = _post_raw(
            "/api/solve",
            {
                "allowed_prefixes": ["A"],
                "min_credits": 8,
                "max_credits": 12,
                "max_workload": 5,
                "allow_d1_edits": True,
                "max_d1_edits": 1,
            },
        )
        assert status == 200
        solved = json.loads(raw_solve.decode("utf-8"))
        assert solved["result"]["clusters"]
        base_id = solved["result"]["clusters"][0]["selection_id"]

        # 2. StrictInt validation on ExportPlanRequest & CalendarExportRequest (bool, str, 0, 31 -> 400)
        for bad_idx in (True, "2", 0, 31):
            for endpoint, base_body in (
                ("/api/export/plan.csv", {"rank": 1}),
                ("/api/calendar/preview", {"source": "plan", "rank": 1}),
            ):
                with pytest.raises(HTTPError) as exc_bad:
                    _post_raw(
                        endpoint, {**base_body, "selection_id": base_id, "variant_index": bad_idx}
                    )
                assert exc_bad.value.code == 400, (endpoint, bad_idx)

        # 3. Populate variants memo via /api/plan/variants
        real_enum = app_workspace_store.enumerate_cluster_variants
        enum_calls = 0

        def _spy_enum(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
            nonlocal enum_calls
            enum_calls += 1
            return real_enum(*args, **kwargs)

        monkeypatch.setattr(app_workspace_store, "enumerate_cluster_variants", _spy_enum)

        st_var, raw_var, _ = _post_raw(
            "/api/plan/variants", {"rank": 1, "base_selection_id": base_id, "max_variants": 24}
        )
        assert st_var == 200
        var_data = json.loads(raw_var.decode("utf-8"))
        variants = var_data["variants"]
        assert len(variants) >= 2
        assert enum_calls == 1

        v1_groups = {s["code"]: s["to_group"] for s in variants[0]["steps"] if s.get("to_group")}
        v2_groups = {s["code"]: s["to_group"] for s in variants[1]["steps"] if s.get("to_group")}
        diff_codes = [c for c in v2_groups if v2_groups[c] != v1_groups.get(c)]
        assert diff_codes, (v1_groups, v2_groups)
        diff_code = diff_codes[0]
        v2_grp = v2_groups[diff_code]

        # Selection identity, not the displayed index, resolves the actual assignment.
        enum_calls = 0
        st_csv1, raw_csv1, hdr_csv1 = _post_raw(
            "/api/export/plan.csv",
            {"rank": 1, "variant_index": 1, "selection_id": variants[0]["selection_id"]},
        )
        assert st_csv1 == 200
        assert enum_calls == 0
        cd1 = hdr_csv1.get("Content-Disposition", "")
        assert f'filename="hcmut_{ws.term.lower()}_plan_1.csv"' in cd1
        csv1_text = raw_csv1.decode("utf-8-sig")
        assert v1_groups[diff_code] in csv1_text

        # 5. Variant #2 hits _variants_memo (0 extra enumerator calls) across CSV, preview, and ICS
        st_csv2, raw_csv2, hdr_csv2 = _post_raw(
            "/api/export/plan.csv",
            {"rank": 1, "variant_index": 2, "selection_id": variants[1]["selection_id"]},
        )
        assert st_csv2 == 200
        assert enum_calls == 0
        cd2 = hdr_csv2.get("Content-Disposition", "")
        assert f'filename="hcmut_{ws.term.lower()}_plan_1_v2.csv"' in cd2
        csv2_text = raw_csv2.decode("utf-8-sig")
        assert v2_grp in csv2_text

        cal_v2_body = {
            "source": "plan",
            "rank": 1,
            "variant_index": 2,
            "selection_id": variants[1]["selection_id"],
            "plan_scope": "full_semester",
            "include_dkmh_window": True,
        }
        st_prev2, raw_prev2, _ = _post_raw("/api/calendar/preview", cal_v2_body)
        assert st_prev2 == 200
        assert enum_calls == 0
        prev2 = json.loads(raw_prev2.decode("utf-8"))
        assert prev2["selected_variant_index"] == 2
        ev_groups = {str(ev.get("group", "")) for ev in prev2["events"]}
        assert v2_grp in ev_groups
        dkmh_descs = [
            str(ev.get("description", "")) for ev in prev2["events"] if ev.get("is_dkmh_reminder")
        ]
        assert dkmh_descs and f" · Cách 2/{len(variants)}" in dkmh_descs[0]

        st_ics2, raw_ics2, _ = _post_raw("/api/export/calendar.ics", cal_v2_body)
        assert st_ics2 == 200
        assert enum_calls == 0
        ics2_unfolded = re.sub(r"\r?\n[ \t]", "", raw_ics2.decode("utf-8"))
        assert v2_grp in ics2_unfolded
        assert f"Cách 2/{len(variants)}" in ics2_unfolded

        for endpoint in (
            "/api/export/plan.csv",
            "/api/calendar/preview",
            "/api/export/calendar.ics",
        ):
            body = {"rank": 1, "selection_id": "unknown", "variant_index": 30}
            if endpoint != "/api/export/plan.csv":
                body["source"] = "plan"
            with pytest.raises(HTTPError) as invalid:
                _post_raw(endpoint, body)
            assert invalid.value.code == 409

        # 7. _variants_memo clears on workspace reload and misses on filter change
        with st.lock:
            assert len(st._variants_memo) >= 1
        st.load_workspace(ws, save_cache=False)
        with pytest.raises(HTTPError) as stale:
            _post_raw("/api/calendar/preview", cal_v2_body)
        assert stale.value.code == 409
        with st.lock:
            assert len(st._variants_memo) == 0
        enum_calls = 0
        _, solved_raw, _ = _post_raw(
            "/api/solve",
            {
                "allowed_prefixes": ["A"],
                "min_credits": 8,
                "max_credits": 12,
                "max_workload": 5,
                "allow_d1_edits": True,
                "max_d1_edits": 1,
            },
        )
        _post_raw(
            "/api/plan/variants",
            {
                "rank": 1,
                "base_selection_id": json.loads(solved_raw)["result"]["clusters"][0][
                    "selection_id"
                ],
                "max_variants": 24,
            },
        )
        assert enum_calls == 1
        _, solved_raw, _ = _post_raw(
            "/api/solve",
            {
                "allowed_prefixes": ["A"],
                "min_credits": 8,
                "max_credits": 12,
                "max_workload": 5,
                "allow_d1_edits": False,
                "max_d1_edits": 0,
            },
        )
        _post_raw(
            "/api/plan/variants",
            {
                "rank": 1,
                "base_selection_id": json.loads(solved_raw)["result"]["clusters"][0][
                    "selection_id"
                ],
                "max_variants": 24,
            },
        )
        assert enum_calls == 2
    finally:
        server.shutdown()
        th.join()
        server.server_close()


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


def test_audit_m1_course_sections_hits_busy_sorting_and_busy_lock_warnings() -> None:
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="SP1033", name="Kinh tế chính trị", credits=2, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO3065", name="CNPM nâng cao", credits=3, mandatory_term=4),
        ),
        registered_d1={"SP1033": "A01"},
        sections=(
            # D1 SP1033: A01 (D1 orig, busy T2 P2-4), A02 (free T4 P2-4), A03 (busy T2 P3-5)
            WorkspaceSection(
                code="SP1033",
                group="A01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H1-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SP1033",
                group="A02",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H1-102", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SP1033",
                group="A03",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=3, end=5, room="H1-103", campus="CS2"),),
            ),
            # CO2017: A01 (busy T2 P2-4), A02 (free T4 P7-9), A03 (free T6 P7-9)
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A03",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="H6-203", campus="CS2"),),
            ),
            # CO3065: only A01 (busy T2 P2-4) -> excluded by busy, retained in course_sections
            WorkspaceSection(
                code="CO3065",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-301", campus="CS2"),),
            ),
        ),
    )

    busy = (CustomBusySlot(day=2, start_period=2, end_period=4),)
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=2,
            max_credits=10,
            allowed_prefixes=("A",),
            max_workload=5,
            custom_busy_slots=busy,
        ),
    )
    assert res["status"] == "OPTIMAL"
    assert res["pin_errors"] == []
    assert res["busy_lock_warnings"] == []

    # CO3065 retained in course_sections with hits_busy=True
    assert res["course_sections"]["CO3065"][0]["hits_busy"] is True

    # CO2017 sorts non-busy (A02, A03) before busy (A01)
    co2017_secs = res["course_sections"]["CO2017"]
    assert [s["group"] for s in co2017_secs] == ["A02", "A03", "A01"]
    assert [s["hits_busy"] for s in co2017_secs] == [False, False, True]

    # D1 SP1033 keeps D1 original (A01) first even when busy, then free (A02), then busy (A03)
    sp_secs = res["course_sections"]["SP1033"]
    assert [s["group"] for s in sp_secs] == ["A01", "A02", "A03"]
    assert [s["is_d1_original"] for s in sp_secs] == [True, False, False]
    assert [s["hits_busy"] for s in sp_secs] == [True, False, True]

    # Locking busy sections stays OPTIMAL with zero pin_errors and emits busy_lock_warnings
    res_locked = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=2,
            max_credits=10,
            allowed_prefixes=("A",),
            max_workload=5,
            custom_busy_slots=busy,
            locked_groups={"CO3065": "A01", "SP1033": "A02"},
        ),
    )
    assert res_locked["status"] == "OPTIMAL"
    assert res_locked["pin_errors"] == []
    assert len(res_locked["busy_lock_warnings"]) == 1
    warn = res_locked["busy_lock_warnings"][0]
    assert warn["code"] == "CO3065" and warn["group"] == "A01"
    assert "trùng giờ bận" in warn["reason"]

    # Also verify D1 locked onto a busy group emits a non-blocking warning
    res_d1_busy_lock = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=2,
            max_credits=10,
            allowed_prefixes=("A",),
            max_workload=5,
            custom_busy_slots=busy,
            locked_groups={"SP1033": "A03"},
        ),
    )
    assert res_d1_busy_lock["status"] == "OPTIMAL"
    assert res_d1_busy_lock["pin_errors"] == []
    assert any(
        w["code"] == "SP1033" and w["group"] == "A03"
        for w in res_d1_busy_lock["busy_lock_warnings"]
    )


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


def test_audit_m3_max_workload_enforced_on_heavy_retakes_option_a() -> None:
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(
                code="CO3005", name="Nguyên lý Ngôn ngữ Lập trình", credits=4, groups=("C",)
            ),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4, groups=("A",)),
        ),
        grades=(
            Grade(code="CO3005", letter="C", score=6.0, attempted=True),
            Grade(code="MT1005", letter="C", score=6.0, attempted=True),
        ),
        sections=(
            WorkspaceSection(
                code="CO3005",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=5, room="H6-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="MT1005",
                group="A01",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=5, room="H1-101", campus="CS2"),),
            ),
        ),
    )

    # CO3005 retake still has workload=4/5 after -2đ discount -> excluded at max_workload=3;
    # MT1005 retake has workload=2/5 -> remains eligible.
    res = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=4,
            max_credits=8,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
        ),
    )
    cand_codes = {c["code"] for c in res["candidates"]}
    excl_map = {e["code"]: e for e in res["excluded"]}
    assert "MT1005" in cand_codes
    assert "CO3005" not in cand_codes
    assert "CO3005" in excl_map
    assert excl_map["CO3005"]["category"] == "filtered"
    assert "vượt ngưỡng" in excl_map["CO3005"]["reason"]

    # Explicit override (force_include_codes) allows CO3005 back in
    res_ov = solve_interactive(
        ws,
        InteractiveFilter(
            min_credits=4,
            max_credits=8,
            allowed_prefixes=("A",),
            max_workload=3,
            tier2_mode="balanced",
            force_include_codes=("CO3005",),
        ),
    )
    assert "CO3005" in {c["code"] for c in res_ov["candidates"]}


def test_audit_m6_fetch_extra_courses_unhides_excluded_and_public_demo_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Public demo server with preloaded demo workspace (session-isolated cloud mode):
    #    succeeds (200) and unhides excluded codes on both new and already-present courses.
    srv_demo, _ = create_server(
        host="0.0.0.0", port=0, root_dir=tmp_path / "pub_demo", public_demo=True
    )
    base_demo = f"http://127.0.0.1:{srv_demo.server_address[1]}"
    th_demo = threading.Thread(target=srv_demo.serve_forever, daemon=True)
    th_demo.start()

    def _post_with_opener(
        opener: Any, base_url: str, csrf: str, path: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        req = Request(
            f"{base_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with opener.open(req, timeout=10) as resp:
            assert resp.status == 200
            return json.loads(resp.read().decode("utf-8"))

    try:
        jar_demo = CookieJar()
        op_demo = build_opener(HTTPCookieProcessor(jar_demo))
        with op_demo.open(f"{base_demo}/", timeout=10) as r_home:
            m_csrf = re.search(
                r'name="csrf-token" content="([^"]+)"', r_home.read().decode("utf-8")
            )
        assert m_csrf is not None
        csrf_demo = m_csrf.group(1)

        with op_demo.open(f"{base_demo}/api/state", timeout=10) as r_st:
            init_st = json.loads(r_st.read().decode("utf-8"))
        assert init_st["is_demo"] is True
        assert init_st["public_demo"] is True

        # Put IM1003 in excluded_codes via /api/solve before fetching it
        _post_with_opener(
            op_demo,
            base_demo,
            csrf_demo,
            "/api/solve",
            {
                "allowed_prefixes": [],
                "min_credits": 6,
                "max_credits": 22,
                "max_workload": 5,
                "excluded_codes": ["IM1003"],
            },
        )
        demo_add = _post_with_opener(
            op_demo,
            base_demo,
            csrf_demo,
            "/api/workspace/fetch-extra-courses",
            {"codes": ["IM1003"], "force_include": True},
        )
        assert demo_add["ok"] is True
        assert demo_add["mode"] == "demo"
        assert demo_add["unhidden_codes"] == ["IM1003"]
        assert "IM1003" not in demo_add["state"]["filter"]["excluded_codes"]
        assert any(c["code"] == "IM1003" for c in demo_add["state"]["result"]["candidates"])

        # Already-present code re-excluded then fetched again must ALSO be unhidden
        _post_with_opener(
            op_demo,
            base_demo,
            csrf_demo,
            "/api/solve",
            {
                "allowed_prefixes": [],
                "min_credits": 6,
                "max_credits": 22,
                "max_workload": 5,
                "excluded_codes": ["IM1003"],
            },
        )
        demo_readd = _post_with_opener(
            op_demo,
            base_demo,
            csrf_demo,
            "/api/workspace/fetch-extra-courses",
            {"codes": ["IM1003"], "force_include": False},
        )
        assert demo_readd["ok"] is True
        assert demo_readd["unhidden_codes"] == ["IM1003"]
        assert "IM1003" not in demo_readd["state"]["filter"]["excluded_codes"]

        # 2. Public demo server with uploaded real (non-demo) JSON workspace -> 403 PUBLIC_DEMO
        real_ws = _sample_hk262_workspace().model_copy(
            update={
                "scan_audit": ScanAudit(source_mode="mybk_live_http", read_only_verified=True),
            }
        )
        loaded_real = _post_with_opener(
            op_demo,
            base_demo,
            csrf_demo,
            "/api/workspace/load",
            {"source": "json", "workspace": real_ws.model_dump(mode="json")},
        )
        assert loaded_real["ok"] is True

        with op_demo.open(f"{base_demo}/api/state", timeout=10) as r_st2:
            real_st = json.loads(r_st2.read().decode("utf-8"))
        assert real_st["is_demo"] is False
        assert real_st["public_demo"] is True

        with op_demo.open(f"{base_demo}/api/catalog/tctd-search?q=IM", timeout=10) as resp:
            assert resp.status == 200
            search_res = json.loads(resp.read().decode("utf-8"))
        assert search_res["is_demo"] is False
        assert search_res["public_demo"] is True
        assert search_res["has_live_session"] is False

        req_forbid = Request(
            f"{base_demo}/api/workspace/fetch-extra-courses",
            data=json.dumps({"codes": ["IM1003"], "force_include": True}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_demo},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_403:
            op_demo.open(req_forbid, timeout=10)
        assert exc_403.value.code == 403
        err_payload = json.loads(exc_403.value.read().decode("utf-8"))
        assert err_payload.get("code") == "PUBLIC_DEMO"
        assert "csrf" not in str(err_payload.get("error", "")).lower()
    finally:
        srv_demo.shutdown()
        th_demo.join()
        srv_demo.server_close()

    # 3. Live mode also strips added codes from cur_flt.excluded_codes & returns unhidden_codes
    srv_live, st_live = create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path / "live_srv", public_demo=False
    )
    base_live = f"http://127.0.0.1:{srv_live.server_address[1]}"
    th_live = threading.Thread(target=srv_live.serve_forever, daemon=True)
    th_live.start()
    try:
        live_ws = _sample_hk262_workspace().model_copy(
            update={"scan_audit": ScanAudit(source_mode="mybk_live_http", read_only_verified=True)}
        )
        st_live.load_workspace(live_ws, save_cache=False)
        st_live.mybk_storage_state = {"cookies": [{"name": "JSESSIONID", "value": "live_sid"}]}
        st_live.mybk_session_updated_at = time.monotonic()
        with st_live.lock:
            st_live.last_filter = InteractiveFilter(
                allowed_prefixes=("A",),
                min_credits=8,
                max_credits=18,
                max_workload=5,
                excluded_codes=("IM1003",),
            )

        def _fake_live_fetch(
            existing_workspace: WorkspaceData,
            extra_codes: Any,
            *,
            storage_state: Any = None,
            target_dot_hint: str = "",
            session_out: dict[str, Any] | None = None,
        ) -> WorkspaceData:
            return existing_workspace.model_copy(
                update={
                    "courses": (
                        *existing_workspace.courses,
                        WorkspaceCourse(
                            code="IM1003",
                            name="Kinh tế học vi mô",
                            credits=3,
                            canonical_category="free_elective",
                            is_mandatory=False,
                            outside_ctdt=True,
                        ),
                    ),
                    "sections": (
                        *existing_workspace.sections,
                        WorkspaceSection(
                            code="IM1003",
                            group="A01",
                            registered=10,
                            capacity=60,
                            slots=(
                                WorkspaceSlot(day=5, start=7, end=9, room="C5-204", campus="CS1"),
                            ),
                        ),
                    ),
                }
            )

        monkeypatch.setattr(
            app_session_runner, "quick_fetch_extra_courses_via_http", _fake_live_fetch
        )
        req_live = Request(
            f"{base_live}/api/workspace/fetch-extra-courses",
            data=json.dumps({"codes": ["IM1003"], "force_include": True}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st_live.csrf_token},
            method="POST",
        )
        with urlopen(req_live, timeout=10) as resp_live:
            assert resp_live.status == 200
            live_res = json.loads(resp_live.read().decode("utf-8"))
        assert live_res["ok"] is True
        assert live_res["mode"] == "live"
        assert live_res["unhidden_codes"] == ["IM1003"]
        assert "IM1003" not in (st_live.last_filter.excluded_codes if st_live.last_filter else ())
        assert any(c["code"] == "IM1003" for c in live_res["state"]["result"]["candidates"])
    finally:
        srv_live.shutdown()
        th_live.join()
        srv_live.server_close()


def test_audit_l1_gpa_reverse_solver_pending_retake_floor_and_piecewise_exactness() -> None:
    from hcmut_planner.rules.gpa import _solve_required_term_avg_gpa4

    # 1. Pending active retake (3 TC C=2.0) on GPA 3.05: target <= 3.05 MUST be already_met (0.0)
    s_ret = {
        "current": {"gpa_credits": 20, "total_points_4": 61.0, "total_points_10": 152.5},
        "graded_courses": [
            {
                "code": "MT1005",
                "credits": 3,
                "gpa4": 2.0,
                "score": 6.0,
                "counted_in_gpa": True,
            }
        ],
    }
    for tgt in (2.80, 3.00, 3.05):
        proj = simulate_gpa_projection(
            s_ret,
            active_targets=[{"code": "MT1005", "credits": 3, "target_letter": "B+"}],
            target_cum_gpa4=tgt,
        )
        assert proj["target_status"] == "already_met", (tgt, proj)
        assert proj["required_term_avg_gpa4"] == 0.0
        assert proj["max_achievable_gpa4"] == 3.35

    proj_310 = simulate_gpa_projection(
        s_ret,
        active_targets=[{"code": "MT1005", "credits": 3, "target_letter": "B+"}],
        target_cum_gpa4=3.10,
    )
    assert proj_310["target_status"] == "feasible"
    assert proj_310["required_term_avg_gpa4"] == 2.33

    proj_350 = simulate_gpa_projection(
        s_ret,
        active_targets=[{"code": "MT1005", "credits": 3, "target_letter": "B+"}],
        target_cum_gpa4=3.50,
    )
    assert proj_350["target_status"] == "impossible"
    assert proj_350["required_term_avg_gpa4"] == 5.0
    assert proj_350["max_achievable_gpa4"] == 3.35

    # 2. Mixed pending new (3 TC, floor 0) + pending retake (3 TC, floor 3.0) piecewise-linear exactness
    s_mix = {
        "current": {"gpa_credits": 20, "total_points_4": 60.0, "total_points_10": 150.0},
        "graded_courses": [
            {
                "code": "CO2017",
                "credits": 3,
                "gpa4": 3.0,
                "score": 7.5,
                "counted_in_gpa": True,
            }
        ],
    }
    mix_targets = [
        {"code": "CO2003", "credits": 3, "target_letter": "B+"},
        {"code": "CO2017", "credits": 3, "target_letter": "B+"},
    ]
    assert (
        simulate_gpa_projection(s_mix, active_targets=mix_targets, target_cum_gpa4=2.60)[
            "target_status"
        ]
        == "already_met"
    )
    p_mix_low = simulate_gpa_projection(s_mix, active_targets=mix_targets, target_cum_gpa4=2.80)
    assert p_mix_low["target_status"] == "feasible"
    assert p_mix_low["required_term_avg_gpa4"] == 1.47
    p_mix_high = simulate_gpa_projection(s_mix, active_targets=mix_targets, target_cum_gpa4=3.05)
    assert p_mix_high["target_status"] == "feasible"
    assert p_mix_high["required_term_avg_gpa4"] == 3.19

    # 3. Multi-floor pending retakes + new course: verify F(req) == target * cr_total across segments
    pending_multi = [(3, 0.0), (3, 1.0), (4, 2.5)]
    fixed_pts4 = 50.0
    cr_total = 23
    for tgt in (2.30, 2.55, 2.95, 3.30):
        req_r, max_ach, st_r = _solve_required_term_avg_gpa4(
            fixed_pts4, cr_total, tgt, pending_multi
        )
        assert req_r is not None
        assert st_r == "feasible"
        assert max_ach == round((50.0 + 3 * 4.0 + 3 * 3.0 + 4 * 1.5) / cr_total, 2)
        achieved_pts = fixed_pts4 + sum(cr * max(0.0, req_r - flr) for cr, flr in pending_multi)
        # req_r is rounded to 2 decimals -> max residual <= 0.005 * sum(credits) = 0.05
        assert abs(achieved_pts - tgt * cr_total) <= 0.05 + 1e-9, (tgt, req_r, achieved_pts)

    # 4. Degenerate retake of already-A (4.0) course: zero division safe + exact max_achievable
    s_deg = {
        "current": {"gpa_credits": 20, "total_points_4": 60.0, "total_points_10": 150.0},
        "graded_courses": [
            {
                "code": "MT1003",
                "credits": 3,
                "gpa4": 4.0,
                "score": 9.0,
                "counted_in_gpa": True,
            }
        ],
    }
    p_deg_met = simulate_gpa_projection(
        s_deg,
        active_targets=[{"code": "MT1003", "credits": 3, "target_letter": "A"}],
        target_cum_gpa4=3.00,
    )
    assert p_deg_met["target_status"] == "already_met"
    assert p_deg_met["required_term_avg_gpa4"] == 0.0
    assert p_deg_met["max_achievable_gpa4"] == 3.0

    p_deg_imp = simulate_gpa_projection(
        s_deg,
        active_targets=[{"code": "MT1003", "credits": 3, "target_letter": "A"}],
        target_cum_gpa4=3.20,
    )
    assert p_deg_imp["target_status"] == "impossible"
    assert p_deg_imp["max_achievable_gpa4"] == 3.0
    assert p_deg_imp["required_term_avg_gpa4"] is not None
    assert p_deg_imp["required_term_avg_gpa4"] > 4.0

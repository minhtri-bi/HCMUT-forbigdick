"""Unit and integration tests for HCMUT rules, interactive CP-SAT solver, MyBK scanner, and web UI."""

from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

import pytest
from pydantic import ValidationError

from hcmut_planner import webapp
from hcmut_planner.assemble import build_snapshot
from hcmut_planner.cli import _default_local_root
from hcmut_planner.engine import audit as audit_snapshot
from hcmut_planner.gpa_engine import (
    HCMUT_GRADE_SCALE,
    build_gpa_workspace_summary,
    calculate_course_target,
    classify_gpa4,
    next_gpa_tier,
    round_score_1,
    score_to_grade,
    simulate_gpa_projection,
)
from hcmut_planner.hcmut_rules import (
    PLAN_RANKING_LABELS,
    PLAN_RANKING_WEIGHTS,
    WORKLOAD_RUBRIC,
    WORKLOAD_SCALE,
    assess_course,
    build_plan_ranking_rubric,
    check_tctl_gate,
    course_catalog_label,
    evaluate_standing,
    focus_relevance,
    is_project_course,
    is_retake_eligible_course,
    load_local_khmt_enrichment,
    pe_part,
    reconcile_earned_credits,
)
from hcmut_planner.models import Course, Grade, Profile, Rule, Snapshot
from hcmut_planner.mybk_scanner import (
    ALLOWED_DKMH_POST,
    _expand_sparse_search_prefixes,
    extract_active_from_tkb_json,
    extract_dot_dk_code,
    is_request_allowed_readonly,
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
from hcmut_planner.planner_advanced import (
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
    export_clusters_csv,
    export_plan_detail_csv,
    score_plan_rubric,
    solve_interactive,
)
from hcmut_planner.tables import campus, normalize_mybk_grade, parse_tables, parse_week_mask
from hcmut_planner.webapp import ScanStartRequest, create_server


def test_tables_handles_b10_b11_campus_and_mybk_special_grade_codes():
    assert campus("", "B10-205") == "CS1"
    assert campus("", "B11-101") == "CS1"
    assert campus("", "C10-302") == "CS1"
    assert campus("", "H6-201") == "CS2"

    assert normalize_mybk_grade(None, "12") == ("MT", None)
    assert normalize_mybk_grade(None, "21") == ("DT", None)
    assert normalize_mybk_grade("--", "13") == (None, None)
    assert normalize_mybk_grade("C", "6.0") == ("C", 6.0)

    header = ["Mã MH", "Điểm số", "Điểm chữ"]
    rows = [
        ["LA1003", "12", "--"],
        ["MI1003", "21", ""],
        ["MT1005", "6.0", "C"],
    ]
    parsed = parse_tables([[header, *rows]], "grades")
    assert parsed == [
        {"code": "LA1003", "letter": "MT", "score": None, "attempted": False},
        {"code": "MI1003", "letter": "DT", "score": None, "attempted": False},
        {"code": "MT1005", "letter": "C", "score": 6.0, "attempted": False},
    ]

    assert parse_week_mask("123--678---") == (1, 2, 3, 6, 7, 8)


def test_assemble_drops_group_k_activity_courses():
    cat = {
        "courses": [
            {"code": "CO2017", "name": "Hệ điều hành", "credits": 3},
            {"code": "SA0002", "name": "Hoạt động công tác xã hội", "credits": 0},
        ],
        "blocks": {},
        "groups": {},
        "memberships": {
            "CO2017": [{"group": "C"}],
            "SA0002": [{"group": "K"}],
        },
    }
    snap = build_snapshot(cat, {"mandatory_terms": {"CO2017": 4}}, [], [], [], "262", None, [], [])
    assert [c.code for c in snap.courses] == ["CO2017"]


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
            group="A03",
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
        # 1. GET / returns HTML with CSRF token
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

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
            data=b'{"rank":1}',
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
        assert "scroll-padding-top" in css_text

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
    assert len(WORKLOAD_RUBRIC) == 5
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
    assert len(r_new["workload_rubric"]) == 5 and len(r_new["workload_scale"]) == 5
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

    # CLI audit engine also blocks 0-credit courses from grade_improvement=True
    snap = Snapshot(
        schema_version=1,
        term="HK262",
        active=(),
        blocks={},
        sections=(),
        courses=(
            Course(code="LA1053", name="Tiếng Nhật 2", credits=0),
            Course(code="MT1005", name="Giải tích 2", credits=4),
        ),
        grades=(
            Grade(code="LA1053", letter="C", score=6.1, attempted=True),
            Grade(code="MT1005", letter="C", score=6.0, attempted=True),
        ),
    )
    aud = audit_snapshot(snap, Profile(offering_term="HK262", grade_improvement=True))
    assert "MT1005" in {c.course.code for c in aud.candidates}
    assert "LA1053" not in {c.course.code for c in aud.candidates}
    assert "not eligible for grade improvement" in aud.excluded["LA1053"]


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

    # Case 3: CLI audit engine keeps failed 0-credit courses eligible to retake
    snap = Snapshot(
        schema_version=1,
        term="HK262",
        active=(),
        blocks={},
        sections=(),
        courses=(Course(code="LA1053", name="Tiếng Nhật 2", credits=0),),
        grades=(Grade(code="LA1053", letter="F", score=2.5, attempted=True),),
    )
    aud = audit_snapshot(snap, Profile(offering_term="HK262", grade_improvement=False))
    assert "LA1053" in {c.course.code for c in aud.candidates}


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

    monkeypatch.setattr(webapp, "scan_mybk_readonly", _fake_scan)
    app_st = webapp.AppState(root_dir=tmp_path / "scan_state")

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
    valid_modes = ("balanced", "max_credits", "keep_d1", "light_load", "gpa_boost", "free_days")
    expected_keys = [
        "credits_progress",
        "curriculum_unlock",
        "d1_stability",
        "workload_balance",
        "academic_fit",
        "seat_safety",
        "schedule_quality",
        "weekly_rhythm",
    ]
    valid_grades = {"Rất đẹp", "Tốt", "Khá", "Cân nhắc"}

    # e) InteractiveFilter accepts all 6 rank_mode values and rejects invalid values
    for mode in valid_modes:
        assert sum(PLAN_RANKING_WEIGHTS[mode].values()) == 100
        assert PLAN_RANKING_LABELS.get(mode)
        rubric = build_plan_ranking_rubric(mode)
        assert [item["key"] for item in rubric] == expected_keys
        assert sum(item["max_score"] for item in rubric) == 100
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
    assert res_a["required_avg"] == 8.88
    assert res_a["status"] == "stretch"
    assert res_a["max_possible_score"] == 9.1
    assert res_a["max_possible_letter"] == "A"
    matrix_map = {m["letter"]: m for m in res_a["targets_matrix"]}
    assert [m["letter"] for m in res_a["targets_matrix"]] == ["D", "C", "C+", "B", "B+", "A", "A+"]
    assert matrix_map["D"]["status"] == "guaranteed" and matrix_map["D"]["required_avg"] == 0.0
    assert matrix_map["B+"]["status"] == "feasible" and matrix_map["B+"]["required_avg"] == 7.88
    assert matrix_map["A+"]["status"] == "impossible" and matrix_map["A+"]["required_avg"] == 10.88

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
    assert res_4["required_avg"] == 7.71
    assert res_4["status"] == "feasible"

    two_comps = [
        {"name": "Giữa kỳ", "weight": 30, "score": 5.0},
        {"name": "Cuối kỳ", "weight": 70, "score": None},
    ]
    res_2_imp = calculate_course_target(two_comps, target_letter="A+")
    assert res_2_imp["status"] == "impossible"
    assert res_2_imp["required_avg"] == 11.43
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
    assert res_10["weight_valid"] is True and res_10["required_avg"] == 8.0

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

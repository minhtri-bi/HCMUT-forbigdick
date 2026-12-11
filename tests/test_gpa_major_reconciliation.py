"""Comprehensive unit & API tests for MyBK CTĐT metadata, GPA reconciliation & live program override."""

from __future__ import annotations

import io
import json
import re
import threading
from http.client import HTTPMessage
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener, urlopen
from urllib.response import addinfourl

import pytest

from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    ScanAudit,
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.enrichment import _prepare_course_enrichment
from hcmut_planner.mybk.http_client import (
    ScanProgress,
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
)
from hcmut_planner.mybk.parsers import (
    parse_mybk_ctdt_api_json,
    parse_mybk_ctdt_tables,
)
from hcmut_planner.mybk.scanner import _scan_mybk_via_http
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    evaluate_curriculum_health,
    evaluate_standing,
    is_non_gpa_course,
)
from hcmut_planner.rules.gpa import (
    build_gpa_workspace_summary,
    calculate_course_target,
    round_score_1,
)
from hcmut_planner.webapp import create_server


def _slot(day: int = 2, start: int = 2, end: int = 4) -> WorkspaceSlot:
    return WorkspaceSlot(
        day=day,
        start=start,
        end=end,
        room="H6-201",
        campus="CS2",
        weeks=tuple(range(1, 16)),
        weeks_raw="1-15",
    )


def test_parse_mybk_ctdt_api_and_html_preserves_metadata_retakes_and_credits():
    api = parse_mybk_ctdt_api_json(
        student_info={"id": 42, "code": "2410123", "classCode": "MT24KH01"},
        ctdt_info={
            "tenctdt": "Khoa học Máy tính",
            "mactdt": "DH_CQ_MT_NG_7480101_2024",
            "tenkhoa": "Khoa Khoa học và Kỹ thuật Máy tính",
            "namapdung": "2024",
            "sotctl": "50/132",
            "tbtlhe10": "7.45/10",
            "tbtlhe4": "--",
        },
        ctdt_rows=[
            {
                "mamonhoc": "CO1005",
                "tenmonhoc": "Nhập môn điện toán",
                "sotc": 3,
                "diemchu": "B",
                "diemso": 7.5,
                "tenkhoikienthuc": "Cơ sở ngành",
                "khoikienthucbatbuoc": True,
            },
            {
                "mamonhoc": "MT1003",
                "tenmonhoc": "Giải tích 1",
                "sotc": 4,
                "diemchu": "F",
                "diemso": 3.0,
                "tenkhoikienthuc": "Toán và KHTN",
                "khoikienthucbatbuoc": True,
            },
            {
                "mamonhoc": "LA1003",
                "tenmonhoc": "Anh văn 1",
                "sotc": 2,
                "diemchu": "M",
                "diemso": None,
                "tenkhoikienthuc": "Ngoại ngữ",
                "khoikienthucbatbuoc": True,
            },
        ],
        grade_rows=[
            # Retake scored LOWER (C 6.0) after prior B (7.5): MUST keep B (7.5) with attempts=2
            {
                "maHocKy": "20241",
                "maMonHoc": "CO1005",
                "tenMonHoc": "Nhập môn điện toán",
                "soTinChi": 3,
                "diemChu": "B",
                "diemSo": 7.5,
                "diemDat": True,
            },
            {
                "maHocKy": "20242",
                "maMonHoc": "CO1005",
                "tenMonHoc": "Nhập môn điện toán",
                "soTinChi": 3,
                "diemChu": "C",
                "diemSo": 6.0,
                "diemDat": True,
            },
            # Retake passing after F even when diemDat is omitted: MUST replace F with B (7.4), attempts=2
            {
                "maHocKy": "20241",
                "maMonHoc": "MT1003",
                "tenMonHoc": "Giải tích 1",
                "soTinChi": 4,
                "diemChu": "F",
                "diemSo": 3.0,
                "diemDat": False,
            },
            {
                "maHocKy": "20242",
                "maMonHoc": "MT1003",
                "tenMonHoc": "Giải tích 1",
                "soTinChi": 4,
                "diemChu": "B",
                "diemSo": 7.4,
                "diemDat": None,
            },
            # Duplicate identical row in same term must NOT inflate attempts
            {
                "maHocKy": "20242",
                "maMonHoc": "MT1003",
                "tenMonHoc": "Giải tích 1",
                "soTinChi": 4,
                "diemChu": "B",
                "diemSo": 7.4,
                "diemDat": None,
            },
            # Empty/diemDat=1 must not overwrite MT on LA1003
            {"maHocKy": "20241", "maMonHoc": "LA1003", "diemChu": "", "diemSo": None, "diemDat": 1},
            # BANGDIEM_MONHOC-only course absent from ctdt_rows -> outside_ctdt=True
            {
                "maHocKy": "20242",
                "maMonHoc": "IM1003",
                "tenMonHoc": "Kinh tế học vi mô",
                "soTinChi": 3,
                "diemChu": "A",
                "diemSo": 8.8,
                "diemDat": True,
            },
        ],
        grade_terms=[
            {
                "maNamHocHocKy": "20242",
                "soTCTLChung": 50,
                "diemTBTLChung": 3.8,  # 10-point low GPA must NEVER be misclassified into gpa_4
            }
        ],
    )

    assert api["program_name"] == "Khoa học Máy tính"
    assert api["program_code"] == "DH_CQ_MT_NG_7480101_2024"
    assert api["faculty_name"] == "Khoa Khoa học và Kỹ thuật Máy tính"
    assert api["cohort_year"] == 2024
    assert api["earned_credits"] == 50
    assert api["total_credits_required"] == 132
    assert api["gpa_4"] is None
    assert api["gpa_10"] == pytest.approx(7.45)

    assert api["grades"]["CO1005"].letter == "B"
    assert api["grades"]["CO1005"].score == pytest.approx(7.5)
    assert api["grades"]["CO1005"].attempts == 2

    assert api["grades"]["MT1003"].letter == "B"
    assert api["grades"]["MT1003"].score == pytest.approx(7.4)
    assert api["grades"]["MT1003"].attempts == 2

    assert api["grades"]["LA1003"].letter == "MT"
    assert api["grades"]["LA1003"].attempts == 1

    assert api["courses"]["CO1005"].outside_ctdt is False
    assert api["courses"]["IM1003"].outside_ctdt is True

    # Verify low 10-pt fallback (<= 4.0) fills gpa_10, NEVER gpa_4
    low_10_api = parse_mybk_ctdt_api_json(
        student_info={},
        ctdt_info={"tbtlhe4": "--", "tongtc": 130},
        ctdt_rows=[],
        grade_rows=[],
        grade_terms=[{"maNamHocHocKy": "20242", "soTCTLChung": 12, "diemTBTLChung": 3.7}],
    )
    assert low_10_api["gpa_4"] is None
    assert low_10_api["gpa_10"] == pytest.approx(3.7)
    assert low_10_api["total_credits_required"] == 130

    # Verify HTML CTĐT parser denominator, metadata, and keep-highest-grade merge
    html_parsed = parse_mybk_ctdt_tables(
        (
            "Ngành: Khoa học Máy tính - DH_MT_7480101_2024\n"
            "Khoa: Khoa học và Kỹ thuật Máy tính\n"
            "Năm áp dụng: 2024\n"
            "Số tín chỉ tích lũy: 20/128\n"
        ),
        [
            [
                ["1", "MT1003", "Giải tích 1", "7.5", "B", "4"],
                ["2", "MT1003", "Giải tích 1", "6.0", "C", "4"],
                ["3", "CO1007", "Cấu trúc rời rạc", "3.0", "F", "4"],
                ["4", "CO1007", "Cấu trúc rời rạc", "8.6", "A", "4"],
            ]
        ],
    )
    assert html_parsed["earned_credits"] == 20
    assert html_parsed["total_credits_required"] == 128
    assert html_parsed["program_code"] == "DH_MT_7480101_2024"
    assert html_parsed["faculty_name"] == "Khoa học và Kỹ thuật Máy tính"
    assert html_parsed["cohort_year"] == 2024
    assert html_parsed["grades"]["MT1003"].letter == "B"
    assert html_parsed["grades"]["MT1003"].attempts == 2
    assert html_parsed["grades"]["CO1007"].letter == "A"
    assert html_parsed["grades"]["CO1007"].attempts == 2


def test_prepare_course_enrichment_enforces_catalog_zero_tc_non_gpa_and_clears_outside_ctdt():
    ctdt_data = {
        "program_name": "Khoa học Máy tính",
        "program_code": "DH_CQ_MT_NG_7480101_2024",
        "faculty_name": "Khoa học và Kỹ thuật Máy tính",
        "cohort_year": 2024,
        "student_class": "MT24KH01",
        "earned_credits": 11,
        "total_credits_required": 128,
        "gpa_4": 3.1,
        "gpa_10": 7.6,
        "courses": {
            # MyBK nominal credits on MI1003 (8 TC) and PE1041 (1 TC) must be zeroed by catalog
            "MI1003": WorkspaceCourse(code="MI1003", name="Giáo dục quốc phòng", credits=8),
            "PE1041": WorkspaceCourse(code="PE1041", name="Cầu lông", credits=1),
            # Course found only in BANGDIEM_MONHOC but actually in KHMT CTĐT -> outside_ctdt cleared
            "CO1005": WorkspaceCourse(
                code="CO1005", name="Nhập môn điện toán", credits=3, outside_ctdt=True
            ),
            # Truly outside-CTĐT course stays outside_ctdt=True
            "ZZ9999": WorkspaceCourse(
                code="ZZ9999", name="Môn ngoài CTĐT", credits=3, outside_ctdt=True
            ),
        },
        "grades": {
            "MI1003": Grade(code="MI1003", letter="B", score=7.5),
            "PE1041": Grade(code="PE1041", letter="C", score=6.0),
            "CO1005": Grade(code="CO1005", letter="A", score=8.8),
            "ZZ9999": Grade(code="ZZ9999", letter="B+", score=8.1),
        },
    }
    tkb_data = {
        "active_term": "20252",
        "student_class": "MT24KH01",
        "active": [],
        "active_courses": {},
        "detected_prefix": "L",
        "tkb_rows": [],
    }
    enriched = _prepare_course_enrichment(
        ctdt_data=ctdt_data,
        tkb_data=tkb_data,
        registered_d1={},
        enrichment={},
    )
    cmap = enriched["courses_map"]
    assert enriched["matched_program_id"].startswith("cse__khoa_hoc_may_tinh__")
    assert cmap["MI1003"].credits == 0
    assert cmap["PE1041"].credits == 0
    assert cmap["CO1005"].outside_ctdt is False
    assert cmap["ZZ9999"].outside_ctdt is True


def test_tkb_only_scan_preserves_profile_and_synthesizes_courses():
    token_val = "jwt-tkb-only-999"

    def _resp(url: str, status: int, body: str, ctype: str = "application/json; charset=utf-8"):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = ctype
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK"
        return r

    prog = ScanProgress()
    client = _ReadOnlyHttpClient(
        {"cookies": [{"name": "TGC", "value": "ok"}], "origins": []}, prog=prog
    )

    class _TkbHandler(HTTPSHandler):
        def https_open(self, req: Request):
            parts = urlsplit(req.full_url)
            if parts.path.startswith("/app/login"):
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
                            "data": {
                                "id": 77,
                                "code": "2510777",
                                "classCode": "MT25KH01",
                                "majorName": "Khoa học Máy tính",
                            },
                        }
                    ),
                )
            if parts.path == "/api/v1/semester-year/short":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {"code": "200", "data": [{"semesterYear": "20252", "isCurrent": True}]}
                    ),
                )
            if parts.path == "/api/v1/student/schedule":
                return _resp(
                    req.full_url,
                    200,
                    json.dumps(
                        {
                            "code": "200",
                            "data": [
                                {
                                    "subject": {
                                        "code": "CO2003",
                                        "nameVi": "Cấu trúc Dữ liệu và Giải thuật",
                                        "numOfCredits": 4,
                                    },
                                    "classGroup": "L01",
                                    "dayOfWeek": 2,
                                    "startTime": "07:00",
                                    "endTime": "09:50",
                                    "startLesson": 2,
                                    "numOfLesson": 3,
                                    "room": {
                                        "code": "H6-201",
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
        _ReadOnlyRedirectHandler(prog=prog),
        _TkbHandler(),
    )
    try:
        ws = _scan_mybk_via_http(
            mode="session",
            audit_mode="session",
            prog=prog,
            emit=lambda _s, _p, _m: None,
            tkb_only=True,
            client=client,
        )
    finally:
        client.close()

    assert ws.program_name == "Khoa học Máy tính"
    assert ws.student_class == "MT25KH01"
    assert [c.code for c in ws.courses] == ["CO2003"]
    assert ws.courses[0].credits == 4
    gpa_sum = build_gpa_workspace_summary(ws)
    assert gpa_sum["current"]["active_credits"] == 4
    assert [c["code"] for c in gpa_sum["active_courses"]] == ["CO2003"]


def test_non_gpa_filtering_half_up_target_and_curriculum_health_credit_priority():
    # Unified non-GPA filter excludes PE/MI/SA/SK/ENG_ even with non-zero nominal credits,
    # while preserving real faculty academic courses tagged with group "I" when canonical_category is set.
    assert is_non_gpa_course("MI1003", "GDQP", 8, ()) is True
    assert is_non_gpa_course("PE1041", "Cầu lông", 1, ()) is True
    assert is_non_gpa_course("SA0002", "Sinh hoạt SV", 1, ("K",)) is True
    assert is_non_gpa_course("SK1001", "Kỹ năng", 2, ()) is True
    assert is_non_gpa_course("ENG_GC", "Chuẩn TA", 2, ()) is True
    assert is_non_gpa_course("AS3015", "FEM", 3, ("I",), canonical_category="major_core") is False

    # Half-up 0.05 rounding verification on calculate_course_target
    edge_bplus = calculate_course_target(
        [
            {"name": "GK", "weight": 50, "score": 5.9},  # 2.95
            {"name": "CK", "weight": 50, "score": None},
        ],
        target_letter="B+",
    )
    assert edge_bplus["max_possible_score"] == 8.0
    assert edge_bplus["max_possible_letter"] == "B+"
    assert edge_bplus["required_avg"] == 10.0
    assert edge_bplus["status"] == "stretch"

    # Every feasible/stretch target in matrix guarantees round_score_1(total) >= min_score
    calc = calculate_course_target(
        [
            {"name": "CC", "weight": 10, "score": 10.0},
            {"name": "BTL", "weight": 20, "score": 8.0},
            {"name": "GK", "weight": 20, "score": None},
            {"name": "CK", "weight": 50, "score": None},
        ],
        target_letter="B+",
    )
    known = calc["known_points"]
    rem_ratio = calc["remaining_weight"] / 100.0
    for row in calc["targets_matrix"]:
        req = row["required_avg"]
        if req <= 10.0:
            assert round_score_1(known + req * rem_ratio) >= row["min_score"] - 1e-9

    # evaluate_curriculum_health priority: catalog > mybk > fallback
    st = evaluate_standing(earned_credits=40, active_credits=12)
    h_cat = evaluate_curriculum_health(
        {"major": "KHMT", "faculty": "KH&KTMT", "cohort": "2024", "total_credits": 132},
        {},
        earned_codes=set(),
        active_codes=set(),
        planned_codes=set(),
        standing=st,
        workspace_total_credits=130,
    )
    assert h_cat["total_credits_required"] == 132
    assert h_cat["total_credits_source"] == "catalog"

    h_mybk = evaluate_curriculum_health(
        None,
        {},
        earned_codes=set(),
        active_codes=set(),
        planned_codes=set(),
        standing=st,
        workspace_total_credits=131,
    )
    assert h_mybk["total_credits_required"] == 131
    assert h_mybk["total_credits_source"] == "mybk"

    h_fb = evaluate_curriculum_health(
        None,
        {},
        earned_codes=set(),
        active_codes=set(),
        planned_codes=set(),
        standing=st,
        workspace_total_credits=0,
    )
    assert h_fb["total_credits_required"] == 128
    assert h_fb["total_credits_source"] == "fallback"


def test_gpa_summary_reconciliation_graduation_horizon_and_retake_5pct_rule():
    # Build a workspace with:
    # - 16 courses (>= 15) + doubled header earned_credits to verify standing == curriculum_health == gpa_summary
    # - MI1003 (nominal 8 TC) and PE1041 (nominal 1 TC) graded -> excluded from GPA/TCTL, tracked in non_gpa_excluded_credits
    # - LA1003/LA1005 MT/DT (4 TC exempt)
    # - CO1007 F (4 TC, attempts=1) -> failed_gpa_credits=4
    # - MT1005 C (4 TC, attempts=2) -> retake_credits=4
    # - ZZ9999 B+ (3 TC, outside_ctdt=True) -> outside_ctdt_credits=3
    # - Active: CO2003 (4 TC new) + MT1005 (4 TC retake) -> active_new=4, active_retake=4, active_credits=8
    # - D1 + open section CO2017 (3 TC) -> planned_courses
    ws = WorkspaceData(
        term="HK262",
        program_name="Khoa học Máy tính - DH_MT_7480101_2024",
        program_id="cse__khoa_hoc_may_tinh__2024",
        program_code="DH_MT_7480101_2024",
        faculty_name="KHOA KHOA HỌC VÀ KỸ THUẬT MÁY TÍNH",
        cohort_year=2024,
        total_credits_required=128,
        earned_credits=66,  # intentionally inflated vs actual 33 to test unified reconciliation
        gpa_4=2.6,
        gpa_10=6.8,
        courses=(
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4),
            WorkspaceCourse(code="MT1005", name="Giải tích 2", credits=4),
            WorkspaceCourse(code="MT1007", name="Đại số tuyến tính", credits=3),
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4),
            WorkspaceCourse(code="SP1031", name="Triết học Mác - Lênin", credits=3),
            WorkspaceCourse(code="CO1005", name="Nhập môn điện toán", credits=3),
            WorkspaceCourse(code="CO1007", name="Cấu trúc rời rạc", credits=4),
            WorkspaceCourse(code="CO1023", name="Hệ thống số", credits=3),
            WorkspaceCourse(code="CO1027", name="Kỹ thuật lập trình", credits=3),
            WorkspaceCourse(code="LA1003", name="Anh văn 1", credits=2),
            WorkspaceCourse(code="LA1005", name="Anh văn 2", credits=2),
            WorkspaceCourse(code="MI1003", name="Giáo dục quốc phòng", credits=8),
            WorkspaceCourse(code="PE1041", name="Cầu lông", credits=1),
            WorkspaceCourse(code="ZZ9999", name="Môn ngoài CTĐT", credits=3, outside_ctdt=True),
            WorkspaceCourse(code="CO2003", name="CTDL và GT", credits=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
        ),
        grades=(
            Grade(code="MT1003", letter="A", score=8.8, attempts=1),
            Grade(code="MT1005", letter="C", score=6.0, attempts=2),
            Grade(code="MT1007", letter="B", score=7.4, attempts=1),
            Grade(code="PH1003", letter="B+", score=8.1, attempts=1),
            Grade(code="SP1031", letter="C+", score=6.7, attempts=1),
            Grade(code="CO1005", letter="A", score=9.0, attempts=1),
            Grade(code="CO1007", letter="F", score=3.0, attempts=1),
            Grade(code="CO1023", letter="B", score=7.2, attempts=1),
            Grade(code="CO1027", letter="B+", score=8.2, attempts=1),
            Grade(code="LA1003", letter="MT", score=None, attempts=1),
            Grade(code="LA1005", letter="DT", score=None, attempts=1),
            Grade(code="MI1003", letter="B", score=7.5, attempts=1),
            Grade(code="PE1041", letter="C", score=6.0, attempts=1),
            Grade(code="ZZ9999", letter="B+", score=8.1, attempts=1),
        ),
        active=("CO2003", "MT1005"),
        registered_d1={"CO2017": "L01"},
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="L01",
                registered=20,
                capacity=60,
                slots=(_slot(2, 2, 4),),
            ),
            WorkspaceSection(
                code="CO2013",
                group="L01",
                registered=20,
                capacity=60,
                slots=(_slot(3, 2, 4),),
            ),
        ),
    )

    res = solve_interactive(
        ws, InteractiveFilter(min_credits=3, max_credits=12, allowed_prefixes=("L",))
    )
    gs = res["gpa_summary"]
    cur = gs["current"]
    pc = gs["program_context"]
    rec = gs["credit_reconciliation"]
    gh = gs["graduation_horizon"]

    # Unified earned_credits across standing, curriculum_health, and gpa_summary (66 -> reconciled to 33)
    # Passed non-non_gpa: MT1003(4)+MT1005(4)+MT1007(3)+PH1003(4)+SP1031(3)+CO1005(3)+CO1023(3)+CO1027(3)+LA1003(2)+LA1005(2)+ZZ9999(3) = 34
    assert cur["earned_credits"] == 34
    assert res["standing"]["earned_credits"] == 34
    assert res["curriculum_health"]["earned_credits"] == 34

    # Non-GPA MI1003(8) & PE1041(1) excluded from GPA/TCTL, tracked in non_gpa_excluded_credits
    assert rec["non_gpa_excluded_credits"] == 9
    assert cur["exempt_credits"] == 4
    assert cur["failed_gpa_credits"] == 4
    # GPA credits: 34 - 4(exempt) + 4(CO1007 F) = 34
    assert cur["gpa_credits"] == 34
    assert cur["active_credits"] == 8
    assert cur["active_new_credits"] == 4
    assert cur["active_retake_credits"] == 4

    # Program context populated from matched catalog CTĐT
    assert pc["program_id"] == "cse__khoa_hoc_may_tinh__2024"
    assert pc["faculty"]
    assert pc["major"]
    assert pc["cohort_year"] == 2024
    assert pc["match_source"] == "catalog"
    assert pc["is_manual_override"] is False
    assert pc["total_credits_required"] == 128
    assert pc["total_credits_source"] == "catalog"

    # Credit reconciliation & >5% retake warning (history 4 + active retake 4 + unretaken F 4 = 12 / 128 = 9.38% > 5%)
    assert rec["total_required"] == 128
    assert rec["earned_tctl"] == 34
    assert rec["outside_ctdt_credits"] == 3
    assert rec["outside_ctdt_earned_credits"] == 3
    assert rec["remaining_to_graduate_now"] == 94
    assert rec["remaining_after_active"] == 90
    assert rec["retake_total_credits"] == 12
    assert rec["retake_ratio_pct"] == pytest.approx(9.38, abs=0.05)
    assert rec["retake_exceeds_5pct"] is True
    assert gh["retake_honors_downgrade_risk"] is True

    # Graduation horizon targets
    assert gh["remaining_gpa_credits_now"] == 94
    assert gh["remaining_gpa_credits_after_active"] == 90
    assert [t["target_gpa4"] for t in gh["targets"]] == [2.5, 3.0, 3.2, 3.6]
    assert all(
        {
            "target_gpa4",
            "label",
            "required_avg_gpa4_all_remaining",
            "required_avg_gpa4_after_active",
            "feasible",
        }
        <= set(t.keys())
        for t in gh["targets"]
    )
    assert gh["max_possible_gpa4_at_graduation"] <= 4.0

    # Graded courses enrichment
    by_code = {g["code"]: g for g in gs["graded_courses"]}
    assert by_code["CO1005"]["in_ctdt"] is True
    assert by_code["CO1005"]["gpa_status"] == "counted"
    assert by_code["CO1005"]["block_label"]
    assert by_code["CO1005"]["attempts"] == 1
    assert by_code["MT1005"]["attempts"] == 2
    assert by_code["MT1005"]["retake_credits"] == 4
    assert by_code["CO1007"]["gpa_status"] == "failed_in_gpa"
    assert by_code["LA1003"]["gpa_status"] == "exempt"
    assert by_code["MI1003"]["gpa_status"] == "non_gpa"
    assert by_code["MI1003"]["counted_in_gpa"] is False
    assert by_code["PE1041"]["gpa_status"] == "non_gpa"
    assert by_code["ZZ9999"]["in_ctdt"] is False
    assert by_code["ZZ9999"]["gpa_status"] == "outside_ctdt"

    # Planned courses populated from D1 / solved cluster without duplicating active courses
    planned_codes = {p["code"] for p in gs["planned_courses"]}
    assert "CO2017" in planned_codes
    assert "CO2003" not in planned_codes
    assert rec["planned_new_credits"] >= 3


def test_webapp_live_program_override_and_pre_session_invariants(tmp_path: Path):
    server, _state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        # 1. Pre-session invariants on /docs, /docs/, and /api/updates
        for pre_path in ("/docs", "/docs/", "/api/updates"):
            with urlopen(f"{base}{pre_path}") as resp:
                assert resp.status == 200
                assert resp.headers.get("Cache-Control") == "no-cache"
                assert resp.headers.get("Set-Cookie") is None

        # Obtain CSRF token
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        def _post(path: str, payload: dict):
            req = Request(
                f"{base}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            return urlopen(req)

        # 2. POST /api/workspace/program before loading workspace -> 400
        with pytest.raises(HTTPError) as exc_no_ws:
            _post("/api/workspace/program", {"program_id": "cse__khoa_hoc_may_tinh__2024"})
        assert exc_no_ws.value.code == 400

        # 3. Load live-style workspace with real grades, active, D1, sections, and TKB rows
        live_ws = WorkspaceData(
            term="HK262",
            active_term="20252",
            program_name="Khoa học Máy tính - DH_MT_7480101_2024",
            program_code="DH_MT_7480101_2024",
            student_class="MT24KH01",
            total_credits_required=128,
            earned_credits=11,
            gpa_4=3.3,
            gpa_10=8.0,
            courses=(
                WorkspaceCourse(code="CO1005", name="Nhập môn điện toán", credits=3),
                WorkspaceCourse(code="CO2003", name="CTDL và GT", credits=4),
                WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4),
                WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3),
            ),
            grades=(
                Grade(code="CO1005", letter="A", score=8.8, attempts=1),
                Grade(code="CO2003", letter="B+", score=8.2, attempts=2),
                Grade(code="MT1003", letter="B", score=7.5, attempts=1),
            ),
            active=("CO2017",),
            registered_d1={"CO2017": "L01"},
            sections=(
                WorkspaceSection(
                    code="CO2017",
                    group="L01",
                    registered=20,
                    capacity=60,
                    slots=(_slot(2, 2, 4),),
                ),
            ),
            current_tkb_rows=(
                TkbCalendarRow(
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
                    campus="CS2",
                    weeks=(1, 2, 3),
                ),
            ),
            scan_audit=ScanAudit(source_mode="mybk_live_credentials", read_only_verified=True),
        )
        with _post(
            "/api/workspace/load",
            {"source": "json", "workspace": live_ws.model_dump(mode="json")},
        ) as resp:
            loaded = json.loads(resp.read().decode("utf-8"))
        assert loaded["ok"] is True

        # Check GET /api/state exposes enriched workspace_meta fields
        with urlopen(f"{base}/api/state") as resp:
            st_payload = json.loads(resp.read().decode("utf-8"))
        wm = st_payload["workspace_meta"]
        assert wm["program_code"] == "DH_MT_7480101_2024"
        assert wm["student_class"] == "MT24KH01"
        assert wm["total_credits_required"] == 128
        assert wm["manual_program_override"] is False
        assert wm["earned_credits"] == 11
        assert wm["gpa_4"] == pytest.approx(3.3)
        assert wm["gpa_10"] == pytest.approx(8.0)
        assert wm["source_mode"] == "mybk_live_credentials"
        orig_pid = wm["program_id"]
        assert orig_pid.startswith("cse__khoa_hoc_may_tinh__")

        # 4. Invalid program_id -> 404
        with pytest.raises(HTTPError) as exc_404:
            _post("/api/workspace/program", {"program_id": "nonexistent__major__2099"})
        assert exc_404.value.code == 404

        # 5. Live manual override to Electrical Engineering (ee__ky_thuat_dien__2024)
        with _post("/api/workspace/program", {"program_id": "ee__ky_thuat_dien__2024"}) as resp:
            over = json.loads(resp.read().decode("utf-8"))
        assert over["ok"] is True
        assert over["workspace_meta"]["program_id"] == "ee__ky_thuat_dien__2024"
        assert over["workspace_meta"]["manual_program_override"] is True
        assert over["workspace_meta"]["total_credits_required"] == 132

        gs_over = over["result"]["gpa_summary"]
        assert gs_over["program_context"]["program_id"] == "ee__ky_thuat_dien__2024"
        assert gs_over["program_context"]["is_manual_override"] is True
        assert gs_over["program_context"]["match_source"] == "manual"
        assert gs_over["program_context"]["total_credits_required"] == 132

        # Real student grades, attempts, active, D1, sections & TKB rows MUST remain intact!
        graded_map = {g["code"]: g for g in gs_over["graded_courses"]}
        assert set(graded_map) == {"CO1005", "CO2003", "MT1003"}
        assert graded_map["CO2003"]["attempts"] == 2
        assert graded_map["CO2003"]["in_ctdt"] is False
        assert graded_map["CO2003"]["gpa_status"] == "outside_ctdt"
        assert graded_map["MT1003"]["in_ctdt"] is True
        assert [c["code"] for c in gs_over["active_courses"]] == ["CO2017"]
        assert len(_state.workspace.current_tkb_rows) == 1
        assert _state.workspace.registered_d1 == {"CO2017": "L01"}
        assert len(_state.workspace.sections) == 1

        # 6. Reset to auto-detection with program_id=""
        with _post("/api/workspace/program", {"program_id": ""}) as resp:
            reset = json.loads(resp.read().decode("utf-8"))
        assert reset["ok"] is True
        assert reset["workspace_meta"]["manual_program_override"] is False
        assert reset["workspace_meta"]["program_id"] == orig_pid
        gs_reset = reset["result"]["gpa_summary"]
        assert gs_reset["program_context"]["is_manual_override"] is False
        assert gs_reset["program_context"]["match_source"] == "catalog"
        graded_reset = {g["code"]: g for g in gs_reset["graded_courses"]}
        assert graded_reset["CO2003"]["in_ctdt"] is True
        assert graded_reset["CO2003"]["attempts"] == 2
    finally:
        server.shutdown()
        server.server_close()


def test_gpa_reconciliation_pending_ch_and_active_failed_retake_horizon():
    """Pending CH grades stay ignored and active failed retakes reduce remaining_after_active."""
    ws = WorkspaceData(
        term="HK262",
        total_credits_required=128,
        earned_credits=120,
        courses=(
            WorkspaceCourse(code="CO1001", name="Core A", credits=30),
            WorkspaceCourse(code="CO1002", name="Core B", credits=30),
            WorkspaceCourse(code="CO1003", name="Core C", credits=30),
            WorkspaceCourse(code="CO1004", name="Core D", credits=30),
            WorkspaceCourse(code="CO2003", name="CTDL", credits=4),
            WorkspaceCourse(code="CO2013", name="CSDL Pending", credits=4),
        ),
        grades=(
            Grade(code="CO1001", letter="A", score=8.8),
            Grade(code="CO1002", letter="A", score=8.8),
            Grade(code="CO1003", letter="B+", score=8.2),
            Grade(code="CO1004", letter="B+", score=8.2),
            Grade(code="CO2003", letter="F", score=2.0),
            Grade(code="CO2013", letter="CH", score=0.0),
        ),
        active=("CO2003",),
    )
    summary = build_gpa_workspace_summary(ws)
    assert summary["current"]["failed_gpa_credits"] == 4
    assert "CO2013" not in {g["code"] for g in summary["graded_courses"]}
    assert summary["credit_reconciliation"]["remaining_to_graduate_now"] == 8
    assert summary["credit_reconciliation"]["remaining_after_active"] == 4
    assert summary["graduation_horizon"]["remaining_gpa_credits_after_active"] == 4

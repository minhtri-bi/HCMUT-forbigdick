"""Tests for pre-session /docs & /api/updates routes, structured concise copy, GPA alignment, and changelog CLI."""

from __future__ import annotations

import importlib.util
import json
import threading
from datetime import UTC, datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner.app import errors as app_errors
from hcmut_planner.app.errors import load_deploy_updates
from hcmut_planner.app.schemas import CalendarExportRequest
from hcmut_planner.app.server import create_server
from hcmut_planner.app.state import AppState, _build_calendar_bundle_for_state
from hcmut_planner.domain.models import (
    CustomBusySlot,
    Grade,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.planner.cluster import _lunch_break_check
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import (
    check_tctl_gate_with_tag,
    evaluate_standing,
)
from hcmut_planner.rules.gpa import (
    HCMUT_GRADE_SCALE,
    REPRESENTATIVE_SCORES,
    classify_gpa4,
    simulate_gpa_projection,
)

_VN_TZ = timezone(timedelta(hours=7))


def _load_add_changelog_module() -> Any:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "add_changelog.py"
    spec = importlib.util.spec_from_file_location("add_changelog", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_load_deploy_updates_24h_window_sorting_and_resilience(tmp_path: Path):
    now = datetime(2026, 12, 7, 23, 30, 0, tzinfo=_VN_TZ)
    changelog_path = tmp_path / "changelog.json"

    # Missing file returns clean empty lists with +07:00 server_time
    empty_res = load_deploy_updates(changelog_path, now=now)
    assert empty_res["window_hours"] == 24
    assert empty_res["server_time"].endswith("+07:00")
    assert empty_res["recent"] == []
    assert empty_res["all"] == []

    # Invalid JSON degrades gracefully
    changelog_path.write_text("{broken json", encoding="utf-8")
    bad_res = load_deploy_updates(changelog_path, now=now)
    assert bad_res["recent"] == []
    assert bad_res["all"] == []

    # Valid entries: 1h ago (included), 26h ago (excluded from 24h recent, kept in all),
    # 5h ago (included, sorted after 1h ago), and future timestamp (excluded from recent).
    entries = [
        {
            "id": "old-26h",
            "deployed_at": (now - timedelta(hours=26)).isoformat(timespec="seconds"),
            "title": "Bản cũ 26 giờ trước",
            "bullets": ["Cũ hơn 24h"],
            "updates_tm_script": False,
        },
        {
            "id": "recent-5h",
            "deployed_at": (now - timedelta(hours=5)).isoformat(timespec="seconds"),
            "title": "Cập nhật 5 giờ trước",
            "bullets": ["Tối ưu lịch tuần"],
            "updates_tm_script": False,
        },
        {
            "id": "recent-1h",
            "deployed_at": (now - timedelta(hours=1)).isoformat(timespec="seconds"),
            "title": "Cập nhật 1 giờ trước",
            "bullets": ["Thêm trang /docs", None, "  ", "Cập nhật trợ lý ĐKMH"],
            "updates_tm_script": True,
        },
        {
            "id": "future-2h",
            "deployed_at": (now + timedelta(hours=2)).isoformat(timespec="seconds"),
            "title": "Bản tương lai",
            "bullets": [],
            "updates_tm_script": False,
        },
    ]
    changelog_path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")

    res24 = load_deploy_updates(changelog_path, window_hours=24, now=now)
    assert res24["window_hours"] == 24
    assert res24["server_time"] == "2026-12-07T23:30:00+07:00"
    assert [e["id"] for e in res24["recent"]] == ["recent-1h", "recent-5h"]
    assert res24["recent"][0]["updates_tm_script"] is True
    assert res24["recent"][0]["bullets"] == ["Thêm trang /docs", "Cập nhật trợ lý ĐKMH"]
    assert [e["id"] for e in res24["all"]] == ["future-2h", "recent-1h", "recent-5h", "old-26h"]

    # Custom window_hours=48 includes the 26h entry; clamping enforces 1..168
    res48 = load_deploy_updates(changelog_path, window_hours=48, now=now)
    assert [e["id"] for e in res48["recent"]] == ["recent-1h", "recent-5h", "old-26h"]

    res_clamped_lo = load_deploy_updates(changelog_path, window_hours=0, now=now)
    assert res_clamped_lo["window_hours"] == 1
    assert [e["id"] for e in res_clamped_lo["recent"]] == ["recent-1h"]

    res_clamped_hi = load_deploy_updates(changelog_path, window_hours=999, now=now)
    assert res_clamped_hi["window_hours"] == 168


def test_webapp_presession_docs_and_updates_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_web = tmp_path / "web"
    fake_web.mkdir()
    now_utc = datetime.now(UTC)
    entries = [
        {
            "id": "deploy-1h",
            "deployed_at": (now_utc - timedelta(hours=1))
            .astimezone(_VN_TZ)
            .isoformat(timespec="seconds"),
            "title": "Gọn giao diện & thêm /docs",
            "bullets": ["Thêm trang hướng dẫn"],
            "updates_tm_script": True,
        },
        {
            "id": "deploy-26h",
            "deployed_at": (now_utc - timedelta(hours=26))
            .astimezone(_VN_TZ)
            .isoformat(timespec="seconds"),
            "title": "Cập nhật hôm qua",
            "bullets": ["Cải tiến bộ lọc"],
            "updates_tm_script": False,
        },
    ]
    (fake_web / "changelog.json").write_text(
        json.dumps(entries, ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setattr(app_errors, "_WEB_DIR", fake_web)

    # Cloud mode enabled -> SessionManager active -> pre-session routes MUST NOT create sessions
    server, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _get(path_and_query: str) -> tuple[int, dict[str, str], bytes]:
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", path_and_query)
            resp = conn.getresponse()
            body = resp.read()
            headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, headers, body
        finally:
            conn.close()

    try:
        # 1. GET /docs returns clean 404 when docs.html is missing (no Set-Cookie, no session)
        status404, hdrs404, _ = _get("/docs")
        assert status404 == 404
        assert "set-cookie" not in hdrs404
        assert hdrs404.get("cache-control") == "no-cache"

        # 2. Write docs.html -> both /docs and /docs/ serve 200 text/html + Cache-Control: no-cache
        (fake_web / "docs.html").write_text(
            "<!doctype html><html><body><h1>BK Plan Docs</h1></body></html>",
            encoding="utf-8",
        )
        for route in ("/docs", "/docs/"):
            status, hdrs, body = _get(route)
            assert status == 200
            assert "text/html" in hdrs.get("content-type", "").lower()
            assert hdrs.get("cache-control") == "no-cache"
            assert "set-cookie" not in hdrs
            assert "BK Plan Docs" in body.decode("utf-8")

        # 3. GET /api/updates returns 24h filtered recent + full all, no-cache, no Set-Cookie
        status, hdrs, body = _get("/api/updates")
        assert status == 200
        assert hdrs.get("cache-control") == "no-cache"
        assert "set-cookie" not in hdrs
        data = json.loads(body.decode("utf-8"))
        assert data["window_hours"] == 24
        assert data["server_time"].endswith("+07:00")
        assert [e["id"] for e in data["recent"]] == ["deploy-1h"]
        assert [e["id"] for e in data["all"]] == ["deploy-1h", "deploy-26h"]

        # 4. Query param ?window_hours=48 widens window; ?window_hours=999 clamps to 168
        status48, _, body48 = _get("/api/updates?window_hours=48")
        assert status48 == 200
        data48 = json.loads(body48.decode("utf-8"))
        assert data48["window_hours"] == 48
        assert [e["id"] for e in data48["recent"]] == ["deploy-1h", "deploy-26h"]

        status_hi, _, body_hi = _get("/api/updates?window_hours=999")
        assert status_hi == 200
        data_hi = json.loads(body_hi.decode("utf-8"))
        assert data_hi["window_hours"] == 168

        # 5. Confirm zero cloud sessions were created by /docs or /api/updates!
        status_h, _, body_h = _get("/health")
        assert status_h == 200
        health = json.loads(body_h.decode("utf-8"))
        assert health["active_sessions"] == 0
    finally:
        server.shutdown()
        server.server_close()


def test_bkalendar_missing_tkb_error_is_concise(tmp_path: Path):
    st = AppState(root_dir=tmp_path)
    req = CalendarExportRequest(source="current_tkb")
    with pytest.raises(ValueError) as exc:
        _build_calendar_bundle_for_state(st, req)
    assert str(exc.value) == "Chưa có TKB MyBK — hãy quét lại hoặc dán tay."


def test_structured_step_notes_excluded_reason_tags_and_lunch_tips():
    # Build a focused workspace covering:
    # - D1 course kept (CO2013), D1 course swapped (CO2003), D1 course dropped (CO2007)
    # - New D2 course non-clashing (SP1033) + new D2 course clashing with old D1 (CO2017)
    # - Excluded courses: 0-TC passed (LA1053), SV_N4 gated (CO4029), missing prereq (CO2039),
    #   full section (CO2011), custom busy conflict (SP1035), high workload (CO3005)
    ws = WorkspaceData(
        term="HK262",
        earned_credits=60,
        gpa_4=2.6,
        gpa_10=6.8,
        courses=(
            WorkspaceCourse(code="CO2013", name="Hệ cơ sở dữ liệu", credits=4, groups=("C",)),
            WorkspaceCourse(code="CO2003", name="CTDL & GT", credits=4, groups=("C",)),
            WorkspaceCourse(code="CO2007", name="Kiến trúc Máy tính", credits=4, groups=("C",)),
            WorkspaceCourse(code="SP1033", name="Kinh tế Chính trị", credits=2, groups=("B.1",)),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, groups=("C",)),
            WorkspaceCourse(code="LA1053", name="Tiếng Nhật 1", credits=0, groups=("B.3",)),
            WorkspaceCourse(code="CO4029", name="Đồ án Chuyên ngành", credits=2, groups=("F",)),
            WorkspaceCourse(
                code="CO2039",
                name="Lập trình Nâng cao",
                credits=3,
                groups=("C",),
                rules=(Rule(kind="prerequisite", code="CO9999"),),
            ),
            WorkspaceCourse(code="CO2011", name="Mô hình hóa Toán học", credits=3, groups=("C",)),
            WorkspaceCourse(code="SP1035", name="Chủ nghĩa Xã hội", credits=2, groups=("B.1",)),
            WorkspaceCourse(
                code="IM1013", name="Kinh tế học đại cương", credits=3, groups=("B.2",)
            ),
            WorkspaceCourse(code="CO3005", name="Nguyên lý Ngôn ngữ LT", credits=4, groups=("C",)),
        ),
        grades=(
            Grade(code="LA1053", letter="C", score=6.0),
            Grade(code="SP1031", letter="A", score=8.8),
        ),
        registered_d1={"CO2013": "L01", "CO2003": "L01", "CO2007": "L01"},
        sections=(
            WorkspaceSection(
                code="CO2013",
                group="L01",
                registered=40,
                capacity=80,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2003",
                group="L01",
                registered=40,
                capacity=80,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2003",
                group="L02",
                registered=35,
                capacity=80,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2007",
                group="L01",
                registered=40,
                capacity=80,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-203", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SP1033",
                group="L01",
                registered=30,
                capacity=80,
                slots=(WorkspaceSlot(day=6, start=2, end=3, room="H6-204", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="L01",
                registered=30,
                capacity=80,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-205", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2011",
                group="L01",
                registered=80,
                capacity=80,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="H6-206", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SP1035",
                group="L01",
                registered=20,
                capacity=80,
                slots=(WorkspaceSlot(day=2, start=7, end=8, room="H6-207", campus="CS2"),),
            ),
            WorkspaceSection(
                code="IM1013",
                group="L01",
                registered=20,
                capacity=80,
                slots=(WorkspaceSlot(day=2, start=7, end=8, room="H6-207", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO3005",
                group="L01",
                registered=20,
                capacity=80,
                slots=(WorkspaceSlot(day=5, start=7, end=9, room="H6-208", campus="CS2"),),
            ),
        ),
    )

    flt = InteractiveFilter(
        allowed_prefixes=["L"],
        min_credits=10,
        max_credits=18,
        max_workload=3,
        max_d1_edits=2,
        exclude_full=True,
        enforce_tctl_gate=True,
        pinned_codes=["SP1033", "CO2017"],
        excluded_codes=["CO2007"],
        custom_busy_slots=[CustomBusySlot(day=2, start_period=7, end_period=9, label="Bận")],
    )
    res = solve_interactive(ws, flt)
    assert res["clusters"]
    steps = res["clusters"][0]["steps"]
    by_code = {s["code"]: s for s in steps}

    # Verify concise operational note + separate note_detail
    assert by_code["SP1033"]["note"] == "Giữ chỗ trước · không đụng Đ1"
    assert isinstance(by_code["SP1033"]["note_detail"], str)
    assert len(by_code["SP1033"]["note"]) <= 40

    assert by_code["CO2007"]["action"] == "HỦY MÔN Đ1"
    assert by_code["CO2007"]["note"] == "Hủy trước khi đăng ký môn thay thế"
    assert by_code["CO2007"]["note_detail"] == ""

    assert by_code["CO2003"]["action"] == "ĐỔI NHÓM Đ1"
    assert by_code["CO2003"]["note"] == "Đổi nhóm L01 → L02"
    assert by_code["CO2003"]["note_detail"] == ""

    assert by_code["CO2017"]["action"] == "ĐĂNG KÝ MỚI Đ2"
    assert by_code["CO2017"]["note"] == "Sau khi đổi/hủy Đ1"
    assert isinstance(by_code["CO2017"]["note_detail"], str)

    assert by_code["CO2013"]["action"] == "GIỮ NGUYÊN Đ1"
    assert by_code["CO2013"]["note"] == "Không cần thao tác"
    assert by_code["CO2013"]["note_detail"] == ""

    # Verify every excluded item has full reason AND crisp reason_tag <= 30 chars
    excl_by_code = {e["code"]: e for e in res["excluded"]}
    for item in res["excluded"]:
        assert item["reason"]
        assert item["reason_tag"]
        assert len(item["reason_tag"]) <= 30, f"Tag too long: {item['reason_tag']!r}"

    assert excl_by_code["LA1053"]["reason_tag"] == "0 TC · không tính GPA"
    assert "môn 0 TC không tính GPA" in excl_by_code["LA1053"]["reason"]
    assert excl_by_code["CO4029"]["reason_tag"] == "Cần ≥89 TCTL"
    assert excl_by_code["CO2039"]["reason_tag"] == "Thiếu TQ: CO9999"
    assert excl_by_code["CO2011"]["reason_tag"] == "Hết chỗ"
    assert excl_by_code["SP1035"]["reason_tag"] == "Chưa học môn CT trước"
    assert excl_by_code["IM1013"]["reason_tag"] == "Trùng giờ bận"
    assert excl_by_code["CO2007"]["reason_tag"] == "Đã chọn hủy Đ1"

    # Also verify check_tctl_gate_with_tag SV_N4 / SV_N3 tags directly
    st_n2 = evaluate_standing(earned_credits=40, active_credits=0)
    hit_n3 = check_tctl_gate_with_tag("CO3029", st_n2)
    assert hit_n3 is not None and hit_n3[1] == "Cần bậc SV_N3 (≥55 TC)"
    st_n3 = evaluate_standing(earned_credits=60, active_credits=0)
    hit_n4 = check_tctl_gate_with_tag("CO4099", st_n3)
    assert hit_n4 is not None and hit_n4[1] == "Cần bậc SV_N4 (≥85 TC)"

    # Verify concise lunch tip 1-liner
    c_am = WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4, groups=("A",))
    c_pm = WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4, groups=("A",))
    sec_am = WorkspaceSection(
        code="MT1003",
        group="L01",
        slots=(WorkspaceSlot(day=4, start=5, end=6, room="H6-101", campus="CS2"),),
    )
    sec_pm = WorkspaceSection(
        code="PH1003",
        group="L01",
        slots=(WorkspaceSlot(day=4, start=7, end=8, room="H6-102", campus="CS2"),),
    )
    sec_pm_alt = WorkspaceSection(
        code="PH1003",
        group="L02",
        slots=(WorkspaceSlot(day=5, start=2, end=3, room="H6-103", campus="CS2"),),
    )
    tips = _lunch_break_check(
        [(c_am, sec_am), (c_pm, sec_pm)],
        {"MT1003": [sec_am], "PH1003": [sec_pm, sec_pm_alt]},
        min_gap=0,
        forbid_switch=False,
    )
    assert len(tips) == 1
    assert "Thứ 4 liền P6–P7" in tips[0]
    assert "PH1003 → L02" in tips[0]
    assert len(tips[0]) <= 85


def test_smart_preset_recommendations_emit_rationale_short():
    ws = WorkspaceData(
        term="HK262",
        active_term="HK261",
        target_semester=4,
        earned_credits=45,
        gpa_4=2.45,
        gpa_10=6.5,
        program_name="Khoa học Máy tính",
        faculty_name="Khoa Khoa học và Kỹ thuật Máy tính",
        cohort_year=2024,
        detected_prefix="L",
        courses=(
            WorkspaceCourse(
                code="CO1007",
                name="Cấu trúc Rời rạc",
                credits=4,
                groups=("A",),
                mandatory_term=2,
            ),
            WorkspaceCourse(
                code="CO2003",
                name="CTDL & GT",
                credits=4,
                groups=("C",),
                mandatory_term=3,
            ),
            WorkspaceCourse(
                code="CO2013",
                name="Hệ CSDL",
                credits=4,
                groups=("C",),
                mandatory_term=4,
            ),
        ),
        grades=(
            Grade(code="CO1007", letter="F", score=3.0),
            Grade(code="CO2003", letter="C", score=6.0),
        ),
        active=("CO2013",),
        registered_d1={"CO2013": "L01"},
        sections=(
            WorkspaceSection(
                code="CO2013",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO1007",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2003",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-203", campus="CS2"),),
            ),
        ),
    )
    res = solve_interactive(
        ws, InteractiveFilter(allowed_prefixes=["L"], min_credits=4, max_credits=18)
    )
    profile = res["student_profile"]
    all_presets = [profile["recommended_preset"], *profile["alternative_presets"]]
    assert len(all_presets) == 3
    for preset in all_presets:
        assert preset["rationale"]
        assert preset["rationale_short"]
        assert len(preset["rationale_short"]) < len(preset["rationale"])
    assert "1 môn chưa qua" in profile["recommended_preset"]["rationale_short"]


def test_gpa_engine_canonical_constants_and_non_negative_retake_delta():
    assert REPRESENTATIVE_SCORES["A+"] == 9.6
    assert REPRESENTATIVE_SCORES["A"] == 8.8
    assert classify_gpa4(1.99) == "Yếu / Cảnh báo"
    scale_by_letter = {r["letter"]: r["label"] for r in HCMUT_GRADE_SCALE}
    assert scale_by_letter["C+"] == "TB khá"
    assert scale_by_letter["F"] == "Không đạt"

    # Retaking a B (3.0 / 7.5) and scoring lower (C = 2.0 / 6.0) must NOT reduce cumulative GPA
    summary = {
        "current": {
            "gpa_credits": 20,
            "total_points_4": 60.0,
            "total_points_10": 150.0,
            "computed_gpa_4": 3.0,
            "computed_gpa_10": 7.5,
        },
        "graded_courses": [
            {
                "code": "CO2017",
                "credits": 4,
                "score": 7.5,
                "letter": "B",
                "gpa4": 3.0,
                "counted_in_gpa": True,
            }
        ],
        "active_courses": [],
        "d1_extra_courses": [],
    }
    proj_active_lower = simulate_gpa_projection(
        summary,
        active_targets=[{"code": "CO2017", "credits": 4, "completed_score": 6.0}],
        target_cum_gpa4=3.2,
    )
    assert proj_active_lower["projected_gpa4"] == 3.0
    assert proj_active_lower["projected_gpa10"] == 7.5
    assert proj_active_lower["delta_gpa4"] == 0.0

    proj_retake_lower = simulate_gpa_projection(
        summary,
        retakes=[{"code": "CO2017", "target_letter": "C"}],
        target_cum_gpa4=3.2,
    )
    assert proj_retake_lower["projected_gpa4"] == 3.0
    assert proj_retake_lower["delta_gpa4"] == 0.0


def test_add_changelog_cli_prepends_vn_timestamp_and_unique_ids(tmp_path: Path):
    mod = _load_add_changelog_module()
    cl_path = tmp_path / "changelog.json"

    # 1. CLI call creates new file with +07:00 timestamp and updates_tm_script=True
    rc1 = mod.main(
        [
            "--title",
            "Gọn giao diện & thêm trang /docs",
            "--bullet",
            "Thêm trang hướng dẫn /docs",
            "--bullet",
            "Rút gọn bảng ĐKMH",
            "--tm",
            "--path",
            str(cl_path),
        ]
    )
    assert rc1 == 0
    data1 = json.loads(cl_path.read_text(encoding="utf-8"))
    assert len(data1) == 1
    assert data1[0]["title"] == "Gọn giao diện & thêm trang /docs"
    assert data1[0]["bullets"] == ["Thêm trang hướng dẫn /docs", "Rút gọn bảng ĐKMH"]
    assert data1[0]["updates_tm_script"] is True
    assert data1[0]["deployed_at"].endswith("+07:00")
    first_id = data1[0]["id"]
    assert first_id

    # 2. Second CLI call with same title prepends at index 0 and deduplicates ID
    rc2 = mod.main(
        [
            "--title",
            "Gọn giao diện & thêm trang /docs",
            "--bullet",
            "Bản vá nhanh",
            "--path",
            str(cl_path),
        ]
    )
    assert rc2 == 0
    data2 = json.loads(cl_path.read_text(encoding="utf-8"))
    assert len(data2) == 2
    assert data2[0]["id"] != first_id
    assert data2[0]["id"].startswith(first_id)
    assert data2[0]["updates_tm_script"] is False
    assert data2[1]["id"] == first_id


def test_merged_web_assets_cross_branch_contracts():
    import re

    web_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
    index_html = (web_dir / "index.html").read_text(encoding="utf-8")
    app_js = (web_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (web_dir / "styles.css").read_text(encoding="utf-8")
    docs_html = (web_dir / "docs.html").read_text(encoding="utf-8")
    userscript = (web_dir / "bkplan-dkmh-highlighter.user.js").read_text(encoding="utf-8")
    changelog = json.loads((web_dir / "changelog.json").read_text(encoding="utf-8"))

    # 1. Every /docs#<anchor> link & inline help anchor resolves to an ID in docs.html
    doc_ids = set(re.findall(r'id="([^"]+)"', docs_html))
    referenced_anchors = (
        set(re.findall(r"/docs#([a-zA-Z0-9_-]+)", index_html))
        | set(re.findall(r"/docs#([a-zA-Z0-9_-]+)", app_js))
        | set(re.findall(r'anchor:\s*"([^"]+)"', app_js))
        | set(re.findall(r'data-help-anchor="([^"]+)"', index_html + app_js))
    )
    assert referenced_anchors
    missing_anchors = sorted(a for a in referenced_anchors if a not in doc_ids)
    assert missing_anchors == [], f"Broken /docs anchors: {missing_anchors}"

    # 2. Theme storage key & 6-theme default synced between app.js and docs.html
    assert "bkplan_theme" in app_js
    assert "bkplan_theme" in docs_html
    assert "pure-black" in docs_html and "warm-paper" in docs_html

    # 3. Userscript auto-update headers & expected version pin in app.js
    assert "@updateURL" in userscript and "@downloadURL" in userscript
    m_expected_ver = re.search(r'TM_EXPECTED_VERSION\s*=\s*["\']([^"\']+)["\']', app_js)
    assert m_expected_ver is not None and m_expected_ver.group(1) == "1.2.7"

    # 3a. Inline 3-step Allow User Scripts setup guide & auto-hide contract
    for marker in (
        'id="tmSetupStrip"',
        'id="shareTmSetupStrip"',
        'id="btnCopyExtUrl"',
        'id="btnShareCopyExtUrl"',
        "Allow User Scripts",
        "chrome://extensions",
        "edge://extensions",
    ):
        assert marker in index_html, f"Missing Allow User Scripts setup marker: {marker}"
    for js_marker in (
        "detectBrowserExtensionsTarget",
        "chrome://extensions",
        "edge://extensions",
        "stripEl.hidden = Boolean(installedVer)",
    ):
        assert js_marker in app_js, f"Missing Allow User Scripts JS contract: {js_marker}"

    # 3b. docs.html custom theme luminance parity, 8 anchors, typography, and MyBK Monitor / Share->TM coverage
    assert "0.04045" in docs_html and ">= 0.20" in docs_html
    assert "0.03928" not in docs_html and "> 0.35" not in docs_html
    for anchor in (
        "quickstart",
        "planner-modes",
        "rubric",
        "dkmh-steps",
        "excluded",
        "gpa",
        "bkalendar",
        "radar",
        "changelog",
    ):
        assert f'id="{anchor}"' in docs_html, f"Missing stable docs anchor #{anchor}"
    assert "font-style: italic" not in docs_html and "font-style:italic" not in docs_html
    assert not re.search(r"font-size\s*:\s*\d+\.5px", docs_html)
    assert not re.search(r"font-size\s*:\s*(?:[0-9]|1[01])px", docs_html)
    assert "line-height: 1.65" in docs_html
    quickstart_doc = docs_html[
        docs_html.index('id="quickstart"') : docs_html.index('id="planner-modes"')
    ]
    assert "MyBK Monitor" in quickstart_doc and "Discord Webhook" in quickstart_doc
    assert "5 phút" in quickstart_doc and "12 giờ" in quickstart_doc
    dkmh_doc = docs_html[docs_html.index('id="dkmh-steps"') : docs_html.index('id="excluded"')]
    assert (
        "L01_L01" in dkmh_doc
        and "ĐỔI Đ1" in dkmh_doc
        and "Tiết 1" in dkmh_doc
        and "Chủ nhật" in dkmh_doc
    )

    # 4. All integrated UI component classes exist in styles.css + typography floor holds
    required_selectors = (
        ".updates-stack-bar",
        ".update-banner-row",
        ".ws-updates-bar",
        ".updates-anchor",
        ".updates-popover",
        ".updates-pop-item-foot",
        ".topbar-docs-link",
        ".topbar-updates-btn",
        ".inline-help-btn",
        ".inline-help-popover",
        ".inline-help-head",
        ".inline-help-close",
        ".roadmap-title-row",
        ".stepper-title-row",
        ".rubric-pop-foot",
        ".smart-why-btn",
        ".smart-strip-why",
        ".steps-keep-toggle-row",
        ".tm-more-menu",
        ".step-note-tag",
        ".gpa-retake-mandatory-pill",
        ".bkal-credit-inline",
        ".bkal-err-details",
        "details.bkal-err-details .mono",
        ".tm-more-menu.is-align-left",
        ".topbar-updates-btn:not(.has-unread) .updates-dot",
    )
    missing_css = [sel for sel in required_selectors if sel not in styles_css]
    assert missing_css == [], f"Missing CSS selectors: {missing_css}"
    assert styles_css.count("{") == styles_css.count("}")
    assert not re.search(r"font-size\s*:\s*\d+\.5px", styles_css)
    assert "grid-template-columns: 1.15fr 1.2fr 0.85fr" not in styles_css
    assert 'html[data-theme="dark"] .update-tm-btn:hover' in styles_css
    assert 'html[data-theme="dark"] .topbar-updates-btn:hover' in styles_css
    assert 'html[data-theme="dark"] .btn-action' in docs_html
    assert 'html[data-theme="dark"] .top-pill-link:hover' in docs_html

    # 5. Shipped changelog.json is non-empty, valid newest-first ISO-8601 +07:00, and zero raw semver noise
    assert isinstance(changelog, list) and len(changelog) >= 15
    assert any(
        e.get("updates_tm_script") is True
        and "13 khoa" in e["title"].lower()
        and "tampermonkey" in e["title"].lower()
        and len(e.get("bullets", [])) >= 5
        for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is False
        and "5 năm" in e.get("title", "").lower()
        and "pfiev" in e.get("title", "").lower()
        and len(e.get("bullets", [])) >= 3
        for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is False
        and "tương phản" in e.get("title", "").lower()
        and "png" in e.get("title", "").lower()
        and len(e.get("bullets", [])) >= 4
        for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is False
        and "Radar Slot" in e.get("title", "")
        and "tìm kiếm" in e.get("title", "").lower()
        and len(e.get("bullets", [])) >= 3
        for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is False
        and "Radar Slot" in e.get("title", "")
        and "popup" in e.get("title", "")
        and len(e.get("bullets", [])) >= 3
        for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is False
        and "Rubric" in e.get("title", "")
        and "Radar Slot" in e.get("title", "")
        and len(e.get("bullets", [])) >= 3
        for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is False
        and "tuần học" in e.get("title", "")
        and len(e.get("bullets", [])) >= 3
        for e in changelog
    )
    assert any(
        "Tiếng Nhật K25+/NUT" in e.get("title", "") and len(e.get("bullets", [])) >= 5
        for e in changelog
    )
    assert any("Custom Theme Studio" in e.get("title", "") for e in changelog)
    assert any("TCTD" in e.get("title", "") for e in changelog)
    assert any(
        "mốc TCTL" in e.get("title", "") and len(e.get("bullets", [])) >= 4 for e in changelog
    )
    assert any("0 TC" in e.get("title", "") and len(e.get("bullets", [])) >= 3 for e in changelog)
    assert any(
        "GPA kỳ này" in e.get("title", "") and len(e.get("bullets", [])) >= 5 for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is False
        and "TCTD" in e.get("title", "")
        and len(e.get("bullets", [])) >= 3
        for e in changelog
    )
    assert any(
        e.get("updates_tm_script") is True
        and any("Allow User Scripts" in b for b in e.get("bullets", []))
        for e in changelog
    )
    semver_re = re.compile(r"\bv\d+\.\d+\.\d+\b", re.IGNORECASE)
    for entry in changelog:
        assert entry["id"] and entry["title"]
        assert isinstance(entry.get("updates_tm_script"), bool)
        assert not semver_re.search(entry["title"]), f"Raw semver in title: {entry['title']!r}"
        for bullet in entry.get("bullets", []):
            assert not semver_re.search(bullet), f"Raw semver in bullet: {bullet!r}"
        assert entry["deployed_at"].endswith("+07:00")
        datetime.fromisoformat(entry["deployed_at"])


def test_tampermonkey_script_version_sync():
    """Verify @version, SCRIPT_VERSION, and TM_EXPECTED_VERSION stay strictly synced at 1.2.7."""
    import re

    web_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
    app_js = (web_dir / "app.js").read_text(encoding="utf-8")
    userscript = (web_dir / "bkplan-dkmh-highlighter.user.js").read_text(encoding="utf-8")

    m_meta_ver = re.search(r"@version\s+(\S+)", userscript)
    m_script_ver = re.search(r'SCRIPT_VERSION\s*=\s*["\']([^"\']+)["\']', userscript)
    m_expected_ver = re.search(r'TM_EXPECTED_VERSION\s*=\s*["\']([^"\']+)["\']', app_js)
    assert m_meta_ver and m_script_ver and m_expected_ver
    assert m_meta_ver.group(1) == m_script_ver.group(1) == m_expected_ver.group(1) == "1.2.7"
    assert "@updateURL" in userscript and "@downloadURL" in userscript


def test_gpa_major_credit_reconciliation_frontend_and_docs_contract():
    import subprocess

    web_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
    index_html = (web_dir / "index.html").read_text(encoding="utf-8")
    app_js = (web_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (web_dir / "styles.css").read_text(encoding="utf-8")
    docs_html = (web_dir / "docs.html").read_text(encoding="utf-8")

    for marker in (
        'id="gpaProgramStrip"',
        'id="gpaProgramTitle"',
        'id="gpaProgramSourcePill"',
        'id="btnGpaChangeProgram"',
        'id="gpaProgramPicker"',
        'id="btnGpaApplyProgram"',
        'id="btnGpaResetProgram"',
        'id="gpaCreditRecon"',
        'id="gpaReconPills"',
        'id="gpaTargetGradSub"',
        'id="btnGpaImportPlan"',
        'id="gpaAuditDetails"',
        'id="gpaAuditFilters"',
        'id="gpaAuditTableBody"',
    ):
        assert marker in index_html, f"Missing GPA reconciliation marker in index.html: {marker}"

    for sel in (
        ".gpa-program-strip",
        ".gpa-program-picker",
        ".gpa-credit-recon",
        ".gpa-recon-pills",
        ".gpa-grad-horizon-note",
        ".gpa-audit-filters",
        ".gpa-audit-table",
    ):
        assert sel in styles_css, f"Missing GPA CSS selector: {sel}"

    for tok in (
        "/api/workspace/program",
        "resolveGpaProgramContext",
        "resolveGpaCreditReconciliation",
        "renderGpaProgramStrip",
        "renderGpaAuditTable",
        "importSelectedPlanCoursesToGpa",
        "isNonGpaCourseClient",
    ):
        assert tok in app_js, f"Missing GPA JS symbol/endpoint: {tok}"
    assert "g4 * 2.5" not in app_js

    gpa_doc = docs_html[docs_html.index('id="gpa"') : docs_html.index('id="bkalendar"')]
    assert "Đổi CTĐT" in gpa_doc
    assert "Lấy từ Xếp lịch" in gpa_doc
    assert "5%" in gpa_doc

    # Verify JS GPA math & isolation invariants directly in Node
    node_script = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");
const slice = src.slice(src.indexOf("const GPA_TARGET_LETTERS ="), src.indexOf("/* ---- GPA Studio Event Bindings ---- */"));
const sandbox = {
  state: {
    workspaceMeta: { program_id: "cs_2024", cohort_year: 2024, active_term: "HK252", source_mode: "live_mybk" },
    isDemoWorkspace: false,
    result: {gpa_summary: {scale: JSON.parse(process.argv[2])}},
    pinnedCodes: new Set(),
    gpa: { initializedKey: null, dataFingerprint: null, calcMode: "components", targetCumGpa4: 3.2, activeCourses: [], retakeSelections: {}, showBRetakes: false, auditFilter: "all", programPickerOpen: false, programPickerSaving: false, programPickerFacultyId: "ALL", programPickerQuery: "", programPickerMajorKey: null, nextId: 1 },
  },
  $: () => null,
  document: { querySelectorAll: () => [], querySelector: () => null, activeElement: null },
  localStorage: { _m: new Map(), getItem(k) { return this._m.get(k) ?? null; }, setItem(k, v) { this._m.set(k, String(v)); }, removeItem(k) { this._m.delete(k); } },
  escapeHtml: (s) => String(s ?? ""),
  foldVi: (s) => String(s ?? "").toLowerCase(),
  formatCohortLabel: (y) => `K${String(y).slice(-2)}`,
  getCatalogEntries: () => [],
  pickDefaultCatalogCohort: (c) => c[0],
  getPlanByRankOrVariant: () => null,
  showToast: () => {},
  animateNumberTick: () => {},
  Math, Number, String, Boolean, Array, Object, Set, Map, JSON,
};
vm.createContext(sandbox);
vm.runInContext(slice + "\nglobalThis.__g = { roundHalfUp1, evaluateGpaCourse, buildDefaultGpaState, getGpaStorageKey, initGpaStateForWorkspace, computeGpaProjection, isNonGpaCourseClient, getFallbackGpaSummary };", sandbox);
const g = sandbox.__g;

const ev = g.evaluateGpaCourse({ manualScore: null, targetLetter: "B+", components: [{ name: "GK", weight: 50, score: 6.0 }, { name: "CK", weight: 50, score: null }] });
if (ev.targetOutcome.kind !== "needed" || ev.targetOutcome.required !== 9.9) throw new Error("half-up 0.05 mismatch");

const def375 = g.buildDefaultGpaState({ current: { computed_gpa_4: 3.75, next_tier_gpa4: null }, active_courses: [], retake_candidates: [] });
if (def375.targetCumGpa4 !== 3.75) throw new Error("default target >=3.60 mismatch");

const sum = { current: { earned_credits: 60, gpa_credits: 60, total_points_4: 180, computed_gpa_4: 3.0 }, active_courses: [{ code: "CO2013", name: "CSDL", credits: 4 }] };
sandbox.state.isDemoWorkspace = true;
const kDemo = g.getGpaStorageKey(sum);
sandbox.state.isDemoWorkspace = false;
const kLive = g.getGpaStorageKey(sum);
if (kDemo === kLive || !kDemo.includes("_demo_") || !kLive.includes("_live_")) throw new Error("cache key collision");

sandbox.state.result = { standing: { gpa_4: 3.2, earned_credits: 60, active_credits: 15 } };
if (g.getFallbackGpaSummary().current.computed_gpa_10 !== null) throw new Error("fallback gpa10 fabricated");

if (!g.isNonGpaCourseClient({ code: "PE1003", credits: 0 }) || !g.isNonGpaCourseClient({ code: "MI1003", credits: 3 }) || g.isNonGpaCourseClient({ code: "CO2013", credits: 4 })) {
  throw new Error("non-GPA filter mismatch");
}

// Parity with gpa_engine.py: failed_gpa_credits (4 TC) already in gpa_credits (64) must not inflate grad denominator (128, not 132)
sandbox.state.result = {
  gpa_summary: {
    scale: JSON.parse(process.argv[2]),
    current: { earned_credits: 60, gpa_credits: 64, failed_gpa_credits: 4, total_points_4: 180, total_points_10: 450, computed_gpa_4: 2.81, computed_gpa_10: 7.03 },
    program_context: { program_id: "cs_2024", major: "KHMT", total_credits_required: 128 },
    credit_reconciliation: { total_required: 128, earned_tctl: 60, gpa_credits: 64, failed_gpa_credits: 4, remaining_to_graduate_now: 68, remaining_after_active: 68 },
    graduation_horizon: { remaining_gpa_credits_now: 68, remaining_gpa_credits_after_active: 68 },
    active_courses: [],
    retake_candidates: [],
    graded_courses: [],
  },
};
const kf = g.getGpaStorageKey(sandbox.state.result.gpa_summary);
g.initGpaStateForWorkspace(kf, sandbox.state.result.gpa_summary, true);
sandbox.state.gpa.targetCumGpa4 = 3.2;
const pf = g.computeGpaProjection();
const expectedReq = (3.2 * 128 - 180) / 68;
const expectedMax = Math.min(4.0, (180 + 68 * 4.0) / 128);
if (Math.abs(pf.gradAfterActiveRequired - expectedReq) > 1e-6) throw new Error("failed_gpa_credits denom mismatch: " + pf.gradAfterActiveRequired);
if (Math.abs(pf.gradAfterActiveMax - expectedMax) > 1e-6) throw new Error("failed_gpa_credits max mismatch: " + pf.gradAfterActiveMax);
"""
    proc = subprocess.run(
        ["node", "-e", node_script, str(web_dir / "app.js"), json.dumps(HCMUT_GRADE_SCALE)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node GPA invariant test failed: {proc.stderr}"


def test_minimalist_ui_button_labels_and_tooltips_contract():
    """Verify Landing & Workspace action buttons use crisp 1-2 word labels with intact tooltips."""
    import html as html_lib
    import re

    web_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
    index_html = (web_dir / "index.html").read_text(encoding="utf-8")
    app_js = (web_dir / "app.js").read_text(encoding="utf-8")

    expected_buttons: dict[str, str] = {
        "btnOpenShareFromAuth": "Mã lịch",
        "btnLandingSubmit": "Quét MyBK",
        "btnLandingUploadJson": "Nhập JSON",
        "btnOpenCatalogLanding": "Dùng thử ngay",
        "btnLandingCache": "Bản cũ",
        "btnLaunchMybkHighlight": "Mở MyBK ↗",
        "btnShareLaunchMybkTm": "Mở MyBK ↗",
        "btnOpenLocalCachedDkmh": "Mở Edge",
        "btnStepsMoreMenu": "Xuất",
        "btnInstallTampermonkey": "Cài trợ lý",
        "btnShareInstallTmScript": "Cài trợ lý",
        "btnInstallTmExtension": "Tampermonkey ↗",
        "btnShareInstallTmExt": "Tampermonkey ↗",
        "btnCopyExtUrl": "Copy",
        "btnShareCopyExtUrl": "Copy",
        "btnShareCopyTmJson": "Copy JSON",
        "shareTabBtnExport": "Tạo mã",
        "shareTabBtnImport": "Nhập mã",
        "btnShareGoImport": "Nhập mã →",
        "btnCopyShareLink": "Copy link",
        "btnApplyFriendMatch": "⭐ Ghép lịch",
        "btnApplyFriendPin": "📌 Ghim môn",
        "btnClearSession": "Xóa phiên",
        "btnLogoutMybk": "Đăng xuất",
        "btnOpenCatalogPop": "Đổi ngành",
        "btnSaveMonitorWebhook": "Bật",
        "btnTctdSubmit": "Quét thêm",
        "btnCheckCatalogUpdates": "Cập nhật CTĐT",
        "btnLoadProgramDemo": "Dùng thử",
        "btnRescanWithSession": "Quét lại",
        "btnSwitchAccount": "Đổi tài khoản",
        "btnLoadCache": "Bản cũ",
        "btnBackFromExcluded": "← Xếp lịch",
        "btnResetExcludedFilters": "Đặt lại",
        "btnQuickSeatCheck": "Sĩ số",
        "btnFreeReoptimize": "Tối ưu lại",
        "btnGpaResetProgram": "Tự nhận diện",
    }

    for elem_id, expected_label in expected_buttons.items():
        m = re.search(
            rf"<(?:button|a)\b([^>]*\bid=\"{re.escape(elem_id)}\"[^>]*)>([\s\S]*?)</(?:button|a)>",
            index_html,
        )
        assert m is not None, f"Missing element #{elem_id}"
        attrs, inner = m.group(1), m.group(2)
        visible_text = html_lib.unescape(" ".join(re.sub(r"<[^>]+>", " ", inner).split()))
        assert visible_text == expected_label, (
            f"#{elem_id} label mismatch: got {visible_text!r}, expected {expected_label!r}"
        )
        title_m = re.search(r'title="([^"]+)"', attrs)
        assert title_m is not None and len(title_m.group(1).strip()) >= 12, (
            f"#{elem_id} missing descriptive title tooltip"
        )

    adv_m = re.search(
        r'<details[^>]*id="landingAdvancedDot"[^>]*>[\s\S]*?<summary([^>]*)>([\s\S]*?)</summary>',
        index_html,
    )
    assert adv_m is not None
    assert "Nâng cao" == " ".join(re.sub(r"<[^>]+>", " ", adv_m.group(2)).split())
    assert 'title="Chọn đợt ĐKMH và mã môn quét thêm"' in adv_m.group(1)

    for stale_verbose in (
        "Mở MyBK & Tự tô sáng",
        "Bật & gửi thử",
        "Quét lớp mở & thêm vào lịch",
        "Kiểm tra CTĐT mới từ HCMUT",
        "Tải lịch mẫu ngành này",
        "Cài trợ lý 1 chạm",
        "Cài Tampermonkey (",
        "Kiểm tra nhanh sĩ số",
        "Kiểm tra sĩ số (đăng nhập 1 lần)",
    ):
        assert stale_verbose not in app_js, (
            f"Stale verbose runtime label in app.js: {stale_verbose}"
        )

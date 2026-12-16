"""Course inclusion, elective search, and registration constraints."""

from __future__ import annotations

import json
import re
import threading
import time
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

import pytest
from hk262_scenarios import _sample_hk262_workspace
from pydantic import ValidationError

from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.app.schemas import FetchExtraCoursesRequest, ScanStartRequest
from hcmut_planner.app.server import create_server
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    Rule,
    ScanAudit,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache
from hcmut_planner.mybk.parsers import parse_mybk_ctdt_tables
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.rules.academic import assess_course, assess_tctd_warning, course_catalog_label


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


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

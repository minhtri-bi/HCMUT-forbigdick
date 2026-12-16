"""Grade scaling, GPA targets, and reverse projections."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from urllib.request import Request, urlopen

import pytest
from hk262_scenarios import _sample_hk262_workspace

from hcmut_planner.app.server import create_server
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache
from hcmut_planner.planner.solver import solve_interactive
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


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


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

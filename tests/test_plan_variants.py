"""Plan variants, locked groups, busy slots, and change sets."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from hcmut_planner.app import schemas as app_schemas
from hcmut_planner.app import workspace_store as app_workspace_store
from hcmut_planner.app.server import create_server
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
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache
from hcmut_planner.planner.solver import solve_interactive


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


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

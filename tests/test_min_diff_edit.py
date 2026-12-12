"""Unit and HTTP API tests for minimum-diff course add/remove stability."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from hcmut_planner.domain.models import (
    BlockedSection,
    CustomBusySlot,
    FriendTargetCourse,
    InteractiveFilter,
    Rule,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.variants import enumerate_cluster_variants
from hcmut_planner.webapp import create_server


def _plan_groups(plan: dict[str, Any]) -> dict[str, str]:
    """Return {code: group} for every active (non-dropped) course in a solved plan."""
    return {
        str(step["code"]).upper(): str(step["to_group"])
        for step in plan["steps"]
        if step["action"] != "HỦY MÔN Đ1"
    }


def _build_stability_workspace() -> WorkspaceData:
    """Build a deterministic workspace where pure CP-SAT prefers different sections than anchored ones."""
    courses = (
        WorkspaceCourse(code="CO2017", name="Operating Systems", credits=3, mandatory_term=4),
        WorkspaceCourse(code="CO2039", name="Advanced Programming", credits=3, mandatory_term=4),
        WorkspaceCourse(
            code="MT2013", name="Probability and Statistics", credits=4, mandatory_term=4
        ),
        WorkspaceCourse(code="SP1031", name="Marxist Philosophy", credits=2, mandatory_term=4),
        WorkspaceCourse(code="CO3005", name="Programming Languages", credits=3, mandatory_term=4),
        # High-priority overdue Tier-1 course that unlocks downstream courses so pure CP-SAT loves it.
        WorkspaceCourse(code="CO3011", name="Software Project Mgmt", credits=3, mandatory_term=3),
        WorkspaceCourse(
            code="CO4011",
            name="Capstone Prep",
            credits=3,
            mandatory_term=5,
            rules=(Rule(kind="prerequisite", code="CO3011"),),
        ),
        WorkspaceCourse(
            code="CO4012",
            name="Capstone Design",
            credits=3,
            mandatory_term=6,
            rules=(Rule(kind="prerequisite", code="CO3011"),),
        ),
    )
    sections = (
        # CO2017 (D1 original A01): A01 is Mon P2-4 (CS2, open); A02 is Tue P2-4 (CS2, open, D1 edit).
        WorkspaceSection(
            code="CO2017",
            group="A01",
            registered=15,
            capacity=60,
            slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
        ),
        WorkspaceSection(
            code="CO2017",
            group="A02",
            registered=18,
            capacity=60,
            slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-202", campus="CS2"),),
        ),
        # CO2039: A01 is Wed P2-4 (CS2, wide open); A02 is Sat P2-4 (CS2, tight 55/60 -> pure CP-SAT avoids!).
        # A03 is Fri P9-11 (CS1, tight -> fallback for conflict test, causes switch/tight);
        # A04 is Thu P7-9 (CS2, wide open -> conflicts with MT2013 A02!).
        WorkspaceSection(
            code="CO2039",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-301", campus="CS2"),),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A02",
            registered=55,
            capacity=60,
            slots=(WorkspaceSlot(day=7, start=2, end=4, room="H6-302", campus="CS2"),),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A03",
            registered=56,
            capacity=60,
            slots=(WorkspaceSlot(day=6, start=9, end=11, room="B4-201", campus="CS1"),),
        ),
        WorkspaceSection(
            code="CO2039",
            group="A04",
            registered=12,
            capacity=60,
            slots=(WorkspaceSlot(day=5, start=7, end=9, room="H6-304", campus="CS2"),),
        ),
        # MT2013: A01 is Wed P7-10 (CS2, wide open); A02 is Thu P7-10 (CS1, tight 54/60 -> pure CP-SAT avoids!).
        WorkspaceSection(
            code="MT2013",
            group="A01",
            registered=12,
            capacity=60,
            slots=(WorkspaceSlot(day=4, start=7, end=10, room="H1-101", campus="CS2"),),
        ),
        WorkspaceSection(
            code="MT2013",
            group="A02",
            registered=54,
            capacity=60,
            slots=(WorkspaceSlot(day=5, start=7, end=10, room="B1-102", campus="CS1"),),
        ),
        # SP1031: A01 is Mon P7-8 (CS2, open — shares Mon with D1 CO2017 A01 so pure CP-SAT in
        # free_days mode keeps D1 CO2017 A01 with 0 D1 edits); A02 is Fri P2-3 (CS2, open).
        WorkspaceSection(
            code="SP1031",
            group="A01",
            registered=20,
            capacity=60,
            slots=(WorkspaceSlot(day=2, start=7, end=8, room="H2-101", campus="CS2"),),
        ),
        WorkspaceSection(
            code="SP1031",
            group="A02",
            registered=15,
            capacity=60,
            slots=(WorkspaceSlot(day=6, start=2, end=3, room="H2-102", campus="CS2"),),
        ),
        # CO3005: A01 overlaps CO2039 A02 (Sat P2-4) with wide-open seats;
        # A02 is Fri P4-6 (CS2, tight 55/60) — non-conflicting with anchored sections.
        WorkspaceSection(
            code="CO3005",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=7, start=2, end=4, room="H3-101", campus="CS2"),),
        ),
        WorkspaceSection(
            code="CO3005",
            group="A02",
            registered=55,
            capacity=60,
            slots=(WorkspaceSlot(day=6, start=4, end=6, room="H3-102", campus="CS2"),),
        ),
        # CO3011: Thu P2-4 (CS2, wide open — non-conflicting with Thu P7-10 CS1 because gap=2 >= min_gap=2).
        WorkspaceSection(
            code="CO3011",
            group="A01",
            registered=10,
            capacity=60,
            slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-401", campus="CS2"),),
        ),
    )
    return WorkspaceData(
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


def test_remove_course_preserves_all_remaining_sections_against_stronger_cp_sat_tiebreak() -> None:
    """Removing a course keeps 0 section changes on remaining courses even when pure CP-SAT reshuffles."""
    ws = _build_stability_workspace()

    # Baseline without anchor: pure CP-SAT in free_days mode rejects Saturday CO2039 A02,
    # rejects tight/CS1 MT2013 A02, reverts D1 CO2017 to A01, and pulls in high-scoring CO3011.
    baseline_flt = InteractiveFilter(
        min_credits=10,
        max_credits=16,
        allowed_prefixes=("A",),
        allow_d1_edits=True,
        max_d1_edits=1,
        max_workload=5,
        exclude_projects=False,
        rank_mode="free_days",
        excluded_codes=("CO3005",),
    )
    baseline = solve_interactive(ws, baseline_flt)
    assert baseline["anchor_mode"] == "none"
    assert baseline["clusters"]
    base_top = baseline["clusters"][0]
    assert "anchor_diff" not in base_top
    base_groups = _plan_groups(base_top)
    assert base_groups.get("CO2017") == "A01"
    assert base_groups.get("CO2039") != "A02" or base_groups.get("MT2013") != "A02"

    # Anchored edit removal: user removes CO3005 from active plan {CO2017:A02, CO2039:A02, MT2013:A02, CO3005:A02}.
    # Even if CO3005 is accidentally still present in anchor_plan_courses alongside excluded_codes,
    # edit mode filters excluded_codes out and keeps CO2017:A02, CO2039:A02, MT2013:A02 untouched!
    anchor_items = (
        FriendTargetCourse(code="CO2017", group="A02"),
        FriendTargetCourse(code="CO2039", group="A02"),
        FriendTargetCourse(code="MT2013", group="A02"),
        FriendTargetCourse(code="CO3005", group="A02"),
    )
    for mode_arg in ("edit", "auto"):
        edit_flt = baseline_flt.model_copy(
            update={
                "anchor_plan_courses": anchor_items,
                "anchor_mode": mode_arg,
            }
        )
        res = solve_interactive(ws, edit_flt)
        assert res["anchor_mode"] == "edit"
        assert len(res["clusters"]) >= 2  # Still returns diverse alternatives after plan #1

        top = res["clusters"][0]
        top_groups = _plan_groups(top)
        assert top_groups == {
            "CO2017": "A02",
            "CO2039": "A02",
            "MT2013": "A02",
        }
        assert "CO3005" not in top_groups
        assert "CO3011" not in top_groups

        ad = top["anchor_diff"]
        assert ad["mode"] == "edit"
        assert ad["anchor_total"] == 3
        assert ad["kept_courses"] == 3
        assert ad["kept_exact_groups"] == 3
        assert ad["anchor_matched"] == 3
        assert ad["section_diff_count"] == 0
        assert ad["swapped_groups"] == []
        assert ad["dropped_courses"] == []
        assert ad["replaced_courses"] == []
        assert ad["added_requested_courses"] == []
        assert ad["diff_count"] == 0


def test_add_non_conflicting_course_zero_section_changes_even_when_new_section_is_uglier() -> None:
    """Adding a course with a non-conflicting fallback section causes 0 swaps on existing courses."""
    ws = _build_stability_workspace()
    anchor = (
        FriendTargetCourse(code="CO2017", group="A01"),
        FriendTargetCourse(code="CO2039", group="A02"),
        FriendTargetCourse(code="MT2013", group="A02"),
    )
    # CO3005 A01 (wide open) conflicts with anchored CO2039 A02 (Sat P2-4);
    # CO3005 A02 (tight 55/60) is conflict-free with all anchored sections.
    flt = InteractiveFilter(
        min_credits=10,
        max_credits=18,
        allowed_prefixes=("A",),
        allow_d1_edits=True,
        max_d1_edits=1,
        max_workload=5,
        exclude_projects=False,
        rank_mode="free_days",
        pinned_codes=("CO3005",),
        anchor_plan_courses=anchor,
        anchor_mode="edit",
    )
    res = solve_interactive(ws, flt)
    assert res["anchor_mode"] == "edit"
    assert res["clusters"]

    top = res["clusters"][0]
    top_groups = _plan_groups(top)
    assert top_groups == {
        "CO2017": "A01",
        "CO2039": "A02",
        "MT2013": "A02",
        "CO3005": "A02",
    }

    ad = top["anchor_diff"]
    assert ad["mode"] == "edit"
    assert ad["anchor_total"] == 3
    assert ad["kept_courses"] == 3
    assert ad["kept_exact_groups"] == 3
    assert ad["anchor_matched"] == 3
    assert ad["section_diff_count"] == 0
    assert ad["swapped_groups"] == []
    assert ad["added_requested_courses"] == ["CO3005"]
    assert ad["replaced_courses"] == []
    assert ad["dropped_courses"] == []
    assert ad["diff_count"] == 0


def test_add_conflicting_course_moves_only_conflicting_course_min_diff_1() -> None:
    """Adding a course that conflicts with 1 anchored section moves ONLY that course (diff = 1)."""
    base_ws = _build_stability_workspace()
    # Keep only CO3005 A01 (Sat P2-4, conflicts with CO2039 A02) and remove CO2039 A01 so CO2039
    # MUST pick either:
    # - A03 (Fri P9-11 CS1 tight -> 0 extra swaps, ugly schedule, diff = 1), or
    # - A04 (Thu P7-9 CS2 open -> conflicts with MT2013 A02, forcing MT2013 to ALSO swap -> diff = 2).
    filtered_secs = tuple(
        s
        for s in base_ws.sections
        if not (s.code == "CO3005" and s.group == "A02")
        and not (s.code == "CO2039" and s.group == "A01")
    )
    ws = base_ws.model_copy(update={"sections": filtered_secs})

    anchor = (
        FriendTargetCourse(code="CO2017", group="A01"),
        FriendTargetCourse(code="CO2039", group="A02"),
        FriendTargetCourse(code="MT2013", group="A02"),
        FriendTargetCourse(code="SP1031", group="A01"),
    )
    # min_credits=10 would permit dropping CO2039 entirely; edit mode MUST keep CO2039 via A03 instead!
    flt = InteractiveFilter(
        min_credits=10,
        max_credits=18,
        allowed_prefixes=("A",),
        allow_d1_edits=True,
        max_d1_edits=1,
        max_workload=5,
        exclude_projects=False,
        rank_mode="free_days",
        pinned_codes=("CO3005",),
        anchor_plan_courses=anchor,
        anchor_mode="edit",
    )
    res = solve_interactive(ws, flt)
    assert res["anchor_mode"] == "edit"
    assert res["clusters"]

    top = res["clusters"][0]
    top_groups = _plan_groups(top)
    assert top_groups == {
        "CO2017": "A01",
        "CO2039": "A03",
        "MT2013": "A02",
        "SP1031": "A01",
        "CO3005": "A01",
    }

    ad = top["anchor_diff"]
    assert ad["mode"] == "edit"
    assert ad["anchor_total"] == 4
    assert ad["kept_courses"] == 4
    assert ad["kept_exact_groups"] == 3
    assert ad["anchor_matched"] == 3
    assert ad["section_diff_count"] == 1
    assert ad["swapped_groups"] == [{"code": "CO2039", "from_group": "A02", "to_group": "A03"}]
    assert ad["added_requested_courses"] == ["CO3005"]
    assert ad["replaced_courses"] == []
    assert ad["dropped_courses"] == []
    assert ad["diff_count"] == 1


def test_baseline_without_anchor_and_anchor_mode_none_identical() -> None:
    """Solving without anchor_plan_courses or with anchor_mode='none' matches baseline pure CP-SAT."""
    ws = _build_stability_workspace()
    base_flt = InteractiveFilter(
        min_credits=10,
        max_credits=16,
        allowed_prefixes=("A",),
        allow_d1_edits=True,
        max_d1_edits=1,
        max_workload=5,
        exclude_projects=False,
        rank_mode="balanced",
    )
    res_baseline = solve_interactive(ws, base_flt)

    none_flt = base_flt.model_copy(
        update={
            "anchor_plan_courses": (
                FriendTargetCourse(code="CO2017", group="A02"),
                FriendTargetCourse(code="CO2039", group="A02"),
                FriendTargetCourse(code="MT2013", group="A02"),
            ),
            "anchor_mode": "none",
        }
    )
    res_none = solve_interactive(ws, none_flt)

    assert res_baseline["anchor_mode"] == "none"
    assert res_none["anchor_mode"] == "none"
    assert len(res_baseline["clusters"]) == len(res_none["clusters"])
    for cl_a, cl_b in zip(res_baseline["clusters"], res_none["clusters"], strict=True):
        assert "anchor_diff" not in cl_a
        assert "anchor_diff" not in cl_b
        assert cl_a["cluster_id"] == cl_b["cluster_id"]
        assert cl_a["rubric_score"] == cl_b["rubric_score"]
        assert _plan_groups(cl_a) == _plan_groups(cl_b)


def test_d1_drop_and_restore_preserves_other_sections() -> None:
    """Dropping and restoring a D1 course keeps all other active courses on their anchored sections."""
    ws = _build_stability_workspace()
    # Drop D1 CO2017 while keeping CO2039 A02 + MT2013 A02 + SP1031 A01 (9 credits).
    drop_flt = InteractiveFilter(
        min_credits=9,
        max_credits=16,
        allowed_prefixes=("A",),
        max_workload=5,
        exclude_projects=False,
        excluded_codes=("CO2017",),
        anchor_plan_courses=(
            FriendTargetCourse(code="CO2039", group="A02"),
            FriendTargetCourse(code="MT2013", group="A02"),
            FriendTargetCourse(code="SP1031", group="A01"),
        ),
        anchor_mode="edit",
    )
    res_drop = solve_interactive(ws, drop_flt)
    top_drop = res_drop["clusters"][0]
    assert _plan_groups(top_drop) == {
        "CO2039": "A02",
        "MT2013": "A02",
        "SP1031": "A01",
    }
    assert top_drop["anchor_diff"]["diff_count"] == 0
    assert top_drop["anchor_diff"]["section_diff_count"] == 0

    # Restore D1 CO2017 (remove from excluded_codes): CO2017 is reported in added_requested_courses!
    restore_flt = drop_flt.model_copy(update={"excluded_codes": ()})
    res_restore = solve_interactive(ws, restore_flt)
    top_restore = res_restore["clusters"][0]
    assert _plan_groups(top_restore) == {
        "CO2017": "A01",
        "CO2039": "A02",
        "MT2013": "A02",
        "SP1031": "A01",
    }
    ad_restore = top_restore["anchor_diff"]
    assert ad_restore["added_requested_courses"] == ["CO2017"]
    assert ad_restore["replaced_courses"] == []
    assert ad_restore["section_diff_count"] == 0
    assert ad_restore["diff_count"] == 0


def test_remove_course_below_min_credits_keeps_anchored_sections_with_min_replacement() -> None:
    """When removing a course drops below min_credits, remaining anchored sections stay intact."""
    ws = _build_stability_workspace()
    # Remaining anchor {CO2017:A01 (3), CO2039:A02 (3), MT2013:A02 (4)} = 10 credits, min_credits=12.
    # Solver must add 1 course (>= 2 cr) without disturbing CO2017/CO2039/MT2013 sections!
    flt = InteractiveFilter(
        min_credits=12,
        max_credits=18,
        allowed_prefixes=("A",),
        max_workload=5,
        exclude_projects=False,
        excluded_codes=("CO3005",),
        anchor_plan_courses=(
            FriendTargetCourse(code="CO2017", group="A01"),
            FriendTargetCourse(code="CO2039", group="A02"),
            FriendTargetCourse(code="MT2013", group="A02"),
        ),
        anchor_mode="edit",
    )
    res = solve_interactive(ws, flt)
    top = res["clusters"][0]
    groups = _plan_groups(top)
    assert groups["CO2017"] == "A01"
    assert groups["CO2039"] == "A02"
    assert groups["MT2013"] == "A02"
    ad = top["anchor_diff"]
    assert ad["kept_courses"] == 3
    assert ad["kept_exact_groups"] == 3
    assert ad["section_diff_count"] == 0
    assert len(ad["replaced_courses"]) == 1
    assert ad["diff_count"] == 1


def test_anchor_edit_with_friend_match_and_hard_constraints() -> None:
    """Edit stability preserves anchored sections while friend_match guides new course; busy slots stay hard."""
    ws = _build_stability_workspace()
    # 1. With friend_match active: friend has CO2039 A01 (different from anchor A02) AND SP1031 A02 (new course).
    # Anchored CO2039 MUST stay on A02, while newly pinned SP1031 picks friend's A02!
    flt_friend = InteractiveFilter(
        min_credits=10,
        max_credits=18,
        allowed_prefixes=("A",),
        max_workload=5,
        exclude_projects=False,
        pinned_codes=("SP1031",),
        friend_targets=(
            FriendTargetCourse(code="CO2039", group="A01"),
            FriendTargetCourse(code="SP1031", group="A02"),
        ),
        friend_match_mode="balanced",
        anchor_plan_courses=(
            FriendTargetCourse(code="CO2017", group="A01"),
            FriendTargetCourse(code="CO2039", group="A02"),
            FriendTargetCourse(code="MT2013", group="A02"),
        ),
        anchor_mode="edit",
    )
    res_friend = solve_interactive(ws, flt_friend)
    top_f = res_friend["clusters"][0]
    assert _plan_groups(top_f) == {
        "CO2017": "A01",
        "CO2039": "A02",
        "MT2013": "A02",
        "SP1031": "A02",
    }
    assert top_f["anchor_diff"]["section_diff_count"] == 0
    assert top_f["anchor_diff"]["diff_count"] == 0
    assert "SP1031" in top_f["friend_match"]["exact_group_codes"]

    # 2. Custom busy slot hitting anchored CO2039 A02 (Sat P2-4) is a hard constraint:
    # ONLY CO2039 moves off Saturday while CO2017 A01 and MT2013 A02 stay untouched!
    flt_busy = InteractiveFilter(
        min_credits=10,
        max_credits=16,
        allowed_prefixes=("A",),
        max_workload=5,
        exclude_projects=False,
        custom_busy_slots=(CustomBusySlot(day=7, start_period=2, end_period=4),),
        anchor_plan_courses=(
            FriendTargetCourse(code="CO2017", group="A01"),
            FriendTargetCourse(code="CO2039", group="A02"),
            FriendTargetCourse(code="MT2013", group="A02"),
        ),
        anchor_mode="edit",
    )
    res_busy = solve_interactive(ws, flt_busy)
    top_b = res_busy["clusters"][0]
    groups_b = _plan_groups(top_b)
    assert groups_b["CO2017"] == "A01"
    assert groups_b["MT2013"] == "A02"
    assert groups_b["CO2039"] != "A02"
    assert top_b["anchor_diff"]["section_diff_count"] == 1
    assert top_b["anchor_diff"]["kept_exact_groups"] == 2

    # 3. Variant enumeration in edit mode keeps minimum-diff variant at index 0.
    variants = enumerate_cluster_variants(ws, flt_friend, top_f, max_variants=12)
    assert len(variants) >= 2
    assert _plan_groups(variants[0]) == _plan_groups(top_f)
    assert variants[0]["anchor_diff"]["mode"] == "edit"
    assert variants[0]["anchor_diff"]["diff_count"] == 0


def test_http_api_solve_variants_and_backup_stability_contract(tmp_path: Path) -> None:
    """End-to-end HTTP API tests for /api/solve, /api/plan/variants, /api/state, edit & backup modes."""
    ws = _build_stability_workspace()
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.load_workspace(ws, save_cache=False)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    opener = build_opener(ProxyHandler({}))

    def _get_json(path: str) -> dict[str, Any]:
        with opener.open(Request(f"{base}{path}", method="GET"), timeout=10) as resp:
            assert resp.status == 200
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(path: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = Request(
            f"{base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with opener.open(req, timeout=10) as resp:
            assert resp.status == 200
            return json.loads(resp.read().decode("utf-8"))

    try:
        # 1. Invalid anchor_mode -> HTTP 400
        with pytest.raises(HTTPError) as exc_bad:
            _post_json("/api/solve", {"anchor_mode": "invalid_mode"})
        assert exc_bad.value.code == 400

        # 2. Course removal via /api/solve with anchor_mode="edit"
        edit_payload = {
            "min_credits": 10,
            "max_credits": 16,
            "allowed_prefixes": ["A"],
            "allow_d1_edits": True,
            "max_d1_edits": 1,
            "max_workload": 5,
            "exclude_projects": False,
            "rank_mode": "free_days",
            "excluded_codes": ["CO3005"],
            "anchor_plan_courses": [
                {"code": "CO2017", "group": "A02"},
                {"code": "CO2039", "group": "A02"},
                {"code": "MT2013", "group": "A02"},
            ],
            "anchor_mode": "edit",
        }
        edit_resp = _post_json("/api/solve", edit_payload)
        assert edit_resp["ok"] is True
        assert edit_resp["filter"]["anchor_mode"] == "edit"
        edit_res = edit_resp["result"]
        assert edit_res["anchor_mode"] == "edit"
        top_edit = edit_res["clusters"][0]
        assert _plan_groups(top_edit) == {
            "CO2017": "A02",
            "CO2039": "A02",
            "MT2013": "A02",
        }
        assert top_edit["anchor_diff"]["mode"] == "edit"
        assert top_edit["anchor_diff"]["section_diff_count"] == 0
        assert top_edit["anchor_diff"]["diff_count"] == 0

        # /api/state echoes filter.anchor_mode
        state_data = _get_json("/api/state")
        assert state_data["filter"]["anchor_mode"] == "edit"

        # 3. /api/plan/variants without explicit filter inherits last_filter (edit mode!)
        var_resp = _post_json(
            "/api/plan/variants",
            {"rank": 1, "base_selection_id": top_edit["selection_id"], "max_variants": 12},
        )
        assert var_resp["variant_count"] >= 2
        assert _plan_groups(var_resp["variants"][0]) == {
            "CO2017": "A02",
            "CO2039": "A02",
            "MT2013": "A02",
        }
        assert var_resp["variants"][0]["anchor_diff"]["mode"] == "edit"
        assert var_resp["variants"][0]["anchor_diff"]["diff_count"] == 0

        # 4. Explicit fresh re-solve with anchor_mode="none" clears stability
        fresh_resp = _post_json(
            "/api/solve",
            {**edit_payload, "anchor_mode": "none"},
        )
        assert fresh_resp["filter"]["anchor_mode"] == "none"
        assert fresh_resp["result"]["anchor_mode"] == "none"
        assert "anchor_diff" not in fresh_resp["result"]["clusters"][0]

        # 5. Seat-Loss Backup via anchor_mode="auto" + blocked_sections resolves to "backup"
        # and keeps even Saturday/tight unblocked anchor sections intact!
        backup_payload = {
            "min_credits": 10,
            "max_credits": 10,
            "allowed_prefixes": ["A"],
            "allow_d1_edits": True,
            "max_d1_edits": 1,
            "max_workload": 5,
            "exclude_projects": False,
            "rank_mode": "free_days",
            "blocked_sections": [{"code": "CO2039", "group": "A02"}],
            "anchor_plan_courses": [
                {"code": "CO2017", "group": "A01"},
                {"code": "CO2039", "group": "A02"},
                {"code": "MT2013", "group": "A02"},
            ],
        }
        backup_resp = _post_json("/api/solve", backup_payload)
        assert backup_resp["filter"]["anchor_mode"] == "auto"
        backup_res = backup_resp["result"]
        assert backup_res["anchor_mode"] == "backup"
        top_backup = backup_res["clusters"][0]
        backup_groups = _plan_groups(top_backup)
        assert backup_groups["CO2017"] == "A01"
        assert backup_groups["MT2013"] == "A02"  # Tight/CS1 unblocked anchor kept intact!
        assert backup_groups["CO2039"] in {"A01", "A03"}
        assert backup_groups["CO2039"] != "A02"
        ad_b = top_backup["anchor_diff"]
        assert ad_b["mode"] == "backup"
        assert ad_b["anchor_total"] == 3
        assert ad_b["kept_courses"] == 3
        assert ad_b["kept_exact_groups"] == 2
        assert ad_b["anchor_matched"] == 2
        assert ad_b["section_diff_count"] == 1
        assert ad_b["diff_count"] == 1
        assert ad_b["replaced_courses"] == []
        assert ad_b["dropped_courses"] == []

        # Also verify direct unit call for BlockedSection backup mode
        direct_backup = solve_interactive(
            ws,
            InteractiveFilter(
                min_credits=10,
                max_credits=10,
                allowed_prefixes=("A",),
                max_workload=5,
                exclude_projects=False,
                blocked_sections=(BlockedSection(code="CO2039", group="A02"),),
                anchor_plan_courses=(
                    FriendTargetCourse(code="CO2017", group="A01"),
                    FriendTargetCourse(code="CO2039", group="A02"),
                    FriendTargetCourse(code="MT2013", group="A02"),
                ),
            ),
        )
        assert direct_backup["anchor_mode"] == "backup"
        assert direct_backup["clusters"][0]["anchor_diff"]["diff_count"] == 1
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_plan_b_blocked_d1_and_subgroup_anchor_consistency() -> None:
    """Plan B blocked D1 orig enumerates variants at max_d1_edits=0 and aligns subgroup anchor matches."""
    ws = WorkspaceData(
        term="HK262",
        detected_prefix="A",
        target_semester=4,
        earned_credits=60,
        courses=(
            WorkspaceCourse(code="CO2017", name="Operating Systems", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2039", name="Advanced Prog", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2017": "A01"},
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="A01",
                registered=60,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02",
                registered=15,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A03",
                registered=18,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-203", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2039",
                group="A01",
                subgroup="TH1",
                registered=12,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-301", campus="CS2"),),
            ),
        ),
    )
    flt = InteractiveFilter(
        min_credits=6,
        max_credits=12,
        allowed_prefixes=("A",),
        allow_d1_edits=False,
        max_d1_edits=0,
        max_workload=5,
        blocked_sections=(BlockedSection(code="CO2017", group="A01"),),
        anchor_plan_courses=(
            FriendTargetCourse(code="CO2017", group="A01"),
            FriendTargetCourse(code="CO2039", group="A01"),
        ),
        anchor_mode="auto",
    )
    res = solve_interactive(ws, flt)
    assert res["status"] == "OPTIMAL"
    assert res["anchor_mode"] == "backup"
    top = res["clusters"][0]
    assert top["variant_count"] == 2
    # Anchored CO2039 group "A01" matches section label "A01/TH1" cleanly (0 swap on CO2039)
    assert top["anchor_diff"]["kept_exact_groups"] == 1
    assert top["anchor_diff"]["section_diff_count"] == 1
    variants = enumerate_cluster_variants(ws, flt, top, max_variants=10)
    assert len(variants) == 2

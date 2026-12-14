"""Exercise summer planning at the session boundary, without live MyBK or a browser."""

from unittest.mock import Mock

import pytest

from hcmut_planner.app import routes_planner, session_runner, workspace_store
from hcmut_planner.app.errors import StaleWorkspaceError
from hcmut_planner.app.schemas import CalendarExportRequest
from hcmut_planner.app.state import AppState, _build_calendar_bundle_for_state
from hcmut_planner.domain.models import (
    CustomBusySlot,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)


def _workspace(term="HK263"):
    course = WorkspaceCourse(code="EE2011", name="Mạch điện", credits=3, mandatory_term=4)
    return WorkspaceData(
        term=term,
        dot_dk_name=f"{term}_D1",
        program_id="synthetic-ee",
        faculty_name="Điện",
        billing_program="CQ",
        detected_prefix="L",
        earned_credits=60,
        courses=(course,),
        offering_states={course.code: "scheduled"},
        sections=tuple(
            WorkspaceSection(
                code=course.code,
                group=group,
                capacity=40,
                registered=12,
                billable_credits=credits,
                offering_type="Thực hành",
                slots=(WorkspaceSlot(day=day, start=2, end=4, weeks=(2,), campus="CS2"),),
            )
            for group, day, credits in (("L01", 2, 2), ("L02", 3, 3))
        ),
    )


def _post(state, path, body):
    response = Mock(headers={})
    routes_planner.handle_post(response, None, path, body, None, state, {})
    return response._send_json.call_args.args[1]


def test_effective_budget_binds_solve_variants_repairs_and_export(tmp_path):
    state = AppState(root_dir=tmp_path, cloud_mode=True)
    initial = state.load_workspace(_workspace())
    assert initial["term_policy"]["default_max_credits"] == 8
    assert (state.last_filter.min_credits, state.last_filter.max_credits) == (0, 8)
    payload = _post(
        state, "/api/solve", {"max_credits": 6, "budget_vnd": 4_000_000, "pinned_codes": ["EE2011"]}
    )
    assert payload["filter"]["min_credits"] == 0 and payload["filter"]["max_credits"] == 6
    top = payload["result"]["clusters"][0]
    variants = state.get_cluster_variants(1, base_selection_id=top["selection_id"])
    assert {v["tuition"]["upper_bound"] for v in variants} == {2_600_000, 3_900_000}
    cheap = next(v for v in variants if v["tuition"]["upper_bound"] == 2_600_000)
    previews = _post(
        state,
        "/api/plan/repair",
        {"rank": 1, "selection_id": cheap["selection_id"], "code": "EE2011", "target_group": "L02"},
    )["options"]
    assert previews[0]["tuition"]["upper_bound"] == 3_900_000
    applied = _post(
        state, "/api/plan/repair/apply", {"rank": 1, "selection_id": previews[0]["selection_id"]}
    )["plan"]
    assert applied["tuition"] == previews[0]["tuition"]
    with pytest.raises(ValueError, match="không khớp"):
        _build_calendar_bundle_for_state(
            state,
            CalendarExportRequest(
                source="plan", selection_id=applied["selection_id"], semester="HK262"
            ),
        )

    constrained = _post(
        state,
        "/api/solve",
        {"max_credits": 30, "budget_vnd": 3_000_000, "pinned_codes": ["EE2011"]},
    )
    assert constrained["filter"]["max_credits"] == 8
    cheaper = constrained["result"]["clusters"][0]
    assert cheaper["tuition"]["upper_bound"] == 2_600_000
    variants = state.get_cluster_variants(
        1, flt=InteractiveFilter(), base_selection_id=cheaper["selection_id"]
    )
    assert variants and all(v["tuition"]["upper_bound"] <= 3_000_000 for v in variants)
    with pytest.raises(StaleWorkspaceError):
        _build_calendar_bundle_for_state(
            state, CalendarExportRequest(source="plan", selection_id=applied["selection_id"])
        )


def test_filter_and_policy_memos_are_private_and_evidence_sensitive(tmp_path, monkeypatch):
    ws = _workspace()
    state = AppState(root_dir=tmp_path, cloud_mode=True, workspace=ws)
    original = workspace_store.solve_interactive
    calls = []

    def observed(current, flt, **kwargs):
        calls.append(flt)
        return original(current, flt, **kwargs)

    monkeypatch.setattr(workspace_store, "solve_interactive", observed)
    a = state.run_solve(InteractiveFilter(max_credits=30))
    b = state.run_solve(InteractiveFilter(max_credits=8, min_credits=0))
    assert len(calls) == 1 and calls[0].max_credits == 8
    assert a["clusters"][0]["selection_id"] != b["clusters"][0]["selection_id"]
    monkeypatch.setattr(workspace_store, "tuition_policy_id", lambda term: "new-test-policy")
    state.run_solve(state.last_filter)
    assert len(calls) == 2
    state.run_solve(state.last_filter.model_copy(update={"budget_vnd": 3_000_000}))
    assert len(calls) == 3
    other = AppState(root_dir=tmp_path, cloud_mode=True, workspace=ws)
    other.run_solve(state.last_filter)
    assert len(calls) == 4
    assert not state.cache_path.exists()


def test_private_scans_preserve_same_term_and_reset_cross_term(tmp_path, monkeypatch):
    ws = _workspace().model_copy(update={"registered_d1": {"EE2011": "L01", "ME2013": "L02"}})
    extra = WorkspaceCourse(code="ME2013", name="Cơ học", credits=18, mandatory_term=4)
    ws = ws.model_copy(update={"courses": (*ws.courses, extra)})
    inputs = []
    session = {
        "cookies": [{"domain": "mybk.hcmut.edu.vn", "name": "JSESSIONID", "value": "synthetic"}]
    }

    def scan(**kwargs):
        inputs.append(kwargs["existing_workspace"])
        kwargs["session_out"].update(session)
        return ws

    monkeypatch.setattr(session_runner, "scan_mybk_readonly", scan)
    state = AppState(root_dir=tmp_path, cloud_mode=True)
    busy = CustomBusySlot(day=6, start_period=1, end_period=3)

    def wait_for_scan(**kwargs):
        state.start_scan(**kwargs)
        with state.scan_event_cond:
            assert state.scan_event_cond.wait_for(lambda: state.scan_status != "running", timeout=8)
            assert state.scan_status == "done", state.scan_error

    wait_for_scan(
        mode="credentials", username="synthetic", password="synthetic", custom_busy_slots=(busy,)
    )
    assert state.last_filter.max_credits == 8
    prefs = state.last_filter.model_copy(
        update={
            "max_credits": 6,
            "budget_vnd": 4_000_000,
            "pinned_codes": ("EE2011",),
            "rank_mode": "free_days",
        }
    )
    state.run_solve(prefs)
    wait_for_scan(mode="session", only_codes=("EE2011",))
    assert inputs[-1] is not None and state.last_filter == prefs
    wait_for_scan(mode="session")
    assert inputs[-1] is None and state.last_filter == prefs

    ws = ws.model_copy(update={"term": "HK271", "dot_dk_name": "HK271_D1"})
    wait_for_scan(mode="session", only_codes=("ME2013",))
    assert state.last_filter.custom_busy_slots == (busy,)
    assert state.last_filter.budget_vnd is None and not state.last_filter.pinned_codes
    assert state.last_filter.rank_mode == "balanced" and state.last_filter.min_credits == 14
    assert (
        state.last_filter.max_credits
        == state.last_result["term_policy"]["default_max_credits"]
        == 21
    )
    main = _post(state, "/api/solve", {"budget_vnd": 0, "max_credits": 24})
    assert main["filter"]["budget_vnd"] is None and main["filter"]["max_credits"] == 24


def test_demand_and_tba_added_without_calendar_or_sat_promises(tmp_path, monkeypatch):
    ws = _workspace()
    session = {
        "cookies": [{"domain": "mybk.hcmut.edu.vn", "name": "JSESSIONID", "value": "synthetic"}]
    }
    state = AppState(root_dir=tmp_path, cloud_mode=True, mybk_storage_state=session)
    issued = state.load_workspace(ws)["clusters"][0]["selection_id"]
    extra = WorkspaceCourse(code="CH2013", name="Hóa lý", credits=2, mandatory_term=4)
    private = ws.model_copy(
        update={
            "sections": (),
            "courses": (*ws.courses, extra),
            "offering_states": {"EE2011": "demand", "CH2013": "tba", "ME2013": "failed"},
            "demand_groups": {"EE2011": ("N2--",)},
        }
    )
    monkeypatch.setattr(
        session_runner, "quick_fetch_extra_courses_via_http", lambda *a, **kw: private
    )
    added = state.fetch_extra_courses(["EE2011", "CH2013", "ME2013"], force_include=True)
    assert added["added_codes"] == ["EE2011", "CH2013"] and not added["not_found_codes"]
    assert added["failed_codes"] == ["ME2013"] and state.last_filter.force_include_codes == (
        "EE2011",
        "CH2013",
    )
    assert not added["state"]["result"]["clusters"]
    assert state.get_cluster_variants(1) == []
    assert state.last_result["offering_states"] == private.offering_states
    sat = state.check_roadmap_sat_candidates(["EE2011", "CH2013", "ME2013"])["results"]
    assert "nhu cầu" in sat["EE2011"]["reason"] and "lịch" in sat["CH2013"]["reason"]
    assert all(
        not item["feasible"] and not item["needs_cap_raise"] and "Trùng lịch" not in item["reason"]
        for item in sat.values()
    )
    with pytest.raises(StaleWorkspaceError):
        _build_calendar_bundle_for_state(
            state, CalendarExportRequest(source="plan", selection_id=issued)
        )
    with pytest.raises(StaleWorkspaceError):
        _post(state, "/api/plan/repair", {"rank": 1, "selection_id": issued, "code": "EE2011"})
    with pytest.raises(ValueError):
        _post(state, "/api/export/clusters.csv", {})


def test_budget_probe_does_not_report_a_clash_or_offer_credit_raise(tmp_path):
    state = AppState(root_dir=tmp_path, workspace=_workspace(), cloud_mode=True)
    flt = InteractiveFilter(min_credits=0, max_credits=30, budget_vnd=1)
    probe = state.check_roadmap_sat_candidates(["EE2011"], flt=flt)["results"]["EE2011"]
    assert not probe["feasible"] and not probe["needs_cap_raise"]
    assert probe["needed_max_credits"] == 8 and "ngân sách" in probe["reason"]


def test_private_live_refresh_revokes_stale_plan_on_fee_and_availability_change(
    tmp_path, monkeypatch
):
    ws = _workspace()
    state = AppState(
        root_dir=tmp_path,
        cloud_mode=True,
        workspace=ws,
        mybk_storage_state={
            "cookies": [{"domain": "mybk.hcmut.edu.vn", "name": "JSESSIONID", "value": "synthetic"}]
        },
    )
    top = state.run_solve(
        InteractiveFilter(
            min_credits=0, max_credits=8, budget_vnd=3_000_000, pinned_codes=("EE2011",)
        )
    )["clusters"][0]
    changed = ws.model_copy(
        update={
            "sections": (),
            "offering_states": {"EE2011": "demand"},
            "demand_groups": {"EE2011": ("N1--",)},
        }
    )
    monkeypatch.setattr(
        "hcmut_planner.app.radar_manager.quick_fetch_extra_courses_via_http",
        lambda *a, **kw: changed,
    )
    result = state.radar_manager.trigger_personal_refresh(["EE2011"])
    assert result["refreshed_codes"] == ["EE2011"] and not result["not_open_codes"]
    assert (
        state.workspace.demand_groups == changed.demand_groups and not state.last_result["clusters"]
    )
    assert state.last_filter.budget_vnd == 3_000_000 and not state.radar_opportunities
    with state.lock, pytest.raises(StaleWorkspaceError):
        state.workspace_store.resolve_plan_variant_locked(1, top["selection_id"])

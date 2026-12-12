"""In-process capacity and snapshot ownership under concurrent planner requests."""

import threading
from concurrent.futures import Future, ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from hcmut_planner.app import workspace_store
from hcmut_planner.app.errors import StaleWorkspaceError
from hcmut_planner.app.queues import FifoSolveGate, QueueFullError
from hcmut_planner.app.state import AppState, SessionManager
from hcmut_planner.domain.models import (
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)


def _workspace():
    return WorkspaceData(
        courses=tuple(WorkspaceCourse(code=c, name=c, credits=3) for c in ("CH2013", "EE2021")),
        sections=tuple(
            WorkspaceSection(
                code=code,
                group=group,
                registered=7,
                capacity=20,
                slots=(WorkspaceSlot(day=2, start=1, end=2, weeks=(week,)),),
            )
            for week, (code, group) in enumerate((("CH2013", "VP01"), ("EE2021", "CC01")), 1)
        ),
    )


def _result():
    return {"clusters": [{"rank": 1, "steps": [{"code": "CH2013"}]}]}


def test_demo_sessions_share_only_frozen_data(tmp_path):
    seed = _workspace()
    template = _result()
    mgr = SessionManager(
        root_dir=tmp_path,
        cloud_mode=False,
        public_demo=True,
        demo_template=(seed, InteractiveFilter(), template),
    )
    a, b = (mgr.get_or_create(None)[1] for _ in range(2))
    template["clusters"].clear()
    assert a.workspace is not None and b.workspace is not None
    assert a.workspace.sections[0] is b.workspace.sections[0]
    with pytest.raises(ValidationError, match="frozen"):
        a.workspace.sections[0].slots[0].room = "changed"
    a.workspace.registered_d1["CH2013"] = "VP01"
    a.workspace.scan_audit.notes = ("private",)
    a.last_filter.locked_groups["EE2021"] = "CC01"
    plan = a.get_state_payload()["result"]["clusters"][0]
    plan["steps"].clear()
    other = b.get_state_payload()["result"]["clusters"][0]
    assert other["steps"] == [{"code": "CH2013"}]
    assert other["selection_id"] != plan["selection_id"]
    assert not b.workspace.registered_d1 and not b.workspace.scan_audit.notes
    assert not b.last_filter.locked_groups
    with b.lock, pytest.raises(StaleWorkspaceError):
        b.workspace_store.resolve_plan_variant_locked(1, plan["selection_id"])


@pytest.mark.parametrize("fail", [False, True])
def test_identical_requests_share_one_solve_but_only_latest_publishes(tmp_path, monkeypatch, fail):
    state = AppState(root_dir=tmp_path, workspace=_workspace(), solve_gate=FifoSolveGate())
    entered, joined = threading.Event(), threading.Event()
    calls = []

    class ObservedFlight(Future):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout=4)

    def solve(*args, **kwargs):
        calls.append(True)
        entered.set()
        assert joined.wait(3)
        if fail and len(calls) == 1:
            raise QueueFullError("busy")
        return _result()

    monkeypatch.setattr(workspace_store, "Future", ObservedFlight)
    monkeypatch.setattr(workspace_store, "solve_interactive", solve)
    flt = InteractiveFilter(allowed_prefixes=("CC", "VP"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(state.run_solve, flt)
        assert entered.wait(2)
        second = pool.submit(state.run_solve, flt)
        with pytest.raises(QueueFullError if fail else StaleWorkspaceError):
            first.result(timeout=5)
        if fail:
            with pytest.raises(QueueFullError):
                second.result(timeout=5)
            assert state.last_result is None
            current = state.run_solve(flt)
        else:
            current = second.result(timeout=5)
    plan = current["clusters"][0]
    plan["steps"].clear()
    fresh = state.run_solve(flt)["clusters"][0]
    assert fresh["selection_id"] != plan["selection_id"]
    assert fresh["steps"] == [{"code": "CH2013"}]
    assert len(calls) == (2 if fail else 1)


def test_refresh_invalidates_on_seat_registration_filter_and_full_reload(tmp_path, monkeypatch):
    ws = _workspace()
    state = AppState(root_dir=tmp_path, workspace=ws, cloud_mode=True)
    store = state.workspace_store
    calls = []

    def solve(current, flt, **kwargs):
        calls.append((current, flt))
        return _result()

    monkeypatch.setattr(workspace_store, "solve_interactive", solve)
    flt = InteractiveFilter(allowed_prefixes=("VP",))
    original = state.run_solve(flt)["clusters"][0]["selection_id"]
    with store.lock:
        store.merge_live_sections_locked(ws, {"CH2013"})
        assert store.resolve_plan_variant_locked(1, original)["steps"]

    def refresh(new_ws, *, partial=True):
        with store.lock:
            store.set_workspace_locked(new_ws, filter_override=flt, reuse_unchanged=partial)
        return state.run_solve(flt)["clusters"][0]["selection_id"]

    same = ws.model_copy(
        update={"scan_audit": ws.scan_audit.model_copy(update={"notes": ("new",)})}
    )
    assert refresh(same) != original and len(calls) == 1
    assert state.workspace is not None
    assert state.workspace.scan_audit.notes == ("new",)
    with store.lock, pytest.raises(StaleWorkspaceError):
        store.resolve_plan_variant_locked(1, original)
    changed = ws.model_copy(update={"registered_d1": {"CH2013": "VP01"}})
    refresh(changed)
    assert len(calls) == 2
    changed = changed.model_copy(
        update={"sections": (ws.sections[0].model_copy(update={"registered": 20}), ws.sections[1])}
    )
    refresh(changed)
    assert len(calls) == 3
    flt = InteractiveFilter(allowed_prefixes=("CC",))
    refresh(changed)
    assert len(calls) == 4
    refresh(changed, partial=False)
    assert len(calls) == 5
    monkeypatch.setattr(workspace_store, "_SOLVE_MEMO_BYTES", 1)
    refresh(changed, partial=False)
    assert refresh(changed) and len(calls) == 7


def test_zero_solve_queue_still_serves_available_slots(monkeypatch):
    monkeypatch.setenv("HCMUT_MAX_SOLVE_QUEUE", "0")
    gate = FifoSolveGate()
    with gate.slot():
        with pytest.raises(QueueFullError):
            gate.acquire()
        assert gate.stats()["queued_solves"] == 0
    with gate.slot():
        assert gate.stats()["active_solves"] == 1

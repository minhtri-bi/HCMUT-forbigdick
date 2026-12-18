from __future__ import annotations

import contextlib
import threading
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Error, expect, sync_playwright

from hcmut_planner.app import session_runner as session_runner_mod
from hcmut_planner.app.server import create_server
from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    CustomBusySlot,
    Grade,
    ScanAudit,
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)

_VALID_COOKIES: dict[str, Any] = {
    "cookies": [
        {
            "name": "JSESSIONID",
            "value": "synthetic-session",
            "domain": "mybk.hcmut.edu.vn",
            "path": "/",
        }
    ],
    "origins": [],
}


def _workspace(student: str) -> WorkspaceData:
    code, group = ("CO2017", "A01") if student == "alice" else ("EE2001", "CC01")
    return WorkspaceData(
        term="HK262",
        active_term="HK262",
        program_name=f"Synthetic {student}",
        courses=(WorkspaceCourse(code=code, name=student, credits=3),),
        sections=(
            WorkspaceSection(
                code=code,
                group=group,
                slots=(WorkspaceSlot(day=2, start=2, end=4),),
            ),
        ),
        registered_d1={code: group},
        grades=(Grade(code="MT1003", letter="A"),) if student == "alice" else (),
        scan_audit=ScanAudit(source_mode="mybk_live_credentials", read_only_verified=True),
    )


def _wait_terminal(state: AppState) -> None:
    cond = state.session_runner.scan_event_cond
    with cond:
        assert cond.wait_for(lambda: state.scan_status != "running", timeout=5)
        assert state.scan_status == "done", state.scan_error


def test_partial_scan_never_reuses_workspace_after_account_switch(
    tmp_path: Path, monkeypatch: Any
) -> None:
    inputs = []

    def scan(**kwargs: Any) -> WorkspaceData:
        inputs.append((kwargs["existing_workspace"], kwargs["only_codes"]))
        kwargs["session_out"].update(_VALID_COOKIES)
        return kwargs["existing_workspace"] or _workspace(kwargs["username"])

    monkeypatch.setattr(session_runner_mod, "scan_mybk_readonly", scan)
    state = AppState(root_dir=tmp_path)
    slot = CustomBusySlot(day=4, start_period=1, end_period=3)
    state.start_scan(mode="credentials", username="alice", password="pw", custom_busy_slots=(slot,))
    _wait_terminal(state)
    alice = state.workspace
    assert alice is not None
    state.start_scan(mode="session", only_codes=("CO2017",))
    _wait_terminal(state)
    assert inputs[-1] == (alice, ("CO2017",))
    assert state.last_filter.custom_busy_slots == (slot,)

    state.start_scan(
        mode="credentials",
        username="bob",
        password="pw",
        only_codes=("CO2017",),
        custom_busy_slots=(slot,),
    )
    _wait_terminal(state)
    assert inputs[-1] == (None, ())
    assert state.workspace is not None
    assert state.workspace.registered_d1 == {"EE2001": "CC01"}
    assert not state.workspace.grades and not state.last_filter.custom_busy_slots

    # An uploaded copy can claim any scan source but cannot inherit a RAM binding.
    state.load_workspace(WorkspaceData.model_validate_json(alice.model_dump_json()))
    state.start_scan(mode="session", tkb_only=True)
    _wait_terminal(state)
    assert inputs[-1] == (None, ())
    assert state.workspace.registered_d1 == {"EE2001": "CC01"}


def test_playwright_logout_then_scan_another_timetable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def scan(**kwargs: Any) -> WorkspaceData:
        kwargs["session_out"].update(_VALID_COOKIES)
        if not kwargs["tkb_only"]:
            assert kwargs["username"] == "alice"
            return _workspace("alice")
        assert kwargs["username"] == "bob"
        ws = kwargs["existing_workspace"] or WorkspaceData(term="HK262")
        row = TkbCalendarRow(
            semester="20261",
            code="EE2001",
            name="Electrical networks",
            group="CC01",
            weekday=3,
            start_hm=(7, 0),
            end_hm=(9, 50),
            periods="2-4",
            weeks=(35, 36),
        )
        return ws.model_copy(update={"current_tkb_rows": (row,), "active_term": "20261"})

    monkeypatch.setattr(session_runner_mod, "scan_mybk_readonly", scan)
    monkeypatch.setattr(session_runner_mod, "ping_mybk_session_readonly", lambda s: ("alive", s))
    server, state = create_server(port=0, root_dir=tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            for channel in ("msedge", "chrome", None):
                with contextlib.suppress(Error):
                    browser = pw.chromium.launch(channel=channel)
                    break
            else:
                pytest.fail("A Chromium browser is required for account isolation")
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            page.set_default_timeout(8000)
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.locator("#btnLandingConnect").click()
            page.locator("#inpLandingUser").fill("alice")
            page.locator("#inpLandingPass").fill("synthetic")
            page.locator("#btnLandingSubmit").click()
            page.locator("#btnProfile").click()
            page.locator("#btnLogoutMybk").click()
            expect(page.locator("#profilePopover")).to_be_hidden()
            assert state.workspace and state.workspace.registered_d1 == {"CO2017": "A01"}
            assert not state.has_mybk_session()
            page.locator("#btnTabBkalendar").click()
            page.locator("#tabCalCurrentTkb").click()
            page.locator("#btnScanCurrentTkb").click()
            page.locator("#inpMybkUser").fill("bob")
            page.locator("#inpMybkPass").fill("synthetic")
            page.locator("#btnStartScan").click()
            expect(page.locator("#bkalWeekGrid")).to_contain_text("EE2001", timeout=10000)
            assert state.workspace and state.workspace.program_name != "Synthetic alice"
            assert not state.workspace.grades and not state.workspace.registered_d1
            assert not state.workspace.sections
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

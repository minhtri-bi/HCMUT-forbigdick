from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Error, expect, sync_playwright

from hcmut_planner.app import session_runner, workspace_store
from hcmut_planner.app.errors import StaleWorkspaceError
from hcmut_planner.app.queues import FifoScanQueue, QueueFullError
from hcmut_planner.app.schemas import ScanStartRequest
from hcmut_planner.app.server import create_server
from hcmut_planner.app.state import AppState, SessionManager
from hcmut_planner.catalog.demo import build_demo_workspace_for_program
from hcmut_planner.domain.models import (
    Grade,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import section_hits_busy_slots
from hcmut_planner.mybk.enrichment import _prepare_course_enrichment
from hcmut_planner.mybk.seat_radar import SeatFeedHub


@pytest.fixture
def local_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Browser, AppState, str]]:
    server, state = create_server(port=0, root_dir=tmp_path)
    monkeypatch.setattr(session_runner, "ping_mybk_session_readonly", lambda s: ("alive", s))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            for channel in ("msedge", "chrome", None):
                with contextlib.suppress(Error):
                    browser = pw.chromium.launch(channel=channel)
                    break
            else:
                pytest.fail("A Chromium browser is required")
            yield browser, state, f"http://127.0.0.1:{server.server_port}"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _session() -> dict[str, Any]:
    return {
        "cookies": [{"name": "JSESSIONID", "value": "synthetic", "domain": "mybk.hcmut.edu.vn"}]
    }


@pytest.mark.parametrize("queued", [True, False])
def test_close_cancels_queued_or_inflight_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queued: bool
) -> None:
    manager = SessionManager(root_dir=tmp_path, cloud_mode=True, public_demo=False)
    hub = manager.seat_feed_hub = SeatFeedHub()
    queue = manager.scan_queue = FifoScanQueue(max_concurrent=1, max_queued=1)
    sid, old, _ = manager.get_or_create(None)
    started = threading.Event()
    finish = threading.Event()
    completed = threading.Event()
    calls = []
    release = queue.release

    def signal_release(ticket: Any) -> None:
        release(ticket)
        completed.set()

    def scan(**kwargs: Any) -> WorkspaceData:
        calls.append(kwargs["username"])
        started.set()
        assert finish.wait(5)
        kwargs["progress_cb"](session_runner.ScanProgress(student_name="stale"))
        kwargs["on_public_seats"]("7", "HK262", "CO2039", ())
        kwargs["session_out"].update(_session())
        return WorkspaceData(term="HK262")

    monkeypatch.setattr(queue, "release", signal_release)
    monkeypatch.setattr(session_runner, "scan_mybk_readonly", scan)
    old.add_radar_rule(course_code="CO2039")
    holder = queue.acquire() if queued else None
    old.start_scan(mode="credentials", username="old", password="synthetic")
    if queued:
        assert queue.stats()["queued_scans"] == 1
    else:
        assert started.wait(3)
    scan_seq = old.session_runner.scan_event_seq
    alert_seq = old.radar_manager.alert_seq
    _, new = manager.rotate_session(sid)
    assert old.session_runner.scan_event_seq > scan_seq
    assert old.radar_manager.alert_seq > alert_seq
    closed_seq = (old.session_runner.scan_event_seq, old.radar_manager.alert_seq)
    old.close_radar()
    old.radar_manager.sync_subscription()
    assert hub.subscriber_stats()["active_sessions"] == 0
    with pytest.raises(ValueError):
        old.add_radar_rule(course_code="CO2039")
    with pytest.raises(StaleWorkspaceError):
        old.start_scan(mode="credentials", username="old", password="synthetic")
    assert queue.stats()["queued_scans"] == 0
    assert queue.stats()["active_scans"] == 1
    new.add_radar_rule(course_code="CO2039")
    received = []
    hub.register_session("observer", ["CO2039"], callback=received.append)
    finish.set()
    assert completed.wait(3)
    if holder:
        release(holder)
    assert calls == ([] if queued else ["old"])
    assert not received and not old.has_mybk_session() and not old.student_name
    assert old.workspace is None and old.last_result is None
    assert closed_seq == (old.session_runner.scan_event_seq, old.radar_manager.alert_seq)
    assert queue.stats()["active_scans"] == 0
    assert new.session_runner.run_with_scan_slot(lambda: "usable") == "usable"
    assert hub.subscriber_stats()["active_sessions"] == 2


def test_playwright_solve_snapshot_two_tabs(
    local_app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser, state, url = local_app
    state.workspace = WorkspaceData(term="HK262")
    entered, release = threading.Event(), threading.Event()
    calls = []

    def solve(ws: WorkspaceData, flt: InteractiveFilter, **kwargs: Any) -> dict[str, Any]:
        calls.append(flt.max_credits)
        if flt.max_credits == 19:
            entered.set()
            assert release.wait(10)
        if flt.max_credits == 21:
            raise QueueFullError("busy")
        return {"clusters": [], "limit": flt.max_credits, "term": ws.term}

    monkeypatch.setattr(workspace_store, "solve_interactive", solve)
    context = browser.new_context()
    a, b = context.new_page(), context.new_page()
    for page in (a, b):
        page.goto(url + "/health")
    request = """([limit,csrf]) => {window.result = fetch('/api/solve', {method:'POST',
      headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify({max_credits:limit})}).then(async r=>[r.status, await r.json()]);}"""
    for current in (20, 22):
        entered.clear()
        release.clear()
        a.evaluate(request, [19, state.csrf_token])
        assert entered.wait(5)
        b.evaluate(request, [current, state.csrf_token])
        status, result = b.evaluate("result")
        assert status == 200 and result["result"]["limit"] == current
        release.set()
        status, result = a.evaluate("result")
        assert status == 409 and result["code"] == "STALE_WORKSPACE"
        snapshot = state.get_state_payload()
        assert snapshot["filter"]["max_credits"] == snapshot["result"]["limit"] == current
        with state.lock:
            state.workspace_store.clear_memos_locked()
    b.evaluate(request, [21, state.csrf_token])
    assert b.evaluate("result")[0] == 503
    assert state.get_state_payload()["result"]["limit"] == state.last_filter.max_credits == 22
    entered.clear()
    release.clear()
    a.evaluate(request, [19, state.csrf_token])
    assert entered.wait(5)
    state.load_workspace(WorkspaceData(term="HK271"))
    release.set()
    assert a.evaluate("result")[0] == 409
    assert state.last_result["term"] == "HK271"
    state.run_solve(InteractiveFilter(max_credits=23))
    state.run_solve(InteractiveFilter(max_credits=24))
    state.run_solve(InteractiveFilter(max_credits=23))
    assert calls.count(23) == 1
    assert state.last_filter.max_credits == state.last_result["limit"] == 23


@pytest.mark.parametrize("change", ["program", "extra"])
def test_workspace_change_cannot_publish_after_newer_solve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    state = AppState(
        root_dir=tmp_path, workspace=WorkspaceData(term="HK262"), mybk_storage_state=_session()
    )
    entered, release = threading.Event(), threading.Event()

    def solve(ws: WorkspaceData, flt: InteractiveFilter, **kwargs: Any) -> dict[str, Any]:
        if flt.max_credits == 18:
            entered.set()
            assert release.wait(5)
        return {"clusters": [], "limit": flt.max_credits}

    monkeypatch.setattr(workspace_store, "solve_interactive", solve)
    monkeypatch.setattr(
        session_runner, "quick_fetch_extra_courses_via_http", lambda ws, codes, **kw: ws
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        if change == "program":
            pending = executor.submit(state.set_workspace_program, "")
        else:
            pending = executor.submit(state.fetch_extra_courses, ["IM1003"])
        assert entered.wait(4)
        assert state.last_result is None
        state.run_solve(InteractiveFilter(max_credits=20))
        release.set()
        with pytest.raises(StaleWorkspaceError):
            pending.result(timeout=2)
        assert state.get_state_payload()["result"]["limit"] == state.last_filter.max_credits == 20


def test_playwright_extra_course_overload(local_app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    browser, state, url = local_app
    queue = state.scan_queue = FifoScanQueue(max_concurrent=1, max_queued=0)
    state.load_workspace(WorkspaceData(term="HK262", earned_credits=90))
    state.mybk_storage_state = _session()
    calls = []

    def fetch(ws: WorkspaceData, codes: list[str], **kwargs: Any) -> WorkspaceData:
        calls.append(codes)
        return ws.model_copy(update={"sections": (WorkspaceSection(code=codes[0], group="L01"),)})

    monkeypatch.setattr(session_runner, "quick_fetch_extra_courses_via_http", fetch)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(8000)
    page.goto(url)
    endpoint = url + "/api/workspace/fetch-extra-courses"
    invalid = page.request.post(
        endpoint, headers={"X-CSRF-Token": state.csrf_token}, data={"codes": ["bad"]}
    )
    assert invalid.status == 400
    page.locator("#railTabCourses").click()
    page.locator("#btnOpenTctdPicker").click()
    page.locator("#inpTctdSearch").fill("IM1003")
    page.locator('[data-tctd-toggle="IM1003"]').click()
    submit = page.locator("#btnTctdSubmit")
    holder = queue.acquire()
    try:
        with page.expect_response(endpoint) as caught:
            submit.click()
        failure = caught.value
        assert failure.status == 503 and failure.json()["code"] == "QUEUE_FULL"
        assert failure.headers["retry-after"] == "5"
        expect(page.locator("#tctdError")).to_contain_text("Thử lại sau 5 giây")
        assert not calls
    finally:
        queue.release(holder)
    with page.expect_response(endpoint) as retried:
        submit.click()
    assert retried.value.ok and retried.value.json()["ok"]
    expect(page.locator("#tctdPickerModal")).to_be_hidden()
    assert calls == [["IM1003"]]


@pytest.mark.parametrize("outcome", ["success", "error", "switch"])
def test_playwright_latest_pin_filter(
    local_app: Any, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    browser, state, url = local_app
    state.load_workspace(build_demo_workspace_for_program("cse__khoa_hoc_may_tinh__2024", 5))
    if outcome == "switch":
        state.cloud_mode = True
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(8000)
    page.goto(url)
    page.locator("#railTabCourses").click()
    candidates = page.locator("[data-toggle-pin]").evaluate_all(
        "els => els.map(el => el.dataset.togglePin)"
    )
    grid = state.last_result["clusters"][0]["day_schedule"]
    codes = sorted({slot["code"] for day in grid.values() for slot in day} & set(candidates))[:2]
    assert len(codes) == 2
    entered, release = threading.Event(), threading.Event()
    original = workspace_store.solve_interactive
    requests = []

    def delayed(ws: WorkspaceData, flt: InteractiveFilter, **kwargs: Any) -> dict[str, Any]:
        requests.append(flt)
        if len(requests) == 1:
            entered.set()
            assert release.wait(20)
            if outcome == "error":
                raise QueueFullError("Busy")
        return original(ws, flt, **kwargs)

    monkeypatch.setattr(workspace_store, "solve_interactive", delayed)
    try:
        for code in codes:
            page.locator(f'[data-toggle-pin="{code}"]').click()
            assert entered.wait(4)
        page.locator("#btnOpenSettings").click()
        page.locator("#selRankMode").select_option("free_days")
        page.locator("#btnCloseSettings").click()
        if outcome == "switch":
            page.locator("#btnProfile").click()
            page.locator("#btnClearSession").click()
            expect(page.locator("#landingView")).to_be_visible()
    finally:
        release.set()
    page.wait_for_function("document.querySelector('#solvingPill').hidden")
    if outcome == "switch":
        assert len(requests) == 1 and state.last_result is None
        expect(page.locator("[data-unpin]")).to_have_count(0)
        return
    assert len(requests) == 2 and requests[-1] == state.last_filter
    assert set(requests[-1].pinned_codes) == set(codes) and requests[-1].rank_mode == "free_days"
    groups = {
        slot["code"]: slot["group"]
        for day in state.last_result["clusters"][0]["day_schedule"].values()
        for slot in day
    }
    for code in codes:
        expect(page.locator(f'[data-unpin="{code}"]')).to_have_count(1)
        rendered = page.locator(f'.slot-block[data-course-code="{code}"]').first
        assert json.loads(rendered.get_attribute("data-slot"))["group"] == groups[code]


@pytest.mark.parametrize("saved_count", [58, 61, 64])
def test_playwright_busy_slot_boundary(local_app: Any, saved_count: int) -> None:
    browser, state, url = local_app
    state.load_workspace(WorkspaceData(term="HK262", earned_credits=90))
    key = "bkplan_custom_blocks_v1"
    saved = [
        {
            "day": 8,
            "start_period": 16,
            "end_period": 16,
            "kind": "busy",
            "avoid_conflict": True,
            "title": f"Lab {i}",
            "id": f"lab{i}",
        }
        for i in range(saved_count)
    ]
    context = browser.new_context(
        viewport={"width": 1440, "height": 960},
        storage_state={
            "cookies": [],
            "origins": [
                {"origin": url, "localStorage": [{"name": key, "value": json.dumps(saved)}]}
            ],
        },
    )
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(url)

    def stored() -> list[dict[str, Any]]:
        return page.evaluate("key => JSON.parse(localStorage.getItem(key))", key)

    def add(title: str) -> None:
        page.locator("#btnAddCustomBlock").click()
        page.locator("#cbTitle").fill(title)
        page.locator("#cbWeeksInput").fill("1234567")
        page.locator("#btnCbSave").click()

    if saved_count == 58:
        for n in (59, 60):
            # Restoring persisted blocks can start an earlier solve on boot.
            with page.expect_response(
                lambda r, n=n: (
                    r.url == url + "/api/solve"
                    and len(r.request.post_data_json["custom_busy_slots"]) == n
                )
            ) as response:
                add(f"Busy {n}")
            assert response.value.ok
            payload = response.value.request.post_data_json["custom_busy_slots"]
            assert len(payload) == len(stored()) == n
            assert stored()[-1]["weeks"] == payload[-1]["weeks"] == list(range(1, 8))
            assert (
                len(
                    ScanStartRequest(
                        mode="interactive", custom_busy_slots=payload
                    ).custom_busy_slots
                )
                == n
            )
        target = payload[-1]
        for weeks, expected in (((7,), True), ((15,), False), ((), True)):
            slot = WorkspaceSlot(
                day=target["day"],
                start=target["start_period"],
                end=target["end_period"],
                weeks=weeks,
            )
            sec = WorkspaceSection(code="CH1003", group="CC01", slots=(slot,))
            assert (
                section_hits_busy_slots(sec, state.last_filter.custom_busy_slots[-1:]) is expected
            )
        assert WorkspaceSlot(day=2, start=2, end=4, weeks_raw="1234567").weeks == tuple(range(1, 8))
    before = stored()
    assert len(before) == max(saved_count, 60)
    add("Overflow")
    expect(page.locator("#cbFormError")).to_contain_text("60")
    assert stored() == before
    previous = state.last_filter
    for n in (61, 64):
        body = {"custom_busy_slots": [{"day": 3, "start_period": 2, "end_period": 4}] * n}
        for endpoint in ("/api/solve", "/api/scan/start"):
            error = page.request.post(
                url + endpoint, headers={"X-CSRF-Token": state.csrf_token}, data=body
            )
            assert error.status == 400 and "60" in error.text(), error.text()
            assert state.last_filter == previous


def test_playwright_export_reordered_selection_and_stale_tab(local_app: Any) -> None:
    browser, state, url = local_app
    code = "CO2017"
    sections = tuple(
        WorkspaceSection(
            code=code,
            group="L01",
            subgroup=f"L0{i}",
            registered=i * 10,
            capacity=60,
            slots=(
                WorkspaceSlot(day=i + 2, start=2, end=4, weeks=(i, i + 2, i + 4), room=f"H6-10{i}"),
            ),
        )
        for i in (1, 2)
    )
    state.load_workspace(
        WorkspaceData(
            term="HK262",
            earned_credits=90,
            detected_prefix="L",
            courses=(WorkspaceCourse(code=code, name="Operating systems", credits=3),),
            sections=sections,
        )
    )
    flt = InteractiveFilter(min_credits=3, max_credits=3, allowed_prefixes=("L",), max_workload=5)
    base = state.run_solve(flt)["clusters"][0]
    initial = next(iter(base["day_schedule"].values()))[0]["group"]
    friend = next(s.label for s in sections if s.label != initial)
    context = browser.new_context(viewport={"width": 1440, "height": 960})
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(url)

    def reorder(route: Any) -> None:
        body = route.request.post_data_json
        body["filter"].update(
            friend_match_mode="max_match", friend_targets=[{"code": code, "group": friend}]
        )
        route.continue_(post_data=json.dumps(body))

    page.route("**/api/plan/variants", reorder)
    with page.expect_response(url + "/api/plan/variants") as response:
        page.locator("#btnVariantLabel").click()
    variants = response.value.json()["variants"]
    assert not variants[0]["matches_base"] and variants[1]["matches_base"]
    for idx, expected in enumerate((friend, initial), 1):
        if idx == 2:
            page.locator("#btnModePlanner").click()
            page.locator("#btnVariantLabel").click()
        page.locator(f'[data-select-variant-idx="{idx}"]').click()
        block = page.locator(f'.slot-block[data-course-code="{code}"]').first
        slot = json.loads(block.get_attribute("data-slot"))
        assert slot["group"] == expected
        weeks = list(next(s for s in sections if s.label == expected).slots[0].weeks)
        assert slot["week_list"] == weeks
        page.locator("#btnTabSteps").click()
        page.locator("#btnStepsMoreMenu").click()
        with (
            page.expect_download() as downloaded,
            page.expect_response(url + "/api/export/plan.csv") as csv,
        ):
            page.locator("#btnExportPlanCsv2").click()
        posted = csv.value.request.post_data_json
        assert posted["selection_id"] == variants[idx - 1]["selection_id"]
        text = downloaded.value.path().read_text(encoding="utf-8-sig")
        assert expected in text and ",".join(map(str, weeks)) in text
        preview = page.request.post(
            url + "/api/calendar/preview",
            headers={"X-CSRF-Token": state.csrf_token},
            data={
                **posted,
                "source": "plan",
                "plan_scope": "full_semester",
                "include_dkmh_window": False,
            },
        )
        event = preview.json()["events"][0]
        assert event["group"] == expected and event["weeks_count"] == len(weeks)
    other = context.new_page()
    other.goto(url + "/health")
    assert other.request.post(
        url + "/api/solve",
        headers={"X-CSRF-Token": state.csrf_token},
        data=flt.model_dump(mode="json"),
    ).ok
    page.locator("#btnStepsMoreMenu").click()
    with page.expect_response(url + "/api/export/plan.csv") as stale:
        page.locator("#btnExportPlanCsv2").click()
    assert stale.value.status == 409 and stale.value.json()["code"] == "STALE_WORKSPACE"


@pytest.mark.parametrize(
    "major,expected", [("", ""), ("Khoa học Máy tính", "cse__khoa_hoc_may_tinh__2024")]
)
def test_playwright_program_evidence(local_app: Any, major: str, expected: str) -> None:
    browser, state, url = local_app
    enriched = _prepare_course_enrichment(
        ctdt_data={
            "courses": {},
            "grades": {},
            "program_name": major,
            "cohort_year": 2024,
            "earned_credits": 0,
        },
        tkb_data={"active": []},
        registered_d1={},
        enrichment={},
    )
    assert enriched["matched_program_id"] == expected
    if not expected:
        assert not enriched["courses_map"]
    state.load_workspace(
        WorkspaceData(
            term="HK262",
            program_name=major,
            cohort_year=2024,
            courses=(WorkspaceCourse(code="MT1003", name="Calculus", credits=4),),
            sections=(
                WorkspaceSection(
                    code="MT1003", group="L01", slots=(WorkspaceSlot(day=2, start=1, end=3),)
                ),
            ),
        )
    )
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(8000)
    page.goto(url)
    page.locator("#btnTabGpa").click()
    page.locator("#btnGpaChangeProgram").click()
    majors = page.locator("#selGpaProgMajor")
    expect(majors).to_be_enabled()
    expect(page.locator("#selGpaProgCohort")).to_have_value(expected)
    if not expected:
        expect(majors).to_have_value("")
        expect(page.locator("#btnGpaApplyProgram")).to_be_disabled()
        majors.select_option(index=1)
    expect(page.locator("#btnGpaApplyProgram")).to_be_enabled()


def test_playwright_roadmap_snapshot(local_app: Any) -> None:
    browser, state, url = local_app
    ws = build_demo_workspace_for_program("cse__khoa_hoc_may_tinh__2024", 5)
    state.load_workspace(ws)
    page = browser.new_page(viewport={"width": 1440, "height": 960})
    page.set_default_timeout(12000)
    page.goto(url)
    endpoint = url + "/api/roadmap/check-sat"
    page.locator("#btnTabRoadmap").click()

    def probe() -> dict[str, Any]:
        blocks = state.last_result["curriculum_health"]["blocks"]
        eligible = [b for b in blocks if any(c["status"] == "eligible" for c in b["courses"])]
        block = min(eligible, key=lambda b: sum(c["status"] == "eligible" for c in b["courses"]))
        card = page.locator(f'[data-roadmap-block="{block["category"]}"]')
        expected_codes = {c["code"] for c in block["courses"] if c["status"] == "eligible"}
        if card.get_attribute("aria-expanded") == "true":
            card.click()
        with page.expect_response(
            lambda r: (
                r.url == endpoint
                and bool(set((r.request.post_data_json or {}).get("codes", [])) & expected_codes)
            )
        ) as hit:
            card.click()
        response = hit.value
        body = response.request.post_data_json
        assert response.ok and body["workspace_version"] == state.workspace_version
        result = response.json()["results"]
        expected = state.check_roadmap_sat_candidates(
            body["codes"], flt=InteractiveFilter.model_validate(body["filter"])
        )["results"]
        for code, item in expected.items():
            assert result[code]["feasible"] == item["feasible"]
            row = page.locator(".rm-detail-row").filter(has_text=code)
            expect(row.locator(".rm-sat-pill")).to_contain_text(
                "SAT thỏa" if item["feasible"] else "Chưa thỏa SAT"
            )
        return body

    initial = probe()
    page.locator("#btnModePlanner").click()
    page.locator("#btnOpenSettings").click()
    with page.expect_response(url + "/api/solve") as solved:
        page.locator("#selRankMode").select_option("free_days")
        page.locator("#btnCloseSettings").click()
    assert solved.value.ok
    page.wait_for_function("document.querySelector('#solvingPill').hidden")
    page.locator("#btnTabRoadmap").click()
    changed = probe()
    assert changed["filter"] == {**initial["filter"], "rank_mode": "free_days"}
    state.load_workspace(ws.model_copy(update={"term": "HK263"}))
    stale = page.request.post(endpoint, headers={"X-CSRF-Token": state.csrf_token}, data=changed)
    assert stale.status == 409 and stale.json()["code"] == "STALE_WORKSPACE"
    page.reload()
    page.locator("#btnTabRoadmap").click()
    assert probe()["workspace_version"] != initial["workspace_version"]


def test_playwright_gpa_draft_and_program_switch(local_app: Any) -> None:
    browser, state, url = local_app
    ws = WorkspaceData(
        term="HK262",
        active_term="HK261",
        program_id="cse__khoa_hoc_may_tinh__2024",
        cohort_year=2024,
        active=("CO2003",),
        grades=(Grade(code="CO1005", score=6.0),),
        earned_credits=3,
        courses=(
            WorkspaceCourse(code="CO1005", name="Computing", credits=3),
            WorkspaceCourse(code="CO2003", name="Data structures", credits=3),
            WorkspaceCourse(code="CO2017", name="Systems", credits=3),
        ),
        sections=(
            WorkspaceSection(
                code="CO2017", group="L01", slots=(WorkspaceSlot(day=3, start=2, end=4),)
            ),
        ),
    )
    state.load_workspace(ws)
    initial = state.last_filter
    page = browser.new_page(viewport={"width": 1440, "height": 960}, reduced_motion="reduce")
    page.set_default_timeout(9000)
    solves = []
    page.on(
        "request", lambda req: solves.append(req.url) if req.url == url + "/api/solve" else None
    )
    page.goto(url)
    page.locator("#btnTabGpa").click()
    expect(page.locator("#gpaCur4")).to_have_text("2.00")
    page.locator('[data-gpa-calc-mode="manual"]').click()
    score = page.locator("#gpaActiveList [data-manual-score]").first
    score.fill("6.0")
    expect(page.locator("#gpaTerm4")).to_have_text("2.00")
    expect(page.locator("#gpaProj4")).to_have_text("2.00")
    retake = page.locator('[data-retake-toggle="CO1005"]')
    retake.check()
    page.locator('[data-retake-target="CO1005"]').select_option("A")
    expect(page.locator("#gpaProj4")).to_have_text("3.00")
    page.reload()
    page.locator("#btnTabGpa").click()
    expect(retake).to_be_checked()
    expect(score).to_have_value("6")
    expect(page.locator("#gpaProj4")).to_have_text("3.00")
    page.locator("#btnResetGpaState").click()
    expect(retake).not_to_be_checked()
    expect(score).to_have_value("")
    expect(page.locator("#gpaProj4")).to_have_text("2.75")
    assert state.last_filter == initial and not solves
    page.locator("#btnGpaChangeProgram").click()
    page.locator("#selGpaProgFaculty").select_option("ee")
    page.locator("#selGpaProgMajor").select_option(label="Kỹ thuật Điện")
    page.locator("#selGpaProgCohort").select_option("ee__ky_thuat_dien__2024")
    with page.expect_response(url + "/api/workspace/program") as changed:
        page.locator("#btnGpaApplyProgram").click()
    assert changed.value.ok
    expect(page.locator("#gpaProgramTitle")).to_contain_text("Kỹ thuật Điện")
    expect(page.locator("#gpaCur4")).to_have_text("2.00")
    assert state.last_filter == initial and not solves

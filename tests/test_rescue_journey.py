"""Exercise timetable repairs against issued plans, without a MyBK session."""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import pytest
import test_workspace_concurrency
from playwright.sync_api import Browser, Locator, Page, Response, Route, expect

from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)

SOURCE, NEIGHBOR, COMPLETED = "EE2011", "ME2013", "CH2015"
REPAIR = "/api/plan/repair"
APPLY = "/api/plan/repair/apply"
EXPORT = "/api/export/plan.csv"
Schedule = dict[str, WorkspaceSection]
local_app = test_workspace_concurrency.local_app


@pytest.fixture
def planner(local_app: tuple[Browser, AppState, str]) -> Iterator[tuple[Page, AppState, str]]:
    browser, state, url = local_app
    context = browser.new_context(viewport={"width": 1440, "height": 960}, service_workers="block")
    blocked = []

    def local_only(route: Route) -> None:
        req = route.request
        if req.url.startswith(url + "/") and (
            req.method in {"GET", "HEAD"}
            or (req.method == "POST" and urlsplit(req.url).path in {REPAIR, APPLY, EXPORT})
        ):
            route.continue_()
        else:
            blocked.append((req.method, req.url))
            route.abort()

    context.route(re.compile(r"^https?://"), local_only)
    page = context.new_page()
    try:
        yield page, state, url
    finally:
        context.close()
        assert not blocked, f"Unexpected network operations: {blocked}"


def _solve(state: AppState, prefix: str) -> tuple[dict[str, Any], Schedule, Schedule]:
    # Either starting group works: moving SOURCE always displaces NEIGHBOR, but
    # the first period at SOURCE's alternate day is empty and can accept a drop.
    def section(code: str, number: int, day: int, start: int) -> WorkspaceSection:
        return WorkspaceSection(
            code=code,
            group=f"{prefix}{number:02}",
            capacity=40,
            registered=10,
            slots=(WorkspaceSlot(day=day, start=start, end=start + 2, weeks=(1, 2), campus="CS1"),),
        )

    sections = (
        section(SOURCE, 1, 2, 2),
        section(SOURCE, 2, 3, 2),
        section(NEIGHBOR, 1, 3, 3),
        section(NEIGHBOR, 2, 2, 3),
        section(COMPLETED, 1, 5, 2),
    )
    state.load_workspace(
        WorkspaceData(
            term="HK262",
            dot_dk_name="262",
            detected_prefix=prefix,
            earned_credits=60,
            courses=tuple(
                WorkspaceCourse(code=c, name=c, credits=3, mandatory_term=4)
                for c in (SOURCE, NEIGHBOR, COMPLETED)
            ),
            sections=sections,
        )
    )
    base = state.run_solve(
        InteractiveFilter(min_credits=9, max_credits=9, allowed_prefixes=(prefix,))
    )["clusters"][0]
    groups = {s["code"]: s["group"] for day in base["day_schedule"].values() for s in day}
    before = {s.code: s for s in sections if s.label == groups[s.code]}
    after = before | {s.code: s for s in sections if s.label != groups[s.code]}
    return base, before, after


def _cell(page: Page, section: WorkspaceSection) -> Locator:
    slot = section.slots[0]
    return page.locator(f'#timetableGrid td[data-day="{slot.day}"][data-period="{slot.start}"]')


def _check_grid(page: Page, expected: Schedule) -> None:
    for code, section in expected.items():
        block = _cell(page, section).locator(f'.slot-block[data-course-code="{code}"]')
        expect(block).to_be_visible()
        expect(block).to_contain_text(section.label)


def _check_preview(page: Page, before: Schedule, after: Schedule) -> None:
    dialog = page.locator("#repairDialog")
    expect(dialog.locator("[data-repair-apply]")).to_be_visible()
    for code in (SOURCE, NEIGHBOR):
        expect(dialog).to_contain_text(code)
        expect(dialog).to_contain_text(before[code].label)
        expect(dialog).to_contain_text(after[code].label)


def _check_export(page: Page, url: str, plan: dict[str, Any], expected: Schedule) -> None:
    page.locator("#btnTabSteps").click()
    for code, section in expected.items():
        row = page.locator("#stepsTableBody tr").filter(has_text=code)
        expect(row).to_contain_text(section.label)
    page.locator("#btnStepsMoreMenu").click()
    with page.expect_download() as download, page.expect_response(url + EXPORT) as response:
        page.locator("#btnExportPlanCsv2").click()
    posted = response.value.request.post_data_json
    assert (posted["rank"], posted["selection_id"]) == (plan["rank"], plan["selection_id"])
    with download.value.path().open(encoding="utf-8-sig", newline="") as stream:
        groups = {
            row[2]: row[6] for row in csv.reader(stream) if len(row) > 6 and row[2] in expected
        }
    assert groups == {code: section.label for code, section in expected.items()}


def test_playwright_what_if_drag_cancel_then_keyboard_apply(planner) -> None:
    page, state, url = planner
    base, before, after = _solve(state, "L")
    previews: list[Response] = []
    applies: list[Response] = []

    def observe(response: Response) -> None:
        if response.url == url + REPAIR:
            previews.append(response)
        elif response.url == url + APPLY:
            applies.append(response)

    page.on("response", observe)
    page.goto(url)
    _check_grid(page, before)
    page.locator("#btnTabSteps").click()
    page.locator("#stepsTableBody tr").filter(has_text=COMPLETED).get_by_role("checkbox").check()
    page.locator("#btnModePlanner").click()

    source = page.locator(f'#timetableGrid .slot-block[data-course-code="{SOURCE}"]')
    target = after[SOURCE].label
    dialog = page.locator("#repairDialog")
    source.drag_to(_cell(page, after[SOURCE]))
    _check_preview(page, before, after)
    assert previews[-1].request.post_data_json == {
        "rank": base["rank"],
        "selection_id": base["selection_id"],
        "code": SOURCE,
        "target_group": target,
        "protected_codes": [COMPLETED],
    }
    dialog.locator("[data-repair-cancel]").click()
    expect(dialog).to_be_hidden()
    _check_grid(page, before)
    _check_export(page, url, base, before)
    page.locator(f'[data-seatloss-code="{SOURCE}"]').click()
    _check_preview(page, before, after)
    assert previews[-1].request.post_data_json["target_group"] == ""
    dialog.press("Escape")
    expect(dialog).to_be_hidden()
    assert not applies

    page.locator("#btnModePlanner").click()
    expect(source).to_be_visible()
    source.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#coursePopover [data-repair-choose]", state="visible", timeout=5_000)
    page.locator("#coursePopover [data-repair-choose]").press("Enter")
    page.wait_for_selector(f'[data-repair-group="{target}"]', state="visible", timeout=5_000)
    page.locator(f'[data-repair-group="{target}"]').press("Enter")
    _check_preview(page, before, after)
    [option] = previews[-1].json()["options"]
    assert option["selection_id"] != base["selection_id"]
    assert not applies
    with page.expect_response(url + APPLY) as applied:
        dialog.locator("[data-repair-apply]").press("Enter")
    assert applied.value.ok
    assert applied.value.request.post_data_json == {
        "rank": option["rank"],
        "selection_id": option["selection_id"],
    }
    expect(dialog).to_be_hidden()
    _check_grid(page, after)
    confirmed = applied.value.json()["plan"]
    assert confirmed["selection_id"] != option["selection_id"]
    _check_export(page, url, confirmed, after)
    expect(
        page.locator("#stepsTableBody tr").filter(has_text=COMPLETED).get_by_role("checkbox")
    ).to_be_checked()
    calendar = page.request.post(
        url + "/api/calendar/preview",
        headers={"X-CSRF-Token": state.csrf_token},
        data={
            "rank": confirmed["rank"],
            "selection_id": confirmed["selection_id"],
            "source": "plan",
            "plan_scope": "full_semester",
            "include_dkmh_window": False,
        },
    )
    assert calendar.ok
    assert {event["code"]: event["group"] for event in calendar.json()["events"]} == {
        code: section.label for code, section in after.items()
    }


def test_playwright_group_row_opens_repair_before_mutating(planner) -> None:
    page, state, url = planner
    base, before, after = _solve(state, "L")
    previews: list[Response] = []

    page.on(
        "response",
        lambda response: previews.append(response) if response.url == url + REPAIR else None,
    )
    page.goto(url)
    _check_grid(page, before)

    page.locator(f'#timetableGrid .slot-block[data-course-code="{SOURCE}"]').click()
    row = page.locator("#cpSectionsList [data-lock-group]").filter(has_text=after[SOURCE].label)
    expect(row).to_be_visible()
    with page.expect_response(url + REPAIR) as preview:
        row.click()

    assert preview.value.request.post_data_json == {
        "rank": base["rank"],
        "selection_id": base["selection_id"],
        "code": SOURCE,
        "target_group": after[SOURCE].label,
        "protected_codes": [],
    }
    _check_preview(page, before, after)
    _check_grid(page, before)
    assert previews
    assert not page.locator("#repairDialog [data-repair-apply]").is_hidden()


def test_playwright_radar_seat_loss_offers_repair_without_applying(planner) -> None:
    page, state, url = planner
    base, before, after = _solve(state, "VP")
    selected = before[SOURCE]
    state.add_radar_rule(course_code=SOURCE, target_group=selected.label)
    applied = []
    page.on("request", lambda req: applied.append(req) if req.url == url + APPLY else None)
    with page.expect_response(url + "/api/radar/state") as initial:
        page.goto(url)
    assert initial.value.json()["radar"]["live_seats"][SOURCE]["full_count"] == 0
    _check_grid(page, before)
    notice = page.locator("#repairNotice [data-repair-open]")
    expect(notice).to_be_hidden()

    # Real local Radar event, not a browser-state patch. Eleven additional open
    # groups put the now-full group beyond Radar's twelve-row display limit.
    alternate = after[SOURCE]
    seats = (
        selected.model_copy(update={"registered": selected.capacity}),
        alternate,
        *(alternate.model_copy(update={"group": f"VP{n:02}"}) for n in range(3, 14)),
    )
    with page.expect_response(url + REPAIR) as rescue:
        state.seat_feed_hub.publish_public_sections("262", "HK262", SOURCE, seats)
    assert rescue.value.ok
    assert rescue.value.request.post_data_json == {
        "rank": base["rank"],
        "selection_id": base["selection_id"],
        "code": SOURCE,
        "target_group": "",
        "protected_codes": [],
    }
    expect(notice).to_be_visible()
    _check_grid(page, before)
    notice.click()
    _check_preview(page, before, after)
    page.locator("#repairDialog [data-repair-cancel]").click()
    _check_grid(page, before)
    assert not applied

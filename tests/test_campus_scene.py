from __future__ import annotations

import contextlib
import threading
from pathlib import Path
from typing import Any

import pytest
import test_workspace_concurrency
from playwright.sync_api import Browser, Error, expect, sync_playwright

from hcmut_planner.app import session_runner
from hcmut_planner.app.campus_scene import campus_scene
from hcmut_planner.app.server import create_server
from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    TkbCalendarRow,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)

local_app = test_workspace_concurrency.local_app


def _row(site: str, room: str = "", weeks: tuple[int | None, ...] = ()) -> TkbCalendarRow:
    return TkbCalendarRow(
        code="CO2017",
        name="Networks",
        weekday=2,
        start_hm=(7, 0),
        end_hm=(8, 50),
        campus=site,
        room=room,
        weeks=weeks,
    )


def _workspace(*rows: TkbCalendarRow) -> WorkspaceData:
    return WorkspaceData(
        courses=(WorkspaceCourse(code="CO2017", name="Networks", credits=3),),
        sections=(
            WorkspaceSection(
                code="CO2017",
                group="L01",
                subgroup="L01_A",
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="A1-102"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="L02",
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H2-203"),),
            ),
        ),
        registered_d1={"CO2017": "L02"},
        current_tkb_rows=rows,
    )


@pytest.mark.parametrize(
    ("rows", "site", "source"),
    [
        ((_row("Lý Thường Kiệt"), _row("ONLINE", "H2-201")), "CS1", "timetable"),
        ((_row("Dĩ An"), _row("", "H6-102"), _row("CS1")), "CS2", "timetable"),
        ((_row("", "B4-101", (3, None, 5)), _row("CS2", "", (None, 4, None))), "CS1", "timetable"),
        ((_row("CS1"), _row("CS2")), "CS2", "registration"),
        ((_row("online"), _row("", "TBA")), "CS2", "registration"),
        ((), "CS2", "registration"),
    ],
)
def test_prefer_physical_meetings_then_registered_group(rows, site, source) -> None:
    scene = campus_scene(_workspace(*rows), account="", fallback_scope="demo")
    assert (scene["campus"], scene["source"]) == (site, source)


def test_unknown_registration_never_uses_offerings_or_guesses_from_class() -> None:
    ws = _workspace().model_copy(update={"registered_d1": {"CO2017": "L03"}, "student_class": "H2"})
    scene = campus_scene(ws, account="", fallback_scope="demo")
    assert (scene["campus"], scene["source"]) == ("CS1", "default")


def test_campus_choices_follow_accounts_not_previous_browser_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def scan(**kwargs: Any) -> WorkspaceData:
        kwargs["session_out"].update(
            cookies=[
                {
                    "name": "JSESSIONID",
                    "value": "synthetic",
                    "domain": "mybk.hcmut.edu.vn",
                    "path": "/",
                }
            ],
            origins=[],
        )
        return _workspace(_row("CS1" if kwargs["username"] == "alice" else "CS2"))

    monkeypatch.setattr(session_runner, "scan_mybk_readonly", scan)
    monkeypatch.setattr(session_runner, "ping_mybk_session_readonly", lambda s: ("alive", s))
    server, state = create_server(port=0, root_dir=tmp_path)

    def login(username: str) -> None:
        state.start_scan(mode="credentials", username=username, password="synthetic")
        cond = state.session_runner.scan_event_cond
        with cond:
            assert cond.wait_for(lambda: state.scan_status != "running", timeout=5)
            assert state.scan_status == "done", state.scan_error

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            for channel in ("msedge", "chrome", None):
                with contextlib.suppress(Error):
                    browser = pw.chromium.launch(channel=channel)
                    break
            else:
                pytest.fail("A Chromium browser is required to verify campus backgrounds")
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            page.route("https://**/*", lambda route: route.abort())
            page.clock.set_fixed_time("2026-05-12T03:00:00Z")
            mode = page.locator("#campusMode")
            hint = page.locator("#campusHint")
            canvas = page.locator(".campus-landscape")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def landmark() -> list[int]:
                expect(canvas).to_be_visible()
                return canvas.evaluate(
                    "c => Array.from(c.getContext('2d')"
                    ".getImageData(c.width/2-50, c.height-70, 100, 1).data)"
                )

            login("alice")
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            expect(hint).to_have_text("CS1 · Lịch hiện tại")
            day_cs1 = landmark()
            original_filter = state.last_filter
            page.locator("#btnThemeToggle").click()
            glass = page.locator("#campusGlass")
            grid = page.locator("#timetableGrid")
            glass.press("Home")
            solid = grid.evaluate("el => getComputedStyle(el).backgroundColor")
            glass.press("End")
            expect(grid).to_have_css("background-color", "rgba(0, 0, 0, 0)")
            expect(page.locator("#viewCalendar .calendar-card")).to_have_css(
                "background-color", "rgba(0, 0, 0, 0)"
            )
            assert solid != "rgba(0, 0, 0, 0)"
            mode.select_option("CS2")
            day_cs2 = landmark()
            assert day_cs1 != day_cs2
            assert state.last_filter == original_filter
            assert "alice" not in page.evaluate("JSON.stringify(localStorage)")
            page.reload()
            expect(mode).to_have_value("CS2")
            expect(glass).to_have_value("75")
            assert landmark() == day_cs2

            login("bob")
            page.reload()
            expect(hint).to_have_text("CS2 · Lịch hiện tại")
            expect(mode).to_have_value("auto")
            expect(glass).not_to_have_value("75")
            assert landmark() == day_cs2
            login("alice")
            page.reload()
            expect(mode).to_have_value("CS2")
            page.locator("#btnThemeToggle").click()
            mode.select_option("off")
            expect(canvas).to_be_hidden()
            expect(glass).to_be_hidden()
            expect(grid).to_have_css("background-color", "rgb(10, 10, 13)")
            mode.select_option("auto")
            assert landmark() == day_cs1
            page.emulate_media(reduced_motion="reduce")
            page.clock.set_fixed_time("2026-05-12T10:45:00Z")
            page.reload()
            dusk = landmark()
            page.clock.set_fixed_time("2026-05-12T14:00:00Z")
            page.reload()
            night = landmark()
            assert dusk != day_cs1 and night not in (day_cs1, dusk)
            assert page.locator(".campus-life").evaluate(
                "c => !c.getContext('2d').getImageData(0,0,c.width,c.height).data.some(Boolean)"
            )
            page.locator("#btnThemeToggle").click()
            page.locator("#effectsLevel").select_option("minimal")
            expect(canvas).to_be_hidden()
            assert not errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_playwright_campus_surfaces_follow_scene_clock(
    local_app: tuple[Browser, AppState, str],
) -> None:
    browser, _, url = local_app
    page = browser.new_page(viewport={"width": 1366, "height": 768})
    page.route("https://**/*", lambda route: route.abort())
    page.clock.install(time="2026-05-12T03:00:00Z")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def snapshot() -> dict[str, str]:
        expect(page.locator(".campus-landscape")).to_be_visible()
        return page.locator("html").evaluate(
            """root => {
              const rootStyle = getComputedStyle(root);
              const body = getComputedStyle(document.body);
              const shell = getComputedStyle(document.querySelector(".app-shell"));
              const grid = getComputedStyle(document.querySelector("#timetableGrid"));
              return {
                scheme: root.dataset.scheme || "",
                phase: root.dataset.campusLight || "",
                body: body.backgroundColor,
                canvas: rootStyle.getPropertyValue("--campus-canvas").trim(),
                card: rootStyle.getPropertyValue("--campus-card").trim(),
                table: rootStyle.getPropertyValue("--campus-table").trim(),
                ink: shell.color,
                grid: grid.backgroundColor,
              };
            }"""
        )

    page.goto(url)
    day = snapshot()
    assert day["phase"] == "day"

    page.locator("#btnThemeToggle").click()
    page.locator('[data-theme-choice="warm-paper"]').click()
    light_day = snapshot()
    assert light_day["scheme"] == "light"
    assert light_day["grid"] != "rgb(0, 0, 0)"
    expect(page.locator('[data-theme-choice="pure-black"]')).to_be_visible()
    page.locator('[data-theme-choice="pure-black"]').click()

    page.clock.set_fixed_time("2026-05-12T11:15:00Z")
    page.reload()
    dusk = snapshot()
    assert dusk["phase"] == "dusk"

    page.clock.set_fixed_time("2026-05-12T16:00:00Z")
    page.reload()
    night = snapshot()
    assert night["phase"] == "night"

    assert len({day["body"], dusk["body"], night["body"]}) == 3
    assert len({day["card"], dusk["card"], night["card"]}) == 3
    assert len({day["table"], dusk["table"], night["table"]}) == 3
    assert day["grid"] == dusk["grid"] == night["grid"] == "rgba(0, 0, 0, 0)"
    assert len({day["ink"], dusk["ink"], night["ink"]}) == 3

    # Enter demo workspace so body:not(.is-landing), timetable slots, and BKalendar are active.
    page.locator("#btnStartDemoLanding").click()
    expect(page.locator("body")).not_to_have_class("is-landing")
    expect(page.locator("#timetableGrid td:has(.slot-block)").first).to_be_visible()

    # Verify crisp canvas opacity, matching border radii, no square black td bleed, and AA contrast.
    visual = page.evaluate(
        """() => {
          const canvas = getComputedStyle(document.querySelector(".campus-scene canvas"));
          const stage = getComputedStyle(document.querySelector(".stage"));
          const stageBar = getComputedStyle(document.querySelector(".stage-bar"));
          const calCard = getComputedStyle(document.querySelector("#viewCalendar .calendar-card"));
          const calFoot = getComputedStyle(document.querySelector("#viewCalendar .calendar-foot-bar"));
          const slotTd = document.querySelector("#timetableGrid td:has(.slot-block)");
          const slot = document.querySelector("#timetableGrid .slot-block");
          const shell = getComputedStyle(document.querySelector(".app-shell"));
          return {
            canvasOpacity: canvas.opacity,
            stageRadius: stage.borderTopLeftRadius,
            stageBarRadius: stageBar.borderTopLeftRadius,
            calCardRadius: calCard.borderBottomLeftRadius,
            calFootRadius: calFoot.borderBottomLeftRadius,
            slotTdBg: slotTd ? getComputedStyle(slotTd).backgroundColor : "",
            slotBgImg: slot ? getComputedStyle(slot).backgroundImage : "",
            shellColor: shell.color,
          };
        }"""
    )
    assert visual["canvasOpacity"] == "1"
    assert visual["stageBarRadius"] == visual["stageRadius"] == "20px"
    assert visual["calFootRadius"] == visual["calCardRadius"] == "14px"
    assert visual["slotTdBg"] == "rgba(0, 0, 0, 0)"
    assert "linear-gradient" in visual["slotBgImg"]

    def _contrast_ratio(fg_css: str, bg_hex: str) -> float:
        import re as _re

        nums = [float(x) for x in _re.findall(r"[\d.]+", fg_css)][:3]
        if fg_css.startswith("rgb"):
            rgb = [v / 255.0 for v in nums]
        else:
            rgb = nums
        bg = [int(bg_hex[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]

        def _lum(vals: list[float]) -> float:
            ch = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in vals]
            return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]

        la, lb = _lum(rgb), _lum(bg)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

    assert _contrast_ratio(day["ink"], "#18181f") >= 4.5
    assert _contrast_ratio(light_day["ink"], "#fffefa") >= 4.5
    assert _contrast_ratio(dusk["ink"], "#18181f") >= 4.5
    assert _contrast_ratio(night["ink"], "#18181f") >= 4.5

    # Verify night light-theme ink stays dark & legible, and BKalendar grid wrap stays transparent under glass.
    page.locator("#btnThemeToggle").click()
    page.locator('[data-theme-choice="warm-paper"]').click()
    light_night = snapshot()
    assert light_night["scheme"] == "light"
    assert _contrast_ratio(light_night["ink"], "#fffefa") >= 4.5
    page.locator("#btnTabBkalendar").click()
    expect(page.locator(".bkal-week-grid-wrap")).to_be_visible()
    expect(page.locator(".bkal-week-grid-wrap")).to_have_css("background-color", "rgba(0, 0, 0, 0)")

    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(page.locator(".campus-landscape")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert not errors
    page.close()


def test_playwright_campus_secrets_respect_focus_and_motion(
    local_app: tuple[Browser, AppState, str],
) -> None:
    browser, _, url = local_app
    page = browser.new_page(viewport={"width": 1366, "height": 768}, reduced_motion="no-preference")
    page.route("https://**/*", lambda route: route.abort())
    page.clock.install(time="2026-05-12T03:00:00Z")
    page.goto(url)
    hit = page.get_by_role("button", name="Quả cầu Hồ Chìa Khóa", exact=False)
    expect(hit).to_be_visible()
    hit.dblclick()
    online = page.get_by_text("BK đang online", exact=True)
    expect(online).to_be_hidden()
    hit.click()
    expect(online).to_be_visible()
    brand = page.locator(".brand")
    glow = page.locator(".app-shell")
    brand.click(click_count=5)
    assert "rgb(120, 237, 255)" in glow.evaluate("el => getComputedStyle(el,'::after').boxShadow")
    page.clock.fast_forward(5100)
    expect(online).to_be_hidden()
    assert glow.evaluate("el => getComputedStyle(el,'::after').boxShadow") == "none"
    code = ["ArrowUp"] * 2 + ["ArrowDown"] * 2 + ["ArrowLeft", "ArrowRight"] * 2 + ["b", "a"]
    page.locator("#btnLandingConnect").click()
    field = page.locator("#inpLandingUser")
    field.focus()
    for key in code:
        page.keyboard.press(key)
    expect(field).to_have_value("ba")
    brand.click()
    for key in code:
        page.keyboard.press(key)
    page.clock.fast_forward(350)
    # The jumping cat occupies the otherwise empty sky over the central buildings.
    life = page.locator(".campus-life")
    sky = "c => c.getContext('2d').getImageData(c.width/2-100,20,200,55).data"
    assert life.evaluate(sky + ".filter((v,i) => i%4 === 3 && v === 255).length") > 200
    page.emulate_media(reduced_motion="reduce")
    expect(hit).to_be_hidden()
    page.clock.fast_forward(500)
    assert life.evaluate(sky + ".every(v => !v)")
    page.close()

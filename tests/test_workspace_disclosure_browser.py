"""Browser journeys for workspace actions grouped behind progressive disclosures."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner.app.server import create_server
from hcmut_planner.domain.models import (
    PublicSectionSeat,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)


def test_playwright_audit_remediation_web_and_userscript_e2e(tmp_path: Path) -> None:
    """Real browser E2E: TBA tfoot, P15-16 desktop/mobile, mobile custom-block edit, GPA guard, TM v1.2.6."""
    import threading

    playwright_sync = pytest.importorskip("playwright.sync_api")
    from hcmut_planner.app.server import create_server
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program

    ws = build_demo_workspace_for_program("cse__khoa_hoc_may_tinh__2024", target_semester=5)
    tba_course = WorkspaceCourse(
        code="CO4337",
        name="Đồ án tốt nghiệp (KHMT)",
        credits=4,
        groups=("E.2",),
        canonical_category="graduation",
    )
    # Guarantee deterministic active-only block completion on `management` (earned=0, active=3/3)
    mgmt_codes = {c.code for c in ws.courses if c.canonical_category == "management"} | {
        "IM1013",
        "IM1023",
        "IM1025",
        "IM1031",
    }
    filtered_grades = tuple(g for g in ws.grades if g.code not in mgmt_codes)
    active_with_mgmt = tuple(dict.fromkeys((*ws.active, "IM1023")))
    ws_with_tba = ws.model_copy(
        update={
            "courses": (*ws.courses, tba_course),
            "grades": filtered_grades,
            "active": active_with_mgmt,
            "registered_d1": {**ws.registered_d1, "CO4337": "L01"},
        }
    )
    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws_with_tba, save_cache=False)
    state.run_solve(state.last_filter)
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    userscript = (WEB_DIR / "bkplan-dkmh-highlighter.user.js").read_text(encoding="utf-8")
    try:
        with playwright_sync.sync_playwright() as p:
            browser = None
            for launch_kw in (
                {"channel": "msedge", "headless": True},
                {"channel": "chrome", "headless": True},
                {"headless": True},
            ):
                try:
                    browser = p.chromium.launch(**launch_kw)
                    break
                except (playwright_sync.Error, OSError):
                    continue
            if browser is None:
                pytest.skip("No Chromium/Edge executable available")
            # Part 1: BK Plan Web App desktop + mobile QA
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            console_errs: list[str] = []
            page_errs: list[str] = []
            page.on(
                "console",
                lambda m: console_errs.append(m.text) if m.type == "error" else None,
            )
            page.on("pageerror", lambda e: page_errs.append(str(e)))
            page.goto(base_url, wait_until="networkidle")
            page.wait_for_selector("#timetableGrid tbody tr", timeout=15000)

            # TBA <tfoot> present
            tfoot = page.locator("#timetableGrid tfoot tr.tt-tba-row")
            assert tfoot.count() == 1 and "CO4337" in tfoot.inner_text()

            # Period 15-16 custom block saves and renders on desktop & mobile
            page.click("#btnAddCustomBlock")
            page.wait_for_selector("#customBlockModal:not([hidden])", timeout=5000)
            page.fill("#cbTitle", "Lớp tối P15-16")
            page.select_option("#cbDay", "4")
            page.select_option("#cbStartPeriod", "15")
            page.select_option("#cbEndPeriod", "16")
            page.click("#btnCbSave")
            page.wait_for_timeout(700)
            tt_text = page.locator("#timetableGrid").inner_text()
            assert "20:00" in tt_text and "21:00" in tt_text and "Lớp tối P15-16" in tt_text

            # Mobile 390x844: custom block renders & clicking opens edit modal with 0 overflow
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(400)
            cb_card = page.locator("#mobileAgendaList [data-custom-block-id]").first
            assert cb_card.count() == 1 and "Lớp tối P15-16" in cb_card.inner_text()
            cb_card.click()
            page.wait_for_selector("#customBlockModal:not([hidden])", timeout=5000)
            assert page.locator("#cbTitle").input_value() == "Lớp tối P15-16"
            page.keyboard.press("Escape")
            page.wait_for_timeout(200)
            assert (
                page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth") == 0
            )

            # GPA custom course rejects non-GPA PE1003
            page.set_viewport_size({"width": 1366, "height": 768})
            page.wait_for_timeout(200)
            page.click("#btnTabGpa")
            page.wait_for_timeout(400)
            page.click("#btnAddCustomGpaCourse")
            page.wait_for_selector("#gpaCustomCourseModal:not([hidden])", timeout=5000)
            page.fill("#inpGpaCustomName", "Thể chất 1")
            page.fill("#inpGpaCustomCode", "PE1003")
            page.fill("#inpGpaCustomCredits", "2")
            page.click("#gpaCustomCourseForm button[type='submit']")
            page.wait_for_timeout(300)
            assert not page.locator("#gpaCustomCourseModal").is_hidden()
            assert "không tính vào GPA" in page.locator("#gpaCustomModalErr").inner_text()
            assert console_errs == [] and page_errs == []

            # Export PNG modal displays honest native pixel dimensions (no false "PNG 2× Retina")
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            page.click("#btnModePlanner")
            page.wait_for_timeout(200)
            page.click("#stageToolsMenu > summary") if not page.locator(
                "#stageToolsMenu"
            ).get_attribute("open") else None
            page.click("#btnExportMenu")
            page.wait_for_timeout(150)
            page.click("#btnOpenExportPng")
            page.wait_for_selector("#exportPngModal:not([hidden])", timeout=5000)
            png_meta = page.locator("#pngPreviewMeta").inner_text()
            assert "1920 × 1080 px · PNG" in png_meta and "Retina" not in png_meta
            page.keyboard.press("Escape")

            # BKalendar #calPreviewList click on GG ↗ link with data-has-exdate='1' fires EXDATE toast
            page.evaluate(
                """() => {
                  const listEl = document.getElementById("calPreviewList");
                  listEl.hidden = false;
                  listEl.innerHTML =
                    '<a class="btn btn-ghost btn-xs cal-ev-gg-btn" href="#noop" ' +
                    'data-has-exdate="1">GG ↗</a>';
                  const a = listEl.querySelector("a.cal-ev-gg-btn");
                  a.addEventListener("click", (ev) => ev.preventDefault());
                  a.click();
                }"""
            )
            page.wait_for_function(
                '() => (document.getElementById("toastRegion")?.innerText || "").includes("EXDATE")',
                timeout=5000,
            )
            toast_text = page.locator("#toastRegion").inner_text()
            assert "EXDATE" in toast_text
            assert console_errs == [] and page_errs == []
            page.wait_for_timeout(150)
            page.click("#stageToolsMenu > summary") if not page.locator(
                "#stageToolsMenu"
            ).get_attribute("open") else None

            # Compare Plans modal displays week labels on diff slots
            cmp_btn = page.locator("#btnComparePlans")
            assert cmp_btn.is_visible() and not cmp_btn.is_disabled()
            cmp_btn.click()
            page.wait_for_selector("#comparePlansModal:not([hidden])", timeout=5000)
            diff_txt = page.locator("#cmpDiffGrid").inner_text()
            assert re.search(r"T\d", diff_txt), (
                f"Expected week label in #cmpDiffGrid, got: {diff_txt[:240]}"
            )
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)

            # Roadmap: active-only completion shows "Đủ sau khi qua môn kỳ này" (not "✓ Đủ chuẩn khối")
            page.click("#btnTabRoadmap")
            page.wait_for_selector(".rm-block-card[data-roadmap-block='management']", timeout=8000)
            mgmt_card = page.locator(".rm-block-card[data-roadmap-block='management']").first
            assert "is-complete" not in (mgmt_card.get_attribute("class") or "")
            mgmt_card.click()
            page.wait_for_selector("#rmBlockDetailPanel", timeout=5000)
            panel_txt = page.locator("#rmBlockDetailPanel").inner_text()
            assert "Đủ sau khi qua môn kỳ này" in panel_txt
            assert "✓ Đủ chuẩn khối" not in panel_txt
            assert console_errs == [] and page_errs == []

            # Part 2: Tampermonkey v1.2.6 live DOM AJAX drop_d1 + search button + write guard
            tm_page = browser.new_page()
            tm_errs: list[str] = []
            tm_page.on("pageerror", lambda e: tm_errs.append(str(e)))
            tm_page.route(
                "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
                lambda route: route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body=(
                        "<!doctype html><html><body>"
                        '<div class="input-group">'
                        '<input id="txtMSMH" type="text"/>'
                        '<span class="input-group-btn"><button id="btnSearch" type="button" '
                        'onclick="window.__searchClicked=(window.__searchClicked||0)+1;">'
                        "Tìm môn đăng ký</button></span></div>"
                        '<div class="panel panel-default">'
                        '<div class="panel-heading"><h4 class="panel-title">Danh sách môn học đã đăng ký</h4></div>'
                        '<div id="ketQuaDangKy" class="panel-body"></div>'
                        "</div></body></html>"
                    ),
                ),
            )
            tm_page.goto(
                "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
                wait_until="domcontentloaded",
            )
            tm_page.add_script_tag(content=userscript)
            tm_page.wait_for_selector("#bkplan-tm-hud .bkplan-tm-textarea")
            payload = json.dumps(
                {
                    "version": 1,
                    "source": "plan",
                    "plan_label": "Phương án #1",
                    "dot_code": "HK262_D2",
                    "targets": [
                        {
                            "step": "Bước 1",
                            "action": "drop_d1",
                            "code": "CO2003",
                            "name": "CTDL",
                            "from_group": "L01",
                            "to_group": "",
                        },
                        {
                            "step": "Bước 2",
                            "action": "new",
                            "code": "CO2039",
                            "name": "LTNC",
                            "from_group": "",
                            "to_group": "L02",
                        },
                    ],
                }
            )
            tm_page.fill("#bkplan-tm-hud .bkplan-tm-textarea", payload)
            tm_page.click("#bkplan-tm-hud .bkplan-tm-btn-primary")
            tm_page.wait_for_timeout(350)
            first_cls = (
                tm_page.locator("#bkplan-tm-hud .bkplan-tm-item").first.get_attribute("class") or ""
            )
            assert "is-done" not in first_cls

            tm_page.locator("#bkplan-tm-hud .bkplan-tm-find-btn").last.click()
            tm_page.wait_for_timeout(350)
            assert tm_page.evaluate("() => window.__searchClicked || 0") == 1
            assert tm_page.locator("#txtMSMH").input_value() == "CO2039"

            tm_page.evaluate(
                """() => {
                  document.getElementById("ketQuaDangKy").innerHTML =
                    '<div class="panel panel-info"><div class="panel-heading"><div class="panel-title">CO2003 - CTDL</div></div>' +
                    '<div class="panel-body"><table><tr><td>L01</td><td>3</td></tr></table></div></div>';
                }"""
            )
            tm_page.wait_for_timeout(350)
            assert "is-done" not in (
                tm_page.locator("#bkplan-tm-hud .bkplan-tm-item").first.get_attribute("class") or ""
            )
            tm_page.evaluate(
                '() => { document.getElementById("ketQuaDangKy").innerHTML = "<p>Chưa đăng ký môn học nào</p>"; }'
            )
            tm_page.wait_for_selector("#bkplan-tm-hud .bkplan-tm-item.is-done", timeout=5000)
            assert "is-done" in (
                tm_page.locator("#bkplan-tm-hud .bkplan-tm-item").first.get_attribute("class") or ""
            )
            assert tm_errs == []
            browser.close()
    finally:
        server.shutdown()


def test_playwright_radar_single_popup_live_ticker_and_mobile_qa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Live Playwright Edge E2E: single #radarModal popup, continuous ticker, session watch, live SSE update, inline steps, dark/light & mobile 390x844."""
    playwright_sync = pytest.importorskip("playwright.sync_api")
    import hcmut_planner.app.radar_manager as radar_manager_mod

    def _offline_fetch(
        cur_ws: WorkspaceData,
        codes: list[str],
        *,
        storage_state: Any = None,
        target_dot_hint: str = "",
        session_out: dict[str, Any] | None = None,
        mybk_health: str = "",
        on_public_seats: Any = None,
    ) -> WorkspaceData:
        _ = (storage_state, target_dot_hint, session_out, mybk_health)
        if on_public_seats is not None:
            for c in codes:
                secs = tuple(s for s in cur_ws.sections if s.code == c)
                if secs:
                    on_public_seats("DOT1", cur_ws.term, c, secs)
        return cur_ws

    monkeypatch.setattr(radar_manager_mod, "quick_fetch_extra_courses_via_http", _offline_fetch)
    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="262_D1",
        program_name="Kỹ thuật Điện — Điện tử",
        detected_prefix="L",
        earned_credits=60,
        gpa_4=3.1,
        gpa_10=7.8,
        target_semester=4,
        courses=(
            WorkspaceCourse(code="EE2003", name="Mạch điện tử", credits=3, mandatory_term=4),
            WorkspaceCourse(code="ME2001", name="Cơ học kỹ thuật", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=25,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=7, end=9, room="B4-201", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L02",
                registered=50,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-102", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2001",
                group="L01",
                registered=50,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="C4-101", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws, save_cache=False)
    state.mybk_storage_state = {
        "cookies": [
            {"name": "JSESSIONID", "value": "PW_TEST_COOKIE", "domain": "mybk.hcmut.edu.vn"}
        ]
    }
    state.run_solve(
        state.last_filter.model_copy(
            update={"min_credits": 3, "max_credits": 9, "allowed_prefixes": ("L",)}
        )
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        with playwright_sync.sync_playwright() as p:
            browser = None
            launch_errors: list[str] = []
            for launch_kwargs in (
                {"channel": "msedge", "headless": True},
                {"channel": "chrome", "headless": True},
                {"headless": True},
            ):
                try:
                    browser = p.chromium.launch(**launch_kwargs)
                    break
                except (playwright_sync.Error, OSError) as exc:
                    launch_errors.append(str(exc))
            if browser is None:
                pytest.skip(f"No Chromium/Edge executable available: {launch_errors[:1]}")

            page = browser.new_page(viewport={"width": 1366, "height": 768})
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(base, wait_until="networkidle")
            page.wait_for_selector("#stageToolsMenu", timeout=10000)
            page.click("#stageToolsMenu > summary")

            # 1. Strictly ONE minimalist popup (#radarModal); old drawer + 2nd modal are gone!
            assert page.locator("#radarDrawer").count() == 0
            assert page.locator("#radarPreviewModal").count() == 0
            assert page.locator("#radarModal").count() == 1

            # 2. Open popup & verify live ticker controls + quick-pick chips + auto-discovered opportunities
            page.click("#btnOpenRadar")
            page.wait_for_selector("#radarModal:not([hidden])", timeout=5000)
            assert page.locator("#radarLiveBar").is_visible()
            assert page.locator("#selRadarMaxDuration").is_visible()
            assert page.locator("#selRadarInterval").is_visible()
            assert page.locator("#btnRadarToggleWatch").is_visible()

            # Change max duration to 60m and start session watch
            page.select_option("#selRadarMaxDuration", "60")
            page.select_option("#selRadarInterval", "30")
            page.click("#btnRadarToggleWatch")
            page.wait_for_function(
                "() => document.querySelector('#btnRadarToggleWatch')?.textContent?.includes('Dừng')",
                timeout=5000,
            )

            # 3. Add ME2001 via input (quick-add) -> wait for initial background refresh to settle
            # so _offline_fetch cannot race and overwrite the subsequent 49/50 SSE event with stale 50/50.
            page.fill("#inpRadarCode", "ME2001")
            with page.expect_response(
                lambda r: "/api/radar/refresh" in r.url and r.status == 200, timeout=5000
            ):
                page.click("#btnRadarAddRule")
            page.wait_for_function(
                "() => document.querySelector('#radarWatchList')?.textContent?.includes('ME2001')",
                timeout=5000,
            )
            assert "50/50" in page.locator("#radarWatchList").inner_text()

            # 4. Stream a live seat opening (50/50 -> 49/50) over SSE -> popup updates in real time!
            assert state.seat_feed_hub is not None
            state.seat_feed_hub.publish_public_sections(
                dot_id="DOT1",
                term="HK262",
                course_code="ME2001",
                sections=(
                    PublicSectionSeat(
                        course_code="ME2001",
                        group="L01",
                        registered=49,
                        capacity=50,
                        slots=(
                            WorkspaceSlot(
                                day=3,
                                start=2,
                                end=4,
                                room="C4-101",
                                campus="CS1",
                                weeks=(1, 2, 3, 4),
                            ),
                        ),
                    ),
                ),
                source="crowd",
            )
            page.wait_for_function(
                "() => document.querySelector('#radarWatchList')?.textContent?.includes('49/50')",
                timeout=5000,
            )

            # 5. Inline expandable Bước ĐKMH inside opportunity card (zero 2nd modal)
            page.wait_for_selector("#radarOpportunityList [data-radar-expand]", timeout=5000)
            page.locator("#radarOpportunityList [data-radar-expand]").first.click()
            page.wait_for_selector("#radarOpportunityList .radar-inline-detail", timeout=5000)
            assert page.locator("#radarPreviewModal").count() == 0

            # 6. Check typography floor (>= 12px) and zero horizontal overflow on Dark + Light + Mobile
            for theme_id, vp in (
                ("pure-black", {"width": 1366, "height": 768}),
                ("warm-paper", {"width": 1366, "height": 768}),
                ("pure-black", {"width": 390, "height": 844}),
            ):
                page.set_viewport_size(vp)
                page.evaluate(
                    "(t) => { document.documentElement.dataset.theme = t; document.documentElement.dataset.scheme = t === 'warm-paper' ? 'light' : 'dark'; }",
                    theme_id,
                )
                qa = page.evaluate(
                    """() => {
                      const docOverflow = document.documentElement.scrollWidth > document.documentElement.clientWidth;
                      const card = document.querySelector('#radarModal .radar-modal-card');
                      const cardOverflow = card ? (card.scrollWidth > card.clientWidth + 1) : true;
                      const smallFonts = [];
                      if (card) {
                        for (const el of card.querySelectorAll('*')) {
                          const cs = getComputedStyle(el);
                          if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                          const rect = el.getBoundingClientRect();
                          if (rect.width === 0 || rect.height === 0) continue;
                          const hasText = Array.from(el.childNodes).some(
                            (n) => n.nodeType === 3 && n.textContent && n.textContent.trim().length > 0
                          );
                          if (!hasText) continue;
                          const fs = parseFloat(cs.fontSize || '14');
                          if (fs < 11.9) smallFonts.push({ tag: el.tagName, cls: el.className, fs });
                        }
                      }
                      return { docOverflow, cardOverflow, smallFonts };
                    }"""
                )
                assert qa["docOverflow"] is False, f"Doc overflow on {theme_id} {vp}"
                assert qa["cardOverflow"] is False, f"Modal card overflow on {theme_id} {vp}"
                assert qa["smallFonts"] == [], (
                    f"Sub-12px fonts in #radarModal ({theme_id} {vp}): {qa['smallFonts']}"
                )

            # Stop session watch cleanly before closing
            page.click("#btnRadarToggleWatch")
            page.wait_for_function(
                "() => document.querySelector('#btnRadarToggleWatch')?.textContent?.includes('Bắt đầu')",
                timeout=5000,
            )
            browser.close()
            assert console_errors == [], f"Console errors: {console_errors}"
            assert page_errors == [], f"Uncaught page errors: {page_errors}"
    finally:
        server.shutdown()
        server.server_close()


def test_playwright_radar_search_autocomplete_group_spread_and_error_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Live Playwright Edge E2E: search by Vietnamese name/code, spread exact course groups, reject non-existent course/group with visible inline error."""
    playwright_sync = pytest.importorskip("playwright.sync_api")
    import hcmut_planner.app.radar_manager as radar_manager_mod

    def _offline_fetch(
        cur_ws: WorkspaceData,
        codes: list[str],
        *,
        storage_state: Any = None,
        target_dot_hint: str = "",
        session_out: dict[str, Any] | None = None,
        mybk_health: str = "",
        on_public_seats: Any = None,
    ) -> WorkspaceData:
        _ = (storage_state, target_dot_hint, session_out, mybk_health)
        if on_public_seats is not None:
            for c in codes:
                secs = tuple(s for s in cur_ws.sections if s.code == c)
                if secs:
                    on_public_seats("DOT1", cur_ws.term, c, secs)
        return cur_ws

    monkeypatch.setattr(radar_manager_mod, "quick_fetch_extra_courses_via_http", _offline_fetch)

    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="262_D1",
        program_name="Kỹ thuật Điện — Điện tử",
        detected_prefix="L",
        earned_credits=60,
        gpa_4=3.1,
        gpa_10=7.8,
        target_semester=4,
        courses=(
            WorkspaceCourse(code="EE2003", name="Trường điện từ", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CO2017", name="Hệ điều hành", credits=3, mandatory_term=4),
        ),
        sections=(
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="B1-101", campus="CS1"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L02",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2017",
                group="A02_A02",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=3, start=9, end=12, room="A4-504", campus="CS1"),),
            ),
        ),
    )

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws, save_cache=False)
    state.mybk_storage_state = {
        "cookies": [
            {"name": "JSESSIONID", "value": "PW_SEARCH_COOKIE", "domain": "mybk.hcmut.edu.vn"}
        ]
    }
    state.run_solve(
        state.last_filter.model_copy(
            update={"min_credits": 3, "max_credits": 9, "allowed_prefixes": ("L", "A")}
        )
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        with playwright_sync.sync_playwright() as p:
            browser = None
            launch_errors: list[str] = []
            for launch_kwargs in (
                {"channel": "msedge", "headless": True},
                {"channel": "chrome", "headless": True},
                {"headless": True},
            ):
                try:
                    browser = p.chromium.launch(**launch_kwargs)
                    break
                except (playwright_sync.Error, OSError) as exc:
                    launch_errors.append(str(exc))
            if browser is None:
                pytest.skip(f"No Chromium/Edge executable available: {launch_errors[:1]}")

            page = browser.new_page(viewport={"width": 1366, "height": 768})
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(base, wait_until="networkidle")
            page.click("#stageToolsMenu > summary")
            page.click("#btnOpenRadar")
            page.wait_for_selector("#radarModal:not([hidden])", timeout=5000)

            # 1. Non-existent course ZZ9999 -> autocomplete shows empty notice + submit shows inline red error!
            page.fill("#inpRadarCode", "ZZ9999")
            page.wait_for_selector(
                "#radarCourseSuggest:not([hidden]) .radar-suggest-empty", timeout=5000
            )
            page.click("#btnRadarAddRule")
            page.wait_for_selector("#radarAddError:not([hidden])", timeout=5000)
            assert "ZZ9999" in page.locator("#radarAddError").inner_text()
            assert "is-invalid" in (page.locator("#inpRadarCode").get_attribute("class") or "")

            # 2. Search by Vietnamese course name ("Trường điện") -> suggests EE2003, click spreads exact groups L01 & L02!
            page.fill("#inpRadarCode", "Trường điện")
            page.wait_for_selector(
                "#radarCourseSuggest:not([hidden]) [data-radar-suggest-idx]", timeout=5000
            )
            suggest_txt = page.locator("#radarCourseSuggest").inner_text()
            assert "EE2003" in suggest_txt and "Trường điện từ" in suggest_txt
            page.locator("#radarCourseSuggest [data-radar-suggest-idx]").first.click()

            page.wait_for_selector(
                "#radarGroupSpread:not([hidden]) [data-radar-pick-group='L02']", timeout=5000
            )
            spread_txt = page.locator("#radarGroupSpread").inner_text()
            assert "L01" in spread_txt and "L02" in spread_txt and "A02_A02" not in spread_txt

            # 3. Invalid group Z99 -> spread warns + submit rejects with inline error listing L01, L02
            page.fill("#inpRadarGroup", "Z99")
            page.click("#btnRadarAddRule")
            page.wait_for_selector("#radarAddError:not([hidden])", timeout=5000)
            err_grp = page.locator("#radarAddError").inner_text()
            assert "Z99" in err_grp and "L01" in err_grp and "L02" in err_grp

            # 4. Click valid group chip L02 -> fills #inpRadarGroup and adds EE2003 (Nhóm L02) cleanly!
            page.locator("#radarGroupSpread [data-radar-pick-group='L02']").click()
            assert page.locator("#inpRadarGroup").input_value() == "L02"
            page.click("#btnRadarAddRule")
            page.wait_for_function(
                "() => document.querySelector('#radarWatchList')?.textContent?.includes('EE2003') && document.querySelector('#radarWatchList')?.textContent?.includes('Nhóm L02')",
                timeout=5000,
            )
            assert page.locator("#radarAddError").is_hidden()

            # 5. Verify desktop & mobile 390x844 layout with open autocomplete + group spread: 0 overflow, >= 12px text
            page.fill("#inpRadarCode", "CO2017")
            page.wait_for_selector(
                "#radarGroupSpread:not([hidden]) [data-radar-pick-group='A02_A02']", timeout=5000
            )
            for theme_id, vp in (
                ("pure-black", {"width": 1366, "height": 768}),
                ("warm-paper", {"width": 1366, "height": 768}),
                ("pure-black", {"width": 390, "height": 844}),
            ):
                page.set_viewport_size(vp)
                page.evaluate(
                    "(t) => { document.documentElement.dataset.theme = t; document.documentElement.dataset.scheme = t === 'warm-paper' ? 'light' : 'dark'; }",
                    theme_id,
                )
                qa = page.evaluate(
                    """() => {
                      const docOverflow = document.documentElement.scrollWidth > document.documentElement.clientWidth;
                      const card = document.querySelector('#radarModal .radar-modal-card');
                      const cardOverflow = card ? (card.scrollWidth > card.clientWidth + 1) : true;
                      const smallFonts = [];
                      if (card) {
                        for (const el of card.querySelectorAll('*')) {
                          const cs = getComputedStyle(el);
                          if (cs.display === 'none' || cs.visibility === 'hidden') continue;
                          const rect = el.getBoundingClientRect();
                          if (rect.width === 0 || rect.height === 0) continue;
                          const hasText = Array.from(el.childNodes).some(
                            (n) => n.nodeType === 3 && n.textContent && n.textContent.trim().length > 0
                          );
                          if (!hasText) continue;
                          const fs = parseFloat(cs.fontSize || '14');
                          if (fs < 11.9) smallFonts.push({ tag: el.tagName, cls: el.className, fs });
                        }
                      }
                      return { docOverflow, cardOverflow, smallFonts };
                    }"""
                )
                assert qa["docOverflow"] is False, f"Doc overflow on {theme_id} {vp}"
                assert qa["cardOverflow"] is False, f"Card overflow on {theme_id} {vp}"
                assert qa["smallFonts"] == [], (
                    f"Sub-12px fonts ({theme_id} {vp}): {qa['smallFonts']}"
                )

            browser.close()
            unexpected_console = [m for m in console_errors if "400 (Bad Request)" not in m]
            assert unexpected_console == [], f"Unexpected console errors: {unexpected_console}"
            assert page_errors == [], f"Uncaught page errors: {page_errors}"
    finally:
        server.shutdown()
        server.server_close()


WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"

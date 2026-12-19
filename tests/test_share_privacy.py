from __future__ import annotations

import base64
import contextlib
import json
import threading
import zlib
from pathlib import Path

import pytest
from playwright.sync_api import Error, expect, sync_playwright

from hcmut_planner.app.server import create_server
from hcmut_planner.catalog.demo import build_demo_workspace_for_program


@pytest.mark.parametrize("width", [1366, 390])
def test_playwright_share_privacy_reversed_jobs(tmp_path: Path, width: int) -> None:
    server, state = create_server(port=0, root_dir=tmp_path)
    state.load_workspace(build_demo_workspace_for_program("cse__khoa_hoc_may_tinh__2024", 5))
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
            page = browser.new_page(viewport={"width": width, "height": 844})
            page.set_default_timeout(8000)
            page.add_init_script("""
                localStorage.setItem('bkplan_custom_blocks_v1', JSON.stringify([{
                  title:'Private appointment', day:3, start_period:2, end_period:3, kind:'custom'
                }]));
                window.writes = [];
                Object.defineProperty(navigator, 'clipboard', {value: {
                  writeText: async text => window.writes.push(text)
                }});
                window.jobs = [];
                const Native = CompressionStream;
                window.CompressionStream = class {
                  constructor(format) {
                    const delayed = new TransformStream({flush() {
                      return new Promise((resolve, reject) => jobs.push({resolve, reject}));
                    }, transform(chunk, controller) {controller.enqueue(chunk)}});
                    this.writable = delayed.writable;
                    this.readable = delayed.readable.pipeThrough(new Native(format));
                  }
                };
            """)
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            if width > 768:
                page.locator("#stageToolsMenu > summary").click()
            else:
                page.locator("#btnMobileMore").click()
            launch = page.locator(
                "#btnShareSchedule:visible, #btnShareScheduleMobile:visible"
            ).first
            launch.click()
            output = page.locator("#shareCodeOutput")
            copy = page.locator("#btnCopyShareCode")
            option = page.locator("#shareIncludeCustom")
            toggle = page.locator("label:has(#shareIncludeCustom)")
            page.wait_for_function("jobs.length === 1")
            page.evaluate("jobs[0].resolve()")
            expect(copy).to_be_enabled()
            toggle.click()
            expect(option).to_be_checked()
            page.wait_for_function("jobs.length === 2")
            toggle.click()
            expect(option).not_to_be_checked()
            page.wait_for_function("jobs.length === 3")
            expect(copy).to_be_disabled()
            expect(page.locator("#btnCopyShareLink")).to_be_disabled()
            expect(output).to_have_value("")
            copy.dispatch_event("click")
            assert page.evaluate("writes.length") == 0
            page.evaluate("jobs[2].resolve()")
            expect(copy).to_be_enabled()
            code = output.input_value()
            page.evaluate("jobs[1].resolve()")
            await_frames = (
                "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
            )
            page.evaluate(await_frames)
            copy.click()
            assert page.evaluate("writes") == [code]
            prefix, encoded = code.split("-", 1)
            data = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            payload = json.loads(zlib.decompress(data, -15) if prefix == "BK1Z" else data)
            assert payload["c"] and "b" not in payload
            toggle.click()
            page.wait_for_function("jobs.length === 4")
            page.locator("#btnCloseShareModal").click()
            if width > 768:
                page.locator("#stageToolsMenu > summary").click()
            else:
                page.locator("#btnMobileMore").click()
            launch.click()
            page.wait_for_function("jobs.length === 5")
            page.evaluate("jobs[4].reject(new Error('compression failed'))")
            expect(page.locator("#shareCodeMeta")).to_contain_text("Không tạo được mã")
            page.evaluate("jobs[3].resolve()")
            page.evaluate(await_frames)
            expect(output).to_have_value("")
            expect(copy).to_be_disabled()
            expect(option).not_to_be_checked()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

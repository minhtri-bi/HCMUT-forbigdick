"""Local API, cloud session isolation, and deployment contracts."""

from __future__ import annotations

import io
import json
import re
import threading
import time
from http.client import HTTPMessage
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener, urlopen
from urllib.response import addinfourl

import pytest
from hk262_scenarios import _sample_hk262_workspace

from hcmut_planner import webapp
from hcmut_planner.app import schemas as app_schemas
from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.app import state as app_state
from hcmut_planner.app.schemas import ScanStartRequest
from hcmut_planner.app.server import create_server
from hcmut_planner.catalog.demo import build_demo_workspace_for_program
from hcmut_planner.cli import _default_local_root
from hcmut_planner.domain.models import InteractiveFilter, TkbCalendarRow, WorkspaceData
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk import scanner as mybk_scanner_mod
from hcmut_planner.mybk.http_client import (
    _ReadOnlyHttpClient,
    _ReadOnlyRedirectHandler,
    clear_shared_dkmh_cache,
)
from hcmut_planner.planner.solver import solve_interactive


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_webapp_localhost_security_and_end_to_end_api(tmp_path):
    with pytest.raises(ValueError, match="127.0.0.1"):
        create_server(host="0.0.0.0", port=0, root_dir=tmp_path)

    server, _state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    assert server.allow_reuse_address is False
    port = server.server_address[1]
    # A second server requesting the same occupied port must automatically pick a different port.
    server2, _state2 = create_server(host="127.0.0.1", port=port, root_dir=tmp_path)
    try:
        assert server2.server_address[1] != port
    finally:
        server2.server_close()
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. GET / returns HTML with CSRF token and BKalendar studio + top ribbon structure
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)
        assert 'id="btnThemeToggle"' in html
        assert 'id="smartProfileStrip"' in html
        assert 'id="btnOpenSettings"' in html
        assert 'id="settingsDrawer"' in html
        assert 'id="drawerTier2Details"' in html
        assert 'id="drawerScheduleDetails"' in html
        assert 'id="drawerAdvancedDetails"' in html
        assert 'id="btnSmartSuggest"' not in html
        assert 'id="smartProfilePopover"' not in html
        assert 'id="filterControlsPanel"' not in html
        assert 'id="btnTabBkalendar"' in html
        assert 'id="viewBkalendar"' in html
        assert 'id="btnScanCurrentTkb"' in html
        assert 'id="bkalWeekGrid"' in html
        assert 'id="bkalPreviewViewSwitch"' in html
        assert 'id="bkalTimetableControls"' in html
        assert 'id="bkalUpstreamLink"' in html
        assert "https://github.com/bkalendar/bkalendar.github.io" in html
        assert 'id="planRosterGrid"' not in html
        assert 'id="calendarExportModal"' not in html
        assert "bkal-footer-credit" not in html

        # 2. POST without CSRF must be rejected (403)
        req_bad = Request(
            f"{base}/api/workspace/load",
            data=b'{"source":"demo"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            urlopen(req_bad)
        assert exc.value.code == 403

        # 3. POST /api/workspace/load with custom HK262 workspace + valid CSRF
        ws = _sample_hk262_workspace()
        req_load = Request(
            f"{base}/api/workspace/load",
            data=json.dumps({"source": "json", "workspace": ws.model_dump(mode="json")}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_load) as resp:
            loaded = json.loads(resp.read().decode("utf-8"))
        assert loaded["ok"] and len(loaded["result"]["clusters"]) >= 2

        # 4. POST /api/export/plan.csv returns UTF-8 BOM CSV
        req_csv = Request(
            f"{base}/api/export/plan.csv",
            data=json.dumps(
                {"rank": 1, "selection_id": loaded["result"]["clusters"][0]["selection_id"]}
            ).encode(),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_csv) as resp:
            csv_bytes = resp.read()
        assert csv_bytes.startswith(b"\xef\xbb\xbf")
        assert "Thứ tự bấm" in csv_bytes.decode("utf-8-sig")

        # 5. Static CSS / JS contract & offline safety checks
        with urlopen(f"{base}/static/styles.css") as resp:
            assert resp.status == 200
            css_text = resp.read().decode("utf-8")
        assert "font-style: italic" not in css_text
        assert "transition: all" not in css_text
        assert "http://" not in css_text and "https://" not in css_text
        assert "prefers-reduced-motion" in css_text
        assert "prefers-reduced-transparency" in css_text
        assert "scroll-padding-top" in css_text
        assert 'data-theme="dark"' in css_text

        with urlopen(f"{base}/static/app.js") as resp:
            assert resp.status == 200
            js_text = resp.read().decode("utf-8")
        assert "settingsDrawer" in js_text and "syncUrlHash" in js_text and "loginModal" in js_text

        # 6. Strict Request DTO validation rejects wrong types, extra fields, and invalid bounds
        for endpoint, raw_body in [
            (
                "/api/scan/start",
                b'{"mode":"credentials","username":"u","password":"p","headless":"false"}',
            ),
            (
                "/api/scan/start",
                b'{"mode":"credentials","username":"u","password":"p","extra_field":1}',
            ),
            ("/api/workspace/load", b'{"source":"json"}'),
            ("/api/export/plan.csv", b'{"rank":0}'),
            ("/api/solve", b'{"min_credits":20,"max_credits":14}'),
            ("/api/solve", b'{"allowed_prefixes":["CI"]}'),
        ]:
            req_inv = Request(
                f"{base}{endpoint}",
                data=raw_body,
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
            with pytest.raises(HTTPError) as exc_inv:
                urlopen(req_inv)
            assert exc_inv.value.code == 400

        # 7. GET /api/state exposes real HCMUT available_prefixes summary
        with urlopen(f"{base}/api/state") as resp:
            st_data = json.loads(resp.read().decode("utf-8"))
        avail = st_data["workspace_meta"]["available_prefixes"]
        assert any(p["code"] == "A" and p["count"] > 0 for p in avail)
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_webapp_health_and_public_demo_safety(tmp_path):
    # Default local mode still rejects 0.0.0.0
    with pytest.raises(ValueError, match="127.0.0.1"):
        create_server(host="0.0.0.0", port=0, root_dir=tmp_path, public_demo=False)

    # Explicit public_demo=True allows 0.0.0.0, preloads demo, exposes /health, and blocks /api/scan/start
    server, _state = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, public_demo=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/health") as resp:
            assert resp.status == 200
            h_data = json.loads(resp.read().decode("utf-8"))
        assert h_data["status"] == "ok"
        assert h_data["mode"] == "public_demo"
        assert h_data["has_workspace"] is True

        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        with opener.open(f"{base}/api/state") as resp:
            st_data = json.loads(resp.read().decode("utf-8"))
        assert st_data["public_demo"] is True
        assert st_data["has_workspace"] is True

        # MyBK credential scan must be blocked (403) in public_demo mode (with valid cookie + CSRF)
        req_scan = Request(
            f"{base}/api/scan/start",
            data=b'{"mode":"credentials","username":"u","password":"p"}',
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            opener.open(req_scan)
        assert exc.value.code == 403
        err_body = json.loads(exc.value.read().decode("utf-8"))
        assert "Demo công khai" in err_body["error"]
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_webapp_cloud_mode_multi_user_session_isolation(tmp_path):
    server, _state = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/health") as resp:
            assert resp.status == 200
            h_data = json.loads(resp.read().decode("utf-8"))
        assert h_data["status"] == "ok"
        assert h_data["mode"] == "cloud"
        assert h_data["has_workspace"] is False

        jar_a, jar_b = CookieJar(), CookieJar()
        client_a = build_opener(HTTPCookieProcessor(jar_a))
        client_b = build_opener(HTTPCookieProcessor(jar_b))

        with client_a.open(f"{base}/") as resp_a:
            set_cookie_a = resp_a.headers.get("Set-Cookie", "")
            html_a = resp_a.read().decode("utf-8")
        with client_b.open(f"{base}/") as resp_b:
            set_cookie_b = resp_b.headers.get("Set-Cookie", "")
            html_b = resp_b.read().decode("utf-8")

        assert "hcmut_sid=" in set_cookie_a and "HttpOnly" in set_cookie_a
        assert "hcmut_sid=" in set_cookie_b and "HttpOnly" in set_cookie_b
        assert set_cookie_a != set_cookie_b

        m_a = re.search(r'name="csrf-token" content="([^"]+)"', html_a)
        m_b = re.search(r'name="csrf-token" content="([^"]+)"', html_b)
        assert m_a is not None and m_b is not None
        csrf_a, csrf_b = m_a.group(1), m_b.group(1)
        assert csrf_a != csrf_b

        # User A loads custom HK262 workspace -> stays strictly in User A's RAM, zero disk cache, zero leak to User B
        ws_a = _sample_hk262_workspace().model_dump(mode="json")
        req_load_a = Request(
            f"{base}/api/workspace/load",
            data=json.dumps({"source": "json", "workspace": ws_a}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with client_a.open(req_load_a) as resp:
            assert resp.status == 200

        assert not (tmp_path / "data" / "cache" / "latest_workspace.json").exists()

        with client_a.open(f"{base}/api/state") as resp:
            st_a = json.loads(resp.read().decode("utf-8"))
        with client_b.open(f"{base}/api/state") as resp:
            st_b = json.loads(resp.read().decode("utf-8"))

        assert st_a["cloud_mode"] is True
        assert st_a["public_demo"] is False
        assert st_a["allow_interactive_browser"] is False
        assert st_a["csrf_token"] == csrf_a
        assert st_a["has_cache"] is False
        assert st_a["has_workspace"] is True
        assert st_a["workspace_meta"]["term"] == "HK262"
        assert st_b["has_workspace"] is False
        assert st_b["workspace_meta"] is None

        # Interactive desktop Edge window must be rejected (400) in cloud mode
        req_inter = Request(
            f"{base}/api/scan/start",
            data=b'{"mode":"interactive"}',
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc:
            client_a.open(req_inter)
        assert exc.value.code == 400

        # Clearing User A's session resets User A back to clean empty landing state (no demo)
        req_clear = Request(
            f"{base}/api/session/clear",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with client_a.open(req_clear) as resp:
            assert resp.status == 200
            clr_data = json.loads(resp.read().decode("utf-8"))
        assert clr_data["ok"] is True
        assert clr_data["csrf_token"] != csrf_a

        with client_a.open(f"{base}/api/state") as resp:
            st_a_after = json.loads(resp.read().decode("utf-8"))
        assert st_a_after["has_workspace"] is False
        assert st_a_after["workspace_meta"] is None
    finally:
        server.shutdown()
        th.join()
        server.server_close()


def test_single_login_ram_session_reuse_and_expiry_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # a) ScanStartRequest(mode="session", only_codes=["CO2017"]) validates without username/password
    req_sess = ScanStartRequest(mode="session", only_codes=["co2017"])
    assert req_sess.mode == "session"
    assert req_sess.only_codes == ["CO2017"]
    assert req_sess.username == ""
    assert req_sess.password == ""

    # b) & c) Local server: missing RAM session -> 400 SESSION_EXPIRED; RAM session never leaks to
    # /api/state, repr(), or latest_workspace.json; /api/session/clear wipes RAM session
    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        csrf = m_csrf.group(1)

        with urlopen(f"{base}/api/state") as resp:
            st_initial = json.loads(resp.read().decode("utf-8"))
        assert st_initial["has_mybk_session"] is False

        req_no_sess = Request(
            f"{base}/api/scan/start",
            data=b'{"mode":"session","only_codes":["CO2017"]}',
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_no_sess:
            urlopen(req_no_sess)
        assert exc_no_sess.value.code == 400
        err_no_sess = json.loads(exc_no_sess.value.read().decode("utf-8"))
        assert "SESSION_EXPIRED" in err_no_sess["error"]

        st.mybk_storage_state = {
            "cookies": [{"name": "JSESSIONID", "value": "secret_cookie_val"}],
            "origins": [],
        }
        assert "secret_cookie_val" not in repr(st)

        # Save workspace to disk cache and ensure storage_state cookies never touch disk or /api/state
        ws_sample = _sample_hk262_workspace()
        req_load = Request(
            f"{base}/api/workspace/load",
            data=json.dumps(
                {"source": "json", "workspace": ws_sample.model_dump(mode="json")}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_load) as resp:
            assert resp.status == 200

        with urlopen(f"{base}/api/state") as resp:
            raw_state = resp.read().decode("utf-8")
        st_with_sess = json.loads(raw_state)
        assert st_with_sess["has_mybk_session"] is True
        assert "secret_cookie_val" not in raw_state

        cache_file = tmp_path / "data" / "cache" / "latest_workspace.json"
        assert cache_file.exists()
        assert "secret_cookie_val" not in cache_file.read_text(encoding="utf-8")

        req_clear = Request(
            f"{base}/api/session/clear",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_clear) as resp:
            assert resp.status == 200
        with urlopen(f"{base}/api/state") as resp:
            st_cleared = json.loads(resp.read().decode("utf-8"))
        assert st_cleared["has_mybk_session"] is False
        assert st.mybk_storage_state is None
    finally:
        server.shutdown()
        th.join()
        server.server_close()

    # d) Cloud mode Set-Cookie includes HttpOnly and Max-Age=1800
    cloud_srv, _cloud_st = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    cloud_base = f"http://127.0.0.1:{cloud_srv.server_address[1]}"
    cloud_th = threading.Thread(target=cloud_srv.serve_forever, daemon=True)
    cloud_th.start()
    try:
        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{cloud_base}/") as resp_c:
            set_cookie = resp_c.headers.get("Set-Cookie", "")
        assert "HttpOnly" in set_cookie
        assert "Max-Age=1800" in set_cookie
    finally:
        cloud_srv.shutdown()
        cloud_th.join()
        cloud_srv.server_close()

    # e) _default_local_root resolves repo dirs vs empty working directories
    repo_dir = tmp_path / "repo_dir"
    repo_dir.mkdir()
    (repo_dir / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    assert _default_local_root(repo_dir) == repo_dir.resolve()
    assert _default_local_root(empty_dir) == Path.home() / ".hcmut_planner"

    # f) Monkeypatch webapp.scan_mybk_readonly to test session capture, reuse, and expiry wipe
    calls: list[dict[str, object]] = []
    ws_mock = _sample_hk262_workspace()
    captured_cookies = {
        "cookies": [{"name": "JSESSIONID", "value": "ram_only_token_1"}],
        "origins": [],
    }
    refreshed_cookies = {
        "cookies": [{"name": "JSESSIONID", "value": "ram_only_token_2"}],
        "origins": [],
    }
    fail_expired = {"flag": False}

    def _fake_scan(**kwargs):
        calls.append(kwargs)
        if fail_expired["flag"]:
            raise ValueError("SESSION_EXPIRED: Phiên MyBK đã hết hạn, vui lòng đăng nhập lại.")
        sess_out = kwargs.get("session_out")
        if isinstance(sess_out, dict):
            sess_out.clear()
            if kwargs.get("mode") == "credentials":
                sess_out.update(captured_cookies)
            else:
                sess_out.update(refreshed_cookies)
        return ws_mock

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan)
    app_st = app_state.AppState(root_dir=tmp_path / "scan_state")

    def _wait_done() -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with app_st.lock:
                if app_st.scan_status in {"done", "error"}:
                    return
            time.sleep(0.01)
        raise AssertionError("Background scan thread did not finish in time.")

    # Step 1: credentials login populates st.mybk_storage_state via session_out
    app_st.start_scan(mode="credentials", username="sv.demo", password="pw", headless=True)
    _wait_done()
    assert app_st.scan_status == "done"
    assert app_st.mybk_storage_state == captured_cookies
    assert app_st.has_mybk_session() is True
    assert calls[-1]["storage_state"] is None

    # Step 2: subsequent session quick-refresh passes exact saved storage_state back in
    app_st.start_scan(mode="session", only_codes=("CO2017",))
    _wait_done()
    assert app_st.scan_status == "done"
    assert calls[-1]["mode"] == "session"
    assert calls[-1]["storage_state"] == captured_cookies
    assert app_st.mybk_storage_state == refreshed_cookies

    # Step 3: SESSION_EXPIRED wipes st.mybk_storage_state to None and sets scan_status == "error"
    fail_expired["flag"] = True
    app_st.start_scan(mode="session", only_codes=("CO2017",))
    _wait_done()
    assert app_st.scan_status == "error"
    assert "SESSION_EXPIRED" in app_st.scan_error
    assert app_st.mybk_storage_state is None
    assert app_st.has_mybk_session() is False


def test_tkb_only_scan_request_and_app_state_preserves_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify tkb_only=True validates and merges TKB rows without wiping sections or grades."""
    req = app_schemas.ScanStartRequest(mode="session", tkb_only=True)
    assert req.mode == "session"
    assert req.tkb_only is True

    ws_existing = _sample_hk262_workspace()
    orig_sections = ws_existing.sections
    orig_grades = ws_existing.grades
    assert len(orig_sections) > 0
    assert len(orig_grades) > 0

    st = app_state.AppState(root_dir=tmp_path)
    st.load_workspace(ws_existing, expected_auth_gen=st.session_runner._auth_generation)
    st.mybk_storage_state = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "valid-tkb-session",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "expires": -1,
            }
        ],
        "origins": [],
    }

    scanned_row = TkbCalendarRow(
        semester="20261",
        code="CO2003",
        name="Cấu trúc dữ liệu và giải thuật",
        credits=4,
        group="A01",
        weekday=3,
        start_hm=(7, 0),
        end_hm=(9, 50),
        periods="2-4",
        room="B4-301",
        campus="CS1",
        weeks=(35, 36, 37, None, 39),
    )
    captured: dict[str, object] = {}

    def _fake_scan_mybk_readonly(**kwargs):
        captured.update(kwargs)
        existing_ws = kwargs["existing_workspace"]
        assert existing_ws is not None
        assert kwargs["tkb_only"] is True
        return existing_ws.model_copy(
            update={
                "current_tkb_rows": (scanned_row,),
                "active_term": "20261",
            }
        )

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan_mybk_readonly)

    st.start_scan(mode="session", tkb_only=True)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        with st.lock:
            if st.scan_status != "running":
                break
        time.sleep(0.02)

    with st.lock:
        assert st.scan_status == "done"
        assert st.scan_error == ""
        assert st.workspace is not None
        assert st.workspace.current_tkb_rows == (scanned_row,)
        assert st.workspace.active_term == "20261"
        assert st.workspace.sections == orig_sections
        assert st.workspace.grades == orig_grades
    assert captured.get("tkb_only") is True
    assert captured.get("mode") == "session"


def test_webapp_scan_status_surfaces_final_blocked_counts_on_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Real scan_mybk_readonly error after blocked redirect surfaces final counts in /api/scan/status & /api/state."""
    form_html = (
        "<table><tr onclick='getDanhSachDotDK(this, 710)'><td>Học kỳ 2 (HK262)</td></tr></table>"
    )

    def _resp(url: str, status: int, body: str, extra_headers: list[tuple[str, str]] | None = None):
        hdrs = HTTPMessage()
        hdrs["Content-Type"] = "text/html; charset=utf-8"
        for k, v in extra_headers or []:
            hdrs.add_header(k, v)
        r = addinfourl(io.BytesIO(body.encode("utf-8")), hdrs, url, code=status)
        r.msg = "OK" if status == 200 else ("Found" if status == 302 else "Error")
        return r

    real_client_cls = _ReadOnlyHttpClient

    def _patched_client(storage_state, *, prog=None, timeout=15.0, opener=None):
        c = real_client_cls(storage_state, prog=prog, timeout=timeout)

        class _BlockingHandler(HTTPSHandler):
            def https_open(self, req: Request):
                parts = urlsplit(req.full_url)
                if parts.path == "/dkmh/dangKyMonHocForm.action":
                    return _resp(req.full_url, 200, form_html)
                if parts.path == "/app/login":
                    return _resp(req.full_url, 200, "<html><body>portal</body></html>")
                if parts.path in {
                    "/app/sinh-vien/ket-qua-hoc-tap/chuong-trinh-dao-tao",
                    "/app/he-thong-quan-ly/sinh-vien/tkb",
                }:
                    return _resp(req.full_url, 200, "<html><body></body></html>")
                if parts.path == "/dkmh/getDanhSachDotDK.action":
                    # Trigger a blocked redirect right after the last _emit("dkmh", 56, ...)
                    return _resp(
                        req.full_url,
                        302,
                        "",
                        [("Location", "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action")],
                    )
                return _resp(req.full_url, 404, "not found")

        c._opener = build_opener(
            HTTPCookieProcessor(c.jar),
            _ReadOnlyRedirectHandler(prog=prog),
            _BlockingHandler(),
        )
        return c

    monkeypatch.setattr(mybk_scanner_mod, "_ReadOnlyHttpClient", _patched_client)

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = Request(
            f"http://127.0.0.1:{port}/api/scan/start",
            data=json.dumps(
                {"mode": "credentials", "username": "sv_err", "password": "pw_err"}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token},
            method="POST",
        )
        with urlopen(req, timeout=5) as resp:
            assert resp.status == 202

        status_data: dict[str, object] = {}
        for _ in range(50):
            with urlopen(f"http://127.0.0.1:{port}/api/scan/status", timeout=5) as resp:
                status_data = json.loads(resp.read().decode("utf-8"))
            if status_data.get("status") == "error":
                break
            time.sleep(0.05)

        assert status_data["status"] == "error"
        assert int(str(status_data["allowed_requests"])) >= 2
        assert status_data["blocked_requests"] == 1
        assert status_data["blocked_urls"] == ["GET /dkmh/dangKyMonHoc.action"]

        with urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
            state_data = json.loads(resp.read().decode("utf-8"))
        assert int(str(state_data["scan"]["allowed_requests"])) >= 2
        assert state_data["scan"]["blocked_requests"] == 1
        assert state_data["scan"]["blocked_urls"] == ["GET /dkmh/dangKyMonHoc.action"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_webapp_student_name_ram_only_lifecycle_and_cloud_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):

    # --- Part A: Local server lifecycle (RAM-only, pre-seed, logout, SESSION_EXPIRED, clear) ---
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

        scan_behavior: dict[str, Any] = {"mode": "ok", "name": "Nguyễn Văn An", "gate": None}

        def _fake_scan(**kwargs: Any) -> WorkspaceData:
            cb = kwargs.get("progress_cb")
            if scan_behavior["mode"] == "expired":
                raise ValueError("SESSION_EXPIRED: Phiên MyBK đã hết hạn, vui lòng đăng nhập lại.")
            if cb is not None:
                cb(
                    mybk_http_client.ScanProgress(
                        stage="profile",
                        percent=30,
                        message="Đã nhận diện tài khoản MyBK — đang tải CTĐT & bảng điểm...",
                        student_name=scan_behavior["name"],
                    )
                )
            gate = scan_behavior.get("gate")
            if gate is not None:
                gate.wait(timeout=3.0)
            session_out = kwargs.get("session_out")
            if isinstance(session_out, dict):
                session_out.update(
                    {
                        "cookies": [
                            {
                                "name": "JSESSIONID",
                                "value": "ram_only_sid_val",
                                "domain": "mybk.hcmut.edu.vn",
                            }
                        ],
                        "origins": [],
                    }
                )
            if cb is not None:
                cb(
                    mybk_http_client.ScanProgress(
                        stage="done",
                        percent=100,
                        message="Hoàn tất!",
                        student_name=scan_behavior["name"],
                    )
                )
            return _sample_hk262_workspace()

        monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_scan)

        # 1. Start scan & wait for completion
        req_start = Request(
            f"{base}/api/scan/start",
            data=json.dumps(
                {"mode": "credentials", "username": "an.nguyen", "password": "pw"}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_start) as resp:
            assert resp.status == 202

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with urlopen(f"{base}/api/scan/status") as resp:
                s_stat = json.loads(resp.read().decode("utf-8"))
            if s_stat["status"] == "done":
                break
            time.sleep(0.02)

        assert s_stat["status"] == "done"
        assert s_stat["student_name"] == "Nguyễn Văn An"

        with urlopen(f"{base}/api/state") as resp:
            st_json = json.loads(resp.read().decode("utf-8"))
        assert st_json["student_name"] == "Nguyễn Văn An"
        assert st_json["scan"]["student_name"] == "Nguyễn Văn An"

        # 2. Strictly RAM-only: NOT in repr(st) and NOT in latest_workspace.json on disk
        assert "Nguyễn Văn An" not in repr(st)
        cache_path = tmp_path / "data" / "cache" / "latest_workspace.json"
        assert cache_path.exists()
        assert "Nguyễn Văn An" not in cache_path.read_text(encoding="utf-8")

        # 3. Repeat/quick scan pre-seeds scan_progress.student_name immediately at 0ms
        gate = threading.Event()
        scan_behavior["gate"] = gate
        scan_behavior["name"] = ""  # simulate quick scan before profile callback arrives
        req_quick = Request(
            f"{base}/api/scan/start",
            data=json.dumps({"mode": "session", "only_codes": ["CO2017"]}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with urlopen(req_quick) as resp:
            assert resp.status == 202
        with urlopen(f"{base}/api/scan/status") as resp:
            quick_stat = json.loads(resp.read().decode("utf-8"))
        assert quick_stat["student_name"] == "Nguyễn Văn An"
        gate.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with urlopen(f"{base}/api/scan/status") as resp:
                quick_done = json.loads(resp.read().decode("utf-8"))
            if quick_done["status"] == "done":
                break
            time.sleep(0.02)
        assert quick_done["student_name"] == "Nguyễn Văn An"
        scan_behavior["gate"] = None

        # 4. POST /api/session/logout_mybk wipes student_name while preserving workspace
        with urlopen(
            Request(
                f"{base}/api/session/logout_mybk",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            assert resp.status == 200
        with urlopen(f"{base}/api/state") as resp:
            after_logout = json.loads(resp.read().decode("utf-8"))
        assert after_logout["student_name"] == ""
        assert after_logout["scan"]["student_name"] == ""
        assert after_logout["has_workspace"] is True
        with urlopen(f"{base}/api/scan/status") as resp:
            assert json.loads(resp.read().decode("utf-8"))["student_name"] == ""

        # 5. SESSION_EXPIRED error wipes student_name in both /api/state and /api/scan/status
        st.mybk_storage_state = {
            "cookies": [
                {"name": "JSESSIONID", "value": "stale_sid", "domain": "mybk.hcmut.edu.vn"}
            ],
            "origins": [],
        }
        st.student_name = "Nguyễn Văn An"
        scan_behavior["mode"] = "expired"
        with urlopen(
            Request(
                f"{base}/api/scan/start",
                data=json.dumps({"mode": "session"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            assert resp.status == 202
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with urlopen(f"{base}/api/scan/status") as resp:
                exp_stat = json.loads(resp.read().decode("utf-8"))
            if exp_stat["status"] == "error":
                break
            time.sleep(0.02)
        assert exp_stat["status"] == "error"
        assert exp_stat["student_name"] == ""
        with urlopen(f"{base}/api/state") as resp:
            after_exp = json.loads(resp.read().decode("utf-8"))
        assert after_exp["student_name"] == ""
        assert after_exp["scan"]["student_name"] == ""

        # 6. POST /api/session/clear wipes student_name
        st.student_name = "Nguyễn Văn An"
        with urlopen(
            Request(
                f"{base}/api/session/clear",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                method="POST",
            )
        ) as resp:
            assert resp.status == 200
        with urlopen(f"{base}/api/state") as resp:
            after_clear = json.loads(resp.read().decode("utf-8"))
        assert after_clear["student_name"] == ""
        assert after_clear["scan"]["student_name"] == ""
    finally:
        server.shutdown()
        server.server_close()

    # --- Part B: Cloud mode strict per-session student_name isolation ---
    c_server, _ = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    c_port = c_server.server_address[1]
    c_base = f"http://127.0.0.1:{c_port}"
    c_th = threading.Thread(target=c_server.serve_forever, daemon=True)
    c_th.start()
    try:
        jar_a, jar_b = CookieJar(), CookieJar()
        client_a = build_opener(HTTPCookieProcessor(jar_a))
        client_b = build_opener(HTTPCookieProcessor(jar_b))

        with client_a.open(f"{c_base}/") as resp_a:
            html_a = resp_a.read().decode("utf-8")
        with client_b.open(f"{c_base}/") as resp_b:
            html_b = resp_b.read().decode("utf-8")

        m_a = re.search(r'name="csrf-token" content="([^"]+)"', html_a)
        m_b = re.search(r'name="csrf-token" content="([^"]+)"', html_b)
        assert m_a is not None and m_b is not None
        csrf_a = m_a.group(1)

        def _fake_cloud_scan(**kwargs: Any) -> WorkspaceData:
            cb = kwargs.get("progress_cb")
            if cb is not None:
                cb(
                    mybk_http_client.ScanProgress(
                        stage="profile",
                        percent=30,
                        message="profile",
                        student_name="Trần Thị Cloud A",
                    )
                )
                cb(
                    mybk_http_client.ScanProgress(
                        stage="done",
                        percent=100,
                        message="done",
                        student_name="Trần Thị Cloud A",
                    )
                )
            return _sample_hk262_workspace()

        monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_cloud_scan)

        req_a = Request(
            f"{c_base}/api/scan/start",
            data=json.dumps({"mode": "credentials", "username": "a", "password": "pw"}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_a},
            method="POST",
        )
        with client_a.open(req_a) as resp:
            assert resp.status == 202

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with client_a.open(f"{c_base}/api/scan/status") as resp:
                sa = json.loads(resp.read().decode("utf-8"))
            if sa["status"] == "done":
                break
            time.sleep(0.02)

        with client_a.open(f"{c_base}/api/state") as resp:
            state_a = json.loads(resp.read().decode("utf-8"))
        with client_b.open(f"{c_base}/api/state") as resp:
            state_b = json.loads(resp.read().decode("utf-8"))
        with client_b.open(f"{c_base}/api/scan/status") as resp:
            scan_b = json.loads(resp.read().decode("utf-8"))

        assert state_a["student_name"] == "Trần Thị Cloud A"
        assert state_a["scan"]["student_name"] == "Trần Thị Cloud A"
        assert state_b["student_name"] == ""
        assert state_b["scan"]["student_name"] == ""
        assert scan_b["student_name"] == ""
    finally:
        c_server.shutdown()
        c_server.server_close()


def test_webapp_serves_sfx_js_and_index_sfx_wiring(tmp_path: Path):
    server, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/static/sfx.js") as resp:
            assert resp.status == 200
            ctype = resp.headers.get("Content-Type", "")
            assert "application/javascript" in ctype.lower()
            assert resp.headers.get("X-Content-Type-Options", "").lower() == "nosniff"
            sfx_body = resp.read().decode("utf-8")

        assert "BKPlanSFX" in sfx_body
        assert re.search(r"exponentialRampToValueAtTime\(\s*0(?:\.0+)?\s*,", sfx_body) is None
        assert "http://" not in sfx_body.lower()
        assert "https://" not in sfx_body.lower()

        with urlopen(f"{base}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")

        m_sfx = re.search(r'src="(/static/sfx\.js(?:\?[^"]*)?)"', html)
        m_app = re.search(r'src="(/static/app\.js(?:\?[^"]*)?)"', html)
        assert m_sfx is not None
        assert m_app is not None
        assert m_sfx.start() < m_app.start()
        assert 'id="btnSfxToggle"' in html

        # Also verify the exact cache-busted script URL serves HTTP 200
        with urlopen(f"{base}{m_sfx.group(1)}") as resp_v:
            assert resp_v.status == 200
            assert "application/javascript" in resp_v.headers.get("Content-Type", "").lower()
    finally:
        server.shutdown()
        server.server_close()


def test_railway_config_and_dockerfile_deployment_contract():
    repo_root = Path(__file__).resolve().parent.parent
    railway_path = repo_root / "railway.json"
    render_path = repo_root / "render.yaml"
    dockerfile_path = repo_root / "Dockerfile"

    assert railway_path.is_file()
    assert not render_path.exists()
    assert dockerfile_path.is_file()

    cfg = json.loads(railway_path.read_text(encoding="utf-8"))
    assert cfg["$schema"] == "https://railway.com/railway.schema.json"
    assert cfg["build"]["builder"] == "DOCKERFILE"
    assert cfg["build"]["dockerfilePath"] == "Dockerfile"
    assert cfg["deploy"]["healthcheckPath"] == "/health"
    assert cfg["deploy"]["healthcheckTimeout"] == 60
    assert cfg["deploy"]["restartPolicyType"] == "ON_FAILURE"
    assert cfg["deploy"]["restartPolicyMaxRetries"] == 10

    dockerfile_text = dockerfile_path.read_text(encoding="utf-8")
    for expected in (
        "HCMUT_CLOUD_MODE=1",
        "HCMUT_MAX_CONCURRENT_SCANS=4",
        "HCMUT_MAX_SCAN_QUEUE=32",
        "HCMUT_MAX_CONCURRENT_SOLVES=2",
        "HCMUT_DKMH_HTTP_WORKERS=4",
        "HCMUT_MAX_SESSIONS=80",
        "USER appuser",
        "HEALTHCHECK",
        "/health",
        '"--cloud"',
    ):
        assert expected in dockerfile_text, f"Missing {expected!r} in Dockerfile"
    assert "playwright" not in dockerfile_text.lower()


def test_neutral_filter_defaults_and_ui_contract(tmp_path: Path):
    """Default filters stay neutral across majors (all tracks, workload <= 5, prefer_new)."""
    # 1. InteractiveFilter dataclass defaults
    flt_default = InteractiveFilter()
    assert flt_default.focus_track == "all"
    assert flt_default.max_workload == 5
    assert flt_default.tier2_mode == "prefer_new"

    # 2. Legacy allow_retake=False still behaves as new_only with default tier2_mode="prefer_new"
    ws_khmt = _sample_hk262_workspace()
    res_no_retake = solve_interactive(
        ws_khmt,
        InteractiveFilter(
            min_credits=10,
            max_credits=18,
            allowed_prefixes=("A",),
            allow_retake=False,
        ),
    )
    assert res_no_retake["clusters"]
    assert all(not cl["has_retake"] for cl in res_no_retake["clusters"])

    # 3. Loading KHMT workspace (with CO3029/CO3135) must NOT bias to Data & AI or workload 3
    st_khmt = app_state.AppState(root_dir=tmp_path / "khmt")
    res_khmt = st_khmt.load_workspace(ws_khmt, save_cache=False)
    assert st_khmt.last_filter.focus_track == "all"
    assert st_khmt.last_filter.max_workload == 5
    assert st_khmt.last_filter.tier2_mode == "prefer_new"
    assert res_khmt["term_policy"]["default_min_credits"] == st_khmt.last_filter.min_credits == 14
    assert res_khmt["term_policy"]["default_max_credits"] == st_khmt.last_filter.max_credits == 18
    assert res_khmt["clusters"]
    sp_khmt = res_khmt["student_profile"]
    assert sp_khmt["inferred_focus_track"] == "all"
    all_presets_khmt = [sp_khmt["recommended_preset"], *sp_khmt["alternative_presets"]]
    for preset in all_presets_khmt:
        if preset["id"] == "balanced_progress":
            assert preset["filter_patch"]["max_workload"] == 5
            assert preset["filter_patch"]["tier2_mode"] == "prefer_new"

    # 4. Demo & non-KHMT workspaces share the exact same neutral defaults
    for slug, ws_other in (
        ("demo", app_state._load_demo_workspace()),
        ("ck", build_demo_workspace_for_program("ck__ky_thuat_co_khi__2024", target_semester=4)),
    ):
        st_other = app_state.AppState(root_dir=tmp_path / slug)
        res_other = st_other.load_workspace(ws_other, save_cache=False)
        assert st_other.last_filter.focus_track == "all"
        assert st_other.last_filter.max_workload == 5
        assert st_other.last_filter.tier2_mode == "prefer_new"
        assert res_other["clusters"]

    # 5. Frontend HTML/JS default contracts match backend
    web_dir = Path(webapp.__file__).resolve().parent / "web"
    html = (web_dir / "index.html").read_text(encoding="utf-8")
    js = (web_dir / "app.js").read_text(encoding="utf-8")
    assert '<option value="5" selected>Mọi mức</option>' in html
    assert '<option value="3" selected>' not in html
    assert '<option value="prefer_new" selected>Ưu tiên môn tự chọn mới</option>' in html
    assert 'id="drawerTier2SummaryPill">Ưu tiên mới</span>' in html
    assert 'data-val="prefer_new" aria-pressed="true"' in html
    assert "const DEFAULT_MAX_WORKLOAD = 5;" in js
    assert 'const DEFAULT_TIER2_MODE = "prefer_new";' in js
    m_fn = re.search(r"function getDefaultFocusTrack\(\)\s*\{[^}]+\}", js, flags=re.DOTALL)
    assert m_fn is not None and '"data"' not in m_fn.group(0)

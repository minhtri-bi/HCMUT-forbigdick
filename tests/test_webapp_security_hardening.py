"""Comprehensive security & reliability regression tests for webapp.py (H-SEC-3..6, H-BUG-3, M-WEB-1..3, L-WEB-1..4)."""

from __future__ import annotations

import http.client
import json
import re
import socket
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner import webapp
from hcmut_planner.app import errors as app_errors
from hcmut_planner.app import queues as app_queues
from hcmut_planner.app import routes_workspace as app_routes_workspace
from hcmut_planner.app import server as app_server
from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.app import sse as app_sse
from hcmut_planner.app import state as app_state
from hcmut_planner.app import workspace_store as app_workspace_store
from hcmut_planner.domain.models import (
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.monitor import VN_TZ, MybkHealthMonitor, ProbeResult

VALID_HOOK_A = "https://discord.com/api/webhooks/123456789012345678/SecretTokenAlpha_0123456789XYZ"
VALID_HOOK_B = "https://discord.com/api/webhooks/987654321098764321/SecretTokenBeta_9876543210ABC"
_VALID_COOKIES: dict[str, Any] = {
    "cookies": [
        {
            "name": "JSESSIONID",
            "value": "ram-secret-cookie-1",
            "domain": "mybk.hcmut.edu.vn",
            "path": "/dkmh",
        }
    ]
}


def _http_call(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


def _open_cloud_session(host: str, port: int) -> tuple[str, str, str]:
    """Hit GET / in cloud/public_demo mode and return (sid, Cookie header, CSRF token)."""
    status, headers, raw = _http_call(host, port, "GET", "/")
    assert status == 200
    set_cookie = headers.get("set-cookie", "")
    jar = SimpleCookie()
    jar.load(set_cookie)
    assert "hcmut_sid" in jar
    sid = jar["hcmut_sid"].value
    m = re.search(r'name="csrf-token"\s+content="([^"]+)"', raw.decode("utf-8"))
    assert m is not None
    return sid, f"hcmut_sid={sid}", m.group(1)


def _sample_workspace(term: str = "HK262") -> WorkspaceData:
    return WorkspaceData(
        term=term,
        program_name="Ngành Đặc Biệt Không Khớp Catalog XYZ",
        program_code="CUSTOM_XYZ",
        courses=(
            WorkspaceCourse(code="CO1005", name="Nhập môn Điện toán", credits=4),
            WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4),
            WorkspaceCourse(code="PH1003", name="Vật lý 1", credits=4),
            WorkspaceCourse(code="SP1031", name="Triết học Mác-Lênin", credits=3),
        ),
        sections=(
            WorkspaceSection(
                code="CO1005",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-201", campus="CS2"),),
            ),
            WorkspaceSection(
                code="MT1003",
                group="L01",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-202", campus="CS2"),),
            ),
            WorkspaceSection(
                code="PH1003",
                group="L01",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-203", campus="CS2"),),
            ),
            WorkspaceSection(
                code="SP1031",
                group="L01",
                registered=25,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="H6-204", campus="CS2"),),
            ),
        ),
    )


def _wait_scan_terminal(state: app_state.AppState, timeout: float = 4.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with state.lock:
            if state.scan_status in {"done", "error", "idle"}:
                return state.scan_status
        time.sleep(0.01)
    raise AssertionError("Scan worker did not finish in time")


def test_csv_export_sanitizes_term_against_crlf_and_unicode(tmp_path: Path) -> None:
    """H-SEC-3: Sanitize ws.term in CSV Content-Disposition and reject CR/LF in _send_bytes."""
    # Direct unit test of CR/LF header guard
    with pytest.raises(ValueError, match="CR/LF"):
        app_errors._validate_header_pair("X-Test", "ok\r\nX-Injected: 1")
    with pytest.raises(ValueError, match="CR/LF"):
        app_errors._validate_header_pair("X-Bad\nKey", "val")

    server, st = webapp.create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    hdrs = {"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token}
    try:
        for bad_term, expected_slug in (
            ('hk262"\r\nX-Evil: 1', "hk262_x-evil_1"),
            ("Học kỳ 262", "hoc_ky_262"),
        ):
            ws = _sample_workspace(term=bad_term)
            result = st.load_workspace(ws, save_cache=False)

            c_plan, h_plan, raw_plan = _http_call(
                "127.0.0.1",
                port,
                "POST",
                "/api/export/plan.csv",
                headers=hdrs,
                body=json.dumps(
                    {
                        "rank": 1,
                        "selection_id": result["clusters"][0]["selection_id"],
                        "variant_index": 1,
                    }
                ).encode("utf-8"),
            )
            assert c_plan == 200
            assert len(raw_plan) > 20
            assert "x-evil" not in h_plan
            cd_plan = h_plan.get("content-disposition", "")
            assert cd_plan == f'attachment; filename="hcmut_{expected_slug}_plan_1.csv"'
            assert "\r" not in cd_plan and "\n" not in cd_plan

            c_cl, h_cl, raw_cl = _http_call(
                "127.0.0.1",
                port,
                "POST",
                "/api/export/clusters.csv",
                headers=hdrs,
                body=b"{}",
            )
            assert c_cl == 200
            assert len(raw_cl) > 20
            assert "x-evil" not in h_cl
            cd_cl = h_cl.get("content-disposition", "")
            assert cd_cl == f'attachment; filename="hcmut_{expected_slug}_clusters.csv"'
    finally:
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()


def test_presession_monitor_404_and_cookieless_post_do_not_create_or_evict_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H-SEC-4: Pre-session /api/monitor/*, read-only peek, 404 GET, and cookieless POST create 0 sessions."""
    monkeypatch.setenv("HCMUT_MAX_SESSIONS", "2")
    mon = MybkHealthMonitor(enabled=False)
    server, _st = webapp.create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        cloud_mode=True,
        monitor=mon,
        start_monitor=False,
    )
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. Pre-session monitor routes & unauthenticated webhook peek emit 0 Set-Cookie, 0 sessions
        for pre_path in ("/api/monitor/status", "/api/monitor/events"):
            c_m, h_m, _ = _http_call("127.0.0.1", port, "GET", pre_path)
            assert c_m == 200
            assert "set-cookie" not in h_m
            assert "no-cache" in h_m.get("cache-control", "")

        c_wh, h_wh, raw_wh = _http_call("127.0.0.1", port, "GET", "/api/monitor/webhook")
        assert c_wh == 200
        assert "set-cookie" not in h_wh
        assert json.loads(raw_wh.decode("utf-8"))["webhook"]["configured"] is False

        _, _, h0 = _http_call("127.0.0.1", port, "GET", "/health")
        assert json.loads(h0.decode("utf-8"))["active_sessions"] == 0

        # 2. Allocate 2 legitimate sessions via bootstrap GET /
        sid_a, cookie_a, csrf_a = _open_cloud_session("127.0.0.1", port)
        sid_b, cookie_b, csrf_b = _open_cloud_session("127.0.0.1", port)
        assert sid_a != sid_b
        _, _, h2 = _http_call("127.0.0.1", port, "GET", "/health")
        assert json.loads(h2.decode("utf-8"))["active_sessions"] == 2

        # 3. Flood 404 GETs and cookieless/bogus-cookie POSTs -> ZERO Set-Cookie, ZERO eviction!
        for idx in range(6):
            c404, h404, _ = _http_call("127.0.0.1", port, "GET", f"/does-not-exist-{idx}")
            assert c404 == 404
            assert "set-cookie" not in h404

        for bogus_hdrs in (
            {"Content-Type": "application/json"},
            {"Content-Type": "application/json", "Cookie": "hcmut_sid=nonexistent_sid_12345"},
        ):
            for ep in ("/api/solve", "/api/monitor/webhook", "/api/session/clear"):
                c403, h403, raw403 = _http_call(
                    "127.0.0.1", port, "POST", ep, headers=bogus_hdrs, body=b"{}"
                )
                assert c403 == 403
                assert "set-cookie" not in h403
                assert json.loads(raw403.decode("utf-8"))["code"] == "CSRF_INVALID"

        # 4. Both legitimate sessions A & B survived completely intact!
        _, _, h_after = _http_call("127.0.0.1", port, "GET", "/health")
        assert json.loads(h_after.decode("utf-8"))["active_sessions"] == 2

        c_ping_a, _, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/session/ping",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_a,
                "X-CSRF-Token": csrf_a,
            },
            body=b"{}",
        )
        c_ping_b, _, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/session/ping",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_b,
                "X-CSRF-Token": csrf_b,
            },
            body=b"{}",
        )
        assert c_ping_a == 200 and c_ping_b == 200
    finally:
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()


def test_public_demo_session_creation_uses_cached_snapshot_without_holding_lock_on_solve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H-SEC-4: SessionManager solves demo snapshot once at init and deepcopies outside lock."""
    sm = app_state.SessionManager(root_dir=tmp_path, cloud_mode=False, public_demo=True)

    # After init, creating/rotating public_demo sessions must NEVER invoke solve_interactive again
    def _forbid_solve(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("solve_interactive should not run per public_demo session")

    monkeypatch.setattr(app_workspace_store, "solve_interactive", _forbid_solve)

    sid1, st1, is_new1 = sm.get_or_create(None)
    sid2, st2, is_new2 = sm.get_or_create(None)
    assert is_new1 is True and is_new2 is True and sid1 != sid2
    assert st1.workspace is not None and st2.workspace is not None
    assert st1.last_result is not None and st2.last_result is not None
    assert st1.last_result is not st2.last_result

    # Mutating st1.last_result must not affect st2 or rotated sessions
    st1.last_result["mutated"] = True
    assert "mutated" not in st2.last_result
    sid3, st3 = sm.rotate_session(sid1)
    assert sid3 != sid1
    assert st3.last_result is not None and "mutated" not in st3.last_result


def test_session_clear_eviction_cleanup_sid_rotation_and_public_demo_webhook_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H-SEC-5 (webapp side): clear removes webhook + rotates sid, eviction removes webhook, public_demo blocks writes."""
    # Part 1: Cloud mode clear rotation + LRU eviction cleanup + IP rate limit
    monkeypatch.setenv("HCMUT_MAX_SESSIONS", "1")
    mon = MybkHealthMonitor(
        enabled=False,
        discord_sender=lambda _u, _p: True,
        user_webhook_ip_rate_limit=4,
        user_webhook_ip_rate_window_seconds=60.0,
    )
    server, _st = webapp.create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path / "cloud",
        cloud_mode=True,
        monitor=mon,
        start_monitor=False,
    )
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        sid_a, cookie_a, csrf_a = _open_cloud_session("127.0.0.1", port)
        c_set, _, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/monitor/webhook",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_a,
                "X-CSRF-Token": csrf_a,
            },
            body=json.dumps({"webhook_url": VALID_HOOK_A, "send_test": False}).encode("utf-8"),
        )
        assert c_set == 200
        assert mon.get_user_webhook(sid_a)["configured"] is True

        # POST /api/session/clear removes webhook AND rotates hcmut_sid via Set-Cookie
        c_clr, h_clr, raw_clr = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/session/clear",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_a,
                "X-CSRF-Token": csrf_a,
            },
            body=b"{}",
        )
        assert c_clr == 200
        clr_json = json.loads(raw_clr.decode("utf-8"))
        assert clr_json["ok"] is True and clr_json["csrf_token"] != csrf_a
        assert mon.get_user_webhook(sid_a)["configured"] is False

        jar = SimpleCookie()
        jar.load(h_clr.get("set-cookie", ""))
        assert "hcmut_sid" in jar
        sid_rot = jar["hcmut_sid"].value
        assert sid_rot != sid_a
        cookie_rot = f"hcmut_sid={sid_rot}"
        csrf_rot = clr_json["csrf_token"]

        # Old sid_a is immediately invalid (403 CSRF_INVALID)
        c_old, _, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/session/ping",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_a,
                "X-CSRF-Token": csrf_a,
            },
            body=b"{}",
        )
        assert c_old == 403

        # Re-register webhook on rotated session, then trigger LRU eviction (max_sessions=1)
        c_set2, _, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/monitor/webhook",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_rot,
                "X-CSRF-Token": csrf_rot,
            },
            body=json.dumps({"webhook_url": VALID_HOOK_B, "send_test": False}).encode("utf-8"),
        )
        assert c_set2 == 200
        assert mon.get_user_webhook(sid_rot)["configured"] is True

        sid_new, cookie_new, csrf_new = _open_cloud_session("127.0.0.1", port)
        assert sid_new != sid_rot
        # Evicted session's webhook was cleaned up automatically!
        assert mon.get_user_webhook(sid_rot)["configured"] is False

        # Hit per-IP webhook rate limit (limit=4, 2 already spent)
        for _ in range(2):
            c_ok, _, _ = _http_call(
                "127.0.0.1",
                port,
                "POST",
                "/api/monitor/webhook/remove",
                headers={
                    "Content-Type": "application/json",
                    "Cookie": cookie_new,
                    "X-CSRF-Token": csrf_new,
                },
                body=b"{}",
            )
            assert c_ok == 200
        c_rl, h_rl, raw_rl = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/monitor/webhook/remove",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie_new,
                "X-CSRF-Token": csrf_new,
            },
            body=b"{}",
        )
        assert c_rl == 429
        assert int(h_rl.get("retry-after", "0")) >= 1
        assert json.loads(raw_rl.decode("utf-8"))["code"] == "RATE_LIMITED"
    finally:
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()

    # Part 2: Public demo mode blocks all /api/monitor/webhook* writes with 403 PUBLIC_DEMO
    monkeypatch.delenv("HCMUT_MAX_SESSIONS", raising=False)
    srv_demo, _ = webapp.create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path / "demo", public_demo=True
    )
    port_d = int(srv_demo.server_address[1])
    th_d = threading.Thread(target=srv_demo.serve_forever, daemon=True)
    th_d.start()
    try:
        _sid_d, cookie_d, csrf_d = _open_cloud_session("127.0.0.1", port_d)
        for ep, payload in (
            ("/api/monitor/webhook", {"webhook_url": VALID_HOOK_A, "send_test": False}),
            ("/api/monitor/webhook/test", {}),
            ("/api/monitor/webhook/remove", {}),
        ):
            c_pd, _, raw_pd = _http_call(
                "127.0.0.1",
                port_d,
                "POST",
                ep,
                headers={
                    "Content-Type": "application/json",
                    "Cookie": cookie_d,
                    "X-CSRF-Token": csrf_d,
                },
                body=json.dumps(payload).encode("utf-8"),
            )
            assert c_pd == 403
            assert json.loads(raw_pd.decode("utf-8"))["code"] == "PUBLIC_DEMO"
    finally:
        srv_demo.shutdown()
        th_d.join(timeout=3.0)
        srv_demo.server_close()


def test_sse_cap_catalog_fetch_lock_cooldown_and_cloud_solve_time_limit_clamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H-SEC-6: SSE semaphore 503+Retry-After, fetch_updates lock+cooldown, cloud time_limit<=10s."""
    monkeypatch.setenv("HCMUT_MAX_CONCURRENT_SSE", "1")
    monkeypatch.setenv("HCMUT_CATALOG_FETCH_COOLDOWN_SECONDS", "30")

    fetch_entered = threading.Event()
    fetch_release = threading.Event()

    def _slow_ingest(*_args: Any, **_kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        fetch_entered.set()
        fetch_release.wait(timeout=3.0)
        return {"programs": {}}, {"ingested": [], "skipped": [], "meta": {}}

    monkeypatch.setattr(app_routes_workspace, "fetch_and_ingest_hcmut_updates", _slow_ingest)

    seen_time_limits: list[float] = []
    real_solve = app_workspace_store.solve_interactive

    def _spy_solve(ws: Any, flt: Any, **kwargs: Any) -> dict[str, Any]:
        seen_time_limits.append(float(flt.time_limit_seconds))
        return real_solve(ws, flt, **kwargs)

    monkeypatch.setattr(app_workspace_store, "solve_interactive", _spy_solve)

    mon = MybkHealthMonitor(
        enabled=True,
        probe_fn=lambda _url, _t: ProbeResult(True, 200, 120),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
    )
    mon.start()
    server, _st = webapp.create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        cloud_mode=True,
        monitor=mon,
        start_monitor=False,
    )
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. SSE cap: hold 1 open SSE stream on /api/monitor/events -> 2nd returns 503 + Retry-After
        assert app_server.REQUEST_SOCKET_TIMEOUT_SECONDS == 15.0
        assert app_sse.SSE_WRITE_TIMEOUT_SECONDS <= 10.0
        conn_sse = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        try:
            conn_sse.request("GET", "/api/monitor/events")
            resp_sse = conn_sse.getresponse()
            assert resp_sse.status == 200
            # Read initial event line so handler is confirmed inside SSE loop holding semaphore
            first_line = resp_sse.fp.readline()
            assert first_line.startswith(b"event: monitor")

            c_cap, h_cap, raw_cap = _http_call("127.0.0.1", port, "GET", "/api/monitor/events")
            assert c_cap == 503
            assert int(h_cap.get("retry-after", "0")) >= 1
            assert json.loads(raw_cap.decode("utf-8"))["code"] == "SSE_LIMIT"

            # HEAD does not consume SSE slot and still succeeds
            c_head, _, _ = _http_call("127.0.0.1", port, "HEAD", "/api/monitor/events")
            assert c_head == 200
        finally:
            conn_sse.close()

        # 2. /api/catalog/fetch_updates concurrency lock + cooldown
        _sid, cookie, csrf = _open_cloud_session("127.0.0.1", port)
        hdrs = {
            "Content-Type": "application/json",
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
        }
        t_res: list[int] = []

        def _run_fetch() -> None:
            c1, _, _ = _http_call(
                "127.0.0.1",
                port,
                "POST",
                "/api/catalog/fetch_updates",
                headers=hdrs,
                body=json.dumps({"keys": ["cse__khoa_hoc_may_tinh__2024"]}).encode("utf-8"),
            )
            t_res.append(c1)

        t_fetch = threading.Thread(target=_run_fetch, daemon=True)
        t_fetch.start()
        assert fetch_entered.wait(timeout=3.0)

        # Concurrent call while in-flight -> 429 + Retry-After
        c_conc, h_conc, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/catalog/fetch_updates",
            headers=hdrs,
            body=json.dumps({"keys": ["cse__khoa_hoc_may_tinh__2024"]}).encode("utf-8"),
        )
        assert c_conc == 429
        assert int(h_conc.get("retry-after", "0")) >= 1

        fetch_release.set()
        t_fetch.join(timeout=3.0)
        assert t_res == [200]

        # Immediate repeat after completion hits 30s cooldown -> 429 + Retry-After
        c_cool, h_cool, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/catalog/fetch_updates",
            headers=hdrs,
            body=json.dumps({"keys": ["cse__khoa_hoc_may_tinh__2024"]}).encode("utf-8"),
        )
        assert c_cool == 429
        assert int(h_cool.get("retry-after", "0")) >= 1

        # 3. Cloud mode clamps time_limit_seconds=60.0 down to <= 10.0
        ws_json = _sample_workspace().model_dump(mode="json")
        c_load, _, _ = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/workspace/load",
            headers=hdrs,
            body=json.dumps({"source": "json", "workspace": ws_json}).encode("utf-8"),
        )
        assert c_load == 200
        seen_time_limits.clear()

        c_solve, _, raw_solve = _http_call(
            "127.0.0.1",
            port,
            "POST",
            "/api/solve",
            headers=hdrs,
            body=json.dumps({"time_limit_seconds": 60.0}).encode("utf-8"),
        )
        assert c_solve == 200
        solve_data = json.loads(raw_solve.decode("utf-8"))
        assert solve_data["filter"]["time_limit_seconds"] <= 10.0
        assert seen_time_limits and all(t <= 10.0 for t in seen_time_limits)
    finally:
        fetch_release.set()
        mon.stop()
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()


def test_scan_worker_unexpected_exception_sets_error_clears_password_and_allows_eviction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H-BUG-3: Unexpected exception (IncompleteRead) sets error, releases queue, allows eviction; thread.start failure releases ticket."""
    q = app_queues.FifoScanQueue(max_concurrent=1, max_queued=2)
    sm = app_state.SessionManager(
        root_dir=tmp_path, cloud_mode=True, public_demo=False, max_sessions=1
    )
    sid1, st1, _ = sm.get_or_create(None)
    st1.scan_queue = q

    def _boom_incomplete_read(**_kwargs: Any) -> Any:
        raise http.client.IncompleteRead(b"partial-chunk", expected=1024)

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _boom_incomplete_read)
    st1.start_scan(mode="credentials", username="sv.demo", password="SuperSecretPassword123!")
    terminal = _wait_scan_terminal(st1)
    assert terminal == "error"
    assert st1.scan_error != ""
    assert "SuperSecretPassword123!" not in st1.scan_error
    assert "IncompleteRead" not in st1.scan_error
    assert q.stats()["active_scans"] == 0

    # Session is no longer stuck at "running" so SessionManager can evict it!
    sid2, _st2, _ = sm.get_or_create(None)
    assert sid2 != sid1
    assert sid1 not in sm.sessions

    # Guard thread.start() failure: releases FifoScanQueue ticket and resets scan_status = "error"
    st_fail = app_state.AppState(root_dir=tmp_path, scan_queue=q)

    def _boom_start(self: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", _boom_start)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        st_fail.start_scan(mode="credentials", username="sv.demo", password="pw")
    assert st_fail.scan_status == "error"
    assert q.stats()["active_scans"] == 0


def test_logout_during_inflight_scan_or_extra_fetch_does_not_resurrect_cookies_and_serializes_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M-WEB-1: _auth_generation blocks cookie/workspace resurrection; concurrent fetch_extra_courses serialized."""
    # Part 1: Logout during in-flight start_scan
    scan_entered = threading.Event()
    scan_release = threading.Event()

    def _paused_scan(
        *,
        session_out: dict[str, Any] | None = None,
        ctdt_tkb_out: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> WorkspaceData:
        scan_entered.set()
        scan_release.wait(timeout=3.0)
        if session_out is not None:
            session_out.update(_VALID_COOKIES)
        if ctdt_tkb_out is not None:
            ctdt_tkb_out["ctdt_data"] = {"courses": []}
            ctdt_tkb_out["tkb_data"] = {"rows": []}
        return _sample_workspace()

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _paused_scan)
    st = app_state.AppState(root_dir=tmp_path, cloud_mode=True)
    st.start_scan(mode="credentials", username="sv.demo", password="pw")
    assert scan_entered.wait(timeout=3.0)
    st.logout_mybk()
    scan_release.set()
    _wait_scan_terminal(st)
    assert st.mybk_storage_state is None
    assert st.workspace is None
    assert st._ctdt_tkb_cache is None
    assert st.scan_status == "idle"

    # Part 2: Concurrent fetch_extra_courses serialization + logout during in-flight fetch_extra_courses
    st2 = app_state.AppState(root_dir=tmp_path, cloud_mode=True)
    st2.load_workspace(_sample_workspace(), save_cache=False)
    with st2.lock:
        st2.mybk_storage_state = dict(_VALID_COOKIES)
        st2.mybk_session_updated_at = time.monotonic()

    extra_entered = threading.Event()
    extra_release = threading.Event()

    def _paused_extra(
        ws: WorkspaceData,
        _codes: list[str],
        *,
        session_out: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> WorkspaceData:
        extra_entered.set()
        extra_release.wait(timeout=3.0)
        if session_out is not None:
            session_out.update(_VALID_COOKIES)
        return ws

    monkeypatch.setattr(app_session_runner, "quick_fetch_extra_courses_via_http", _paused_extra)
    res_box: list[dict[str, Any]] = []

    def _bg_extra() -> None:
        res_box.append(st2.fetch_extra_courses(["IM1003"]))

    t_ex = threading.Thread(target=_bg_extra, daemon=True)
    t_ex.start()
    assert extra_entered.wait(timeout=3.0)

    # Concurrent 2nd fetch_extra_courses rejected while 1st is in flight
    with pytest.raises(ValueError, match="đang có lượt tải thêm môn|Đang có lượt tải thêm môn"):
        st2.fetch_extra_courses(["IM1013"])

    # Logout while 1st extra fetch is in flight -> must NOT resurrect cookies on completion!
    st2.logout_mybk()
    extra_release.set()
    t_ex.join(timeout=3.0)
    assert res_box and res_box[0]["ok"] is False and res_box[0]["needs_login"] is True
    assert st2.mybk_storage_state is None


def test_invalid_ipv6_url_and_malformed_cookie_return_clean_status_no_500(tmp_path: Path) -> None:
    """M-WEB-2 & L-WEB-2: invalid IPv6 URLs return clean 400; malformed Cookie returns 200 (no CookieError 500)."""
    assert app_errors._safe_urlsplit("//[bad") is None
    assert app_errors._safe_urlsplit("http://[bad") is None
    assert app_errors._sanitize_error_path("//[bad") == "//[bad"

    server, _st = webapp.create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=True)
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. Raw GET/POST http://[bad -> clean 400 (never 500, never 0-byte drop);
        #    Raw GET //[bad -> clean 400 or 404 depending on stdlib slash normalization, never 500
        for verb, target, expected_codes in (
            ("GET", "http://[bad", ("400",)),
            ("POST", "http://[bad", ("400",)),
            ("GET", "//[bad", ("400", "404")),
        ):
            with socket.create_connection(("127.0.0.1", port), timeout=3.0) as sock:
                raw_req = (
                    f"{verb} {target} HTTP/1.1\r\n"
                    "Host: 127.0.0.1\r\n"
                    "Content-Length: 0\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
                sock.sendall(raw_req)
                chunks: list[bytes] = []
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
            reply = b"".join(chunks).decode("utf-8", errors="replace")
            assert reply, f"Empty reply on {verb} {target}"
            status_line = reply.splitlines()[0]
            assert any(code in status_line for code in expected_codes), (
                f"Expected {expected_codes} on {verb} {target}, got {reply!r}"
            )

        # 2. Malformed Cookie header (triggers CookieError in SimpleCookie.load) -> clean 200, no 500
        c_bad_cookie, _, _ = _http_call(
            "127.0.0.1",
            port,
            "GET",
            "/",
            headers={"Cookie": "foo(bar)=1; bad[cookie]=2"},
        )
        assert c_bad_cookie == 200
    finally:
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()


def test_ctdt_reset_restores_original_courses_and_interactive_mode_no_cross_account_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M-WEB-3: Resetting program_id='' restores _orig_courses when auto_prog is None; interactive scan never reuses empty-user cache."""
    # Part 1: Snapshot & restore _orig_courses on program reset
    st = app_state.AppState(root_dir=tmp_path, cloud_mode=True)
    orig_ws = _sample_workspace()
    st.load_workspace(orig_ws, save_cache=False)
    orig_codes = {c.code for c in orig_ws.courses}

    # Override to a real catalog CTĐT (replaces courses with ~40 CSE courses)
    st.set_workspace_program("cse__khoa_hoc_may_tinh__2024")
    assert st.workspace is not None
    assert len(st.workspace.courses) > len(orig_codes)

    # Reset back to auto-detect when auto_prog is None -> original scanned courses restored!
    monkeypatch.setattr(app_workspace_store, "match_program_for_workspace", lambda *_a, **_k: None)
    st.set_workspace_program("")
    assert st.workspace is not None
    assert st.workspace.program_id == ""
    assert {c.code for c in st.workspace.courses} == orig_codes

    # Part 2: Interactive mode (eff_user_norm == "") must NEVER cache or reuse _ctdt_tkb_cache
    seen_cached: list[Any] = []

    def _fake_interactive_scan(
        *,
        cached_ctdt_tkb: Any = None,
        ctdt_tkb_out: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> WorkspaceData:
        seen_cached.append(cached_ctdt_tkb)
        if ctdt_tkb_out is not None:
            ctdt_tkb_out["ctdt_data"] = {"courses": [{"code": "CO1005"}]}
            ctdt_tkb_out["tkb_data"] = {"rows": []}
        return _sample_workspace()

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fake_interactive_scan)
    st_local = app_state.AppState(root_dir=tmp_path, cloud_mode=False)
    st_local.start_scan(mode="interactive")
    assert _wait_scan_terminal(st_local) == "done"
    assert st_local._ctdt_tkb_cache is None

    st_local.start_scan(mode="interactive")
    assert _wait_scan_terminal(st_local) == "done"
    assert seen_cached == [None, None]


def test_static_assets_are_pre_session_and_explicitly_no_cache(tmp_path: Path) -> None:
    server, _st = webapp.create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        cloud_mode=True,
        monitor=MybkHealthMonitor(enabled=False),
        start_monitor=False,
    )
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        for path in ("/static/bkplan-dkmh-highlighter.user.js", "/static/styles.css"):
            status, headers, body = _http_call("127.0.0.1", port, "GET", path)
            assert status == 200
            assert body
            assert headers.get("cache-control") == "no-cache"
            assert "set-cookie" not in headers

        health_status, _, health_raw = _http_call("127.0.0.1", port, "GET", "/health")
        assert health_status == 200
        assert json.loads(health_raw.decode("utf-8"))["active_sessions"] == 0
    finally:
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()


def test_static_blocked_templates_case_insensitive_security_headers_and_empty_request_dto(
    tmp_path: Path,
) -> None:
    """L-WEB-1..4: Case-insensitive template block, X-Frame-Options/Referrer-Policy on / & /docs, EmptyRequest on clear & clusters.csv."""
    server, st = webapp.create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = int(server.server_address[1])
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # L-WEB-1: Case-insensitive block on /static/INDEX.HTML and /static/Error.html
        for path in ("/static/INDEX.HTML", "/static/Error.html", "/static/Index.Html"):
            c_blk, _, _ = _http_call("127.0.0.1", port, "GET", path)
            assert c_blk == 404, f"Expected 404 for {path}, got {c_blk}"

        # L-WEB-3: Security headers on GET /, /index.html, /docs, /docs/
        for doc_path in ("/", "/index.html", "/docs", "/docs/"):
            c_doc, h_doc, _ = _http_call("127.0.0.1", port, "GET", doc_path)
            assert c_doc == 200
            assert h_doc.get("x-frame-options") == "DENY", f"Missing X-Frame-Options on {doc_path}"
            assert h_doc.get("referrer-policy") == "no-referrer", (
                f"Missing Referrer-Policy on {doc_path}"
            )

        # L-WEB-4: EmptyRequest.model_validate rejects extra keys on /api/session/clear & /api/export/clusters.csv
        st.load_workspace(_sample_workspace(), save_cache=False)
        hdrs = {"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token}
        for ep in ("/api/session/clear", "/api/export/clusters.csv"):
            c_ex, _, _ = _http_call(
                "127.0.0.1",
                port,
                "POST",
                ep,
                headers=hdrs,
                body=json.dumps({"unexpected_key": 1}).encode("utf-8"),
            )
            assert c_ex == 400, f"Expected 400 for extra key on {ep}, got {c_ex}"
    finally:
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()

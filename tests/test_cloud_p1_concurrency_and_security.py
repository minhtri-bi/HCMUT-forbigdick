"""Regression & concurrency stress tests for W4.0 Cloud P1 hardening.

Covers:
1. Radar concurrency parity across 40 simultaneous sessions (both FifoScanQueue and scan_semaphore fallback).
2. Per-session + global SSE connection limiting and immediate monitor SSE reclaim on session eviction.
3. Unified Discord webhook delivery worker (reusing MybkHealthMonitor / monitor.py without duplicate threads).
4. HCMUT_TRUST_PROXY_HEADERS guard on X-Forwarded-For (anti-spoofing by default, enabled in Dockerfile).
"""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner import webapp
from hcmut_planner.app import radar_manager as radar_manager_mod
from hcmut_planner.app import state as app_state_mod
from hcmut_planner.app.queues import FifoScanQueue, SseConnectionLimiter
from hcmut_planner.app.state import AppState
from hcmut_planner.domain.models import (
    SeatAlertEvent,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk import discord_webhooks as discord_webhooks_mod
from hcmut_planner.mybk import seat_radar as seat_radar_mod
from hcmut_planner.mybk.monitor import (
    VN_TZ,
    MybkHealthMonitor,
    ProbeResult,
    enqueue_shared_discord_webhook,
)
from hcmut_planner.mybk.seat_radar import (
    EphemeralObserverPoller,
    SeatFeedHub,
    dispatch_radar_discord_alert,
)


def _make_radar_workspace() -> WorkspaceData:
    return WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        courses=(WorkspaceCourse(code="CO2039", name="Lập trình Nâng cao", credits=3),),
        sections=(
            WorkspaceSection(
                code="CO2039",
                group="L01",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
            ),
        ),
    )


def _open_cloud_session(host: str, port: int) -> tuple[str, str, str]:
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        conn.request("GET", "/")
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        sc = resp.getheader("Set-Cookie") or ""
        cookie_pair = sc.split(";", 1)[0].strip()
        sid = cookie_pair.split("=", 1)[1].strip() if "=" in cookie_pair else ""
        m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', body)
        csrf = m.group(1) if m else ""
        return sid, cookie_pair, csrf
    finally:
        conn.close()


def _http_req(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, raw
    finally:
        conn.close()


@pytest.mark.parametrize("mode", ["queue", "semaphore_fallback"])
def test_w40_radar_40_concurrent_sessions_never_exceed_max_concurrent_scans(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """40 simultaneous sessions calling radar refresh / group lookup never exceed max_concurrent=4."""
    max_scans = 4
    shared_queue = (
        FifoScanQueue(max_concurrent=max_scans, max_queued=48) if mode == "queue" else None
    )
    shared_sem = threading.Semaphore(max_scans)

    counter_lock = threading.Lock()
    in_flight = 0
    peak_in_flight = 0
    total_calls = 0

    def _fake_quick_fetch(ws: WorkspaceData, codes: list[str], **_kw: Any) -> WorkspaceData:
        nonlocal in_flight, peak_in_flight, total_calls
        with counter_lock:
            in_flight += 1
            total_calls += 1
            peak_in_flight = max(peak_in_flight, in_flight)
        try:
            time.sleep(0.03)
            if "EE2003" in codes:
                return ws.model_copy(
                    update={
                        "sections": (
                            *ws.sections,
                            WorkspaceSection(
                                code="EE2003",
                                group="L01",
                                registered=20,
                                capacity=50,
                                slots=(
                                    WorkspaceSlot(
                                        day=3, start=2, end=4, room="B1-101", campus="CS1"
                                    ),
                                ),
                            ),
                        )
                    }
                )
            return ws
        finally:
            with counter_lock:
                in_flight -= 1

    monkeypatch.setattr(radar_manager_mod, "quick_fetch_extra_courses_via_http", _fake_quick_fetch)

    ws = _make_radar_workspace()
    storage_state = {
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "CONCURRENCY_OK",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/dkmh",
                "expires": time.time() + 3600,
            }
        ],
        "origins": [],
    }
    hub = SeatFeedHub()
    states: list[AppState] = []
    for _ in range(40):
        st = AppState(
            root_dir=tmp_path,
            cloud_mode=True,
            scan_queue=shared_queue,
            scan_semaphore=shared_sem,
            seat_feed_hub=hub,
        )
        st.workspace = ws
        st.mybk_storage_state = storage_state
        st.radar_watch_active = True
        st.radar_watch_expires_mono = time.monotonic() + 1800.0
        states.append(st)

    barrier = threading.Barrier(40)
    results: list[dict[str, Any]] = []
    res_lock = threading.Lock()

    def _worker(idx: int) -> None:
        st = states[idx]
        barrier.wait(timeout=5.0)
        if idx % 2 == 0:
            out = st.trigger_personal_radar_refresh(["CO2039"])
        else:
            out = st.fetch_radar_course_groups("EE2003")
        with res_lock:
            results.append(out)

    threads = [threading.Thread(target=_worker, args=(i,), daemon=True) for i in range(40)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=15.0)

    assert len(results) == 40
    assert all(r.get("ok") is True for r in results), (
        f"Unexpected failures: {[r for r in results if not r.get('ok')][:3]}"
    )
    assert total_calls == 40
    assert 2 <= peak_in_flight <= max_scans


def test_w40_sse_per_session_cap_global_scaling_and_monitor_eviction_reclaim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SseConnectionLimiter scales to 80*3=240, caps 3/session, and eviction closes monitor SSE immediately."""
    # 1. Pure limiter unit proof: 80 sessions * 3 streams = 240; 4th per session rejected
    lim = SseConnectionLimiter(global_limit=240, per_owner_limit=3)
    for i in range(80):
        key = f"sid:s{i}"
        assert lim.acquire(key) is True
        assert lim.acquire(key) is True
        assert lim.acquire(key) is True
        assert lim.acquire(key) is False
    assert lim.stats()["active_total"] == 240
    assert lim.acquire("sid:s80") is False
    lim.release("sid:s0")
    assert lim.acquire("sid:s80") is True
    # Releasing an unknown/absent owner must be a safe no-op and never corrupt active_total
    before_stats = lim.stats()
    lim.release("sid:does_not_exist")
    assert lim.stats() == before_stats

    # 1b. Deterministic true LRU eviction even when monotonic() returns the exact same tick (Windows 15.6ms)
    from hcmut_planner.app.state import SessionManager

    monkeypatch.setattr(app_state_mod, "monotonic", lambda: 1000.0)
    evicted_log: list[str] = []
    sm = SessionManager(
        root_dir=tmp_path,
        cloud_mode=True,
        public_demo=False,
        max_sessions=2,
        on_evict=evicted_log.append,
    )
    s1, _st1, _ = sm.get_or_create(None)
    s2, _st2, _ = sm.get_or_create(None)
    # Touch s1 so s2 becomes the strictly older session despite identical monotonic() == 1000.0
    assert sm.get_existing(s1) is not None
    s3, _st3, _ = sm.get_or_create(None)
    assert s3 != s1 and s3 != s2
    assert evicted_log == [s2]
    assert sm.has_session(s1) is True and sm.has_session(s2) is False
    # Rotating s1 notifies on_evict with s1
    s4, _st4 = sm.rotate_session(s1)
    assert s4 != s1 and s1 in evicted_log
    monkeypatch.undo()

    # 2. Live HTTP server test: per-session 3 cap + immediate monitor SSE reclaim on eviction
    monkeypatch.setenv("HCMUT_MAX_SESSIONS", "2")
    monkeypatch.setenv("HCMUT_MAX_SSE_PER_SESSION", "3")
    monkeypatch.delenv("HCMUT_MAX_CONCURRENT_SSE", raising=False)

    mon = MybkHealthMonitor(
        enabled=True,
        probe_fn=lambda _url, _t: ProbeResult(True, 200, 100),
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
    open_conns: list[http.client.HTTPConnection] = []
    try:
        sid_a, cookie_a, _csrf_a = _open_cloud_session("127.0.0.1", port)
        sid_b, cookie_b, _csrf_b = _open_cloud_session("127.0.0.1", port)
        assert sid_a and sid_b and sid_a != sid_b

        def _open_sse(
            path: str, cookie: str
        ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            c.request("GET", path, headers={"Cookie": cookie})
            r = c.getresponse()
            assert r.status == 200
            first_line = r.fp.readline()
            assert first_line.startswith(b"event:")
            open_conns.append(c)
            return c, r

        # Session A opens 3 SSE streams (monitor x2 + radar x1) -> all 3 succeed
        _c1, resp_mon_a = _open_sse("/api/monitor/events", cookie_a)
        _open_sse("/api/monitor/events", cookie_a)
        _c3, resp_rad_a = _open_sse("/api/radar/events", cookie_a)

        # 4th SSE stream on Session A is rejected with 503 SSE_LIMIT
        st4, hdrs4, raw4 = _http_req(
            "127.0.0.1", port, "GET", "/api/monitor/events", headers={"Cookie": cookie_a}
        )
        assert st4 == 503
        assert int(hdrs4.get("retry-after", "0")) >= 1
        assert json.loads(raw4.decode("utf-8"))["code"] == "SSE_LIMIT"

        # Session B is unaffected by Session A hitting its per-session cap
        # Also touch Session B via /api/radar/events so Session A is strictly older before eviction
        _cb1, resp_mon_b = _open_sse("/api/monitor/events", cookie_b)
        _open_sse("/api/radar/events", cookie_b)

        # Open a 3rd cloud session -> evicts oldest idle Session A deterministically (even within 15.6ms Windows tick!)
        t0 = time.monotonic()
        _sid_c, _cookie_c, _csrf_c = _open_cloud_session("127.0.0.1", port)
        # Drain remaining data until EOF on BOTH Session A's monitor and radar SSE sockets
        remaining = resp_mon_a.read()
        remaining_rad = resp_rad_a.read()
        elapsed = time.monotonic() - t0
        assert elapsed < 2.5, f"Evicted session monitor SSE took too long to close: {elapsed:.2f}s"
        assert isinstance(remaining, bytes) and isinstance(remaining_rad, bytes)

        # Session B rotating via POST /api/session/clear must ALSO immediately close Session B's monitor SSE!
        t1 = time.monotonic()
        st_clr, _, _ = _http_req(
            "127.0.0.1",
            port,
            "POST",
            "/api/session/clear",
            headers={
                "Cookie": cookie_b,
                "Content-Type": "application/json",
                "X-CSRF-Token": _csrf_b,
            },
            body=b"{}",
        )
        assert st_clr == 200
        remaining_b = resp_mon_b.read()
        elapsed_b = time.monotonic() - t1
        assert elapsed_b < 2.5, (
            f"Rotated session monitor SSE took too long to close: {elapsed_b:.2f}s"
        )
        assert isinstance(remaining_b, bytes)
    finally:
        for c in open_conns:
            c.close()
        mon.stop()
        server.shutdown()
        th.join(timeout=3.0)
        server.server_close()


def test_w40_unified_discord_worker_reuses_monitor_delivery_without_duplicate_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """seat_radar has zero duplicate webhook worker threads and routes via monitor.py."""
    assert not hasattr(seat_radar_mod, "_webhook_queue")
    assert not hasattr(seat_radar_mod, "_webhook_worker_loop")
    assert not hasattr(seat_radar_mod, "_webhook_worker_started")

    delivered: list[tuple[str, str]] = []
    mon_done_ev = threading.Event()
    done_ev = threading.Event()

    def _spy_post(
        url: str, payload: dict[str, Any], timeout_sec: float = 8.0
    ) -> tuple[bool, int | None]:
        delivered.append((url, str(payload.get("username") or "")))
        if len(delivered) >= 2:
            mon_done_ev.set()
        if len(delivered) >= 3:
            done_ev.set()
        return True, 204

    monkeypatch.setattr(discord_webhooks_mod, "_post_discord_webhook_status", _spy_post)

    valid_wh = "https://discord.com/api/webhooks/123456789012345678/AbCdEfGhIjKlMnOpQrStUvWxYz"
    bad_wh = "https://evil.example/api/webhooks/1/secret"

    mon = MybkHealthMonitor(enabled=False)
    try:
        # 1. Observer pause notification routes through monitor's worker
        hub = SeatFeedHub()
        obs = EphemeralObserverPoller(hub, health_monitor=mon, operator_webhook_url=valid_wh)
        obs.inject_session(
            [{"name": "JSESSIONID", "value": "WH_TEST", "domain": "mybk.hcmut.edu.vn"}],
            start_thread=False,
        )
        obs.pause_and_wipe("HTTP 401 from MyBK", notify_operator=True)

        # 2. Radar seat alert routes through monitor's worker
        alert = SeatAlertEvent(
            alert_id="a1",
            kind="explicit_watch",
            course_code="CO2039",
            group="L01",
            registered=48,
            capacity=50,
            remaining=2,
            title_vi="CO2039 · L01 vừa mở 2 slot",
            detail_vi="Mở 2 slot",
            triggered_at="2026-12-10T10:00:00+07:00",
        )
        assert dispatch_radar_discord_alert(valid_wh, alert, health_monitor=mon) is True
        assert dispatch_radar_discord_alert(bad_wh, alert, health_monitor=mon) is False
        assert mon_done_ev.wait(timeout=3.0), f"Monitor worker did not drain 2 alerts: {delivered}"

        # 3. Shared fallback worker works when monitor is stopped/absent and rejects SSRF
        mon.stop()
        assert enqueue_shared_discord_webhook(bad_wh, {"content": "nope"}) is False
        assert enqueue_shared_discord_webhook(valid_wh, {"username": "Fallback"}) is True

        assert done_ev.wait(timeout=3.0), f"Expected 3 webhook deliveries, got {delivered}"
        assert len(delivered) == 3
    finally:
        mon.stop()


def test_w40_x_forwarded_for_trust_proxy_headers_guard_and_dockerfile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """X-Forwarded-For is ignored unless HCMUT_TRUST_PROXY_HEADERS=1; Dockerfile enables it."""
    dockerfile = (Path(__file__).resolve().parent.parent / "Dockerfile").read_text(encoding="utf-8")
    assert "HCMUT_TRUST_PROXY_HEADERS=1" in dockerfile

    admin_tok = "w40-super-secret-admin-token-123456"
    monkeypatch.setenv("BKPLAN_ADMIN_TOKEN", admin_tok)

    # Case 1: Default (HCMUT_TRUST_PROXY_HEADERS unset) -> rotating X-Forwarded-For CANNOT bypass rate limit!
    monkeypatch.delenv("HCMUT_TRUST_PROXY_HEADERS", raising=False)
    srv1, _st1 = webapp.create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=True, start_monitor=False
    )
    port1 = int(srv1.server_address[1])
    th1 = threading.Thread(target=srv1.serve_forever, daemon=True)
    th1.start()
    try:
        statuses1: list[int] = []
        for idx in range(15):
            code, _, _ = _http_req(
                "127.0.0.1",
                port1,
                "GET",
                "/api/admin/observer/status",
                headers={
                    "Authorization": "Bearer wrong-token",
                    "X-Forwarded-For": f"198.51.100.{idx + 1}",
                },
            )
            statuses1.append(code)
        assert 429 in statuses1, f"Expected 429 rate-limit despite spoofed XFF, got {statuses1}"
    finally:
        srv1.shutdown()
        th1.join(timeout=3.0)
        srv1.server_close()

    # Case 2: HCMUT_TRUST_PROXY_HEADERS=1 -> distinct proxied client IPs get separate buckets
    monkeypatch.setenv("HCMUT_TRUST_PROXY_HEADERS", "1")
    srv2, _st2 = webapp.create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=True, start_monitor=False
    )
    port2 = int(srv2.server_address[1])
    th2 = threading.Thread(target=srv2.serve_forever, daemon=True)
    th2.start()
    try:
        statuses2: list[int] = []
        for idx in range(15):
            code, _, _ = _http_req(
                "127.0.0.1",
                port2,
                "GET",
                "/api/admin/observer/status",
                headers={
                    "Authorization": "Bearer wrong-token",
                    "X-Forwarded-For": f"10.0.0.1, 203.0.113.{idx + 1}",
                },
            )
            statuses2.append(code)
        assert all(c == 401 for c in statuses2), (
            f"Expected trusted XFF separation (all 401), got {statuses2}"
        )
    finally:
        srv2.shutdown()
        th2.join(timeout=3.0)
        srv2.server_close()

"""Scan and solve queues, session caches, and monitor events."""

from __future__ import annotations

import json
import re
import threading
import time
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

import pytest
from hk262_scenarios import _sample_hk262_workspace

from hcmut_planner.app import queues as app_queues
from hcmut_planner.app import session_runner as app_session_runner
from hcmut_planner.app import state as app_state
from hcmut_planner.app import workspace_store as app_workspace_store
from hcmut_planner.app.server import create_server
from hcmut_planner.domain.models import InteractiveFilter, WorkspaceCourse, WorkspaceData
from hcmut_planner.mybk import http_client as mybk_http_client
from hcmut_planner.mybk.http_client import ScanProgress, clear_shared_dkmh_cache


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_session_manager_defaults_max_concurrent_scans_to_two(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Cloud SessionManager defaults to 2 concurrent pure-HTTP scans (Render Free 0.1 vCPU tuned)."""
    monkeypatch.delenv("HCMUT_MAX_CONCURRENT_SCANS", raising=False)
    monkeypatch.delenv("HCMUT_MAX_SCAN_QUEUE", raising=False)
    monkeypatch.delenv("HCMUT_MAX_SESSIONS", raising=False)
    mgr = app_state.SessionManager(root_dir=tmp_path, cloud_mode=True, public_demo=False)
    assert mgr.max_sessions == 40
    assert mgr.scan_queue.stats()["max_concurrent_scans"] == 2
    assert mgr.scan_queue.stats()["max_queued_scans"] == 24
    acquired = [mgr.scan_semaphore.acquire(blocking=False) for _ in range(3)]
    try:
        assert acquired == [True, True, False]
    finally:
        for ok in acquired:
            if ok:
                mgr.scan_semaphore.release()


def test_single_flight_ttl_cache_coalescing_isolation_empty_and_expiry():
    cache = mybk_http_client._SingleFlightTTLCache(max_entries=3)

    # 1. 10 concurrent threads on the same key -> exactly 1 upstream fetch
    calls = 0
    calls_lock = threading.Lock()
    entered = threading.Event()
    release = threading.Event()

    def _fetch_slow() -> list[dict[str, int]]:
        nonlocal calls
        with calls_lock:
            calls += 1
        entered.set()
        release.wait(timeout=3.0)
        return [{"group": 1, "seats": 35}]

    results: list[tuple[list[dict[str, int]], bool]] = []
    res_lock = threading.Lock()
    barrier = threading.Barrier(10)

    def _runner() -> None:
        barrier.wait(timeout=3.0)
        val, hit = cache.get_or_fetch(("course", "901", "CO2017"), _fetch_slow, ttl_seconds=10.0)
        # Mutate returned copy to verify deep-copy isolation across callers
        val[0]["seats"] = 999
        with res_lock:
            results.append((val, hit))

    threads = [threading.Thread(target=_runner) for _ in range(10)]
    for t in threads:
        t.start()
    assert entered.wait(timeout=3.0)
    time.sleep(0.05)
    release.set()
    for t in threads:
        t.join(timeout=5.0)

    assert calls == 1
    assert len(results) == 10
    assert sum(1 for _, hit in results if not hit) == 1
    assert sum(1 for _, hit in results if hit) == 9
    # Cached copy was NOT mutated by callers!
    val_after, hit_after = cache.get_or_fetch(
        ("course", "901", "CO2017"), lambda: [{"group": 99}], ttl_seconds=10.0
    )
    assert hit_after is True
    assert val_after == [{"group": 1, "seats": 35}]

    # 2. Empty [] and exceptions are NEVER cached
    empty_calls = 0

    def _fetch_empty() -> list[object]:
        nonlocal empty_calls
        empty_calls += 1
        return []

    v_e1, h_e1 = cache.get_or_fetch(("course", "901", "EMPTY1"), _fetch_empty, ttl_seconds=10.0)
    v_e2, h_e2 = cache.get_or_fetch(("course", "901", "EMPTY1"), _fetch_empty, ttl_seconds=10.0)
    assert (v_e1, h_e1) == ([], False)
    assert (v_e2, h_e2) == ([], False)
    assert empty_calls == 2

    err_calls = 0

    def _fetch_err() -> list[int]:
        nonlocal err_calls
        err_calls += 1
        if err_calls == 1:
            raise RuntimeError("transient upstream 502")
        return [42]

    with pytest.raises(RuntimeError, match="transient"):
        cache.get_or_fetch(("course", "901", "ERR1"), _fetch_err, ttl_seconds=10.0)
    v_ok, h_ok = cache.get_or_fetch(("course", "901", "ERR1"), _fetch_err, ttl_seconds=10.0)
    assert (v_ok, h_ok) == ([42], False)
    assert err_calls == 2

    # 3. TTL expiry refetches cleanly
    ttl_calls = 0

    def _fetch_short() -> list[int]:
        nonlocal ttl_calls
        ttl_calls += 1
        return [ttl_calls]

    v_t1, h_t1 = cache.get_or_fetch(("course", "901", "TTL1"), _fetch_short, ttl_seconds=0.05)
    assert (v_t1, h_t1) == ([1], False)
    time.sleep(0.08)
    v_t2, h_t2 = cache.get_or_fetch(("course", "901", "TTL1"), _fetch_short, ttl_seconds=0.05)
    assert (v_t2, h_t2) == ([2], False)
    assert ttl_calls == 2


def test_fifo_scan_queue_order_live_updates_and_http_503_queue_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):

    # --- Part A: Strict FIFO order + live position/total/ETA callbacks ---
    q = app_queues.FifoScanQueue(max_concurrent=1, max_queued=3, initial_ema_seconds=6.0)
    t0, p0, tot0, eta0 = q.reserve()
    assert (p0, tot0, eta0) == (0, 0, 0)
    assert t0.granted is True

    updates_1: list[tuple[int, int, int]] = []
    updates_2: list[tuple[int, int, int]] = []
    updates_3: list[tuple[int, int, int]] = []
    t1, p1, tot1, eta1 = q.reserve(on_queue_update=lambda p, t, e: updates_1.append((p, t, e)))
    assert (p1, tot1) == (1, 1) and eta1 >= 1
    t2, p2, tot2, eta2 = q.reserve(on_queue_update=lambda p, t, e: updates_2.append((p, t, e)))
    assert (p2, tot2) == (2, 2) and eta2 >= eta1
    t3, p3, tot3, eta3 = q.reserve(on_queue_update=lambda p, t, e: updates_3.append((p, t, e)))
    assert (p3, tot3) == (3, 3) and eta3 >= eta2
    # Waiter 1 received total shifts (1/2 then 1/3)
    assert any(u[0] == 1 and u[1] == 3 for u in updates_1)
    # 4th queued caller immediately hits QueueFullError
    with pytest.raises(app_queues.QueueFullError):
        q.reserve()

    order: list[int] = []
    order_lock = threading.Lock()
    done_ev = [threading.Event(), threading.Event(), threading.Event()]

    def _wait_worker(idx: int, ticket: Any) -> None:
        q.wait_for_slot(ticket)
        with order_lock:
            order.append(idx)
        done_ev[idx - 1].set()

    ws_threads = [
        threading.Thread(target=_wait_worker, args=(1, t1)),
        threading.Thread(target=_wait_worker, args=(2, t2)),
        threading.Thread(target=_wait_worker, args=(3, t3)),
    ]
    for th in ws_threads:
        th.start()
    time.sleep(0.05)

    q.release(t0)
    assert done_ev[0].wait(timeout=3.0)
    assert any(u[0] == 1 and u[1] == 2 for u in updates_2)
    q.release(t1)
    assert done_ev[1].wait(timeout=3.0)
    assert any(u[0] == 1 and u[1] == 1 for u in updates_3)
    q.release(t2)
    assert done_ev[2].wait(timeout=3.0)
    q.release(t3)
    for th in ws_threads:
        th.join(timeout=3.0)
    assert order == [1, 2, 3]

    # --- Part B: HTTP 503 with code="QUEUE_FULL" in cloud mode ---
    monkeypatch.setenv("HCMUT_MAX_CONCURRENT_SCANS", "1")
    monkeypatch.setenv("HCMUT_MAX_SCAN_QUEUE", "1")
    server, _ = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    scan_release = threading.Event()
    scan_entered = threading.Event()
    scans_started = threading.Event()
    scan_workers: list[threading.Thread] = []

    def _blocked_scan(**kwargs: Any) -> WorkspaceData:
        scan_workers.append(threading.current_thread())
        if len(scan_workers) == 2:
            scans_started.set()
        scan_entered.set()
        assert scan_release.wait(timeout=5.0)
        return _sample_hk262_workspace()

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _blocked_scan)

    try:
        clients = []
        csrfs = []
        for _ in range(3):
            jar = CookieJar()
            op = build_opener(HTTPCookieProcessor(jar))
            with op.open(f"{base}/") as resp:
                html = resp.read().decode("utf-8")
            m = re.search(r'name="csrf-token" content="([^"]+)"', html)
            assert m is not None
            clients.append(op)
            csrfs.append(m.group(1))

        def _post_scan(op: Any, csrf_tok: str) -> Any:
            return op.open(
                Request(
                    f"{base}/api/scan/start",
                    data=json.dumps(
                        {"mode": "credentials", "username": "u", "password": "p"}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf_tok},
                    method="POST",
                )
            )

        # User 1 acquires the 1 active slot
        with _post_scan(clients[0], csrfs[0]) as r0:
            assert r0.status == 202
        assert scan_entered.wait(timeout=3.0)

        # User 2 takes the 1 queued slot -> /api/scan/status exposes queue_position=1, queue_total=1
        with _post_scan(clients[1], csrfs[1]) as r1:
            assert r1.status == 202
        with clients[1].open(f"{base}/api/scan/status") as rs1:
            st1 = json.loads(rs1.read().decode("utf-8"))
        assert st1["stage"] == "queued"
        assert st1["queue_position"] == 1
        assert st1["queue_total"] == 1
        assert st1["queue_eta_seconds"] >= 1

        # User 3 exceeds max_queued=1 -> immediate HTTP 503 with code="QUEUE_FULL"
        with pytest.raises(HTTPError) as exc_503:
            _post_scan(clients[2], csrfs[2])
        assert exc_503.value.code == 503
        err_payload = json.loads(exc_503.value.read().decode("utf-8"))
        assert err_payload["code"] == "QUEUE_FULL"
        assert err_payload["error"]

        # The queue slot is released before solving. Drain both accepted scans
        # before the next test installs a process-wide solver probe.
        scan_release.set()
        assert scans_started.wait(timeout=5.0)
        for worker in scan_workers:
            worker.join(timeout=10.0)
            assert not worker.is_alive()
    finally:
        scan_release.set()
        server.shutdown()
        server.server_close()
        th.join(timeout=3.0)


def test_fifo_solve_gate_and_per_session_memoization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):

    # 1. FifoSolveGate(max_concurrent=1) keeps peak_active == 1 across concurrent callers
    gate = app_queues.FifoSolveGate(max_concurrent=1, timeout_seconds=5.0)
    active = 0
    peak_active = 0
    stat_lock = threading.Lock()
    barrier = threading.Barrier(6)

    def _worker() -> None:
        nonlocal active, peak_active
        barrier.wait(timeout=3.0)
        with gate.slot():
            with stat_lock:
                active += 1
                peak_active = max(peak_active, active)
            time.sleep(0.02)
            with stat_lock:
                active -= 1

    threads = [threading.Thread(target=_worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert peak_active == 1
    assert gate.stats()["active_solves"] == 0

    # 2. Per-session 4-entry LRU solve memo hits with 0 extra solve_interactive calls + deep copy safety
    solve_calls = 0
    orig_solve = app_workspace_store.solve_interactive

    def _counting_solve(ws: WorkspaceData, flt: InteractiveFilter, **kwargs: Any) -> dict[str, Any]:
        nonlocal solve_calls
        solve_calls += 1
        return orig_solve(ws, flt, **kwargs)

    monkeypatch.setattr(app_workspace_store, "solve_interactive", _counting_solve)

    st = app_state.AppState(root_dir=tmp_path, cloud_mode=True, solve_gate=gate)
    st.load_workspace(_sample_hk262_workspace(), save_cache=False)
    assert solve_calls == 1

    flt_a = InteractiveFilter(allowed_prefixes=("A",), max_workload=3)
    r1 = st.run_solve(flt_a)
    assert solve_calls == 2
    r1["status"] = "MUTATED_BY_CALLER"

    r2 = st.run_solve(flt_a)
    assert solve_calls == 2  # memo hit!
    assert r2["status"] != "MUTATED_BY_CALLER"

    # Loading a new workspace clears the memo cleanly
    st.load_workspace(_sample_hk262_workspace(), save_cache=False)
    assert solve_calls == 3
    st.run_solve(flt_a)
    assert solve_calls == 4


def test_health_capacity_stats_and_scan_status_queue_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HCMUT_MAX_CONCURRENT_SCANS", "2")
    monkeypatch.setenv("HCMUT_MAX_SCAN_QUEUE", "24")
    mybk_http_client._SHARED_DKMH_CACHE.get_or_fetch(
        ("course", "901", "CO2017"), lambda: ["dummy_section"], ttl_seconds=60.0
    )

    server, _ = create_server(host="0.0.0.0", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/health") as resp:
            assert resp.status == 200
            h = json.loads(resp.read().decode("utf-8"))
        assert h["status"] == "ok"
        assert h["active_scans"] == 0
        assert h["queued_scans"] == 0
        assert h["max_concurrent_scans"] == 2
        assert h["active_solves"] == 0
        assert h["dkmh_cache_entries"] == 1
        assert "student_name" not in h

        jar = CookieJar()
        op = build_opener(HTTPCookieProcessor(jar))
        with op.open(f"{base}/api/scan/status") as resp:
            ss = json.loads(resp.read().decode("utf-8"))
        assert ss["queue_position"] == 0
        assert ss["queue_total"] == 0
        assert ss["queue_eta_seconds"] == 0

        with op.open(f"{base}/api/state") as resp:
            st_json = json.loads(resp.read().decode("utf-8"))
        assert st_json["scan"]["queue_position"] == 0
        assert st_json["scan"]["queue_total"] == 0
        assert st_json["scan"]["queue_eta_seconds"] == 0
    finally:
        server.shutdown()
        server.server_close()


def test_webapp_queue_decoupled_before_solve_busy_slots_and_sse_events(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Verify FifoScanQueue releases before CP-SAT solve, custom_busy_slots applied, and SSE /api/scan/events streams."""
    solve_entered = threading.Event()
    solve_release = threading.Event()
    queue_active_during_solve: list[int] = []

    orig_solve = app_workspace_store.solve_interactive

    def _slow_solve(ws: WorkspaceData, flt: InteractiveFilter, **kwargs: Any) -> dict[str, Any]:
        if st.scan_queue is not None:
            queue_active_during_solve.append(st.scan_queue.stats()["active_scans"])
        solve_entered.set()
        solve_release.wait(timeout=5.0)
        return orig_solve(ws, flt, **kwargs)

    def _fast_scan(**kwargs: Any) -> WorkspaceData:
        cb = kwargs.get("progress_cb")
        if cb is not None:
            cb(
                ScanProgress(
                    stage="dkmh_sections",
                    percent=80,
                    message="Đang quét lớp...",
                    partial_failed_codes=["CO9999"],
                )
            )
        return _sample_hk262_workspace()

    monkeypatch.setattr(app_workspace_store, "solve_interactive", _slow_solve)
    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _fast_scan)

    server, st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    st.scan_queue = app_queues.FifoScanQueue(max_concurrent=1, max_queued=4)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        # 1. Idle SSE returns headers + immediate event: status JSON and closes cleanly
        with urlopen(f"{base}/api/scan/events", timeout=5) as resp_idle:
            ct = resp_idle.headers.get("Content-Type", "")
            xab = resp_idle.headers.get("X-Accel-Buffering", "")
            cc = resp_idle.headers.get("Cache-Control", "")
            body_idle = resp_idle.read().decode("utf-8")
        assert "text/event-stream" in ct
        assert xab == "no"
        assert "no-cache" in cc
        assert "event: status" in body_idle
        data_line = next(ln for ln in body_idle.splitlines() if ln.startswith("data: "))
        idle_ev = json.loads(data_line.removeprefix("data: "))
        assert idle_ev["scan"]["status"] == "idle"
        assert idle_ev["scan"]["partial_failed_codes"] == []

        # 2. Start scan with custom_busy_slots -> queue releases BEFORE CP-SAT solve!
        req_start = Request(
            f"{base}/api/scan/start",
            data=json.dumps(
                {
                    "mode": "credentials",
                    "username": "sv_sse",
                    "password": "pw_sse",
                    "custom_busy_slots": [{"day": 2, "start_period": 2, "end_period": 4}],
                }
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-CSRF-Token": st.csrf_token,
            },
            method="POST",
        )
        with urlopen(req_start, timeout=5) as resp_start:
            assert resp_start.status == 202

        assert solve_entered.wait(timeout=5.0)
        # Queue slot MUST already be released (active_scans == 0) while CP-SAT solve is running!
        assert queue_active_during_solve == [0]
        assert st.scan_queue.stats()["active_scans"] == 0

        # 3. Connect to SSE while solving, then release solve -> receives live solving + done events!
        sse_events: list[dict[str, Any]] = []

        def _consume_sse() -> None:
            with urlopen(f"{base}/api/scan/events", timeout=8) as resp_ev:
                assert "text/event-stream" in resp_ev.headers.get("Content-Type", "")
                assert resp_ev.headers.get("X-Accel-Buffering") == "no"
                for raw_ln in resp_ev:
                    ln = raw_ln.decode("utf-8").strip()
                    if ln.startswith("data: "):
                        sse_events.append(json.loads(ln.removeprefix("data: ")))

        sse_thread = threading.Thread(target=_consume_sse, daemon=True)
        sse_thread.start()
        time.sleep(0.08)
        solve_release.set()
        sse_thread.join(timeout=5.0)

        assert not sse_thread.is_alive()
        assert sse_events
        assert sse_events[-1]["scan"]["status"] == "done"
        assert sse_events[-1]["scan"]["partial_failed_codes"] == ["CO9999"]
        assert sse_events[-1]["has_workspace"] is True

        # 4. Verify custom_busy_slots from POST /api/scan/start was applied to initial InteractiveFilter!
        with st.lock:
            applied_busy = st.last_filter.custom_busy_slots
        assert len(applied_busy) == 1
        assert (applied_busy[0].day, applied_busy[0].start_period, applied_busy[0].end_period) == (
            2,
            2,
            4,
        )
    finally:
        solve_release.set()
        server.shutdown()
        th.join()
        server.server_close()


def test_mybk_monitor_health_states_and_challenge_backoff():
    """Verify all 5 MyBK monitor states (UP, SLOW, DKMH_OK_SSO_DOWN, DOWN, CHALLENGE) and backoff."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DEFAULT_PEAK_END,
        DEFAULT_PEAK_START,
        DKMH_PROBE_URL,
        VN_TZ,
        ProbeResult,
        classify_body,
        compute_next_interval_seconds,
        parse_vn_datetime,
        run_two_stage_probe,
    )

    assert classify_body("<html>cf-turnstile challenge</html>") == "CHALLENGE"
    assert classify_body("<html>503 Service Unavailable</html>") == "SERVER_ERROR"
    assert classify_body("<html>OK</html>") == "CLEAN"

    sso_loc = "https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action"

    # 1. UP (DKMH 302->SSO + SSO 200 <= 5000ms)
    ev_up = run_two_stage_probe(
        probe_fn=lambda url, _t: (
            ProbeResult(True, 302, 180, location=sso_loc)
            if url == DKMH_PROBE_URL
            else ProbeResult(True, 200, 240)
        )
    )
    assert ev_up.status == "UP"
    assert ev_up.latency_ms == 240
    assert ev_up.dkmh["ok"] is True and ev_up.sso["ok"] is True

    # 2. SLOW (both clean, max latency > 5000ms)
    ev_slow = run_two_stage_probe(
        probe_fn=lambda url, _t: (
            ProbeResult(True, 302, 5400, location=sso_loc)
            if url == DKMH_PROBE_URL
            else ProbeResult(True, 200, 420)
        )
    )
    assert ev_slow.status == "SLOW"
    assert ev_slow.latency_ms == 5400

    # 3. DKMH_OK_SSO_DOWN (DKMH clean 302, SSO 503)
    ev_sso_down = run_two_stage_probe(
        probe_fn=lambda url, _t: (
            ProbeResult(True, 302, 210, location=sso_loc)
            if url == DKMH_PROBE_URL
            else ProbeResult(True, 503, 900, body_class="SERVER_ERROR")
        )
    )
    assert ev_sso_down.status == "DKMH_OK_SSO_DOWN"
    assert ev_sso_down.dkmh["ok"] is True and ev_sso_down.sso["ok"] is False

    # 4. DOWN (DKMH timeout, 502, or maintenance redirect)
    ev_down_to = run_two_stage_probe(
        probe_fn=lambda _url, _t: ProbeResult(
            False, 0, 10000, body_class="ERROR", error="Timeout after 10s"
        )
    )
    assert ev_down_to.status == "DOWN"
    assert ev_down_to.dkmh["ok"] is False

    ev_down_maint = run_two_stage_probe(
        probe_fn=lambda _url, _t: ProbeResult(
            True, 302, 120, location="https://mybk.hcmut.edu.vn/maintenance.html"
        )
    )
    assert ev_down_maint.status == "DOWN"

    # 5. CHALLENGE (HTTP 429 or Turnstile signature) + exponential backoff capped at 240s
    ev_chal = run_two_stage_probe(
        probe_fn=lambda _url, _t: ProbeResult(True, 429, 150, body_class="CHALLENGE")
    )
    assert ev_chal.status == "CHALLENGE"

    p_start = parse_vn_datetime(DEFAULT_PEAK_START, DEFAULT_PEAK_START)
    p_end = parse_vn_datetime(DEFAULT_PEAK_END, DEFAULT_PEAK_END)
    now_peak = datetime(2026, 12, 8, 10, 5, 0, tzinfo=VN_TZ)
    d1, m1 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 1, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    d2, m2 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 2, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    d3, m3 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 3, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    d5, m5 = compute_next_interval_seconds(
        now_peak, "CHALLENGE", 5, peak_start=p_start, peak_end=p_end, rng=lambda lo, _hi: lo
    )
    assert (d1, m1) == (30.0, "backoff")
    assert (d2, m2) == (60.0, "backoff")
    assert (d3, m3) == (120.0, "backoff")
    assert (d5, m5) == (240.0, "backoff")


def test_mybk_monitor_utc7_schedule_cadence_and_peak_wake():
    """Verify baseline 120-180s clamped cleanly to 09:00:00+07:00 peak_start and peak 15-25s inside window."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DEFAULT_PEAK_END,
        DEFAULT_PEAK_START,
        VN_TZ,
        compute_next_interval_seconds,
        parse_vn_datetime,
    )

    p_start = parse_vn_datetime(DEFAULT_PEAK_START, DEFAULT_PEAK_START)
    p_end = parse_vn_datetime(DEFAULT_PEAK_END, DEFAULT_PEAK_END)

    # Far before peak -> baseline 120..180s
    d_early, m_early = compute_next_interval_seconds(
        datetime(2026, 12, 7, 23, 0, 0, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda lo, hi: (lo + hi) / 2.0,
    )
    assert m_early == "baseline" and 120.0 <= d_early <= 180.0

    # 45 seconds before peak_start (08:59:15+07:00) -> clamped to wake right at 09:00:00+07:00!
    d_clamp, m_clamp = compute_next_interval_seconds(
        datetime(2026, 12, 8, 8, 59, 15, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda _lo, hi: hi,
    )
    assert m_clamp == "baseline"
    assert d_clamp == pytest.approx(45.0)

    # Inside peak window (09:00..15/12 15:00) -> peak 15..25s (hard floor >= 10s)
    d_peak, m_peak = compute_next_interval_seconds(
        datetime(2026, 12, 8, 9, 0, 0, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda lo, hi: (lo + hi) / 2.0,
    )
    assert m_peak == "peak" and 15.0 <= d_peak <= 25.0

    # After peak_end -> baseline 120..180s
    d_after, m_after = compute_next_interval_seconds(
        datetime(2026, 12, 16, 10, 0, 0, tzinfo=VN_TZ),
        "UP",
        0,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda lo, _hi: lo,
    )
    assert m_after == "baseline" and d_after == 120.0


def test_mybk_monitor_check_now_cooldown_single_inflight_and_discord_antispam():
    """Verify 12s check-now cooldown, single-in-flight mutex, Discord transition-only anti-spam, zero secret leak."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DKMH_PROBE_URL,
        VN_TZ,
        ProbeResult,
    )
    from hcmut_planner.mybk.monitor import MybkHealthMonitor

    fake_mono = [100.0]
    probe_state = ["UP"]
    probe_entered = threading.Event()
    probe_release = threading.Event()
    block_probe = [False]
    probe_calls = [0]
    discord_sent: list[tuple[str, dict[str, Any]]] = []
    secret_hook = "https://discord.com/api/webhooks/123456789012345678/SecretTokenABC987654321"

    def _fake_probe(url: str, _timeout: float) -> ProbeResult:
        if url == DKMH_PROBE_URL:
            probe_calls[0] += 1
            if block_probe[0]:
                probe_entered.set()
                probe_release.wait(timeout=3.0)
            if probe_state[0] == "DOWN":
                return ProbeResult(False, 0, 10000, body_class="ERROR", error="Timeout")
            return ProbeResult(
                True,
                302,
                160,
                location="https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
            )
        return ProbeResult(True, 200, 190)

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        discord_webhook_url=secret_hook,
        discord_mention="@here",
        probe_fn=_fake_probe,
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: discord_sent.append((url, payload)) or True,
    )

    # 1. Initial check-now succeeds: INIT -> UP fires Discord WITH mention; zero webhook leak in snapshot!
    ok1, retry1, snap1 = mon.trigger_check_now()
    assert ok1 is True and retry1 == 0
    assert snap1["status"] == "UP"
    assert snap1["discord_configured"] is True
    assert "SecretTokenABC" not in json.dumps(snap1)
    assert len(discord_sent) == 1
    assert discord_sent[0][1].get("content") == "@here"

    # 2. Immediate repeat within 12s cooldown is rejected cleanly without running a probe
    fake_mono[0] += 5.0
    ok2, retry2, _snap2 = mon.trigger_check_now()
    assert ok2 is False and retry2 == 7
    assert probe_calls[0] == 1

    # 3. After 12s, UP -> UP does NOT spam Discord!
    fake_mono[0] += 10.0
    ok3, retry3, _snap3 = mon.trigger_check_now()
    assert ok3 is True and retry3 == 0
    assert probe_calls[0] == 2
    assert len(discord_sent) == 1  # Anti-spam: no duplicate UP embed!

    # 4. Transition UP -> DOWN sends Discord WITHOUT mention; DOWN -> UP recovery sends WITH mention!
    fake_mono[0] += 15.0
    probe_state[0] = "DOWN"
    ok4, _, snap4 = mon.trigger_check_now()
    assert ok4 is True and snap4["status"] == "DOWN"
    assert len(discord_sent) == 2
    assert "content" not in discord_sent[1][1]

    fake_mono[0] += 15.0
    probe_state[0] = "UP"
    ok5, _, snap5 = mon.trigger_check_now()
    assert ok5 is True and snap5["status"] == "UP"
    assert len(discord_sent) == 3
    assert discord_sent[2][1].get("content") == "@here"

    # 5. Concurrent single-in-flight protection: 2nd caller while 1st is blocked coalesces cleanly!
    fake_mono[0] += 15.0
    block_probe[0] = True
    t1_res: list[tuple[bool, int]] = []

    def _run_t1() -> None:
        a, r, _ = mon.trigger_check_now()
        t1_res.append((a, r))

    t1 = threading.Thread(target=_run_t1, daemon=True)
    t1.start()
    assert probe_entered.wait(timeout=2.0)
    ok_conc, retry_conc, snap_conc = mon.trigger_check_now()
    assert ok_conc is False and retry_conc >= 1
    assert snap_conc["probe_in_flight"] is True
    probe_release.set()
    t1.join(timeout=2.0)
    assert t1_res == [(True, 0)]


def test_webapp_monitor_http_status_check_now_and_sse_events(tmp_path: Path):
    """Verify GET /api/monitor/status, POST /api/monitor/check-now, and SSE GET /api/monitor/events."""
    from datetime import datetime

    from hcmut_planner.mybk.health_prober import (
        DKMH_PROBE_URL,
        VN_TZ,
        ProbeResult,
    )
    from hcmut_planner.mybk.monitor import MybkHealthMonitor

    secret_hook = "https://discord.com/api/webhooks/999888777666555444/SuperSecretTokenXYZ"

    def _fast_probe(url: str, _t: float) -> ProbeResult:
        if url == DKMH_PROBE_URL:
            return ProbeResult(
                True,
                302,
                210,
                location="https://sso.hcmut.edu.vn/cas/login?service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action",
            )
        return ProbeResult(True, 200, 185)

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        discord_webhook_url=secret_hook,
        probe_fn=_fast_probe,
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        discord_sender=lambda _u, _p: True,
    )

    server, st = create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        monitor=mon,
        start_monitor=False,
    )
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        # 1. GET /api/monitor/status (public, no-store, zero secret leak)
        with urlopen(f"{base}/api/monitor/status", timeout=5) as resp:
            assert resp.status == 200
            assert "no-store" in (resp.headers.get("Cache-Control") or "")
            raw_text = resp.read().decode("utf-8")
        assert "SuperSecretTokenXYZ" not in raw_text
        data_st = json.loads(raw_text)
        assert data_st["ok"] is True
        assert data_st["monitor"]["status"] == "INIT"
        assert data_st["monitor"]["discord_configured"] is True

        # 2. POST /api/monitor/check-now triggers immediate check; repeat hits 12s cooldown
        req_check = Request(
            f"{base}/api/monitor/check-now",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req_check, timeout=5) as resp:
            assert resp.status == 200
            d1 = json.loads(resp.read().decode("utf-8"))
        assert d1["ok"] is True and d1["accepted"] is True and d1["retry_after_s"] == 0
        assert d1["monitor"]["status"] == "UP"
        assert d1["monitor"]["latency_ms"] == 210
        assert len(d1["monitor"]["history"]) == 1

        req_check2 = Request(
            f"{base}/api/monitor/check-now",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-CSRF-Token": st.csrf_token},
            method="POST",
        )
        with urlopen(req_check2, timeout=5) as resp:
            d2 = json.loads(resp.read().decode("utf-8"))
        assert d2["ok"] is True and d2["accepted"] is False and d2["retry_after_s"] >= 1

        # 3. GET /api/monitor/events returns SSE headers + immediate event: monitor JSON payload
        with urlopen(f"{base}/api/monitor/events", timeout=5) as resp_ev:
            assert resp_ev.status == 200
            assert "text/event-stream" in (resp_ev.headers.get("Content-Type") or "")
            assert resp_ev.headers.get("X-Accel-Buffering") == "no"
            assert "no-cache" in (resp_ev.headers.get("Cache-Control") or "")
            sse_body = resp_ev.read().decode("utf-8")
        assert "event: monitor" in sse_body
        data_line = next(ln for ln in sse_body.splitlines() if ln.startswith("data: "))
        ev_payload = json.loads(data_line.removeprefix("data: "))
        assert ev_payload["status"] == "UP"
        assert "SuperSecretTokenXYZ" not in sse_body
    finally:
        mon.stop()
        server.shutdown()
        th.join()
        server.server_close()


def test_webapp_per_session_ctdt_tkb_ram_cache_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Per-session CTĐT/TKB RAM cache reuses on warm rescan for same user and invalidates on logout or user switch."""
    seen_cached_args: list[object] = []

    def _stub_scan(**kwargs: Any) -> WorkspaceData:
        seen_cached_args.append(kwargs.get("cached_ctdt_tkb"))
        out_box = kwargs.get("ctdt_tkb_out")
        if isinstance(out_box, dict) and kwargs.get("cached_ctdt_tkb") is None:
            out_box["ctdt_data"] = {
                "courses": {"CO2017": WorkspaceCourse(code="CO2017", name="OS", credits=3)},
                "grades": {},
            }
            out_box["tkb_data"] = {
                "tkb_rows": [],
                "active": [],
                "active_term": "HK261",
                "active_courses": {},
            }
            out_box["diag_note"] = "fresh"
        sess_out = kwargs.get("session_out")
        if isinstance(sess_out, dict):
            sess_out["cookies"] = [{"name": "JSESSIONID", "value": "sid_1"}]
            sess_out["origins"] = []
        return _sample_hk262_workspace()

    monkeypatch.setattr(app_session_runner, "scan_mybk_readonly", _stub_scan)

    st = app_state.AppState(root_dir=tmp_path)

    def _wait_done() -> None:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            with st.lock:
                if st.scan_status in {"done", "error"}:
                    assert st.scan_status == "done", st.scan_error
                    return
            time.sleep(0.02)
        raise AssertionError("scan did not finish in time")

    # 1. Cold credentials scan for alice -> cache miss, populates private per-session RAM cache
    st.start_scan(mode="credentials", username="alice@hcmut.edu.vn", password="pw")
    _wait_done()
    assert seen_cached_args[-1] is None

    # 2. Warm session rescan for same user -> cache HIT!
    st.start_scan(mode="session")
    _wait_done()
    assert seen_cached_args[-1] is not None

    # 3. Switch user to bob -> cache invalidated immediately!
    st.start_scan(mode="credentials", username="bob", password="pw")
    _wait_done()
    assert seen_cached_args[-1] is None

    # 4. Logout clears private RAM cache
    st.logout_mybk()
    st.start_scan(mode="credentials", username="bob", password="pw")
    _wait_done()
    assert seen_cached_args[-1] is None


def test_health_prober_parse_vn_datetime_delegates_and_keeps_fallback() -> None:
    from datetime import timedelta

    from hcmut_planner.mybk import health_prober

    dt_off = health_prober.parse_vn_datetime(
        "2026-12-08T10:00:00+09:00", "2026-12-08T09:00:00+07:00"
    )
    assert (dt_off.hour, dt_off.minute) == (8, 0)
    assert dt_off.utcoffset() == timedelta(hours=7)

    dt_vn = health_prober.parse_vn_datetime("bad", "08/12/2026 09:15")
    assert (dt_vn.day, dt_vn.month, dt_vn.hour, dt_vn.minute) == (8, 12, 9, 15)

    dt_def = health_prober.parse_vn_datetime("bad", "also-bad")
    assert dt_def.utcoffset() == timedelta(hours=7)

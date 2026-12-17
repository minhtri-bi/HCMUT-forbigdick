"""Security, fault-injection, anti-flap, coalescing, admin-gate & live SSE tests for BK Seat Radar."""

from __future__ import annotations

import http.client
import json
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner.app.server import create_server
from hcmut_planner.app.state import AppState, SessionManager
from hcmut_planner.domain.models import (
    PublicSectionSeat,
    SeatAlertEvent,
    SeatSnapshotEvent,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.seat_radar import (
    EphemeralObserverPoller,
    ObserverTransientError,
    SeatFeedHub,
    _build_cookie_header,
    _ObserverHttpClient,
    _parse_raw_cookie_input,
    build_radar_discord_embed,
)
from hcmut_planner.mybk.security import (
    OBSERVER_ALLOWED_DKMH_POST,
    is_allowed_observer_request,
)


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FakeHealthMonitor:
    def __init__(self, status: str = "UP") -> None:
        self.status = status

    def get_snapshot(self) -> dict[str, Any]:
        return {"status": self.status}


def _valid_observer_cookies() -> list[dict[str, Any]]:
    return [
        {
            "name": "JSESSIONID",
            "value": "SECRET_OBS_COOKIE_VALUE_DO_NOT_LEAK",
            "domain": "mybk.hcmut.edu.vn",
            "path": "/dkmh",
            "expires": time.time() + 7200,
        }
    ]


def _sample_dkmh_sections_html(code: str, group: str, reg: int, cap: int) -> str:
    return f"""
    <table class="gridTable">
      <tbody>
        <tr>
          <td>{group}</td>
          <td>{reg}/{cap}</td>
          <td>Tiếng Việt</td>
          <td></td>
          <td></td>
          <td></td>
          <td></td>
          <td>Đăng ký</td>
        </tr>
        <tr>
          <td colspan="8">
            <table>
              <tr>
                <td>Thứ 2</td>
                <td>2-4</td>
                <td>H6-101</td>
                <td>CS2</td>
                <td>12345</td>
                <td>12345</td>
              </tr>
            </table>
          </td>
        </tr>
      </tbody>
    </table>
    """


def test_observer_strict_3_action_allowlist_blocks_all_pii_and_write_routes():
    """Zero-PII / Zero-Mutation Proof: ONLY the 3 public POST DKMH actions pass."""
    assert len(OBSERVER_ALLOWED_DKMH_POST) == 3

    allowed_urls = [
        "https://mybk.hcmut.edu.vn/dkmh/getDanhSachDotDK.action",
        "https://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action",
        "https://mybk.hcmut.edu.vn/dkmh/getThongTinNhomLopMonHoc.action",
    ]
    for url in allowed_urls:
        assert is_allowed_observer_request("POST", url) is True
        # GET is strictly forbidden even on the 3 allowed URLs
        assert is_allowed_observer_request("GET", url) is False

    blocked_urls = [
        # PII & student personal endpoints
        "https://mybk.hcmut.edu.vn/api/v1/student/get-student-info",
        "https://mybk.hcmut.edu.vn/api/share/ket-qua-hoc-tap/view",
        "https://mybk.hcmut.edu.vn/dkmh/getKetQuaDangKy.action",
        "https://mybk.hcmut.edu.vn/dkmh/ketQuaDangKyView.action",
        "https://mybk.hcmut.edu.vn/dkmh/getLichDangKy.action",
        "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action",
        "https://mybk.hcmut.edu.vn/app/he-thong/thong-tin",
        "https://sso.hcmut.edu.vn/cas/login",
        # Mutation / write endpoints
        "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHoc.action",
        "https://mybk.hcmut.edu.vn/dkmh/huyDangKy.action",
        "https://mybk.hcmut.edu.vn/dkmh/chonMonHoc.action",
        "https://mybk.hcmut.edu.vn/dkmh/hieuChinhNhomLop.action",
        "https://mybk.hcmut.edu.vn/dkmh/xoaMonHoc.action",
        "https://mybk.hcmut.edu.vn/dkmh/saveDangKy.action",
        # Path traversal, scheme downgrade, wrong host
        "https://mybk.hcmut.edu.vn/dkmh/getDanhSachDotDK.action/../getKetQuaDangKy.action",
        "http://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action",
        "https://evil.example/dkmh/searchMonHocDangKy.action",
    ]
    client = _ObserverHttpClient()
    hub = SeatFeedHub()
    called = False

    def _never_called(url: str, form: dict[str, str], cookie: str) -> tuple[int, str, str, float]:
        nonlocal called
        called = True
        return 200, "", "", 0.1

    poller = EphemeralObserverPoller(hub, fetch_fn=_never_called)
    for url in blocked_urls:
        assert is_allowed_observer_request("POST", url) is False, f"Should block {url}"
        with pytest.raises(PermissionError):
            client.post_dkmh(url, {}, "JSESSIONID=abc")
        with pytest.raises(PermissionError):
            poller._do_post(url, {}, "JSESSIONID=abc")
    assert called is False, "Upstream fetch must NEVER be called for blocked URLs"


@pytest.mark.parametrize(
    ("label", "resp_tuple"),
    [
        ("http_401", (401, "", "Unauthorized", 0.2)),
        ("http_403", (403, "", "Forbidden", 0.2)),
        ("http_429", (429, "", "Too Many Requests", 0.2)),
        ("sso_302", (302, "https://sso.hcmut.edu.vn/cas/login", "", 0.2)),
        (
            "sso_html",
            (
                200,
                "",
                '<html><form action="https://sso.hcmut.edu.vn/cas/login"><input name="execution"></form></html>',
                0.2,
            ),
        ),
        (
            "challenge",
            (200, "", "<html>Attention Required! Cloudflare Just a moment...</html>", 0.2),
        ),
        ("overload", (200, "", "<html>Hệ thống đang quá tải, vui lòng thử lại sau</html>", 0.2)),
    ],
)
def test_observer_circuit_breaker_wipes_ram_cookies_on_kick_signatures(
    label: str,
    resp_tuple: tuple[int, str, str, float],
):
    """Auto-Wipe Proof: Every kick/challenge/overload immediately wipes RAM cookies and PAUSES."""
    clock = _FakeClock()
    hub = SeatFeedHub(clock=clock)
    hub.register_session("s1", ["CO2039"])

    poller = EphemeralObserverPoller(
        hub,
        clock=clock,
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=lambda _u, _f, _c: resp_tuple,
    )
    poller.inject_session(
        _valid_observer_cookies(), ttl_seconds=3600, dot_id="999", start_thread=False
    )
    assert poller.has_active_cookies() is True

    published = poller.poll_once()
    assert published == 0
    assert poller.has_active_cookies() is False, f"Cookies not wiped on {label}"
    snap = poller.status_snapshot()
    assert snap["state"] == "PAUSED"
    assert snap["has_session"] is False
    assert snap["ttl_remaining_seconds"] == 0
    # Ensure raw cookie secret NEVER leaks into status JSON or public status
    assert "SECRET_OBS_COOKIE_VALUE_DO_NOT_LEAK" not in json.dumps(snap)
    assert "SECRET_OBS_COOKIE_VALUE_DO_NOT_LEAK" not in json.dumps(poller.public_status())


def test_observer_ttl_expiry_and_stop_wipe_cookies():
    clock = _FakeClock(start=5000.0)
    hub = SeatFeedHub(clock=clock)
    hub.register_session("s1", ["CO2039"])
    poller = EphemeralObserverPoller(hub, clock=clock, sleep_fn=lambda _s: None)
    # TTL > 4h is clamped to 4h (14400s)
    snap0 = poller.inject_session(
        _valid_observer_cookies(), ttl_seconds=999_999, dot_id="999", start_thread=False
    )
    assert snap0["ttl_remaining_seconds"] <= 4 * 3600
    assert poller.has_active_cookies() is True

    # Advance past TTL -> poll_once wipes immediately without making any request
    clock.advance(4 * 3600 + 5)
    assert poller.poll_once() == 0
    assert poller.has_active_cookies() is False
    assert poller.status_snapshot()["state"] == "PAUSED"

    # Re-inject & explicit stop() -> wipes and transitions to OFF
    poller.inject_session(
        _valid_observer_cookies(), ttl_seconds=600, dot_id="999", start_thread=False
    )
    assert poller.has_active_cookies() is True
    poller.stop()
    assert poller.has_active_cookies() is False
    assert poller.status_snapshot()["state"] == "OFF"


def test_observer_coalescing_100_subscribers_crowd_skip_health_pause_and_backoff():
    """Coalescing + Crowd-Fresh Skip + HealthMonitor Pause + Exponential Backoff Proof."""
    clock = _FakeClock(start=1000.0)
    hub = SeatFeedHub(clock=clock)
    health = _FakeHealthMonitor(status="UP")

    # 100 concurrent sessions all watching CO2039 -> MUST coalesce into 1 hot-pool entry
    for i in range(100):
        hub.register_session(f"sess_{i}", ["CO2039"])

    pool = hub.get_hot_pool(max_courses=25, crowd_fresh_seconds=35.0)
    assert len(pool) == 1
    assert pool[0][0] == "CO2039"
    assert pool[0][1] == 100

    # Crowd-fresh skip: publish Crowd data -> hot pool skips CO2039 (0 observer requests!)
    hub.publish_public_sections(
        dot_id="999",
        term="HK262",
        course_code="CO2039",
        sections=(
            PublicSectionSeat(course_code="CO2039", group="L01", registered=49, capacity=50),
        ),
        source="crowd",
    )
    assert hub.get_hot_pool(max_courses=25, crowd_fresh_seconds=35.0) == []

    # Advance 40s (> 35s crowd-fresh window) -> CO2039 becomes stale again
    clock.advance(40.0)
    assert len(hub.get_hot_pool(max_courses=25, crowd_fresh_seconds=35.0)) == 1

    calls: list[str] = []

    def _mock_fetch(url: str, form: dict[str, str], _cookie: str) -> tuple[int, str, str, float]:
        calls.append(url)
        if url.endswith("/dkmh/home.action"):
            return 200, "", "<html><body>DKMH Home</body></html>", 0.1
        if url.endswith("searchMonHocDangKy.action"):
            return (
                200,
                "",
                '<tr id="monHoc12345" onclick="getThongTinNhomLopMonHoc(this, 12345)"><td>CO2039</td><td>Lập trình Nâng cao</td><td>3</td></tr>',
                0.2,
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return 200, "", _sample_dkmh_sections_html("CO2039", "L01", 48, 50), 0.2
        return 500, "", "err", 0.2

    poller = EphemeralObserverPoller(
        hub,
        health_monitor=health,  # type: ignore[arg-type]
        clock=clock,
        min_spacing_seconds=0.05,
        crowd_fresh_seconds=35.0,
        sleep_fn=lambda _s: None,
        fetch_fn=_mock_fetch,
    )
    poller.inject_session(
        _valid_observer_cookies(), ttl_seconds=3600, dot_id="999", start_thread=False
    )

    # HealthMonitor DOWN -> 0 requests sent
    health.status = "DOWN"
    assert poller.poll_once() == 0
    assert calls == []

    # HealthMonitor CHALLENGE -> 0 requests sent
    health.status = "CHALLENGE"
    assert poller.poll_once() == 0
    assert calls == []

    # HealthMonitor UP -> exactly 1 home prime + 1 search + 1 sections request for all 100 subscribers!
    health.status = "UP"
    assert poller.poll_once() == 1
    assert len(calls) == 3
    assert calls[0].endswith("/dkmh/home.action")
    assert calls[1].endswith("searchMonHocDangKy.action")
    assert calls[2].endswith("getThongTinNhomLopMonHoc.action")
    snap_obs = hub.cache.get("CO2039", dot_id="999")
    assert snap_obs is not None
    assert snap_obs.source == "observer"
    assert snap_obs.sections[0].registered == 48 and snap_obs.sections[0].capacity == 50

    # Subsequent poll after staleness skips home prime & search (1 sections request only)
    clock.advance(45.0)
    calls.clear()
    assert poller.poll_once() == 1
    assert len(calls) == 1
    assert calls[0].endswith("getThongTinNhomLopMonHoc.action")

    # Verify exponential backoff on 503 (15s -> 60s -> 240s)
    clock.advance(50.0)
    calls.clear()

    def _fail_503(u: str, _f: dict[str, str], _c: str) -> tuple[int, str, str, float]:
        calls.append(u)
        return 503, "", "Service Unavailable", 0.3

    poller._custom_fetch = _fail_503
    assert poller.poll_once() == 0
    assert poller.status_snapshot()["state"] == "BACKOFF"
    # During 15s backoff window, poll_once makes 0 calls
    clock.advance(10.0)
    assert poller.poll_once() == 0
    assert len(calls) == 1  # only the initial failing call
    # After 15s elapses, next failure advances backoff to 60s
    clock.advance(10.0)
    assert poller.poll_once() == 0
    assert len(calls) == 2
    clock.advance(45.0)  # Still inside 60s backoff
    assert poller.poll_once() == 0
    assert len(calls) == 2


def test_anti_flap_hysteresis_steady_open_and_hourly_cap():
    """Anti-Flap Proof: 50->49->50->49 fires ONCE; steady-open fires ONCE; hourly cap holds."""
    clock = _FakeClock(start=2000.0)
    hub = SeatFeedHub(clock=clock)

    # 50/50 -> 49/50 (t=2000): fires alert #1
    assert (
        hub.should_emit_alert("s1", "CO2039", "L01", cooldown_seconds=180, max_alerts_per_hour=2)
        is True
    )
    # 49/50 -> 50/50 (t=2010): closed
    clock.advance(10.0)
    hub.record_group_closed("s1", "CO2039", "L01")
    # 50/50 -> 49/50 (t=2020, still within 180s cooldown): MUST NOT spam
    clock.advance(10.0)
    assert (
        hub.should_emit_alert("s1", "CO2039", "L01", cooldown_seconds=180, max_alerts_per_hour=2)
        is False
    )

    # After cooldown (t=2200) and after it had closed -> re-opening fires alert #2
    clock.advance(180.0)
    assert (
        hub.should_emit_alert("s1", "CO2039", "L01", cooldown_seconds=180, max_alerts_per_hour=2)
        is True
    )

    # Steady-open even after another 300s (WITHOUT closing) -> MUST NOT duplicate
    clock.advance(300.0)
    assert (
        hub.should_emit_alert("s1", "CO2039", "L01", cooldown_seconds=180, max_alerts_per_hour=2)
        is False
    )

    # Hourly cap (max_alerts_per_hour=2 already reached) blocks even a brand-new course!
    assert (
        hub.should_emit_alert("s1", "CO2013", "L02", cooldown_seconds=180, max_alerts_per_hour=2)
        is False
    )


def test_discord_embed_zero_pii_and_ssrf_webhook_rejection(tmp_path: Path):
    """Discord embed contains zero PII/tokens and webhook validator blocks non-Discord SSRF URLs."""
    alert = SeatAlertEvent(
        alert_id="rub_abc123",
        kind="rubric_upgrade",
        course_code="CO2039",
        course_name="Lập trình Nâng cao",
        group="A01_A02",
        registered=49,
        capacity=50,
        remaining=1,
        source="crowd",
        triggered_at="2026-12-09T10:30:00+07:00",
        title_vi="Nâng điểm +4.2đ: CO2039 A01_A02 mở 1 suất",
        detail_vi="81.0đ → 85.2đ (+4.2đ)",
        base_score=81.0,
        new_score=85.2,
        score_delta=4.2,
        top_pillar_label="Quỹ trống tuần",
    )
    payload = build_radar_discord_embed(alert)
    raw = json.dumps(payload, ensure_ascii=False)
    assert "CO2039" in raw and "+4.2đ" in raw
    assert "JSESSIONID" not in raw and "CASTGC" not in raw

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    try:
        for bad_url in (
            "http://169.254.169.254/latest/meta-data/",
            "https://evil.example/api/webhooks/123456/abcdef",
            "http://127.0.0.1:8080/api/webhooks/123456/abcdef",
        ):
            with pytest.raises(ValueError):
                state.set_radar_webhook(bad_url, send_test=False)
    finally:
        server.server_close()


def test_admin_observer_hardening_and_zero_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Admin observer routes: 404 when unconfigured/short, 401 bad Bearer, 429 after 5/min, 0 cloud sessions."""
    monkeypatch.delenv("BKPLAN_ADMIN_TOKEN", raising=False)
    server, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _req(
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            hdrs = dict(headers or {})
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_hdrs, json.loads(raw.decode("utf-8"))
        finally:
            conn.close()

    try:
        # 1. Unset token -> 404 on status, session, stop (and zero Set-Cookie)
        for m, p, b in (
            ("GET", "/api/admin/observer/status", None),
            ("POST", "/api/admin/observer/session", {"cookies": _valid_observer_cookies()}),
            ("POST", "/api/admin/observer/stop", {}),
        ):
            st, hdrs, _ = _req(m, p, b)
            assert st == 404
            assert "set-cookie" not in hdrs

        # 2. Short token (< 32 chars) -> still 404
        monkeypatch.setenv("BKPLAN_ADMIN_TOKEN", "too-short-token")
        st_short, _, _ = _req("GET", "/api/admin/observer/status")
        assert st_short == 404

        # 3. Valid >= 32-char token
        token = "A" * 40
        monkeypatch.setenv("BKPLAN_ADMIN_TOKEN", token)
        # Hit 1: Wrong Bearer -> 401
        st_401, hdrs_401, _ = _req(
            "GET", "/api/admin/observer/status", headers={"Authorization": "Bearer wrong"}
        )
        assert st_401 == 401
        assert "set-cookie" not in hdrs_401

        # Hit 2: Valid Bearer status -> 200
        st_200, hdrs_200, data_200 = _req(
            "GET", "/api/admin/observer/status", headers={"Authorization": f"Bearer {token}"}
        )
        assert st_200 == 200
        assert "set-cookie" not in hdrs_200
        assert data_200["observer"]["state"] == "OFF"

        # Hit 3: Inject ephemeral cookie -> 200, zero cookie secret in response
        st_inj, _, data_inj = _req(
            "POST",
            "/api/admin/observer/session",
            body={"cookies": _valid_observer_cookies(), "ttl_seconds": 1800, "dot_id": "999"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert st_inj == 200
        assert data_inj["observer"]["has_session"] is True
        assert "SECRET_OBS_COOKIE_VALUE_DO_NOT_LEAK" not in json.dumps(data_inj)

        # Hit 4: Stop observer -> 200, wiped
        st_stop, _, data_stop = _req(
            "POST",
            "/api/admin/observer/stop",
            body={},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert st_stop == 200
        assert data_stop["observer"]["state"] == "OFF"
        assert data_stop["observer"]["has_session"] is False

        # Hit 5: One more status (5th hit allowed)
        st_5, _, _ = _req(
            "GET", "/api/admin/observer/status", headers={"Authorization": f"Bearer {token}"}
        )
        assert st_5 == 200

        # Hit 6 within 60s -> 429 RATE_LIMITED with Retry-After!
        st_6, hdrs_6, _ = _req(
            "GET", "/api/admin/observer/status", headers={"Authorization": f"Bearer {token}"}
        )
        assert st_6 == 429
        assert int(hdrs_6.get("retry-after", "0")) >= 1

        # Confirm 0 cloud sessions were ever allocated by any admin call!
        st_h, _, data_h = _req("GET", "/health")
        assert st_h == 200
        assert data_h["active_sessions"] == 0
    finally:
        server.shutdown()
        server.server_close()


def test_end_to_end_radar_http_api_and_live_sse_delivery(tmp_path: Path):
    """Live HTTP + SSE Proof: discover, add watch, enable smart radar, receive SSE seat_alert (prioritizing rubric_upgrade)."""
    ws = WorkspaceData(
        term="HK262",
        earned_credits=60,
        gpa_4=3.1,
        gpa_10=7.8,
        target_semester=5,
        courses=(
            WorkspaceCourse(
                code="CO2941",
                name="Môn A",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2942",
                name="Môn B",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2943",
                name="Môn C",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2944",
                name="Môn D",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
            WorkspaceCourse(
                code="CO2945",
                name="Môn E",
                credits=3,
                groups=("C",),
                mandatory_term=5,
                is_mandatory=True,
            ),
        ),
        sections=(
            WorkspaceSection(
                code="CO2941",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-101", campus="CS2", weeks=(1, 3, 5)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2942",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=6, start=7, end=9, room="B4-201", campus="CS1", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2942",
                group="L02",
                registered=50,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="H6-102", campus="CS2", weeks=(2, 4, 6)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2943",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="H6-103", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2944",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=4, start=2, end=4, room="H6-104", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2945",
                group="L01",
                registered=30,
                capacity=60,
                slots=(
                    WorkspaceSlot(
                        day=5, start=2, end=4, room="H6-105", campus="CS2", weeks=(1, 2, 3, 4)
                    ),
                ),
            ),
        ),
    )

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws, save_cache=False)
    state.run_solve(
        state.last_filter.model_copy(
            update={
                "min_credits": 15,
                "max_credits": 18,
                "rank_mode": "free_days",
                "exclude_full": True,
                "allowed_prefixes": ("L",),
            }
        )
    )
    port = server.server_address[1]
    csrf = state.csrf_token
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _call(method: str, path: str, body: dict[str, Any] | None = None):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            hdrs = {"X-CSRF-Token": csrf}
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    try:
        # 1. Discover opportunities via HTTP
        st_d, _, raw_d = _call(
            "POST",
            "/api/radar/discover",
            {
                "baseline_rank": 1,
                "min_score_gain": 0.5,
                "focus_pillar": "any",
                "max_opportunities": 5,
            },
        )
        assert st_d == 200
        disc = json.loads(raw_d.decode("utf-8"))
        assert any(
            o["target_code"] == "CO2942" and o["target_group"] == "L02"
            for o in disc["opportunities"]
        )

        # 2. Add explicit rule AND enable smart radar for CO2942 L02
        st_add, _, raw_add = _call(
            "POST",
            "/api/radar/watch/add",
            {
                "course_code": "CO2942",
                "target_group": "L02",
                "min_seats": 1,
                "fit_current_schedule": True,
            },
        )
        assert st_add == 200
        rule_id = json.loads(raw_add.decode("utf-8"))["rule"]["rule_id"]

        st_sm, _, _ = _call(
            "POST",
            "/api/radar/smart",
            {"enabled": True, "min_score_gain": 0.5, "focus_pillar": "any", "baseline_rank": 1},
        )
        assert st_sm == 200

        # 3. HEAD /api/radar/events returns 200 text/event-stream immediately
        st_head, hdrs_head, raw_head = _call("HEAD", "/api/radar/events")
        assert st_head == 200
        assert "text/event-stream" in hdrs_head.get("content-type", "")
        assert raw_head == b""

        # 4. Open real SSE stream and publish a Crowd seat-open event for CO2942 L02
        sse_conn = HTTPConnection("127.0.0.1", port, timeout=5)
        sse_conn.request("GET", "/api/radar/events")
        sse_resp = sse_conn.getresponse()
        assert sse_resp.status == 200

        # Read initial snapshot event
        init_lines: list[str] = []
        while True:
            line = sse_resp.fp.readline().decode("utf-8")
            init_lines.append(line)
            if line == "\n":
                break
        assert any(ln.startswith("event: snapshot") for ln in init_lines)

        # Publish seat open on SeatFeedHub -> triggers in-RAM evaluation & wakes SSE!
        assert state.seat_feed_hub is not None
        state.seat_feed_hub.publish_public_sections(
            dot_id="DOT1",
            term="HK262",
            course_code="CO2942",
            sections=(
                PublicSectionSeat(
                    course_code="CO2942",
                    group="L01",
                    registered=30,
                    capacity=60,
                    slots=(
                        WorkspaceSlot(
                            day=6, start=7, end=9, room="B4-201", campus="CS1", weeks=(1, 2, 3, 4)
                        ),
                    ),
                ),
                PublicSectionSeat(
                    course_code="CO2942",
                    group="L02",
                    registered=49,
                    capacity=50,
                    slots=(
                        WorkspaceSlot(
                            day=2, start=2, end=4, room="H6-102", campus="CS2", weeks=(2, 4, 6)
                        ),
                    ),
                ),
            ),
            source="crowd",
        )

        # Read pushed seat_alert event from SSE
        alert_lines: list[str] = []
        while True:
            line = sse_resp.fp.readline().decode("utf-8")
            alert_lines.append(line)
            if line == "\n":
                break
        sse_conn.close()

        assert any(ln.startswith("event: seat_alert") for ln in alert_lines)
        data_line = next(ln for ln in alert_lines if ln.startswith("data: "))
        pushed_alert = json.loads(data_line[6:])
        # Because both Mode A & Mode B matched CO2942 L02, richer rubric_upgrade wins deduplication!
        assert pushed_alert["kind"] == "rubric_upgrade"
        assert pushed_alert["course_code"] == "CO2942"
        assert pushed_alert["group"] == "L02"
        assert pushed_alert["remaining"] == 1
        assert pushed_alert["score_delta"] >= 0.5

        # 5. Clear alerts & remove rule
        st_clr, _, raw_clr = _call("POST", "/api/radar/alerts/clear", {})
        assert st_clr == 200
        assert json.loads(raw_clr.decode("utf-8"))["radar"]["alerts"] == []

        st_rm, _, raw_rm = _call("POST", "/api/radar/watch/remove", {"rule_id": rule_id})
        assert st_rm == 200
        assert json.loads(raw_rm.decode("utf-8"))["removed"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_cloud_radar_state_peek_does_not_allocate_session_or_cookie(tmp_path: Path):
    """Cloud DoS defense: GET /api/radar/state must peek only (0 Set-Cookie, 0 cloud sessions)."""
    server, _state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=True)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/radar/state")
        resp = conn.getresponse()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        body = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 200
        assert "set-cookie" not in hdrs
        assert body["ok"] is True
        assert body["radar"]["explicit_rules"] == []
        assert body["radar"]["has_live_session"] is False

        conn2 = HTTPConnection("127.0.0.1", port, timeout=5)
        conn2.request("GET", "/health")
        h_resp = conn2.getresponse()
        h_body = json.loads(h_resp.read().decode("utf-8"))
        conn2.close()
        assert h_resp.status == 200
        assert h_body["active_sessions"] == 0
    finally:
        server.shutdown()
        server.server_close()


def test_observer_cookie_crlf_rejected_and_http_exception_survives_background_thread():
    """Header-injection cookies are rejected; RemoteDisconnected triggers BACKOFF without killing thread."""
    assert _parse_raw_cookie_input("JSESSIONID=abc\r\nX-Injected: evil") == []
    assert (
        _build_cookie_header(
            [{"name": "JSESSIONID", "value": "abc\r\nX-Evil: 1", "domain": "mybk.hcmut.edu.vn"}]
        )
        == ""
    )

    hub = SeatFeedHub()
    hub.register_session("s1", ["CO2039"])

    called = threading.Event()

    def _drop_conn(_url: str, _form: dict[str, str], _cookie: str):
        called.set()
        raise http.client.RemoteDisconnected("peer reset")

    obs = EphemeralObserverPoller(hub, min_spacing_seconds=0.05, fetch_fn=_drop_conn)
    with pytest.raises(ValueError):
        obs.inject_session("JSESSIONID=abc\r\nX-Injected: evil", start_thread=False)

    obs.inject_session(
        [{"name": "JSESSIONID", "value": "VALID_VAL", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="DOT1",
        start_thread=True,
    )
    try:
        assert called.wait(timeout=2.0)
        time.sleep(0.15)
        snap = obs.status_snapshot()
        assert snap["state"] == "BACKOFF"
        assert obs._thread is not None and obs._thread.is_alive()
    finally:
        obs.stop()
    assert obs.status_snapshot()["state"] == "OFF"


def test_observer_concurrent_stop_and_reinject_generation_guards():
    """In-flight errors from superseded sessions cannot overwrite OFF or wipe newly injected cookies."""
    hub = SeatFeedHub()
    hub.register_session("s1", ["CO2039"])

    # Case 1: Transient error returning after stop() must NOT overwrite OFF with BACKOFF
    entered1 = threading.Event()
    release1 = threading.Event()

    def _slow_transient(_url: str, _form: dict[str, str], _cookie: str):
        entered1.set()
        release1.wait(2.0)
        raise ObserverTransientError("late timeout after stop")

    obs1 = EphemeralObserverPoller(hub, min_spacing_seconds=0.05, fetch_fn=_slow_transient)
    obs1.inject_session(
        [{"name": "JSESSIONID", "value": "G1", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="DOT1",
        start_thread=False,
    )
    t1 = threading.Thread(target=obs1.poll_once, daemon=True)
    t1.start()
    assert entered1.wait(2.0)
    obs1.stop()
    assert obs1.status_snapshot()["state"] == "OFF"
    release1.set()
    t1.join(2.0)
    assert obs1.status_snapshot()["state"] == "OFF"

    # Case 2: Stale 401 from gen #1 returning after inject_session(gen #2) must NOT wipe gen #2
    entered2 = threading.Event()
    release2 = threading.Event()

    def _stale_401(_url: str, _form: dict[str, str], cookie: str):
        if "GEN1" in cookie:
            entered2.set()
            release2.wait(2.0)
            return 401, "", "Unauthorized", 0.05
        return 200, "", "", 0.05

    obs2 = EphemeralObserverPoller(hub, min_spacing_seconds=0.05, fetch_fn=_stale_401)
    obs2.inject_session(
        [{"name": "JSESSIONID", "value": "GEN1", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="DOT1",
        start_thread=False,
    )
    t2 = threading.Thread(target=obs2.poll_once, daemon=True)
    t2.start()
    assert entered2.wait(2.0)
    obs2.inject_session(
        [{"name": "JSESSIONID", "value": "GEN2_FRESH", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="DOT1",
        start_thread=False,
    )
    release2.set()
    t2.join(2.0)
    snap2 = obs2.status_snapshot()
    assert snap2["state"] == "ACTIVE"
    assert snap2["has_session"] is True
    assert obs2.has_active_cookies() is True

    # Case 3: Real background thread hitting 401 wipes cookies and transitions to PAUSED
    revoked_seen = threading.Event()

    def _live_401(_url: str, _form: dict[str, str], _cookie: str):
        revoked_seen.set()
        return 401, "", "Unauthorized", 0.02

    obs3 = EphemeralObserverPoller(hub, min_spacing_seconds=0.05, fetch_fn=_live_401)
    obs3.inject_session(
        [{"name": "JSESSIONID", "value": "LIVE_401", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="DOT1",
        start_thread=True,
    )
    try:
        assert revoked_seen.wait(2.0)
        time.sleep(0.15)
        snap3 = obs3.status_snapshot()
        assert snap3["state"] == "PAUSED"
        assert snap3["has_session"] is False
        assert obs3.has_active_cookies() is False
    finally:
        obs3.stop()


def test_personal_radar_refresh_http_cooldown_single_publish_and_webhook_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """HTTP Proof: POST /api/radar/refresh 1x/30s 429, zero double-publish, cookie refresh & webhook rate/cooldown."""
    import hcmut_planner.app.radar_manager as radar_manager_mod
    import hcmut_planner.app.state as app_state_mod

    fake_now = [2000.0]
    monkeypatch.setattr(radar_manager_mod, "monotonic", lambda: fake_now[0])
    monkeypatch.setattr(app_state_mod, "monotonic", lambda: fake_now[0])

    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="262_D1",
        earned_credits=60,
        gpa_4=3.0,
        gpa_10=7.5,
        target_semester=4,
        courses=(WorkspaceCourse(code="CO2039", name="AP", credits=3),),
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

    open_sec = WorkspaceSection(
        code="CO2039",
        group="L01",
        registered=49,
        capacity=50,
        slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
    )

    def _fake_fetch(
        cur_ws: WorkspaceData,
        codes: list[str],
        *,
        storage_state: Any = None,
        target_dot_hint: str = "",
        session_out: dict[str, Any] | None = None,
        mybk_health: str = "",
        on_public_seats: Any = None,
    ) -> WorkspaceData:
        _ = (storage_state, target_dot_hint, mybk_health)
        if session_out is not None:
            session_out["cookies"] = [
                {"name": "JSESSIONID", "value": "REFRESHED_COOKIE", "domain": "mybk.hcmut.edu.vn"}
            ]
        if on_public_seats is not None:
            on_public_seats("DOT99", cur_ws.term, "CO2039", (open_sec,))
        return cur_ws.model_copy(update={"sections": (open_sec,)})

    monkeypatch.setattr(radar_manager_mod, "quick_fetch_extra_courses_via_http", _fake_fetch)
    monkeypatch.setattr(radar_manager_mod, "send_radar_discord_alert", lambda _u, _a: True)

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws, save_cache=False)
    state.mybk_storage_state = {
        "cookies": [{"name": "JSESSIONID", "value": "OLD_COOKIE", "domain": "mybk.hcmut.edu.vn"}]
    }
    state.add_radar_rule(course_code="CO2039", target_group="L01", fit_current_schedule=False)

    port = server.server_address[1]
    csrf = state.csrf_token
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _post(path: str, body: dict[str, Any]):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(
                "POST",
                path,
                body=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            )
            resp = conn.getresponse()
            return (
                resp.status,
                {k.lower(): v for k, v in resp.getheaders()},
                json.loads(resp.read()),
            )
        finally:
            conn.close()

    try:
        # 1. First personal refresh succeeds, refreshes cookie, publishes EXACTLY ONCE to SeatFeedHub
        st1, _, data1 = _post("/api/radar/refresh", {"codes": ["CO2039"]})
        assert st1 == 200
        assert data1["ok"] is True
        assert data1["refreshed_codes"] == ["CO2039"]
        assert state.mybk_storage_state is not None
        assert state.mybk_storage_state["cookies"][0]["value"] == "REFRESHED_COOKIE"
        assert state.seat_feed_hub is not None
        assert state.seat_feed_hub.cache.stats()["total_ingests"] == 1
        assert len(data1["radar"]["alerts"]) == 1

        # 2. Immediate second refresh -> 429 RATE_LIMITED with Retry-After!
        st2, hdrs2, data2 = _post("/api/radar/refresh", {"codes": ["CO2039"]})
        assert st2 == 429
        assert data2["rate_limited"] is True
        assert int(hdrs2.get("retry-after", "0")) >= 1

        # 3. Webhook send_test cooldown: 1st succeeds, immediate 2nd throttles test_sent=False
        wh_url = (
            "https://discord.com/api/webhooks/123456789012345678/abcdefghijklmnopqrstuvwxyz123456"
        )
        stw1, _, dw1 = _post("/api/radar/webhook", {"webhook_url": wh_url, "send_test": True})
        assert stw1 == 200 and dw1["test_sent"] is True and dw1["retry_after_s"] == 0

        stw2, _, dw2 = _post("/api/radar/webhook", {"webhook_url": wh_url, "send_test": True})
        assert stw2 == 200 and dw2["test_sent"] is False and dw2["retry_after_s"] >= 1
    finally:
        server.shutdown()
        server.server_close()


def test_session_manager_reset_hysteresis_min_seats_and_solve_sync(tmp_path: Path):
    """Session reset cleans up SeatFeedHub & closes SSE; min_seats>1 hysteresis & run_solve sync work."""
    now_t = [100.0]
    hub = SeatFeedHub(clock=lambda: now_t[0])
    sm = SessionManager(root_dir=tmp_path, public_demo=False, cloud_mode=True)
    sm.seat_feed_hub = hub
    sid, st1, _ = sm.get_or_create(None)
    st1.add_radar_rule(course_code="CO2039")
    assert hub.subscriber_stats()["active_sessions"] == 1
    sm.reset_session(sid)
    assert hub.subscriber_stats()["active_sessions"] == 0
    assert st1.is_radar_closed() is True

    # Hysteresis with min_seats=2: 2 (alerts) -> 1 (drops below threshold) -> +250s -> 2 (re-alerts!)
    st2 = AppState(root_dir=tmp_path, seat_feed_hub=hub)
    ws = WorkspaceData(
        term="HK262",
        # A free-day tradeoff is an upgrade only with known curriculum progress.
        program_id="cse__khoa_hoc_may_tinh__2024",
        earned_credits=60,
        gpa_4=3.0,
        gpa_10=7.5,
        target_semester=4,
        courses=(
            WorkspaceCourse(code="CO2039", name="AP", credits=3),
            WorkspaceCourse(code="CO2003", name="DSA", credits=4),
        ),
        sections=(
            WorkspaceSection(
                code="CO2003",
                group="L01",
                registered=20,
                capacity=60,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="CO2039",
                group="L01",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-102", campus="CS2"),),
            ),
        ),
    )
    st2.load_workspace(ws, save_cache=False)
    st2.add_radar_rule(
        course_code="CO2039", target_group="L01", min_seats=2, fit_current_schedule=False
    )

    def _pub(rem: int):
        return st2.on_seat_snapshot_event(
            SeatSnapshotEvent(
                dot_id="D1",
                term="HK262",
                course_code="CO2039",
                source="crowd",
                sections=(
                    PublicSectionSeat(
                        course_code="CO2039",
                        group="L01",
                        registered=50 - rem,
                        capacity=50,
                        slots=(WorkspaceSlot(day=3, start=2, end=4, room="H6-102", campus="CS2"),),
                    ),
                ),
            )
        )

    assert len(_pub(2)) == 1
    now_t[0] += 10.0
    assert len(_pub(1)) == 0
    now_t[0] += 20.0  # Still inside 180s cooldown
    assert len(_pub(2)) == 0
    now_t[0] += 200.0  # Past 180s cooldown after dipping below min_seats
    assert len(_pub(2)) == 1

    # run_solve() changing rank_mode clears stale opportunities when smart radar is disabled
    st2.run_solve(
        st2.last_filter.model_copy(
            update={"min_credits": 4, "max_credits": 12, "allowed_prefixes": ("L",)}
        )
    )
    disc = st2.discover_radar_opportunities(min_score_gain=0.5)
    assert len(disc["opportunities"]) >= 1
    st2.run_solve(st2.last_filter.model_copy(update={"rank_mode": "free_days"}))
    assert st2.radar_opportunities == []

    # When smart radar is enabled, run_solve() automatically refreshes opportunities & SeatFeedHub
    st2.update_radar_smart_config(
        enabled=True,
        min_score_gain=0.5,
        focus_pillar="any",
        baseline_rank=1,
        cooldown_seconds=180,
        max_alerts_per_hour=12,
    )
    assert len(st2.radar_opportunities) >= 1
    st2.run_solve(st2.last_filter.model_copy(update={"rank_mode": "balanced"}))
    assert len(st2.radar_opportunities) >= 1
    assert hub.subscriber_stats()["unique_watched_courses"] >= 1


def test_radar_session_watch_lifecycle_bounds_expiry_crowd_skip_and_auth_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """User-configurable logged-in MyBK session watcher: bounds, Crowd-fresh skip, workspace sync, expiry & 401/429 pause."""
    from urllib.error import HTTPError

    import hcmut_planner.app.radar_manager as radar_manager_mod
    import hcmut_planner.app.state as app_state_mod

    fake_now = [5000.0]
    monkeypatch.setattr(radar_manager_mod, "monotonic", lambda: fake_now[0])
    monkeypatch.setattr(app_state_mod, "monotonic", lambda: fake_now[0])

    # Multi-faculty workspace: CSE (CO2039), EEE (EE2003), Mechanical (ME2001)
    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="262_D1",
        earned_credits=60,
        gpa_4=3.1,
        gpa_10=7.8,
        target_semester=4,
        courses=(
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3),
            WorkspaceCourse(code="EE2003", name="Mạch điện tử", credits=3),
            WorkspaceCourse(code="ME2001", name="Cơ học kỹ thuật", credits=3),
        ),
        sections=(
            WorkspaceSection(
                code="CO2039",
                group="L01",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=40,
                capacity=40,
                slots=(WorkspaceSlot(day=3, start=2, end=4, room="B1-202", campus="CS1"),),
            ),
            WorkspaceSection(
                code="ME2001",
                group="L01",
                registered=45,
                capacity=45,
                slots=(WorkspaceSlot(day=4, start=7, end=9, room="C4-101", campus="CS1"),),
            ),
        ),
    )

    fetch_calls: list[list[str]] = []
    fetch_mode = ["ok"]

    def _fake_fetch(
        cur_ws: WorkspaceData,
        codes: list[str],
        *,
        storage_state: Any = None,
        target_dot_hint: str = "",
        session_out: dict[str, Any] | None = None,
        mybk_health: str = "",
        on_public_seats: Any = None,
    ) -> WorkspaceData:
        _ = (storage_state, target_dot_hint, mybk_health)
        fetch_calls.append(list(codes))
        if fetch_mode[0] == "401":
            raise HTTPError(
                "https://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action",
                401,
                "Unauthorized",
                hdrs=None,  # type: ignore[arg-type]
                fp=None,
            )
        if fetch_mode[0] == "429":
            raise HTTPError(
                "https://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action",
                429,
                "Too Many Requests",
                hdrs=None,  # type: ignore[arg-type]
                fp=None,
            )
        if session_out is not None:
            session_out["cookies"] = [
                {"name": "JSESSIONID", "value": "LIVE_USER_SESSION", "domain": "mybk.hcmut.edu.vn"}
            ]
        new_secs = []
        for s in cur_ws.sections:
            if s.code in codes:
                updated = s.model_copy(update={"registered": max(0, (s.capacity or 50) - 2)})
                new_secs.append(updated)
                if on_public_seats is not None:
                    on_public_seats("DOT262", cur_ws.term, s.code, (updated,))
            else:
                new_secs.append(s)
        return cur_ws.model_copy(update={"sections": tuple(new_secs)})

    monkeypatch.setattr(radar_manager_mod, "quick_fetch_extra_courses_via_http", _fake_fetch)

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.seat_feed_hub = SeatFeedHub(clock=lambda: fake_now[0])
    state.load_workspace(ws, save_cache=False)
    state.add_radar_rule(course_code="CO2039", fit_current_schedule=False)
    state.add_radar_rule(course_code="EE2003", fit_current_schedule=False)
    state.add_radar_rule(course_code="ME2001", fit_current_schedule=False)

    port = server.server_address[1]
    csrf = state.csrf_token
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _post(path: str, body: dict[str, Any]):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(
                "POST",
                path,
                body=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            )
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    try:
        # 1. Without logged-in MyBK session -> needs_login=True
        st_no_login, d_no_login = _post(
            "/api/radar/session-watch",
            {"active": True, "max_duration_minutes": 30, "interval_seconds": 35},
        )
        assert st_no_login == 200
        assert d_no_login["ok"] is False and d_no_login["needs_login"] is True
        assert d_no_login["radar"]["session_watch"]["active"] is False

        # 2. Out-of-range duration/interval rejected by Pydantic schema (400)
        st_bad_dur, _ = _post(
            "/api/radar/session-watch",
            {"active": True, "max_duration_minutes": 999, "interval_seconds": 35},
        )
        assert st_bad_dur == 400
        st_bad_int, _ = _post(
            "/api/radar/session-watch",
            {"active": True, "max_duration_minutes": 30, "interval_seconds": 10},
        )
        assert st_bad_int == 400

        # 3. Log in user session & enable 15-minute auto-watch (30s interval)
        state.mybk_storage_state = {
            "cookies": [
                {"name": "JSESSIONID", "value": "USER_COOKIE_V1", "domain": "mybk.hcmut.edu.vn"}
            ]
        }
        st_on, d_on = _post(
            "/api/radar/session-watch",
            {"active": True, "max_duration_minutes": 15, "interval_seconds": 30},
        )
        assert st_on == 200 and d_on["ok"] is True
        sw = d_on["radar"]["session_watch"]
        assert sw["active"] is True
        assert sw["max_duration_minutes"] == 15
        assert sw["interval_seconds"] == 30
        assert 890 <= sw["remaining_seconds"] <= 900
        assert sw["expires_at"] is not None

        # 4. Crowd-fresh <= 20s skip on automatic tick (codes=[]): CO2039 fresh, EE2003/ME2001 stale
        state.seat_feed_hub.publish_public_sections(
            dot_id="DOT262",
            term="HK262",
            course_code="CO2039",
            sections=(
                PublicSectionSeat(
                    course_code="CO2039",
                    group="L01",
                    registered=49,
                    capacity=50,
                    slots=(WorkspaceSlot(day=2, start=2, end=4, room="H6-101", campus="CS2"),),
                ),
            ),
            source="crowd",
        )
        fake_now[0] += 5.0
        st_auto, d_auto = _post("/api/radar/refresh", {"codes": []})
        assert st_auto == 200 and d_auto["ok"] is True
        assert d_auto["crowd_reused_codes"] == ["CO2039"]
        assert set(d_auto["refreshed_codes"]) == {"EE2003", "ME2001"}
        assert len(fetch_calls) == 1 and "CO2039" not in fetch_calls[0]
        # Workspace sections synchronized in RAM with live MyBK counts!
        assert state.workspace is not None
        ws_by_code = {s.code: s for s in state.workspace.sections}
        assert ws_by_code["EE2003"].registered == 38
        assert ws_by_code["ME2001"].registered == 43
        assert d_auto["radar"]["session_watch"]["polls_completed"] == 1

        # 5. If ALL watched courses are Crowd-fresh <= 20s -> 0 upstream MyBK requests!
        fake_now[0] += 35.0
        for code in ("CO2039", "EE2003", "ME2001"):
            state.seat_feed_hub.publish_public_sections(
                dot_id="DOT262",
                term="HK262",
                course_code=code,
                sections=(
                    PublicSectionSeat(course_code=code, group="L01", registered=39, capacity=40),
                ),
                source="crowd",
            )
        st_skip_all, d_skip_all = _post("/api/radar/refresh", {"codes": []})
        assert st_skip_all == 200 and d_skip_all["ok"] is True
        assert d_skip_all["refreshed_codes"] == []
        assert set(d_skip_all["crowd_reused_codes"]) == {"CO2039", "EE2003", "ME2001"}
        assert len(fetch_calls) == 1  # Still only 1 upstream call!

        # 6. Upstream 401 auto-pauses session_watch safely with paused_reason
        fake_now[0] += 35.0
        fetch_mode[0] = "401"
        st_401, d_401 = _post("/api/radar/refresh", {"codes": ["CO2039"]})
        assert st_401 == 200 and d_401["ok"] is False and d_401["session_expired"] is True
        assert d_401["radar"]["session_watch"]["active"] is False
        assert d_401["radar"]["session_watch"]["paused_reason"] != ""

        # 7. Re-enable and test 429 auto-pause
        _post(
            "/api/radar/session-watch",
            {"active": True, "max_duration_minutes": 15, "interval_seconds": 30},
        )
        fake_now[0] += 35.0
        fetch_mode[0] = "429"
        st_429, d_429 = _post("/api/radar/refresh", {"codes": ["CO2039"]})
        assert st_429 == 429 and d_429["rate_limited"] is True
        assert d_429["radar"]["session_watch"]["active"] is False

        # 8. Re-enable for 5 min, advance past 5 min -> auto-expires (expired=True) with 0 MyBK calls
        _post(
            "/api/radar/session-watch",
            {"active": True, "max_duration_minutes": 5, "interval_seconds": 30},
        )
        calls_before_exp = len(fetch_calls)
        fake_now[0] += 310.0
        st_exp, d_exp = _post("/api/radar/refresh", {"codes": []})
        assert st_exp == 200 and d_exp["ok"] is False and d_exp["expired"] is True
        assert d_exp["radar"]["session_watch"]["active"] is False
        assert "hết thời gian" in d_exp["radar"]["session_watch"]["paused_reason"].lower()
        assert len(fetch_calls) == calls_before_exp

        # 9. Re-enable then logout_mybk() -> immediately stops session_watch
        _post(
            "/api/radar/session-watch",
            {"active": True, "max_duration_minutes": 30, "interval_seconds": 35},
        )
        assert state.get_radar_snapshot()["session_watch"]["active"] is True
        state.logout_mybk()
        snap_after_logout = state.get_radar_snapshot()
        assert snap_after_logout["session_watch"]["active"] is False
        assert snap_after_logout["has_live_session"] is False
    finally:
        server.shutdown()
        server.server_close()

    # 10. Public Demo strictly forbids /api/radar/session-watch (403)
    demo_srv, demo_state = create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path / "demo", public_demo=True
    )
    demo_th = threading.Thread(target=demo_srv.serve_forever, daemon=True)
    demo_th.start()
    try:
        conn = HTTPConnection("127.0.0.1", demo_srv.server_address[1], timeout=5)
        conn.request(
            "POST",
            "/api/radar/session-watch",
            body=json.dumps(
                {"active": True, "max_duration_minutes": 30, "interval_seconds": 35}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": demo_state.csrf_token},
        )
        resp = conn.getresponse()
        resp.read()
        conn.close()
        assert resp.status == 403
    finally:
        demo_srv.shutdown()
        demo_srv.server_close()


def test_radar_live_seats_delta_week_aware_fit_quick_picks_and_non_alert_sse(tmp_path: Path):
    """Live ticker payload computes real-time deltas, week-aware fits_schedule, quick-picks, and streams non-alert SSE snapshots."""
    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="262_D1",
        earned_credits=60,
        gpa_4=3.2,
        gpa_10=8.0,
        target_semester=4,
        detected_prefix="A",
        courses=(
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3, mandatory_term=4),
            WorkspaceCourse(code="EE2003", name="Mạch điện tử", credits=3, mandatory_term=4),
            WorkspaceCourse(code="ME2001", name="Cơ học kỹ thuật", credits=3, mandatory_term=4),
            WorkspaceCourse(code="CH1003", name="Hóa đại cương", credits=3, mandatory_term=4),
        ),
        registered_d1={"CO2039": "A01"},
        sections=(
            WorkspaceSection(
                code="CO2039",
                group="A01",
                registered=30,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="A4-101", campus="CS1", weeks=(2, 4, 6, 8)
                    ),
                ),
            ),
            # Disjoint odd weeks on same day/period -> week-aware fits_schedule MUST be True!
            WorkspaceSection(
                code="EE2003",
                group="A01",
                registered=49,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="B1-202", campus="CS1", weeks=(1, 3, 5, 7)
                    ),
                ),
            ),
            # Overlapping even week on same day/period -> fits_schedule MUST be False!
            WorkspaceSection(
                code="EE2003",
                group="A02",
                registered=48,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=3, start=2, end=4, room="B1-203", campus="CS1", weeks=(2, 4, 6, 8)
                    ),
                ),
            ),
            WorkspaceSection(
                code="ME2001",
                group="A01",
                registered=50,
                capacity=50,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="C4-102", campus="CS1"),),
            ),
            WorkspaceSection(
                code="CH1003",
                group="A01",
                registered=48,
                capacity=50,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="B2-101", campus="CS1"),),
            ),
        ),
    )

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws, save_cache=False)
    state.run_solve(
        state.last_filter.model_copy(
            update={"min_credits": 3, "max_credits": 6, "allowed_prefixes": ("A",)}
        )
    )
    # Watch EE2003 (week-aware check) and ME2001 (min_seats=5 so 45->47 change is a non-alert update!)
    state.add_radar_rule(course_code="EE2003", fit_current_schedule=True)
    state.add_radar_rule(course_code="ME2001", min_seats=5, fit_current_schedule=False)

    snap0 = state.get_radar_snapshot()
    assert "EE2003" in snap0["live_seats"]
    ee_secs = {s["group"]: s for s in snap0["live_seats"]["EE2003"]["sections"]}
    assert ee_secs["A01"]["fits_schedule"] is True
    assert ee_secs["A02"]["fits_schedule"] is False
    assert snap0["live_summary"]["watched_courses"] == 2
    assert snap0["live_summary"]["full_sections_count"] >= 1
    qp_codes = {q["code"] for q in snap0["quick_pick_courses"]}
    assert "CH1003" in qp_codes  # Tight unwatched course offered as 1-click quick pick

    # Seed ME2001 at 45/50 (rem=5) then open SSE and update to 47/50 (rem=3 < min_seats=5 => 0 alerts)
    assert state.seat_feed_hub is not None
    state.seat_feed_hub.publish_public_sections(
        dot_id="DOT1",
        term="HK262",
        course_code="ME2001",
        sections=(
            PublicSectionSeat(
                course_code="ME2001",
                group="A01",
                registered=45,
                capacity=50,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="C4-102", campus="CS1"),),
            ),
        ),
        source="crowd",
    )

    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        sse_conn = HTTPConnection("127.0.0.1", port, timeout=5)
        sse_conn.request("GET", "/api/radar/events")
        sse_resp = sse_conn.getresponse()
        assert sse_resp.status == 200

        def _read_sse_event() -> tuple[str, dict[str, Any]]:
            ev_name = ""
            data_payload: dict[str, Any] = {}
            while True:
                line = sse_resp.fp.readline().decode("utf-8")
                if not line or line == "\n":
                    if ev_name:
                        return ev_name, data_payload
                    continue
                if line.startswith("event: "):
                    ev_name = line[7:].strip()
                elif line.startswith("data: "):
                    data_payload = json.loads(line[6:])

        ev0, payload0 = _read_sse_event()
        assert ev0 == "snapshot"
        assert payload0["radar"]["live_seats"]["ME2001"]["sections"][0]["registered"] == 45

        # Publish non-alert seat change 45/50 -> 47/50 (rem drops 5 -> 3, delta = -2)
        state.seat_feed_hub.publish_public_sections(
            dot_id="DOT1",
            term="HK262",
            course_code="ME2001",
            sections=(
                PublicSectionSeat(
                    course_code="ME2001",
                    group="A01",
                    registered=47,
                    capacity=50,
                    slots=(WorkspaceSlot(day=5, start=2, end=4, room="C4-102", campus="CS1"),),
                ),
            ),
            source="crowd",
        )
        ev1, payload1 = _read_sse_event()
        sse_conn.close()
        assert ev1 == "snapshot"
        me_sec = payload1["radar"]["live_seats"]["ME2001"]["sections"][0]
        assert me_sec["registered"] == 47
        assert me_sec["remaining"] == 3
        assert me_sec["prev_remaining"] == 5
        assert me_sec["delta"] == -2
    finally:
        server.shutdown()
        server.server_close()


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


def test_radar_strict_course_group_validation_schoolwide_search_and_course_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Strict validation rejects non-existent courses/groups; catalog-search spans all 13 faculties & spreads exact groups with 0 cloud sessions."""
    import hcmut_planner.app.radar_manager as radar_manager_mod
    import hcmut_planner.app.state as app_state_mod

    fake_now = [8000.0]
    monkeypatch.setattr(radar_manager_mod, "monotonic", lambda: fake_now[0])
    monkeypatch.setattr(app_state_mod, "monotonic", lambda: fake_now[0])

    # Multi-faculty workspace: CSE (CO2039), EEE (EE2003), Math (MT1003)
    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="262_D1",
        earned_credits=60,
        gpa_4=3.2,
        gpa_10=8.0,
        target_semester=4,
        detected_prefix="A",
        courses=(
            WorkspaceCourse(code="CO2039", name="Lập trình nâng cao", credits=3),
            WorkspaceCourse(code="EE2003", name="Trường điện từ", credits=3),
        ),
        sections=(
            WorkspaceSection(
                code="CO2039",
                group="A04",
                subgroup="A04",
                registered=50,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=3, start=9, end=12, room="A4-504", campus="CS1", weeks=(2, 4, 6)
                    ),
                ),
            ),
            WorkspaceSection(
                code="CO2039",
                group="A04",
                subgroup="A05",
                registered=48,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=3, start=9, end=12, room="A4-504", campus="CS1", weeks=(1, 3, 5)
                    ),
                ),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=35,
                capacity=60,
                slots=(WorkspaceSlot(day=5, start=2, end=4, room="B1-202", campus="CS1"),),
            ),
            WorkspaceSection(
                code="EE2003",
                group="L02",
                registered=60,
                capacity=60,
                slots=(WorkspaceSlot(day=6, start=7, end=9, room="H6-201", campus="CS2"),),
            ),
        ),
    )

    mybk_lookup_calls: list[list[str]] = []

    def _fake_fetch_groups(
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
        mybk_lookup_calls.append(list(codes))
        added_courses = list(cur_ws.courses)
        added_secs = list(cur_ws.sections)
        for c in codes:
            if c == "MT1003":
                sec_mt = WorkspaceSection(
                    code="MT1003",
                    group="L01",
                    registered=45,
                    capacity=50,
                    slots=(WorkspaceSlot(day=2, start=2, end=4, room="H1-101", campus="CS2"),),
                )
                added_courses.append(WorkspaceCourse(code="MT1003", name="Giải tích 1", credits=4))
                added_secs.append(sec_mt)
                if on_public_seats is not None:
                    on_public_seats("DOT262", cur_ws.term, "MT1003", (sec_mt,))
            # LA1003 intentionally returns 0 sections -> simulates course NOT open in current DKMH term!
        return cur_ws.model_copy(
            update={"courses": tuple(added_courses), "sections": tuple(added_secs)}
        )

    monkeypatch.setattr(radar_manager_mod, "quick_fetch_extra_courses_via_http", _fake_fetch_groups)

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    state.load_workspace(ws, save_cache=False)
    state.mybk_storage_state = {
        "cookies": [{"name": "JSESSIONID", "value": "USER_COOKIE", "domain": "mybk.hcmut.edu.vn"}]
    }
    port = server.server_address[1]
    csrf = state.csrf_token
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _req(method: str, path: str, body: dict[str, Any] | None = None):
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            hdrs = {"X-CSRF-Token": csrf} if method == "POST" else {}
            raw = None
            if body is not None:
                hdrs["Content-Type"] = "application/json"
                raw = json.dumps(body).encode("utf-8")
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    try:
        # 1. Non-existent course rejected immediately with HTTP 400 & Vietnamese message
        st_bad, d_bad = _req("POST", "/api/radar/watch/add", {"course_code": "ZZ9999"})
        assert st_bad == 400
        assert "ZZ9999" in d_bad["error"]
        assert state.get_radar_snapshot()["explicit_rules"] == []

        # 2. Invalid group on real course rejected with HTTP 400 listing real groups
        st_bad_grp, d_bad_grp = _req(
            "POST",
            "/api/radar/watch/add",
            {"course_code": "EE2003", "target_group": "Z99"},
        )
        assert st_bad_grp == 400
        assert "Z99" in d_bad_grp["error"]
        assert "L01" in d_bad_grp["error"] and "L02" in d_bad_grp["error"]

        # 3. Valid subgroup (A04_A04) AND valid LT parent group (A04) both accepted
        st_ok_sub, _ = _req(
            "POST",
            "/api/radar/watch/add",
            {"course_code": "CO2039", "target_group": "A04_A04"},
        )
        assert st_ok_sub == 200
        st_ok_lt, _ = _req(
            "POST",
            "/api/radar/watch/add",
            {"course_code": "CO2039", "target_group": "A04"},
        )
        assert st_ok_lt == 200

        # 4. School-wide accent-insensitive Vietnamese name & code search across faculties
        from urllib.parse import quote

        st_s1, d_s1 = _req("GET", f"/api/radar/catalog-search?q={quote('giai tich')}")
        assert st_s1 == 200 and any(it["code"] == "MT1003" for it in d_s1["items"])

        st_s2, d_s2 = _req("GET", f"/api/radar/catalog-search?q={quote('truong dien')}")
        assert st_s2 == 200 and d_s2["items"][0]["code"] == "EE2003"
        assert d_s2["items"][0]["groups_count"] == 2
        assert {g["group"] for g in d_s2["items"][0]["groups"]} == {"L01", "L02"}

        st_s3, d_s3 = _req("GET", f"/api/radar/catalog-search?q={quote('ky nang giao tiep')}")
        assert st_s3 == 200 and any(it["code"] == "SK1001" for it in d_s3["items"])

        st_s4, d_s4 = _req("GET", "/api/radar/catalog-search?code=ZZ9999")
        assert st_s4 == 200 and d_s4["exact_course"]["exists"] is False

        # 5. POST /api/radar/course-groups: cached course uses 0 MyBK calls
        st_cg_cached, d_cg_cached = _req(
            "POST", "/api/radar/course-groups", {"course_code": "EE2003"}
        )
        assert st_cg_cached == 200 and d_cg_cached["cached"] is True
        assert len(mybk_lookup_calls) == 0
        assert {g["group"] for g in d_cg_cached["course"]["groups"]} == {"L01", "L02"}

        # 6. POST /api/radar/course-groups: catalog course not yet in ws fetches live MyBK groups
        st_cg_live, d_cg_live = _req("POST", "/api/radar/course-groups", {"course_code": "MT1003"})
        assert st_cg_live == 200 and d_cg_live["ok"] is True and d_cg_live["fetched"] is True
        assert d_cg_live["course"]["groups"][0]["group"] == "L01"
        assert len(mybk_lookup_calls) == 1

        # 7. POST /api/radar/course-groups: catalog course with 0 open sections on MyBK -> not_open_in_term & blocks watch/add!
        fake_now[0] += 10.0
        st_cg_closed, d_cg_closed = _req(
            "POST", "/api/radar/course-groups", {"course_code": "LA1003"}
        )
        assert st_cg_closed == 200
        assert d_cg_closed["ok"] is False and d_cg_closed["not_open_in_term"] is True
        st_add_unavail, d_add_unavail = _req(
            "POST", "/api/radar/watch/add", {"course_code": "LA1003"}
        )
        assert st_add_unavail == 400
        assert "không có lớp mở" in d_add_unavail["error"].lower()
    finally:
        server.shutdown()
        server.server_close()

    # 8. Cloud mode unauthenticated GET /api/radar/catalog-search creates 0 sessions & 0 Set-Cookie
    c_srv, _c_state = create_server(
        host="127.0.0.1", port=0, root_dir=tmp_path / "cloud_search", cloud_mode=True
    )
    c_port = c_srv.server_address[1]
    c_th = threading.Thread(target=c_srv.serve_forever, daemon=True)
    c_th.start()
    try:
        conn = HTTPConnection("127.0.0.1", c_port, timeout=5)
        conn.request("GET", "/api/radar/catalog-search?q=CO20")
        resp = conn.getresponse()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        assert resp.status == 200
        assert "set-cookie" not in hdrs
        assert any(it["code"] == "CO2039" for it in data["items"])

        conn2 = HTTPConnection("127.0.0.1", c_port, timeout=5)
        conn2.request("GET", "/health")
        h_data = json.loads(conn2.getresponse().read().decode("utf-8"))
        conn2.close()
        assert h_data["active_sessions"] == 0
    finally:
        c_srv.shutdown()
        c_srv.server_close()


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


def test_observer_set_cookie_merge_unit_security_and_path_precedence():
    """Phase 2.1: _merge_observer_set_cookies enforces domain/path/CRLF/expiry/Path=/dkmh precedence."""
    from hcmut_planner.mybk.seat_radar import _merge_observer_set_cookies

    base = "MOD_AUTH_CAS=ST_1; JSESSIONID=OLD_000"

    # 1. Updates JSESSIONID on Path=/dkmh and preserves unrelated cookies
    merged = _merge_observer_set_cookies(
        base,
        ["JSESSIONID=NEW_123; Path=/dkmh; HttpOnly; Secure"],
    )
    assert merged == "MOD_AUTH_CAS=ST_1; JSESSIONID=NEW_123"

    # 2. Path=/dkmh beats Path=/ regardless of Set-Cookie header ordering
    m_dkmh_first = _merge_observer_set_cookies(
        base,
        [
            "JSESSIONID=DKMH_WIN; Path=/dkmh; HttpOnly",
            "JSESSIONID=ROOT_LOSE; Path=/",
        ],
    )
    m_root_first = _merge_observer_set_cookies(
        base,
        [
            "JSESSIONID=ROOT_LOSE; Path=/",
            "JSESSIONID=DKMH_WIN; Path=/dkmh; HttpOnly",
        ],
    )
    assert m_dkmh_first == "MOD_AUTH_CAS=ST_1; JSESSIONID=DKMH_WIN"
    assert m_root_first == "MOD_AUTH_CAS=ST_1; JSESSIONID=DKMH_WIN"

    # 3. Path=/dkmh survives a root Max-Age=0 deletion in the same response
    m_del_root = _merge_observer_set_cookies(
        base,
        [
            "JSESSIONID=DKMH_LIVE; Path=/dkmh",
            "JSESSIONID=; Max-Age=0; Path=/",
        ],
    )
    assert m_del_root == "MOD_AUTH_CAS=ST_1; JSESSIONID=DKMH_LIVE"

    # 4. Reject foreign domains, non-matching paths, and CR/LF header injection
    m_sec = _merge_observer_set_cookies(
        base,
        [
            "EVIL=1; Domain=evil.com; Path=/",
            "SSO_LEAK=1; Domain=sso.hcmut.edu.vn; Path=/",
            "SPOOF=1; Domain=mybk.hcmut.edu.vn.evil.com; Path=/",
            "PUBSUFFIX=1; Domain=.edu.vn; Path=/",
            "APP_ONLY=1; Path=/app",
            "INJ=ok\r\nX-Injected: 1; Path=/dkmh",
            "GOOD_SUB=yes; Domain=.hcmut.edu.vn; Path=/",
            "GOOD_HOST=yes; Domain=mybk.hcmut.edu.vn; Path=/dkmh",
        ],
    )
    assert "EVIL=" not in m_sec
    assert "SSO_LEAK=" not in m_sec
    assert "SPOOF=" not in m_sec
    assert "PUBSUFFIX=" not in m_sec
    assert "APP_ONLY=" not in m_sec
    assert "INJ=" not in m_sec
    assert "GOOD_SUB=yes" in m_sec
    assert "GOOD_HOST=yes" in m_sec

    # 5. Max-Age=0 and expired Expires delete existing cookies; future Expires keeps cookie
    m_exp = _merge_observer_set_cookies(
        "MOD_AUTH_CAS=ST_1; JSESSIONID=OLD_000; KEEP=1",
        [
            "JSESSIONID=; Max-Age=0; Path=/dkmh",
            "MOD_AUTH_CAS=gone; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Path=/",
            "FRESH=ok; Expires=Wed, 21 Oct 2099 07:28:00 GMT; Path=/dkmh",
        ],
        now_ts=1_700_000_000.0,
    )
    assert m_exp == "KEEP=1; FRESH=ok"


def test_observer_http_client_headers_decompression_and_set_cookie_collection():
    """Phase 2.1: _ObserverHttpClient sends Origin/Referer, decompresses gzip/deflate, collects Set-Cookie."""
    import gzip
    import io
    import zlib
    from email.message import Message
    from urllib.error import HTTPError

    seen_requests: list[tuple[str, str, dict[str, str]]] = []

    class _FakeResp:
        def __init__(self, status: int, body_bytes: bytes, headers: Message) -> None:
            self.status = status
            self._buf = io.BytesIO(body_bytes)
            self.headers = headers

        def read(self, amt: int = -1) -> bytes:
            return self._buf.read(amt)

        def __enter__(self):
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

    def _make_headers(pairs: list[tuple[str, str]]) -> Message:
        msg = Message()
        for k, v in pairs:
            msg.add_header(k, v)
        return msg

    next_mode = ["gzip_get"]

    class _FakeOpener:
        def open(self, req: Any, timeout: float = 10.0):
            hdrs = {k.lower(): v for k, v in req.header_items()}
            seen_requests.append((req.get_method(), req.full_url, hdrs))
            if next_mode[0] == "gzip_get":
                gz = gzip.compress("<html>Xin chào DKMH</html>".encode())
                return _FakeResp(
                    200,
                    gz,
                    _make_headers(
                        [
                            ("Content-Encoding", "gzip"),
                            ("Set-Cookie", "JSESSIONID=GZ_999; Path=/dkmh; HttpOnly"),
                            ("Set-Cookie", "BIGIP=node2; Path=/"),
                        ]
                    ),
                )
            if next_mode[0] == "deflate_post":
                raw_def = zlib.compress(b"<table>CO2039</table>")
                return _FakeResp(
                    200,
                    raw_def,
                    _make_headers(
                        [
                            ("Content-Encoding", "deflate"),
                            ("Set-Cookie", "JSESSIONID=DEF_777; Path=/dkmh"),
                        ]
                    ),
                )
            err_hdrs = _make_headers(
                [
                    ("Location", "https://sso.hcmut.edu.vn/cas/login"),
                    ("Set-Cookie", "JSESSIONID=; Max-Age=0; Path=/dkmh"),
                ]
            )
            raise HTTPError(
                req.full_url,
                302,
                "Found",
                err_hdrs,
                io.BytesIO(b"redirect"),
            )

    client = _ObserverHttpClient(opener_factory=lambda: _FakeOpener())

    st, loc, body, _el, sc = client.get_dkmh(
        "https://mybk.hcmut.edu.vn/dkmh/home.action",
        "JSESSIONID=INIT",
    )
    assert st == 200 and loc == ""
    assert "Xin chào DKMH" in body
    assert sc == ("JSESSIONID=GZ_999; Path=/dkmh; HttpOnly", "BIGIP=node2; Path=/")
    assert seen_requests[-1][2]["accept-encoding"] == "gzip, deflate"

    next_mode[0] = "deflate_post"
    st2, _loc2, body2, _el2, sc2 = client.post_dkmh(
        "https://mybk.hcmut.edu.vn/dkmh/searchMonHocDangKy.action",
        {"msmh": "CO2039", "dotDKId": "705"},
        "JSESSIONID=GZ_999",
    )
    assert st2 == 200 and "CO2039" in body2
    assert sc2 == ("JSESSIONID=DEF_777; Path=/dkmh",)
    post_hdrs = seen_requests[-1][2]
    assert post_hdrs["origin"] == "https://mybk.hcmut.edu.vn"
    assert post_hdrs["referer"] == "https://mybk.hcmut.edu.vn/dkmh/home.action"
    assert post_hdrs["x-requested-with"] == "XMLHttpRequest"

    next_mode[0] = "http_err"
    st3, loc3, body3, _el3, sc3 = client.get_dkmh(
        "https://mybk.hcmut.edu.vn/dkmh/home.action",
        "JSESSIONID=DEF_777",
    )
    assert st3 == 302 and "sso.hcmut.edu.vn" in loc3 and body3 == "redirect"
    assert sc3 == ("JSESSIONID=; Max-Age=0; Path=/dkmh",)


def test_observer_poller_set_cookie_propagates_primes_with_dot_id_and_pause_wipe_race():
    """Phase 2.1: home Set-Cookie propagates to all 3 POSTs in poll #1; dot_id still primes; pause_and_wipe race safe."""
    # Scenario 1: Cold start (no dot_id) — home.action rotates JSESSIONID -> all 3 POSTs use NEW_123
    clock1 = _FakeClock(start=2000.0)
    hub1 = SeatFeedHub(clock=clock1)
    hub1.register_session("s1", ["CO2039"])
    seen1: list[tuple[str, str]] = []

    def _fetch_rotate(url: str, form: dict[str, str], cookie: str):
        seen1.append((url, cookie))
        if url.endswith("/dkmh/home.action"):
            return (
                200,
                "",
                "<html><tr onclick='getDanhSachDotDK(this, 730)'><td>HK262</td></tr></html>",
                0.05,
                ["JSESSIONID=NEW_123; Path=/dkmh; HttpOnly", "JSESSIONID=ROOT_NO; Path=/"],
            )
        if url.endswith("getDanhSachDotDK.action"):
            return (
                200,
                "",
                "<table><tr onclick=\"getLichDangKyByDotDKId(this, 10, 705, false, '')\"><td>HK262_D2</td><td>Đang mở</td></tr></table>",
                0.05,
            )
        if url.endswith("searchMonHocDangKy.action"):
            return (
                200,
                "",
                '<tr onclick="getThongTinNhomLopMonHoc(this, 5555)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                0.05,
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return 200, "", _sample_dkmh_sections_html("CO2039", "L01", 12, 50), 0.05
        return 500, "", "", 0.05

    poller1 = EphemeralObserverPoller(
        hub1,
        clock=clock1,
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=_fetch_rotate,
    )
    poller1.inject_session(
        [
            {"name": "MOD_AUTH_CAS", "value": "CAS_TOK", "domain": "mybk.hcmut.edu.vn"},
            {"name": "JSESSIONID", "value": "STALE_000", "domain": "mybk.hcmut.edu.vn"},
        ],
        start_thread=False,
    )
    assert poller1.poll_once() == 1
    assert len(seen1) == 4
    assert seen1[0][0].endswith("/dkmh/home.action") and "JSESSIONID=STALE_000" in seen1[0][1]
    for url, sent_cookie in seen1[1:]:
        assert "JSESSIONID=NEW_123" in sent_cookie, f"Stale cookie sent to {url}: {sent_cookie}"
        assert "MOD_AUTH_CAS=CAS_TOK" in sent_cookie
        assert "ROOT_NO" not in sent_cookie

    # Scenario 2: inject_session(..., dot_id="705") STILL primes home.action exactly once
    clock2 = _FakeClock(start=3000.0)
    hub2 = SeatFeedHub(clock=clock2)
    hub2.register_session("s2", ["CO2039"])
    seen2: list[tuple[str, str]] = []

    def _fetch_with_dot(url: str, form: dict[str, str], cookie: str):
        seen2.append((url, cookie))
        if url.endswith("/dkmh/home.action"):
            return (
                200,
                "",
                "<html><body>Home</body></html>",
                0.05,
                ["JSESSIONID=PRIMED_705; Path=/dkmh"],
            )
        if url.endswith("searchMonHocDangKy.action"):
            assert form.get("dotDKId") == "705"
            return (
                200,
                "",
                '<tr onclick="getThongTinNhomLopMonHoc(this, 6666)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                0.05,
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return 200, "", _sample_dkmh_sections_html("CO2039", "L01", 20, 50), 0.05
        return 500, "", "", 0.05

    poller2 = EphemeralObserverPoller(
        hub2,
        clock=clock2,
        min_spacing_seconds=0.05,
        crowd_fresh_seconds=35.0,
        sleep_fn=lambda _s: None,
        fetch_fn=_fetch_with_dot,
    )
    poller2.inject_session(
        [{"name": "JSESSIONID", "value": "BEFORE_PRIME", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="705",
        start_thread=False,
    )
    assert poller2.poll_once() == 1
    assert [u.rsplit("/", 1)[-1] for u, _ in seen2] == [
        "home.action",
        "searchMonHocDangKy.action",
        "getThongTinNhomLopMonHoc.action",
    ]
    assert "JSESSIONID=PRIMED_705" in seen2[1][1]
    assert "JSESSIONID=PRIMED_705" in seen2[2][1]
    # Second poll after staleness does NOT re-call home.action
    clock2.advance(45.0)
    seen2.clear()
    assert poller2.poll_once() == 1
    assert [u.rsplit("/", 1)[-1] for u, _ in seen2] == ["getThongTinNhomLopMonHoc.action"]
    assert "JSESSIONID=PRIMED_705" in seen2[0][1]

    # Scenario 3: pause_and_wipe() during in-flight request prevents Set-Cookie resurrection
    hub3 = SeatFeedHub()
    hub3.register_session("s3", ["CO2039"])
    entered = threading.Event()
    release = threading.Event()

    def _inflight_set_cookie(url: str, _form: dict[str, str], _cookie: str):
        entered.set()
        release.wait(2.0)
        return (
            200,
            "",
            "<html><tr onclick='getDanhSachDotDK(this, 730)'><td>HK262</td></tr></html>",
            0.05,
            ["JSESSIONID=ZOMBIE_RESURRECTED; Path=/dkmh"],
        )

    poller3 = EphemeralObserverPoller(
        hub3,
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=_inflight_set_cookie,
    )
    poller3.inject_session(
        [{"name": "JSESSIONID", "value": "ALIVE_1", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="705",
        start_thread=False,
    )
    t3 = threading.Thread(target=poller3.poll_once, daemon=True)
    t3.start()
    assert entered.wait(2.0)
    poller3.pause_and_wipe("Operator manual wipe", notify_operator=False)
    assert poller3.has_active_cookies() is False
    release.set()
    t3.join(2.0)
    assert poller3.has_active_cookies() is False
    assert poller3._cookie_header == ""
    assert poller3.status_snapshot()["state"] == "PAUSED"

    # Scenario 4: Server clears only cookie via Max-Age=0 -> session revokes cleanly (never empty Cookie)
    hub4 = SeatFeedHub()
    hub4.register_session("s4", ["CO2039"])
    calls4: list[str] = []

    def _clear_all_cookie(url: str, _form: dict[str, str], _cookie: str):
        calls4.append(url)
        return 200, "", "<html>Home</html>", 0.05, ["JSESSIONID=; Max-Age=0; Path=/dkmh"]

    poller4 = EphemeralObserverPoller(
        hub4,
        min_spacing_seconds=0.05,
        sleep_fn=lambda _s: None,
        fetch_fn=_clear_all_cookie,
    )
    poller4.inject_session(
        [{"name": "JSESSIONID", "value": "ONLY_COOKIE", "domain": "mybk.hcmut.edu.vn"}],
        dot_id="705",
        start_thread=False,
    )
    assert poller4.poll_once() == 0
    assert len(calls4) == 1
    assert poller4.has_active_cookies() is False
    assert poller4.status_snapshot()["state"] == "PAUSED"


def test_observer_rfc6265_extension_attrs_storage_state_scoping_and_cross_response_path_memory():
    """Review-fix: RFC 6265 attrs (Partitioned/Priority/Max-Age>Expires), SSO cookie scoping, cross-response Path=/dkmh."""
    from hcmut_planner.mybk.seat_radar import (
        _build_cookie_header_with_specs,
        _merge_observer_set_cookies,
    )

    # 1. RFC 6265 extension attributes must NOT drop cookies or inject fake attributes as cookies
    m_ext = _merge_observer_set_cookies(
        "JSESSIONID=OLD",
        [
            "JSESSIONID=PART_1; Path=/dkmh; Partitioned; Secure; HttpOnly",
            "BIGIP=node3; Path=/; Priority=High; SameSite=None; Secure",
            "MAXAGE_WINS=alive; Path=/dkmh; Max-Age=3600; Expires=Thu, 01 Jan 1970 00:00:00 GMT",
        ],
        now_ts=1_700_000_000.0,
    )
    assert m_ext == "JSESSIONID=PART_1; BIGIP=node3; MAXAGE_WINS=alive"
    assert "Priority=" not in m_ext

    # 2. Multi-domain/multi-path Playwright storage_state drops SSO CASTGC & /app and prefers /dkmh JSESSIONID
    raw_state = {
        "cookies": [
            {
                "name": "CASTGC",
                "value": "TGT-SSO-SECRET",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "expires": time.time() + 3600,
            },
            {
                "name": "JSESSIONID",
                "value": "SSO_CAS_JSESS",
                "domain": "sso.hcmut.edu.vn",
                "path": "/cas",
                "expires": time.time() + 3600,
            },
            {
                "name": "JSESSIONID",
                "value": "MYBK_ROOT_JSESS",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/",
                "expires": time.time() + 3600,
            },
            {
                "name": "JSESSIONID",
                "value": "MYBK_DKMH_JSESS",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/dkmh",
                "expires": time.time() + 3600,
            },
            {
                "name": "APP_ONLY",
                "value": "NO_DKMH",
                "domain": "mybk.hcmut.edu.vn",
                "path": "/app",
                "expires": time.time() + 3600,
            },
            {
                "name": "HCMUT_SHARED",
                "value": "OK",
                "domain": ".hcmut.edu.vn",
                "path": "/",
                "expires": time.time() + 3600,
            },
        ]
    }
    clean = _parse_raw_cookie_input(raw_state)
    hdr, specs = _build_cookie_header_with_specs(clean)
    assert hdr == "JSESSIONID=MYBK_DKMH_JSESS; HCMUT_SHARED=OK"
    assert specs == {"JSESSIONID": 5, "HCMUT_SHARED": 0}
    assert "CASTGC" not in hdr and "SSO_CAS_JSESS" not in hdr and "APP_ONLY" not in hdr

    # 3. Cross-response Path=/ overwrite or Max-Age=0 MUST NOT clobber or delete active Path=/dkmh JSESSIONID
    clock = _FakeClock(start=5000.0)
    hub = SeatFeedHub(clock=clock)
    hub.register_session("s_cross", ["CO2039"])
    seen_cookies: list[tuple[str, str]] = []

    def _fetch_cross_resp(url: str, _form: dict[str, str], cookie: str):
        seen_cookies.append((url, cookie))
        if url.endswith("/dkmh/home.action"):
            return (
                200,
                "",
                "<html>Home</html>",
                0.05,
                ["JSESSIONID=DKMH_STRONG; Path=/dkmh; Partitioned; HttpOnly"],
            )
        if url.endswith("searchMonHocDangKy.action"):
            # Response 2 emits a root Path=/ JSESSIONID overwrite AND root Max-Age=0 deletion
            return (
                200,
                "",
                '<tr onclick="getThongTinNhomLopMonHoc(this, 8888)"><td>CO2039</td><td>LTNC</td><td>3</td></tr>',
                0.05,
                ["JSESSIONID=ROOT_STALE; Path=/", "JSESSIONID=; Path=/; Max-Age=0"],
            )
        if url.endswith("getThongTinNhomLopMonHoc.action"):
            return (
                200,
                "",
                _sample_dkmh_sections_html("CO2039", "L01", 15, 50),
                0.05,
                ["JSESSIONID=DKMH_ROTATED; Path=/dkmh; HttpOnly"],
            )
        return 500, "", "", 0.05

    poller = EphemeralObserverPoller(
        hub,
        clock=clock,
        min_spacing_seconds=0.05,
        crowd_fresh_seconds=30.0,
        sleep_fn=lambda _s: None,
        fetch_fn=_fetch_cross_resp,
    )
    poller.inject_session(raw_state, dot_id="705", start_thread=False)
    assert poller.poll_once() == 1
    assert seen_cookies[0][1] == "JSESSIONID=MYBK_DKMH_JSESS; HCMUT_SHARED=OK"
    assert "JSESSIONID=DKMH_STRONG" in seen_cookies[1][1]
    # After Response 2's Path=/ clobber/delete attempt, Response 3 still carries DKMH_STRONG!
    assert "JSESSIONID=DKMH_STRONG" in seen_cookies[2][1]
    assert "ROOT_STALE" not in seen_cookies[2][1]
    # Response 3's equal-specificity Path=/dkmh rotation DOES take effect for next poll!
    clock.advance(45.0)
    seen_cookies.clear()
    assert poller.poll_once() == 1
    assert "JSESSIONID=DKMH_ROTATED" in seen_cookies[0][1]

"""Security, fault-injection, anti-flap, coalescing, admin-gate & live SSE tests for BK Seat Radar."""

from __future__ import annotations

import json
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner.app.server import create_server
from hcmut_planner.domain.models import (
    PublicSectionSeat,
    SeatAlertEvent,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.mybk.seat_radar import (
    EphemeralObserverPoller,
    SeatFeedHub,
    _ObserverHttpClient,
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

    # HealthMonitor UP -> exactly 1 search + 1 sections request for all 100 subscribers!
    health.status = "UP"
    assert poller.poll_once() == 1
    assert len(calls) == 2
    snap_obs = hub.cache.get("CO2039", dot_id="999")
    assert snap_obs is not None
    assert snap_obs.source == "observer"
    assert snap_obs.sections[0].registered == 48 and snap_obs.sections[0].capacity == 50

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

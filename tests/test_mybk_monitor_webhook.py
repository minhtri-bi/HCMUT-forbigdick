"""Unit and HTTP integration tests for per-session Discord webhooks in MybkHealthMonitor."""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from io import BytesIO
from pathlib import Path
from typing import Any, Self
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request

import pytest

from hcmut_planner.mybk import discord_webhooks as discord_webhooks_mod
from hcmut_planner.mybk import health_prober as health_prober_mod
from hcmut_planner.mybk.discord_webhooks import (
    INVALID_DISCORD_WEBHOOK_MSG,
    USER_WEBHOOK_TEST_COOLDOWN_SECONDS,
    _post_discord_webhook_status,
    mask_discord_webhook,
    validate_discord_webhook,
)
from hcmut_planner.mybk.health_prober import (
    DKMH_PROBE_URL,
    VN_TZ,
    ProbeResult,
)
from hcmut_planner.mybk.monitor import (
    MAX_USER_WEBHOOK_SUBSCRIBERS,
    USER_WEBHOOK_TTL_SECONDS,
    MybkHealthMonitor,
)
from hcmut_planner.webapp import create_server

SSO_LOC = (
    "https://sso.hcmut.edu.vn/cas/login?"
    "service=https%3A%2F%2Fmybk.hcmut.edu.vn%2Fdkmh%2FdangKyMonHocForm.action"
)

VALID_HOOK_A = "https://discord.com/api/webhooks/123456789012345678/SecretTokenAlpha_0123456789XYZ"
VALID_HOOK_B = (
    "https://ptb.discord.com/api/webhooks/987654321098764321/SecretTokenBeta_9876543210ABC"
)


def _make_stateful_probe(state_box: list[str]):
    """Build a deterministic two-stage probe callable controlled by ``state_box[0]``."""

    def _probe(url: str, _timeout: float) -> ProbeResult:
        mode = state_box[0]
        if url == DKMH_PROBE_URL:
            if mode == "DOWN":
                return ProbeResult(False, 0, 10000, body_class="ERROR", error="Timeout")
            if mode == "CHALLENGE":
                return ProbeResult(True, 429, 140, body_class="CHALLENGE")
            if mode == "SLOW":
                return ProbeResult(True, 302, 5400, location=SSO_LOC)
            return ProbeResult(True, 302, 160, location=SSO_LOC)
        if mode == "DKMH_OK_SSO_DOWN":
            return ProbeResult(True, 503, 400, body_class="SERVER_ERROR")
        return ProbeResult(True, 200, 190)

    return _probe


def _http_call(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 80
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    req_headers = dict(headers or {})
    body: bytes | None = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        conn.request(method, path, body=body, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


def _open_cloud_session(base: str) -> tuple[str, str]:
    """Hit GET / in cloud mode and extract (Cookie header value, CSRF token)."""
    status, headers, body = _http_call(f"{base}/")
    assert status == 200
    set_cookie = headers.get("set-cookie", "")
    jar = SimpleCookie()
    jar.load(set_cookie)
    assert "hcmut_sid" in jar
    cookie_hdr = f"hcmut_sid={jar['hcmut_sid'].value}"
    m = re.search(r'name="csrf-token"\s+content="([^"]+)"', body)
    if not m:
        m = re.search(r'CSRF_TOKEN\s*=\s*"([^"]+)"', body)
    assert m is not None, "Could not locate CSRF token in index.html"
    return cookie_hdr, m.group(1)


def test_discord_webhook_ssrf_validation_and_masking():
    """Verify strict HTTPS Discord allowlist, 300-char cap, and zero-token masking."""
    assert MAX_USER_WEBHOOK_SUBSCRIBERS == 200
    assert USER_WEBHOOK_TTL_SECONDS == 12 * 3600
    assert USER_WEBHOOK_TEST_COOLDOWN_SECONDS == 10.0

    # Valid variants
    for ok_url in (
        VALID_HOOK_A,
        VALID_HOOK_B,
        "https://canary.discord.com/api/webhooks/111222333444555666/tok_en-123",
        "https://discordapp.com/api/webhooks/111222333444555666/tok_en-123?thread_id=999&wait=true",
        f"  {VALID_HOOK_A}  ",
    ):
        assert validate_discord_webhook(ok_url) is True

    # SSRF, bad scheme, bad host, port, userinfo, fragment, missing token, oversized
    oversized = "https://discord.com/api/webhooks/123456789012345678/" + ("a" * 260)
    assert len(oversized) > 300
    for bad_url in (
        "",
        "   ",
        "http://discord.com/api/webhooks/123456789012345678/SecretToken",
        "https://127.0.0.1/api/webhooks/123456789012345678/SecretToken",
        "https://localhost/api/webhooks/123456789012345678/SecretToken",
        "https://169.254.169.254/latest/meta-data/",
        "https://evil.com/api/webhooks/123456789012345678/SecretToken",
        "https://discord.com.evil.com/api/webhooks/123456789012345678/SecretToken",
        "https://discord.com@evil.com/api/webhooks/123456789012345678/SecretToken",
        "https://discord.com:8443/api/webhooks/123456789012345678/SecretToken",
        "https://discord.com/api/webhooks/123456789012345678/",
        "https://discord.com/api/webhooks/123456789012345678",
        "https://discord.com/api/webhooks/notdigits/SecretToken",
        "https://discord.com/api/webhooks/\u0661\u0662\u0663\u0664/ValidToken_123",
        "https://discord.com/api/webhooks/\uff11\uff12\uff13\uff14/ValidToken_123",
        "https://discord.com/api/webhooks/123456789012345678/SecretToken/extra",
        "https://discord.com/api/webhooks/123456789012345678/SecretToken#frag",
        "https://discord.com/api/webhooks/123456789012345678/SecretToken?q=bad space",
        "https://discord.com/api/webhooks/123456789012345678/SecretToken\r\nX-Test: 1",
        oversized,
    ):
        assert validate_discord_webhook(bad_url) is False, f"Should reject {bad_url!r}"
        assert mask_discord_webhook(bad_url) == ""

    # Masking shows only last 4 digits of webhook ID and NEVER echoes token characters
    masked_a = mask_discord_webhook(VALID_HOOK_A)
    assert masked_a == "discord/...5678"
    assert "SecretToken" not in masked_a
    assert "Alpha" not in masked_a
    assert "XYZ" not in masked_a

    masked_short = mask_discord_webhook("https://discord.com/api/webhooks/42/OnlySecretToken")
    assert masked_short == "discord/...42"
    assert "OnlySecretToken" not in masked_short

    # set_user_webhook raises exact Vietnamese ValueError on invalid URL
    mon = MybkHealthMonitor(enabled=False)
    with pytest.raises(ValueError, match=re.escape(INVALID_DISCORD_WEBHOOK_MSG)):
        mon.set_user_webhook("sess-1", "http://127.0.0.1/api/webhooks/123/abc")

    # _post_discord_webhook_status refuses non-Discord URLs immediately
    ok, code = _post_discord_webhook_status("http://127.0.0.1:9999/ssrf", {"content": "x"})
    assert ok is False and code is None


def test_user_webhook_green_only_transitions_and_env_isolation():
    """Verify green-only mode fires strictly on transitions to UP, with zero anti-spam dupes."""
    fake_mono = [100.0]
    probe_state = ["UP"]
    sent: list[tuple[str, dict[str, Any]]] = []

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        discord_webhook_url="",
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: sent.append((url, payload)) or True,
        user_webhook_alert_cooldown_seconds=0.0,
        user_webhook_rearm_down_streak=0,
    )

    wh = mon.set_user_webhook("sess-green", VALID_HOOK_A, notify_on="green")
    assert wh["configured"] is True
    assert wh["masked"] == "discord/...5678"
    assert wh["notify_on"] == "green"
    assert wh["send_count"] == 0
    assert wh["last_sent_at"] is None
    assert wh["expires_at"] is not None

    # Env snapshot must NEVER leak user webhook or flip discord_configured
    snap0 = mon.get_snapshot()
    assert snap0["discord_configured"] is False
    assert "SecretTokenAlpha" not in json.dumps(snap0)
    assert "123456789012345678" not in json.dumps(snap0)

    def _step(target_state: str, dt: float = 15.0) -> None:
        fake_mono[0] += dt
        probe_state[0] = target_state
        accepted, _, _ = mon.trigger_check_now()
        assert accepted is True

    # INIT -> UP fires
    _step("UP")
    assert len(sent) == 1
    assert sent[0][0] == VALID_HOOK_A
    embed0 = sent[0][1]["embeds"][0]
    assert embed0["title"] == "🟢 MyBK ĐKMH vừa mở Xanh!"
    assert embed0["url"] == DKMH_PROBE_URL
    assert "content" not in sent[0][1]  # No @everyone spam

    # UP -> UP must NOT fire
    _step("UP")
    assert len(sent) == 1

    # UP -> DOWN silent; DOWN -> SLOW silent; SLOW -> UP fires
    _step("DOWN")
    assert len(sent) == 1
    _step("SLOW")
    assert len(sent) == 1
    _step("UP")
    assert len(sent) == 2

    # UP -> CHALLENGE silent; CHALLENGE backoff (30s+) honored; CHALLENGE -> UP fires after backoff
    _step("CHALLENGE")
    assert len(sent) == 2
    _step("UP", dt=40.0)
    assert len(sent) == 3

    # UP -> DKMH_OK_SSO_DOWN silent; DKMH_OK_SSO_DOWN -> UP fires
    _step("DKMH_OK_SSO_DOWN")
    assert len(sent) == 3
    _step("UP")
    assert len(sent) == 4

    # UP -> DOWN silent; DOWN -> UP fires
    _step("DOWN")
    assert len(sent) == 4
    _step("UP")
    assert len(sent) == 5

    status_after = mon.get_user_webhook("sess-green")
    assert status_after["send_count"] == 5
    assert status_after["last_sent_at"] == "2026-12-08T10:00:00+07:00"
    assert "SecretTokenAlpha" not in json.dumps(status_after)


def test_user_webhook_usable_mode_transitions():
    """Verify notify_on='usable' fires on unusable->usable recovery AND any non-UP->UP."""
    fake_mono = [100.0]
    probe_state = ["DOWN"]
    sent: list[tuple[str, dict[str, Any]]] = []

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 5, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: sent.append((url, payload)) or True,
        user_webhook_alert_cooldown_seconds=0.0,
        user_webhook_rearm_down_streak=0,
    )
    mon.set_user_webhook("sess-usable", VALID_HOOK_B, notify_on="usable")

    def _step(target_state: str, dt: float = 15.0) -> None:
        fake_mono[0] += dt
        probe_state[0] = target_state
        accepted, _, _ = mon.trigger_check_now()
        assert accepted is True

    # INIT -> DOWN: silent
    _step("DOWN")
    assert len(sent) == 0

    # DOWN -> SLOW: fires (usable recovery)
    _step("SLOW")
    assert len(sent) == 1

    # SLOW -> SLOW: silent
    _step("SLOW")
    assert len(sent) == 1

    # SLOW -> DKMH_OK_SSO_DOWN: silent (already usable, not UP)
    _step("DKMH_OK_SSO_DOWN")
    assert len(sent) == 1

    # DKMH_OK_SSO_DOWN -> UP: fires (turned green)
    _step("UP")
    assert len(sent) == 2

    # UP -> SLOW: silent (degradation, not recovery)
    _step("SLOW")
    assert len(sent) == 2

    # SLOW -> CHALLENGE: silent; CHALLENGE -> DKMH_OK_SSO_DOWN after 30s+ backoff: fires
    _step("CHALLENGE")
    assert len(sent) == 2
    _step("DKMH_OK_SSO_DOWN", dt=40.0)
    assert len(sent) == 3

    assert mon.get_user_webhook("sess-usable")["send_count"] == 3


def test_user_webhook_ttl_expiry_and_subscriber_cap():
    """Verify 12h TTL lazy pruning and MAX_USER_WEBHOOK_SUBSCRIBERS cap enforcement."""
    fake_mono = [1000.0]
    probe_state = ["DOWN"]
    sent: list[tuple[str, dict[str, Any]]] = []

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 9, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: sent.append((url, payload)) or True,
        max_user_webhooks=2,
        user_webhook_ttl_seconds=USER_WEBHOOK_TTL_SECONDS,
    )

    mon.set_user_webhook("s1", VALID_HOOK_A)
    mon.set_user_webhook("s2", VALID_HOOK_B)

    # New key at cap raises OverflowError
    with pytest.raises(OverflowError):
        mon.set_user_webhook("s3", VALID_HOOK_A)

    # Updating an existing key at cap succeeds
    updated = mon.set_user_webhook("s1", VALID_HOOK_A, notify_on="usable")
    assert updated["notify_on"] == "usable"

    # Advance past 12h TTL -> lazily pruned on read & dispatch, and cap frees up
    fake_mono[0] += USER_WEBHOOK_TTL_SECONDS + 1.0
    assert mon.get_user_webhook("s1")["configured"] is False

    # Transition DOWN -> UP does NOT notify expired s2
    probe_state[0] = "UP"
    mon.trigger_check_now()
    assert sent == []
    assert mon.get_user_webhook("s2")["configured"] is False

    # New key can register now that expired subscribers were pruned
    s3_state = mon.set_user_webhook("s3", VALID_HOOK_A)
    assert s3_state["configured"] is True


def test_user_webhook_test_ping_and_cooldown():
    """Verify Vietnamese test ping embed, 10s per-key cooldown, and disabled-monitor support."""
    fake_mono = [0.0]
    sent: list[tuple[str, dict[str, Any]]] = []

    mon = MybkHealthMonitor(
        enabled=False,
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: sent.append((url, payload)) or True,
    )

    # Unconfigured returns configured=False
    ok0, retry0, _, st0 = mon.send_user_webhook_test("sess-x")
    assert ok0 is False and retry0 == 0 and st0["configured"] is False

    # Configure and send immediate test (even at monotonic=0.0!)
    mon.set_user_webhook("sess-x", VALID_HOOK_A)
    ok1, retry1, msg1, st1 = mon.send_user_webhook_test("sess-x")
    assert ok1 is True and retry1 == 0
    assert st1["configured"] is True and st1["send_count"] == 0
    assert "thành công" in msg1.lower()
    assert len(sent) == 1
    embed = sent[0][1]["embeds"][0]
    assert embed["title"] == "🔔 Đã kết nối BK Plan · MyBK Monitor"
    assert embed["url"] == DKMH_PROBE_URL
    assert "content" not in sent[0][1]

    # Within 10s cooldown -> blocked with remaining seconds
    fake_mono[0] += 3.2
    ok2, retry2, _, _ = mon.send_user_webhook_test("sess-x")
    assert ok2 is False and retry2 == 7
    assert len(sent) == 1

    # After 10s elapsed -> allowed again
    fake_mono[0] += 7.0
    ok3, retry3, _, _ = mon.send_user_webhook_test("sess-x")
    assert ok3 is True and retry3 == 0
    assert len(sent) == 2


def test_user_webhook_dead_401_404_auto_cleanup_and_http_status(monkeypatch: pytest.MonkeyPatch):
    """Verify dead webhooks (HTTP 401/404) are auto-removed on recovery dispatch, while 500 is kept."""
    fake_mono = [100.0]
    probe_state = ["DOWN"]

    hook_404 = "https://discord.com/api/webhooks/100000000000000404/DeadToken404_abc"
    hook_401 = "https://discord.com/api/webhooks/100000000000000401/DeadToken401_abc"
    hook_500 = "https://discord.com/api/webhooks/100000000000000500/TempErr500_abc"

    def _sender(url: str, _payload: dict[str, Any]) -> tuple[bool, int | None]:
        if url == hook_404:
            return False, 404
        if url == hook_401:
            return False, 401
        return False, 500

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=_sender,
    )
    mon.set_user_webhook("s404", hook_404)
    mon.set_user_webhook("s401", hook_401)
    mon.set_user_webhook("s500", hook_500)

    # First probe DOWN, then recovery UP
    fake_mono[0] += 15.0
    mon.trigger_check_now()
    fake_mono[0] += 15.0
    probe_state[0] = "UP"
    mon.trigger_check_now()

    assert mon.get_user_webhook("s404")["configured"] is False
    assert mon.get_user_webhook("s401")["configured"] is False
    assert mon.get_user_webhook("s500")["configured"] is True
    assert mon.get_user_webhook("s500")["send_count"] == 0

    # Also test real _post_discord_webhook_status with mocked opener returning 404 and 204
    class _FakeResp:
        def __init__(self, status: int) -> None:
            self.status = status

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    class _FakeOpener404:
        def open(self, req: Request, timeout: float = 8.0) -> Any:
            raise HTTPError(req.full_url, 404, "Not Found", {}, BytesIO(b""))

    class _FakeOpener204:
        def open(self, _req: Request, timeout: float = 8.0) -> Any:
            return _FakeResp(204)

    monkeypatch.setattr(discord_webhooks_mod, "build_opener", lambda *_a: _FakeOpener404())
    assert _post_discord_webhook_status(hook_404, {"embeds": []}) == (False, 404)

    monkeypatch.setattr(discord_webhooks_mod, "build_opener", lambda *_a: _FakeOpener204())
    assert _post_discord_webhook_status(hook_404, {"embeds": []}) == (True, 204)

    # Also test real _post_discord_webhook_ex(wait=True) + _patch_discord_webhook_message
    captured_reqs: list[Request] = []

    class _FakeRespWithBody:
        def __init__(self, status: int, body: bytes = b"") -> None:
            self.status = status
            self._body = body

        def read(self, _n: int = -1) -> bytes:
            return self._body

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    class _FakeOpenerCapture:
        def __init__(self, status: int, body: bytes = b"") -> None:
            self._status = status
            self._body = body

        def open(self, req: Request, timeout: float = 8.0) -> Any:
            captured_reqs.append(req)
            return _FakeRespWithBody(self._status, self._body)

    monkeypatch.setattr(
        discord_webhooks_mod,
        "build_opener",
        lambda *_a: _FakeOpenerCapture(200, b'{"id": "1357924680135792468"}'),
    )
    ok_ex, st_ex, mid_ex = discord_webhooks_mod._post_discord_webhook_ex(
        hook_404, {"username": "BK Plan", "embeds": [{"title": "UP"}]}, wait=True
    )
    assert (ok_ex, st_ex, mid_ex) == (True, 200, "1357924680135792468")
    assert captured_reqs[-1].get_method() == "POST"
    assert "wait=true" in captured_reqs[-1].full_url

    monkeypatch.setattr(
        discord_webhooks_mod, "build_opener", lambda *_a: _FakeOpenerCapture(200, b"{}")
    )
    ok_patch, st_patch = discord_webhooks_mod._patch_discord_webhook_message(
        hook_404,
        "1357924680135792468",
        {"username": "ShouldStrip", "embeds": [{"title": "Edited"}]},
    )
    assert (ok_patch, st_patch) == (True, 200)
    assert captured_reqs[-1].get_method() == "PATCH"
    assert captured_reqs[-1].full_url.endswith("/messages/1357924680135792468")
    patch_sent_body = json.loads((captured_reqs[-1].data or b"{}").decode("utf-8"))
    assert "username" not in patch_sent_body
    assert patch_sent_body["embeds"] == [{"title": "Edited"}]

    # Verify background thread auto-removal when discord_sender is None
    done_ev = threading.Event()

    def _fake_post_ex(
        _url: str, _payload: dict[str, Any], *, wait: bool = False, timeout_sec: float = 8.0
    ):
        assert wait is True
        done_ev.set()
        return False, 404, None

    monkeypatch.setattr(discord_webhooks_mod, "_post_discord_webhook_ex", _fake_post_ex)
    bg_state = ["DOWN"]
    bg_mono = [100.0]
    bg_mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(bg_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: bg_mono[0],
        discord_sender=None,
    )
    bg_mon.set_user_webhook("bg-sub", hook_404)
    bg_mono[0] += 15.0
    bg_mon.trigger_check_now()
    bg_mono[0] += 15.0
    bg_state[0] = "UP"
    bg_mon.trigger_check_now()
    assert done_ev.wait(timeout=3.0)
    # Wait briefly for lock update right after _post_discord_webhook_status returns
    deadline = time.monotonic() + 2.0
    while bg_mon.get_user_webhook("bg-sub")["configured"] and time.monotonic() < deadline:
        time.sleep(0.02)
    assert bg_mon.get_user_webhook("bg-sub")["configured"] is False


def test_webapp_monitor_webhook_local_http_endpoints_and_security(tmp_path: Path):
    """Verify local HTTP GET/POST webhook routes, CSRF, cooldown 429, cap 429, and zero leaks."""
    fake_mono = [200.0]
    probe_state = ["DOWN"]
    sent: list[tuple[str, dict[str, Any]]] = []
    send_should_succeed = [True]

    def _sender(url: str, payload: dict[str, Any]) -> bool:
        sent.append((url, payload))
        return send_should_succeed[0]

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=_sender,
        max_user_webhooks=1,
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
    csrf_hdrs = {"X-CSRF-Token": st.csrf_token}

    try:
        # 1. GET /api/monitor/webhook starts unconfigured
        code, hdrs, raw = _http_call(f"{base}/api/monitor/webhook")
        assert code == 200
        assert "no-store" in hdrs.get("cache-control", "")
        d0 = json.loads(raw)
        assert d0["ok"] is True and d0["webhook"]["configured"] is False

        # 2. CSRF protection on all 3 POST endpoints
        for ep in (
            "/api/monitor/webhook",
            "/api/monitor/webhook/test",
            "/api/monitor/webhook/remove",
        ):
            c_no_csrf, _, _ = _http_call(f"{base}{ep}", method="POST", payload={})
            assert c_no_csrf == 403

        # 3. Allow header invariant preserved on unsupported methods
        c_del, h_del, _ = _http_call(f"{base}/api/monitor/webhook", method="DELETE")
        assert c_del == 405
        assert h_del.get("allow") == "GET, HEAD, POST"

        # 4. POST /api/monitor/webhook rejects SSRF & schema errors with 400
        c_bad, _, raw_bad = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": "http://127.0.0.1:8080/api/webhooks/1/a"},
            headers=csrf_hdrs,
        )
        assert c_bad == 400
        d_bad = json.loads(raw_bad)
        assert d_bad["ok"] is False
        assert INVALID_DISCORD_WEBHOOK_MSG in d_bad["error"]

        c_extra, _, raw_extra = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": VALID_HOOK_A, "unknown_key": 1},
            headers=csrf_hdrs,
        )
        assert c_extra == 400
        assert json.loads(raw_extra)["ok"] is False

        c_nonstrict, _, _ = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": VALID_HOOK_A, "send_test": "true"},
            headers=csrf_hdrs,
        )
        assert c_nonstrict == 400

        # 5. POST /api/monitor/webhook/test when unconfigured returns 400
        c_unconf, _, raw_unconf = _http_call(
            f"{base}/api/monitor/webhook/test",
            method="POST",
            payload={},
            headers=csrf_hdrs,
        )
        assert c_unconf == 400
        assert json.loads(raw_unconf)["ok"] is False

        # 6. POST /api/monitor/webhook with send_test=True saves & sends test ping
        c_save, _, raw_save = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": VALID_HOOK_A, "notify_on": "green", "send_test": True},
            headers=csrf_hdrs,
        )
        assert c_save == 200
        assert "SecretTokenAlpha" not in raw_save
        d_save = json.loads(raw_save)
        assert d_save["ok"] is True
        assert d_save["test_sent"] is True
        assert d_save["retry_after_s"] == 0
        assert d_save["webhook"]["configured"] is True
        assert d_save["webhook"]["masked"] == "discord/...5678"
        assert len(sent) == 1

        # 7. Immediate POST /api/monitor/webhook/test hits 429 + Retry-After header
        fake_mono[0] += 2.0
        c_cd, h_cd, raw_cd = _http_call(
            f"{base}/api/monitor/webhook/test",
            method="POST",
            payload={},
            headers=csrf_hdrs,
        )
        assert c_cd == 429
        assert int(h_cd.get("retry-after", "0")) == 8
        d_cd = json.loads(raw_cd)
        assert d_cd["ok"] is False and d_cd["retry_after_s"] == 8

        # 8. After cooldown, POST /api/monitor/webhook/test succeeds with 200
        fake_mono[0] += 9.0
        c_t2, _, raw_t2 = _http_call(
            f"{base}/api/monitor/webhook/test",
            method="POST",
            payload={},
            headers=csrf_hdrs,
        )
        assert c_t2 == 200
        d_t2 = json.loads(raw_t2)
        assert d_t2["ok"] is True and d_t2["sent"] is True
        assert len(sent) == 2

        # 9. Initial save with send_test=True when Discord rejects returns 200 + test_sent=False
        send_should_succeed[0] = False
        c_failtest, _, raw_failtest = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": VALID_HOOK_B, "notify_on": "green", "send_test": True},
            headers=csrf_hdrs,
        )
        assert c_failtest == 200
        assert "SecretTokenBeta" not in raw_failtest
        d_ft = json.loads(raw_failtest)
        assert d_ft["ok"] is True and d_ft["test_sent"] is False
        assert d_ft["webhook"]["configured"] is True
        assert d_ft["webhook"]["masked"] == "discord/...4321"
        send_should_succeed[0] = True

        # 10. Zero leakage in /api/monitor/status and SSE /api/monitor/events
        c_st, _, raw_st = _http_call(f"{base}/api/monitor/status")
        assert c_st == 200
        assert "SecretToken" not in raw_st
        assert "987654321098764321" not in raw_st
        assert json.loads(raw_st)["monitor"]["discord_configured"] is False

        c_sse, _, raw_sse = _http_call(f"{base}/api/monitor/events")
        assert c_sse == 200
        assert "event: monitor" in raw_sse
        assert "SecretToken" not in raw_sse
        assert "987654321098764321" not in raw_sse

        # 11. Remove webhook -> configured=False
        c_rm, _, raw_rm = _http_call(
            f"{base}/api/monitor/webhook/remove",
            method="POST",
            payload={},
            headers=csrf_hdrs,
        )
        assert c_rm == 200
        d_rm = json.loads(raw_rm)
        assert d_rm["ok"] is True
        assert d_rm["webhook"]["configured"] is False
        assert d_rm["message"] == "Đã tắt báo Discord."

        # 12. Cap exceeded via HTTP returns 429
        mon.set_user_webhook("other-session", VALID_HOOK_A)
        c_cap, _, raw_cap = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": VALID_HOOK_B, "send_test": False},
            headers=csrf_hdrs,
        )
        assert c_cap == 429
        assert json.loads(raw_cap)["ok"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_webapp_monitor_webhook_cloud_multi_session_isolation_and_presession_invariants(
    tmp_path: Path,
):
    """Verify per-session isolation in cloud mode and untouched pre-session /docs & /api/updates."""
    fake_mono = [500.0]
    probe_state = ["DOWN"]
    sent: list[tuple[str, dict[str, Any]]] = []

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 30, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: sent.append((url, payload)) or True,
    )
    server, _st = create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        cloud_mode=True,
        monitor=mon,
        start_monitor=False,
    )
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        # Pre-session invariants: /docs and /api/updates emit zero Set-Cookie and create zero sessions
        for pre_path in ("/docs", "/api/updates"):
            c_pre, h_pre, _ = _http_call(f"{base}{pre_path}")
            assert c_pre == 200
            assert "set-cookie" not in h_pre
            assert "no-cache" in h_pre.get("cache-control", "")

        _, _, health_raw = _http_call(f"{base}/health")
        assert json.loads(health_raw)["active_sessions"] == 0

        # Open two distinct browser sessions A and B
        cookie_a, csrf_a = _open_cloud_session(base)
        cookie_b, csrf_b = _open_cloud_session(base)
        assert cookie_a != cookie_b

        hdr_a = {"Cookie": cookie_a, "X-CSRF-Token": csrf_a}
        hdr_b = {"Cookie": cookie_b, "X-CSRF-Token": csrf_b}

        # Session A registers VALID_HOOK_A
        c_a, _, raw_a = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": VALID_HOOK_A, "notify_on": "green", "send_test": False},
            headers=hdr_a,
        )
        assert c_a == 200
        assert json.loads(raw_a)["webhook"]["masked"] == "discord/...5678"

        # Session B still sees unconfigured (complete isolation)
        c_b_get, _, raw_b_get = _http_call(
            f"{base}/api/monitor/webhook", headers={"Cookie": cookie_b}
        )
        assert c_b_get == 200
        assert json.loads(raw_b_get)["webhook"]["configured"] is False
        assert "5678" not in raw_b_get

        # Session B registers VALID_HOOK_B
        c_b, _, raw_b = _http_call(
            f"{base}/api/monitor/webhook",
            method="POST",
            payload={"webhook_url": VALID_HOOK_B, "notify_on": "green", "send_test": False},
            headers=hdr_b,
        )
        assert c_b == 200
        assert json.loads(raw_b)["webhook"]["masked"] == "discord/...4321"

        # Session B removes its webhook -> Session A remains active
        c_b_rm, _, _ = _http_call(
            f"{base}/api/monitor/webhook/remove",
            method="POST",
            payload={},
            headers=hdr_b,
        )
        assert c_b_rm == 200

        c_a_get, _, raw_a_get = _http_call(
            f"{base}/api/monitor/webhook", headers={"Cookie": cookie_a}
        )
        assert c_a_get == 200
        assert json.loads(raw_a_get)["webhook"]["configured"] is True
        assert json.loads(raw_a_get)["webhook"]["masked"] == "discord/...5678"

        # Probe transitions DOWN -> UP -> notifies ONLY Session A
        fake_mono[0] += 15.0
        mon.trigger_check_now()  # INIT -> DOWN
        assert sent == []

        fake_mono[0] += 15.0
        probe_state[0] = "UP"
        mon.trigger_check_now()  # DOWN -> UP
        assert len(sent) == 1
        assert sent[0][0] == VALID_HOOK_A

        # Session A GET reflects send_count == 1 without leaking URL
        _, _, raw_a_after = _http_call(f"{base}/api/monitor/webhook", headers={"Cookie": cookie_a})
        assert "SecretTokenAlpha" not in raw_a_after
        assert json.loads(raw_a_after)["webhook"]["send_count"] == 1
    finally:
        server.shutdown()
        server.server_close()


def test_mybk_monitor_probes_home_action_and_detects_dkmh_overload_banners():
    """Guard against false-green UP when /dkmh/home.action returns DKMH crowd-control banners."""
    assert DKMH_PROBE_URL == "https://mybk.hcmut.edu.vn/dkmh/home.action"

    # Both HTTP 503 and HTTP 200 overload text (ASCII and Vietnamese diacritics) -> OVERLOAD
    overload_samples = (
        "He thong DKMH dang dong, vui long cho 30 giay roi thu lai.",
        "He thong DKMH dang dong, vui long cho 10 giay roi thu lai",
        "Hệ thống ĐKMH đang đông, vui lòng chờ 15 giây rồi thử lại.",
        "Hệ thống đang quá tải, vui lòng quay lại sau.",
        "Hệ thống đang bảo trì định kỳ.",
        "Vui lòng chờ 20 giây rồi thử lại",
    )
    for sample in overload_samples:
        assert health_prober_mod.classify_body(sample) == "OVERLOAD", f"Missed overload: {sample!r}"

    # Normal healthy HTML stays CLEAN
    assert (
        health_prober_mod.classify_body(
            "<html><head><title>HCMUT - Central Authentication Service</title></head><body>Vui lòng đăng nhập</body></html>"
        )
        == "CLEAN"
    )
    assert (
        health_prober_mod.classify_body("<html><body>Đăng ký môn học HK262</body></html>")
        == "CLEAN"
    )

    # Regression: HTTP 503 and HTTP 200 with DKMH overload banner must evaluate to DOWN (never UP)
    # and must NOT probe SSO or trigger green-recovery Discord webhook.
    probed_urls: list[str] = []
    sent: list[tuple[str, dict[str, Any]]] = []
    fake_mono = [500.0]
    mode = ["OVERLOAD_503"]

    def _probe(url: str, _timeout: float) -> ProbeResult:
        probed_urls.append(url)
        if url == DKMH_PROBE_URL:
            if mode[0] == "OVERLOAD_503":
                return ProbeResult(True, 503, 190, body_class="OVERLOAD")
            if mode[0] == "OVERLOAD_200":
                return ProbeResult(True, 200, 140, body_class="OVERLOAD")
            return ProbeResult(True, 200, 180, body_class="CLEAN")
        return ProbeResult(True, 200, 150, body_class="CLEAN")

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_probe,
        now_fn=lambda: datetime(2026, 12, 8, 15, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: sent.append((url, payload)) or True,
    )
    mon.set_user_webhook("sess-overload", VALID_HOOK_A, notify_on="green")

    ok1, _, snap1 = mon.trigger_check_now()
    assert ok1 is True
    assert snap1["status"] == "DOWN"
    assert snap1["dkmh"]["ok"] is False
    assert "đang đông" in snap1["dkmh"]["detail"]
    assert probed_urls == [DKMH_PROBE_URL]
    assert sent == []

    fake_mono[0] += 15.0
    mode[0] = "OVERLOAD_200"
    ok2, _, snap2 = mon.trigger_check_now()
    assert ok2 is True
    assert snap2["status"] == "DOWN"
    assert snap2["dkmh"]["ok"] is False
    assert snap2["dkmh"]["http_status"] == 200
    assert sent == []

    # Only when /dkmh/home.action + SSO are both cleanly healthy does it transition DOWN -> UP & notify!
    fake_mono[0] += 15.0
    mode[0] = "UP"
    ok3, _, snap3 = mon.trigger_check_now()
    assert ok3 is True
    assert snap3["status"] == "UP"
    assert len(sent) == 1
    assert sent[0][0] == VALID_HOOK_A


def test_user_webhook_antiflapping_cooldown_hysteresis_and_live_edit():
    """Verify instant leading-edge ping, 5m cooldown, >=2 DOWN re-arm, and silent PATCH live-edits."""
    fake_mono = [1000.0]
    probe_state = ["DOWN"]
    posts: list[tuple[str, dict[str, Any]]] = []
    edits: list[tuple[str, str, dict[str, Any]]] = []
    next_msg_id = [1000000000000000001]
    edit_status_override: list[tuple[bool, int | None] | None] = [None]

    def _sender(url: str, payload: dict[str, Any]) -> tuple[bool, int | None, str | None]:
        posts.append((url, payload))
        mid = str(next_msg_id[0])
        next_msg_id[0] += 1
        return True, 200, mid

    def _editor(url: str, msg_id: str, payload: dict[str, Any]) -> tuple[bool, int | None]:
        edits.append((url, msg_id, payload))
        if edit_status_override[0] is not None:
            return edit_status_override[0]
        return True, 200

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 15, 31, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=_sender,
        discord_editor=_editor,
    )
    mon.set_user_webhook("sess-flap", VALID_HOOK_A, notify_on="green")

    def _step(state: str, dt: float = 20.0) -> None:
        fake_mono[0] += dt
        probe_state[0] = state
        ok, _, _ = mon.trigger_check_now()
        assert ok is True

    # 1. Extended outage (4 consecutive DOWNs): completely silent
    for _ in range(4):
        _step("DOWN")
    assert len(posts) == 0 and len(edits) == 0

    # 2. First GREEN sample: instant 0-delay leading-edge PING mentioning outage streak!
    _step("UP")
    assert len(posts) == 1 and len(edits) == 0
    assert "vừa mở Xanh" in posts[0][1]["embeds"][0]["title"]
    assert "4 nhịp lỗi" in posts[0][1]["embeds"][0]["description"]
    first_mid = "1000000000000000001"

    # 3. Consecutive UP #2 & UP #3 silently PATCH the same message; UP #4 is deduplicated (0 calls)
    _step("UP")
    assert len(posts) == 1 and len(edits) == 1
    assert edits[0][1] == first_mid
    assert "username" not in edits[0][2]
    assert "2 nhịp liên tiếp" in edits[0][2]["embeds"][0]["title"]

    _step("UP")
    assert len(posts) == 1 and len(edits) == 2
    assert "XANH ỔN ĐỊNH" in edits[1][2]["embeds"][0]["title"]

    _step("UP")
    assert len(posts) == 1 and len(edits) == 2  # Deduped: stays quiet once stable!

    # 4. Drops back to DOWN x2: silently PATCHes existing message once to "vừa đóng lại", 0 pings
    _step("DOWN")
    assert len(posts) == 1 and len(edits) == 3
    assert "vừa đóng lại" in edits[2][2]["embeds"][0]["title"]
    _step("DOWN")
    assert len(posts) == 1 and len(edits) == 3  # Deduped while staying DOWN

    # 5. Flaps back UP inside 5-minute cooldown -> NO new ping, silently PATCHes message to green
    _step("UP")
    assert len(posts) == 1 and len(edits) == 4
    assert "bật Xanh lại" in edits[3][2]["embeds"][0]["title"]

    # 6. Stabilizes UP x3 during cooldown (disarms old outage), then >5m later has a 1-red glitch & SLOW glitch:
    _step("UP")
    _step("UP")
    assert len(posts) == 1
    _step("SLOW", dt=320.0)  # Past 5m cooldown, but SLOW is not a full outage!
    _step("UP")
    assert len(posts) == 1  # Zero spam on UP -> SLOW -> UP!

    _step("DOWN")  # Only 1 isolated red blip (< 2 re-arm threshold)
    _step("UP")
    assert len(posts) == 1  # Zero spam on isolated 1-red blip!

    # 7. Real new outage (>= 2 consecutive DOWNs) after cooldown -> next UP fires NEW PING #2!
    _step("DOWN")
    _step("DOWN")
    _step("UP")
    assert len(posts) == 2
    assert mon.get_user_webhook("sess-flap")["send_count"] == 2

    # 8. If Discord returns 404 on PATCH (user deleted old message), clear message_id but keep subscriber!
    edit_status_override[0] = (False, 404)
    edits_before = len(edits)
    _step("DOWN")
    assert len(edits) == edits_before + 1
    assert mon.get_user_webhook("sess-flap")["configured"] is True
    # Subsequent transitions stop trying to PATCH the deleted message
    _step("UP")
    assert len(edits) == edits_before + 1


def test_discord_post_and_edit_url_builders_and_ssrf_safety():
    """Verify ?wait=true and PATCH /messages/{id} URL builders enforce strict Discord allowlist."""
    # Preserves thread_id while appending wait=true
    hook_with_thread = f"{VALID_HOOK_A}?thread_id=998877665544332211"
    post_url = discord_webhooks_mod._build_discord_post_url(hook_with_thread, wait=True)
    assert post_url.startswith(f"{VALID_HOOK_A}?")
    assert "thread_id=998877665544332211" in post_url
    assert "wait=true" in post_url

    # Edit URL places /messages/{id} before query, preserves numeric thread_id, drops wait
    edit_url = discord_webhooks_mod._build_discord_edit_url(
        f"{VALID_HOOK_A}?wait=true&thread_id=998877665544332211",
        "1234567890123456789",
    )
    assert edit_url == f"{VALID_HOOK_A}/messages/1234567890123456789?thread_id=998877665544332211"

    # Rejects traversal / non-numeric message IDs / non-Discord URLs
    assert discord_webhooks_mod._build_discord_edit_url(VALID_HOOK_A, "../123456789012") == ""
    assert discord_webhooks_mod._build_discord_edit_url(VALID_HOOK_A, "abc1234567890") == ""
    assert (
        discord_webhooks_mod._build_discord_edit_url(
            "https://evil.example/api/webhooks/1/a", "123456789012"
        )
        == ""
    )
    assert (
        discord_webhooks_mod._build_discord_post_url("http://127.0.0.1/api/webhooks/1/a", wait=True)
        == ""
    )
    # Arbitrary query params rejected on both POST and PATCH builders (H-SEC-5)
    assert discord_webhooks_mod._build_discord_post_url(f"{VALID_HOOK_A}?a=1", wait=False) == ""
    assert discord_webhooks_mod._build_discord_post_url(f"{VALID_HOOK_A}?a=1", wait=True) == ""
    assert (
        discord_webhooks_mod._build_discord_edit_url(f"{VALID_HOOK_A}?a=1", "1234567890123456789")
        == ""
    )


def test_discord_webhook_canonicalization_dedup_cooldown_persistence_and_ip_rate_limit():
    """Verify H-SEC-5: canonicalization, arbitrary query rejection, dedup, cooldown persistence, IP limit."""
    # 1. Arbitrary query parameters rejected; host aliases + wait stripped to canonical discord.com
    for bad_q in (
        f"{VALID_HOOK_A}?a=1",
        f"{VALID_HOOK_A}?foo=bar&thread_id=12345",
        f"{VALID_HOOK_A}?thread_id=notdigits",
        f"{VALID_HOOK_A}?thread_id=111&thread_id=222",
        f"{VALID_HOOK_A}?wait=maybe",
        f"{VALID_HOOK_A}?=1",
    ):
        assert validate_discord_webhook(bad_q) is False
        assert discord_webhooks_mod.canonicalize_discord_webhook(bad_q) == ""

    ptb_variant = VALID_HOOK_A.replace("https://discord.com/", "https://ptb.discord.com/")
    canary_variant = VALID_HOOK_A.replace("https://discord.com/", "https://canary.discordapp.com/")
    assert (
        discord_webhooks_mod.canonicalize_discord_webhook(f"{ptb_variant}?wait=true")
        == VALID_HOOK_A
    )
    assert (
        discord_webhooks_mod.canonicalize_discord_webhook(
            f"{canary_variant}?wait=false&thread_id=555666"
        )
        == f"{VALID_HOOK_A}?thread_id=555666"
    )

    # 2. Deduplication by canonical (webhook_id, token) across subscribers + remove/set cooldown persistence
    fake_mono = [1000.0]
    probe_state = ["DOWN"]
    posts: list[tuple[str, dict[str, Any]]] = []

    mon = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda url, payload: (
            posts.append((url, payload)) or (True, 200, "1000000000000000009")
        ),
        user_webhook_ip_rate_limit=3,
        user_webhook_ip_rate_window_seconds=60.0,
    )

    # Session 1 registers VALID_HOOK_A; Session 2 registers ptb alias of SAME (wid, token)
    mon.set_user_webhook("sess-1", VALID_HOOK_A, client_ip="203.0.113.10")
    mon.set_user_webhook("sess-2", ptb_variant, client_ip="203.0.113.11")
    # Deduplicated: only 1 active subscriber owns (wid, token)
    assert mon.get_user_webhook("sess-1")["configured"] is False
    assert mon.get_user_webhook("sess-2")["configured"] is True

    # Test ping cooldown cannot be bypassed by remove+set or host tweak or new session
    ok_t1, retry_t1, _, _ = mon.send_user_webhook_test("sess-2", client_ip="203.0.113.11")
    assert ok_t1 is True and retry_t1 == 0
    assert len(posts) == 1
    assert posts[0][0] == VALID_HOOK_A  # Canonicalized to discord.com

    fake_mono[0] += 2.0
    mon.remove_user_webhook("sess-2")
    mon.set_user_webhook("sess-2", canary_variant, client_ip="203.0.113.11")
    ok_t2, retry_t2, _, _ = mon.send_user_webhook_test("sess-2", client_ip="203.0.113.11")
    assert ok_t2 is False and retry_t2 == 8
    assert len(posts) == 1

    # Alert cooldown (5 min) also survives remove+set + recovery fires only ONCE (no amplification)
    posts.clear()
    fake_mono[0] += 20.0
    mon.trigger_check_now()  # INIT -> DOWN
    fake_mono[0] += 20.0
    probe_state[0] = "UP"
    mon.trigger_check_now()  # DOWN -> UP -> 1 alert
    assert len(posts) == 1

    fake_mono[0] += 20.0
    mon.remove_user_webhook("sess-2")
    mon.set_user_webhook("sess-3", ptb_variant, client_ip="203.0.113.12")
    probe_state[0] = "DOWN"
    mon.trigger_check_now()
    fake_mono[0] += 20.0
    mon.trigger_check_now()
    fake_mono[0] += 20.0
    probe_state[0] = "UP"
    mon.trigger_check_now()  # Still inside 300s alert cooldown -> 0 new POSTs!
    assert len(posts) == 1

    # 3. Per-IP sliding-window rate limit helper
    assert mon.check_webhook_ip_rate_limit("198.51.100.7") == (True, 0)
    assert mon.check_webhook_ip_rate_limit("198.51.100.7") == (True, 0)
    assert mon.check_webhook_ip_rate_limit("198.51.100.7") == (True, 0)
    allowed4, retry4 = mon.check_webhook_ip_rate_limit("198.51.100.7")
    assert allowed4 is False and retry4 >= 1
    fake_mono[0] += 61.0
    assert mon.check_webhook_ip_rate_limit("198.51.100.7") == (True, 0)


def test_monitor_challenge_overflow_slow_patch_backoff_async_order_and_overload_detection(
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify M-MON-1, M-MON-2, M-MON-3, M-MON-4, and L-MON error sanitization."""
    # 1. M-MON-1: challenge_streak=1025 does NOT raise OverflowError
    p_start = health_prober_mod.parse_vn_datetime(
        health_prober_mod.DEFAULT_PEAK_START, health_prober_mod.DEFAULT_PEAK_START
    )
    p_end = health_prober_mod.parse_vn_datetime(
        health_prober_mod.DEFAULT_PEAK_END, health_prober_mod.DEFAULT_PEAK_END
    )
    delay, mode = health_prober_mod.compute_next_interval_seconds(
        datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        "CHALLENGE",
        1025,
        peak_start=p_start,
        peak_end=p_end,
        rng=lambda lo, _hi: lo,
    )
    assert mode == "backoff" and delay == 240.0

    # M-MON-1: _probe_in_flight always resets in finally even if _now_fn raises
    boom_now = [False]

    def _flaky_now() -> datetime:
        if boom_now[0]:
            boom_now[0] = False
            raise RuntimeError("clock glitch")
        return datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ)

    mon_err = MybkHealthMonitor(
        enabled=True,
        probe_fn=lambda _u, _t: ProbeResult(True, 200, 120),
        now_fn=_flaky_now,
    )
    boom_now[0] = True
    with pytest.raises(RuntimeError, match="clock glitch"):
        mon_err.trigger_check_now()
    assert mon_err.get_snapshot()["probe_in_flight"] is False

    # 2. M-MON-2: SLOW alert does NOT fire spurious immediate PATCH on consecutive SLOW;
    #    down_streak_since_alert resets on every UP
    fake_mono = [500.0]
    probe_state = ["DOWN"]
    posts: list[tuple[str, dict[str, Any]]] = []
    edits: list[tuple[str, str, dict[str, Any]]] = []

    mon_slow = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(probe_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: fake_mono[0],
        discord_sender=lambda u, p: posts.append((u, p)) or (True, 200, "2000000000000000001"),
        discord_editor=lambda u, m, p: edits.append((u, m, p)) or (True, 200),
    )
    mon_slow.set_user_webhook("sess-slow", VALID_HOOK_A, notify_on="usable")
    fake_mono[0] += 15.0
    mon_slow.trigger_check_now()  # DOWN
    fake_mono[0] += 15.0
    probe_state[0] = "SLOW"
    mon_slow.trigger_check_now()  # DOWN -> SLOW (1 POST)
    assert len(posts) == 1 and len(edits) == 0
    fake_mono[0] += 15.0
    mon_slow.trigger_check_now()  # SLOW -> SLOW (0 spurious PATCH!)
    assert len(posts) == 1 and len(edits) == 0

    # Verify down_streak_since_alert resets on EVERY UP even when armed=True
    with mon_slow.lock:
        sub_s = mon_slow._user_webhooks["sess-slow"]
        sub_s.armed = True
        sub_s.down_streak_since_alert = 3
    fake_mono[0] += 15.0
    probe_state[0] = "UP"
    mon_slow.trigger_check_now()
    with mon_slow.lock:
        assert mon_slow._user_webhooks["sess-slow"].down_streak_since_alert == 0

    # 3. M-MON-2: Serialized async delivery drops stale PATCHes & prevents double-POST
    first_patch_started = threading.Event()
    release_first_patch = threading.Event()
    async_patches: list[str] = []

    def _fake_async_post_ex(
        _u: str, _p: dict[str, Any], *, wait: bool = False, timeout_sec: float = 8.0
    ):
        return True, 200, "3000000000000000001"

    def _fake_async_patch(_u: str, _mid: str, payload: dict[str, Any], timeout_sec: float = 8.0):
        title = payload["embeds"][0]["title"]
        async_patches.append(title)
        if len(async_patches) == 1:
            first_patch_started.set()
            release_first_patch.wait(timeout=3.0)
        return True, 200

    monkeypatch.setattr(discord_webhooks_mod, "_post_discord_webhook_ex", _fake_async_post_ex)
    monkeypatch.setattr(discord_webhooks_mod, "_patch_discord_webhook_message", _fake_async_patch)
    async_mono = [100.0]
    async_state = ["DOWN"]
    mon_async = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(async_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: async_mono[0],
        discord_sender=None,
        discord_editor=None,
    )
    mon_async.set_user_webhook("sub-async", VALID_HOOK_A, notify_on="green")
    try:
        async_mono[0] += 15.0
        mon_async.trigger_check_now()  # DOWN
        async_mono[0] += 15.0
        async_state[0] = "UP"
        mon_async.trigger_check_now()  # DOWN -> UP (async POST)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with mon_async.lock:
                if mon_async._user_webhooks["sub-async"].last_message_id:
                    break
            time.sleep(0.01)
        assert mon_async._user_webhooks["sub-async"].last_message_id == "3000000000000000001"

        # Trigger PATCH #1 (UP:2) and block it, then queue PATCH #2 (DOWN) and PATCH #3 (SLOW)
        async_mono[0] += 15.0
        mon_async.trigger_check_now()  # UP:2 -> PATCH #1 starts and blocks
        assert first_patch_started.wait(timeout=2.0)

        async_mono[0] += 15.0
        async_state[0] = "DOWN"
        mon_async.trigger_check_now()  # Queues PATCH #2 (DOWN)
        async_mono[0] += 15.0
        async_state[0] = "SLOW"
        mon_async.trigger_check_now()  # Queues PATCH #3 (SLOW), superseding PATCH #2!

        release_first_patch.set()
        deadline2 = time.monotonic() + 2.0
        while time.monotonic() < deadline2:
            with mon_async.lock:
                if mon_async._user_webhooks["sub-async"].last_edited_state == "SLOW":
                    break
            time.sleep(0.01)
        # PATCH #2 (DOWN) was dropped as stale; only PATCH #1 and PATCH #3 executed!
        assert len(async_patches) == 2
        assert "chậm" in async_patches[-1].lower()
    finally:
        release_first_patch.set()
        mon_async.stop()

    # 4. M-MON-3: trigger_check_now honors CHALLENGE backoff
    ch_mono = [200.0]
    ch_state = ["CHALLENGE"]
    mon_ch = MybkHealthMonitor(
        enabled=True,
        cooldown_seconds=12.0,
        probe_fn=_make_stateful_probe(ch_state),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
        monotonic_fn=lambda: ch_mono[0],
        rng_fn=lambda lo, _hi: lo,
    )
    ok_c1, _, snap_c1 = mon_ch.trigger_check_now()
    assert ok_c1 is True and snap_c1["status"] == "CHALLENGE"
    ch_mono[0] += 15.0  # > 12s normal cooldown, but < 30s CHALLENGE backoff!
    ok_c2, retry_c2, _ = mon_ch.trigger_check_now()
    assert ok_c2 is False and retry_c2 == 15
    ch_mono[0] += 16.0  # Past 30s backoff
    ch_state[0] = "UP"
    ok_c3, _, snap_c3 = mon_ch.trigger_check_now()
    assert ok_c3 is True and snap_c3["status"] == "UP"

    # 5. M-MON-4: HTML entities + newline split -> OVERLOAD; bad 3xx redirect -> DOWN (no SSO probe)
    assert (
        health_prober_mod.classify_body("H&#7879; th&#7889;ng &#272;KMH &#273;ang &#273;&ocirc;ng")
        == "OVERLOAD"
    )
    assert health_prober_mod.classify_body("Hệ thống ĐKMH\n   đang\tđông") == "OVERLOAD"

    for bad_loc in (
        "/dkmh/busy.jsp",
        "/dkmh/closed.action",
        "https://mybk.hcmut.edu.vn/dkmh/overload.html",
        "https://mybk.hcmut.edu.vn/dkmh/quatai.jsp",
        "https://mybk.hcmut.edu.vn/dkmh/wait.html",
        "https://mybk.hcmut.edu.vn/dkmh/dong.html",
        "https://mybk.hcmut.edu.vn/notice.html",
        "https://evil.example/cas/login",
        "",
    ):
        probed: list[str] = []

        def _bad_redir_probe(
            url: str, _t: float, loc: str = bad_loc, seen: list[str] = probed
        ) -> ProbeResult:
            seen.append(url)
            return ProbeResult(True, 302, 110, location=loc)

        ev = health_prober_mod.run_two_stage_probe(probe_fn=_bad_redir_probe)
        assert ev.status == "DOWN", f"Location {bad_loc!r} must be DOWN"
        assert probed == [DKMH_PROBE_URL], f"Should not probe SSO on bad redirect {bad_loc!r}"

    # Healthy /dkmh/login.action redirect still probes SSO and reports UP
    ev_ok = health_prober_mod.run_two_stage_probe(
        probe_fn=lambda url, _t: (
            ProbeResult(True, 302, 100, location="/dkmh/login.action")
            if url == DKMH_PROBE_URL
            else ProbeResult(True, 200, 120)
        )
    )
    assert ev_ok.status == "UP"

    # 6. L-MON: Sanitize raw str(exc) in public snapshots
    secret_marker = "INTERNAL_PROXY_SECRET_10_0_0_99"
    mon_exc = MybkHealthMonitor(
        enabled=True,
        probe_fn=lambda _u, _t: (_ for _ in ()).throw(RuntimeError(f"boom {secret_marker}")),
        now_fn=lambda: datetime(2026, 12, 8, 10, 0, 0, tzinfo=VN_TZ),
    )
    ok_e, _, snap_e = mon_exc.trigger_check_now()
    assert ok_e is True and snap_e["status"] == "DOWN"
    assert secret_marker not in json.dumps(snap_e)

from __future__ import annotations

import http.client
import json
import re
import shutil
import socket
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner import webapp
from hcmut_planner.app import errors as app_errors
from hcmut_planner.app import queues as app_queues
from hcmut_planner.app import routes_workspace as app_routes_workspace
from hcmut_planner.app import state as app_state

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
ERROR_HTML = WEB_DIR / "error.html"
INDEX_HTML = WEB_DIR / "index.html"
STYLES_CSS = WEB_DIR / "styles.css"
APP_JS = WEB_DIR / "app.js"

ALL_ERROR_CODES = (400, 403, 404, 405, 413, 429, 500, 502, 503, 504)
EXPECTED_THEMES = (
    ("pure-black", "dark", "#000000"),
    ("graphite-amber", "dark", "#121110"),
    ("obsidian-pine", "dark", "#070d0a"),
    ("noir-burgundy", "dark", "#0f090b"),
    ("warm-paper", "light", "#f4f1e8"),
    ("swiss-ash", "light", "#f3f3f4"),
)
FORBIDDEN_OCEAN_BLUE_RE = re.compile(
    r"(dce4f0|0066dc|3b96ff|38bdf8|0b111e|0f172a|0b4ea2|09101f|121f3a|edf4fc|f9fbff)",
    re.IGNORECASE,
)


@contextmanager
def _running_server(
    tmp_path: Path,
    *,
    public_demo: bool = False,
    cloud_mode: bool = False,
) -> Iterator[tuple[str, int, app_state.AppState]]:
    server, state = webapp.create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        public_demo=public_demo,
        cloud_mode=cloud_mode,
    )
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "127.0.0.1", port, state
    finally:
        server.shutdown()
        thread.join(timeout=3.0)
        server.server_close()


def _http_request(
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


def _extract_scripts(html_text: str) -> list[str]:
    return re.findall(r"<script>(.*?)</script>", html_text, flags=re.DOTALL | re.IGNORECASE)


def test_render_error_page_all_statuses_and_theme_security_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert set(app_errors.ERROR_CATALOG.keys()) == set(ALL_ERROR_CODES)

    for code in ALL_ERROR_CODES:
        retry = 12 if code in {429, 503} else None
        allow = app_errors.ALLOWED_METHODS if code == 405 else ""
        rendered = app_errors.render_error_page(
            code,
            request_path="/demo-missing" if code in {404, 405} else "",
            retry_after=retry,
            allow_methods=allow,
        ).decode("utf-8")

        assert '<html lang="vi" data-theme="pure-black" data-scheme="dark">' in rendered
        assert '<meta name="theme-color" content="#000000">' in rendered
        assert "fill='%2309090B'" in rendered
        assert 'fill="currentColor"' in rendered
        assert 'stroke="var(--brand-arrow, #3ecf8e)"' in rendered
        assert f"<title>{code} — " in rendered
        assert f"HTTP {code}" in rendered
        assert (
            '<section class="err-card" aria-labelledby="errHeading" aria-describedby="errDesc"'
            in rendered
        )
        assert 'class="err-card" role="alert"' not in rendered
        assert "--glass-pane" not in rendered
        assert "--surface-float" not in rendered
        assert "Object.prototype.hasOwnProperty.call(M, raw)" in rendered
        assert 'id="errPrimaryAction"' in rendered
        assert rendered.count("<main") == 1
        assert rendered.count("<h1") == 1
        assert "http://" not in rendered and "https://" not in rendered
        assert '<link rel="stylesheet"' not in rendered.lower()
        assert "<script src=" not in rendered.lower()
        assert FORBIDDEN_OCEAN_BLUE_RE.search(rendered) is None
        assert "font-style: italic" not in rendered
        assert "transition: all" not in rendered
        assert "@media (prefers-reduced-motion: reduce)" in rendered
        assert "@media (prefers-reduced-transparency: reduce)" in rendered
        assert "@media (forced-colors: active)" in rendered
        assert "@media (max-width: 768px)" in rendered
        assert "bkplan_theme" in rendered
        assert "bkplan_custom_theme_v1" in rendered
        for theme_id, _, _ in EXPECTED_THEMES:
            assert f'"{theme_id}"' in rendered
        assert rendered.index("<script>") < rendered.index("<style>")

    # Traversal paths omitted; long paths safely truncated; placeholders not double-expanded
    trav_html = app_errors.render_error_page(404, request_path="/a/../etc/passwd").decode("utf-8")
    assert "etc/passwd" not in trav_html
    enc_trav_html = app_errors.render_error_page(404, request_path="/%2e%2e/secret").decode("utf-8")
    assert "secret" not in enc_trav_html
    long_path = "/" + ("x" * 240)
    long_html = app_errors.render_error_page(404, request_path=long_path).decode("utf-8")
    assert ("x" * 165) not in long_html
    assert "…" in long_html
    token_html = app_errors.render_error_page(404, request_path="/__ERR_TITLE__").decode("utf-8")
    assert "/__ERR_TITLE__" in token_html

    # 500 defense-in-depth: never reflect detail into HTML
    s500_html = app_errors.render_error_page(500, detail="SECRET_500_TOKEN").decode("utf-8")
    assert "SECRET_500_TOKEN" not in s500_html

    # Hardcoded fallback when error.html cannot be read
    monkeypatch.setattr(app_errors, "_WEB_DIR", tmp_path)
    fallback_html = app_errors.render_error_page(503, retry_after=15).decode("utf-8")
    assert 'role="alert"' in fallback_html
    assert 'id="errPrimaryAction"' in fallback_html
    assert 'id="errCountdown"' in fallback_html
    assert 'data-retry-after="15"' in fallback_html
    assert "http://" not in fallback_html and "https://" not in fallback_html
    monkeypatch.undo()

    if shutil.which("node") is None:
        return

    # Validate inline JS syntax + anti-FOUC theme engine + countdown behavior under Node vm
    sample_html = app_errors.render_error_page(429, retry_after=12).decode("utf-8")
    scripts = _extract_scripts(sample_html)
    assert len(scripts) == 2

    boot_js, runtime_js = scripts
    preset_cases = [
        (None, None, "pure-black", "dark", "#000000"),
        ("dark", None, "pure-black", "dark", "#000000"),
        ("light", None, "warm-paper", "light", "#f4f1e8"),
        ("unknown", None, "pure-black", "dark", "#000000"),
        ("toString", None, "pure-black", "dark", "#000000"),
        ("constructor", None, "pure-black", "dark", "#000000"),
        *[(tid, None, tid, scheme, color) for tid, scheme, color in EXPECTED_THEMES],
        ("custom", "{bad-json", "pure-black", "dark", "#000000"),
        (
            "custom",
            json.dumps({"canvas": "blue", "accent": "#ffffff"}),
            "pure-black",
            "dark",
            "#000000",
        ),
    ]
    custom_cases = [
        (
            json.dumps(
                {
                    "canvas": "#000000",
                    "surface": "#121214",
                    "autoSurface": True,
                    "accent": "#a78bfa",
                }
            ),
            "dark",
            "#000000",
            "#a78bfa",
        ),
        (
            json.dumps({"canvas": "#f5f2eb", "autoSurface": True, "accent": "#8b4a1e"}),
            "light",
            "#f5f2eb",
            "#8b4a1e",
        ),
    ]

    harness = r"""
const vm = require("vm");
const [bootSrc, runtimeSrc, presetJson, customJson] = process.argv.slice(1);
new vm.Script(bootSrc);
new vm.Script(runtimeSrc);

function runBoot(themeVal, customVal) {
  let metaColor = "";
  const props = new Map();
  const root = {
    dataset: {},
    style: {
      colorScheme: "",
      setProperty: (k, v) => props.set(k, String(v)),
    },
  };
  const sandbox = {
    localStorage: {
      getItem: (k) => (k === "bkplan_theme" ? themeVal : k === "bkplan_custom_theme_v1" ? customVal : null),
    },
    document: {
      documentElement: root,
      querySelector: (sel) => (sel === 'meta[name="theme-color"]' ? { setAttribute: (_k, v) => { metaColor = v; } } : null),
    },
  };
  vm.runInNewContext(bootSrc, sandbox);
  return { root, metaColor, props };
}

for (const [t, c, expId, expScheme, expColor] of JSON.parse(presetJson)) {
  const res = runBoot(t, c);
  if (
    res.root.dataset.theme !== expId ||
    res.root.dataset.scheme !== expScheme ||
    res.root.style.colorScheme !== expScheme ||
    res.metaColor !== expColor ||
    res.props.size !== 0
  ) {
    console.error("BOOT PRESET FAIL", { t, c, res });
    process.exit(1);
  }
}

const requiredCustomVars = [
  "--canvas",
  "--accent",
  "--subcard-bg",
  "--accent-soft",
  "--accent-border",
  "--brand-bg",
  "--brand-fg",
  "--brand-border",
  "--brand-arrow",
];
for (const [customVal, expScheme, expCanvas, expAccent] of JSON.parse(customJson)) {
  const res = runBoot("custom", customVal);
  if (
    res.root.dataset.theme !== "custom" ||
    res.root.dataset.scheme !== expScheme ||
    res.metaColor !== expCanvas ||
    res.props.get("--canvas") !== expCanvas ||
    res.props.get("--accent") !== expAccent ||
    res.props.has("--glass-pane") ||
    res.props.has("--surface-float") ||
    requiredCustomVars.some((k) => !res.props.has(k))
  ) {
    console.error("BOOT CUSTOM FAIL", { customVal, props: Object.fromEntries(res.props) });
    process.exit(1);
  }
}

// Countdown runtime test: wall-clock deadline + visibilitychange + milestone flags
function runCountdownScenario(initialSec) {
  let nowMs = 1700000000000;
  let intervalFn = null;
  let visibilityFn = null;
  let cleared = false;
  const liveUpdates = [];
  const classes = new Set();
  const cdEl = {
    getAttribute: (k) => (k === "data-retry-after" ? String(initialSec) : null),
    classList: { add: (c) => classes.add(c) },
  };
  const secEl = { textContent: String(initialSec) };
  const visualEl = { textContent: "" };
  const liveEl = {
    _t: `Vui lòng chờ ${initialSec} giây trước khi thử lại.`,
    get textContent() { return this._t; },
    set textContent(v) { this._t = v; liveUpdates.push(v); },
  };
  const primaryBtn = {
    disabled: false,
    textContent: "Thử tải lại trang",
    attrs: { "data-wait-target": "true" },
    getAttribute(k) { return this.attrs[k] || null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    removeAttribute(k) { delete this.attrs[k]; },
    addEventListener() {},
  };
  const docObj = {
    hidden: false,
    querySelectorAll: () => [],
    addEventListener: (ev, fn) => { if (ev === "visibilitychange") visibilityFn = fn; },
    getElementById: (id) => ({
      errCountdown: cdEl,
      errCountdownSec: secEl,
      errCountdownVisual: visualEl,
      errCountdownLive: liveEl,
      errPrimaryAction: primaryBtn,
    })[id] || null,
  };
  const runtimeSandbox = {
    Date: { now: () => nowMs },
    window: {
      setInterval: (fn) => { intervalFn = fn; return 77; },
      clearInterval: (id) => { if (id === 77) cleared = true; },
      location: { reload() {}, assign() {} },
      history: { length: 1, back() {} },
    },
    document: docObj,
  };
  vm.runInNewContext(runtimeSrc, runtimeSandbox);
  return {
    advance(sec) { nowMs += sec * 1000; },
    tick() { intervalFn(); },
    wakeVisible() { docObj.hidden = false; if (visibilityFn) visibilityFn(); },
    get cleared() { return cleared; },
    primaryBtn,
    secEl,
    classes,
    liveUpdates,
    hasVisibilityListener: () => Boolean(visibilityFn),
  };
}

// Scenario A: normal 1s ticks across 12s
const sc1 = runCountdownScenario(12);
if (!sc1.primaryBtn.disabled || sc1.primaryBtn.attrs["aria-disabled"] !== "true") {
  console.error("COUNTDOWN FAIL: primaryBtn not initially disabled");
  process.exit(1);
}
if (!sc1.hasVisibilityListener()) {
  console.error("COUNTDOWN FAIL: missing visibilitychange listener");
  process.exit(1);
}
for (let i = 0; i < 12; i += 1) {
  sc1.advance(1);
  sc1.tick();
}
if (sc1.primaryBtn.disabled || !sc1.cleared || !sc1.classes.has("is-ready")) {
  console.error("COUNTDOWN FAIL: not re-enabled after 12s wall-clock", { primaryBtn: sc1.primaryBtn, cleared: sc1.cleared });
  process.exit(1);
}
if (sc1.liveUpdates.length !== 2) {
  console.error("COUNTDOWN FAIL: expected 2 polite updates (10s milestone + 0s ready), got", sc1.liveUpdates);
  process.exit(1);
}

// Scenario B: tab sleep jump (45s -> sleep 40s -> wake at 5s -> sleep 5s -> ready)
const sc2 = runCountdownScenario(45);
sc2.advance(40);
sc2.wakeVisible();
if (sc2.secEl.textContent !== "5" || sc2.liveUpdates.length !== 1) {
  console.error("COUNTDOWN SLEEP FAIL: expected remaining=5 and 1 milestone update", { sec: sc2.secEl.textContent, live: sc2.liveUpdates });
  process.exit(1);
}
sc2.advance(5);
sc2.wakeVisible();
if (sc2.primaryBtn.disabled || !sc2.cleared || !sc2.classes.has("is-ready") || sc2.liveUpdates.length !== 2) {
  console.error("COUNTDOWN SLEEP FINISH FAIL", { disabled: sc2.primaryBtn.disabled, cleared: sc2.cleared, live: sc2.liveUpdates });
  process.exit(1);
}
"""
    proc = subprocess.run(
        [
            "node",
            "-e",
            harness,
            boot_js,
            runtime_js,
            json.dumps(preset_cases),
            json.dumps(custom_cases),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_http_content_negotiation_and_xss_escaping(tmp_path: Path) -> None:
    with _running_server(tmp_path) as (host, port, _state):
        # 1. Browser Accept: text/html on XSS path + query secret -> 404 HTML escaped, query stripped
        status, headers, raw = _http_request(
            host,
            port,
            "GET",
            "/<script>alert(1)</script>?secret=LEAK",
            headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
        )
        body = raw.decode("utf-8")
        assert status == 404
        assert headers["content-type"].startswith("text/html")
        assert headers.get("x-frame-options") == "DENY"
        assert headers.get("referrer-policy") == "no-referrer"
        assert headers.get("x-content-type-options") == "nosniff"
        assert headers.get("cache-control") == "no-store"
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
        assert "<script>alert(1)</script>" not in body
        assert "LEAK" not in body

        # 2. Traversal path omitted from HTML reflection
        status_t, _, raw_t = _http_request(
            host,
            port,
            "GET",
            "/foo/../etc/passwd",
            headers={"Accept": "text/html"},
        )
        assert status_t == 404
        assert "etc/passwd" not in raw_t.decode("utf-8")

        # 3. Missing Accept, */*, application/json, text/css -> strictly JSON
        for accept_hdr in (
            None,
            "*/*",
            "application/json",
            "text/css,*/*;q=0.1",
            "application/json, text/html;q=0.5",
            "text/html;q=nan",
            "text/html;q=0",
        ):
            req_hdrs = {"Accept": accept_hdr} if accept_hdr is not None else {}
            st, hdrs, r = _http_request(host, port, "GET", "/nonexistent", headers=req_hdrs)
            assert st == 404
            assert hdrs["content-type"].startswith("application/json")
            data = json.loads(r.decode("utf-8"))
            assert data["error"]

        # 4. /api/* and /health ALWAYS return JSON even when Accept: text/html
        st_api, hdrs_api, raw_api = _http_request(
            host, port, "GET", "/api/missing", headers={"Accept": "text/html"}
        )
        assert st_api == 404
        assert hdrs_api["content-type"].startswith("application/json")
        assert json.loads(raw_api.decode("utf-8"))["code"] == "NOT_FOUND"

        st_hlth, hdrs_hlth, raw_hlth = _http_request(
            host, port, "GET", "/health", headers={"Accept": "text/html"}
        )
        assert st_hlth == 200
        assert hdrs_hlth["content-type"].startswith("application/json")
        assert json.loads(raw_hlth.decode("utf-8"))["status"] == "ok"

        # 5. Raw template files are never exposed under /static/
        for blocked in ("/static/error.html", "/static/index.html"):
            st_blk, _, _ = _http_request(host, port, "GET", blocked)
            assert st_blk == 404


def test_http_hidden_server_banner_head_and_405_allow(tmp_path: Path) -> None:
    with _running_server(tmp_path) as (host, port, _state):
        # 1. Server banner hides BaseHTTP / Python
        st_home, hdrs_home, _ = _http_request(host, port, "GET", "/")
        assert st_home == 200
        assert hdrs_home.get("server") == "BKPlan"
        assert "BaseHTTP" not in hdrs_home.get("server", "")
        assert "Python" not in hdrs_home.get("server", "")

        # 2. Real HEAD on /, /health, /missing, and SSE endpoints returns empty body without hanging
        for head_path, exp_status, exp_ct in (
            ("/", 200, "text/html"),
            ("/health", 200, "application/json"),
            ("/missing", 404, "application/json"),
            ("/api/monitor/events", 200, "text/event-stream"),
            ("/api/scan/events", 200, "text/event-stream"),
        ):
            st, hdrs, raw = _http_request(host, port, "HEAD", head_path)
            assert st == exp_status
            assert hdrs["content-type"].startswith(exp_ct)
            assert hdrs.get("server") == "BKPlan"
            assert raw == b""

        # 3. PUT / with Accept: text/html -> 405 HTML + Allow: GET, HEAD, POST
        st_put, hdrs_put, raw_put = _http_request(
            host, port, "PUT", "/", headers={"Accept": "text/html"}
        )
        assert st_put == 405
        assert hdrs_put.get("allow") == "GET, HEAD, POST"
        assert hdrs_put["content-type"].startswith("text/html")
        assert hdrs_put.get("x-frame-options") == "DENY"
        assert hdrs_put.get("referrer-policy") == "no-referrer"
        assert "HTTP 405" in raw_put.decode("utf-8")

        # 4. DELETE /api/state -> 405 JSON + Allow: GET, HEAD, POST
        st_del, hdrs_del, raw_del = _http_request(
            host, port, "DELETE", "/api/state", headers={"Accept": "text/html"}
        )
        assert st_del == 405
        assert hdrs_del.get("allow") == "GET, HEAD, POST"
        assert hdrs_del["content-type"].startswith("application/json")
        del_payload = json.loads(raw_del.decode("utf-8"))
        assert del_payload["code"] == "METHOD_NOT_ALLOWED"

        # 5. PATCH / OPTIONS / TRACE and unknown method (501 -> 405) all emit 405 + Allow
        for verb in ("PATCH", "OPTIONS", "TRACE", "BREW"):
            st_v, hdrs_v, _ = _http_request(host, port, verb, "/")
            assert st_v == 405
            assert hdrs_v.get("allow") == "GET, HEAD, POST"


def test_http_413_payload_too_large_and_400_bad_json(tmp_path: Path) -> None:
    with _running_server(tmp_path) as (host, port, state):
        csrf = state.csrf_token

        # 1. Oversized Content-Length: 2000001 -> immediate 413 PAYLOAD_TOO_LARGE without sending body
        conn = http.client.HTTPConnection(host, port, timeout=3.0)
        try:
            conn.putrequest("POST", "/api/solve")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", "2000001")
            conn.putheader("X-CSRF-Token", csrf)
            conn.endheaders()
            resp = conn.getresponse()
            raw_413 = resp.read()
            assert resp.status == 413
            payload_413 = json.loads(raw_413.decode("utf-8"))
            assert payload_413["code"] == "PAYLOAD_TOO_LARGE"
            assert "2 MB" in payload_413["error"]
        finally:
            conn.close()

        # 2. Bad JSON, invalid UTF-8, non-object JSON -> 400
        for bad_body in (b"{not-valid-json", b"\xff\xfe", b"[1, 2, 3]"):
            st_bad, _, raw_bad = _http_request(
                host,
                port,
                "POST",
                "/api/solve",
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                body=bad_body,
            )
            assert st_bad == 400
            assert json.loads(raw_bad.decode("utf-8"))["error"]

        # 3. Negative and non-integer Content-Length -> 400 without hanging
        for bad_len in ("-10", "not-a-number"):
            conn_bad = http.client.HTTPConnection(host, port, timeout=3.0)
            try:
                conn_bad.putrequest("POST", "/api/solve")
                conn_bad.putheader("Content-Type", "application/json")
                conn_bad.putheader("Content-Length", bad_len)
                conn_bad.putheader("X-CSRF-Token", csrf)
                conn_bad.endheaders()
                resp_bad = conn_bad.getresponse()
                raw_len_err = resp_bad.read()
                assert resp_bad.status == 400
                assert json.loads(raw_len_err.decode("utf-8"))["error"]
            finally:
                conn_bad.close()


def test_http_429_retry_after_and_countdown_markup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        app_routes_workspace,
        "check_hcmut_page_updates",
        lambda **_kwargs: {
            "checked_at": "2026-12-07T00:00:00Z",
            "total_remote_programs": 10,
            "up_to_date_count": 10,
            "updates": [],
        },
    )

    with _running_server(tmp_path) as (host, port, state):
        hdrs = {"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token}
        st1, _, _ = _http_request(
            host, port, "POST", "/api/catalog/check_updates", headers=hdrs, body=b"{}"
        )
        assert st1 == 200

        st2, resp_hdrs, raw2 = _http_request(
            host, port, "POST", "/api/catalog/check_updates", headers=hdrs, body=b"{}"
        )
        assert st2 == 429
        retry_hdr = resp_hdrs.get("retry-after", "")
        assert retry_hdr.isdigit() and int(retry_hdr) >= 1
        data = json.loads(raw2.decode("utf-8"))
        assert data["code"] == "RATE_LIMITED"
        assert data["retry_after"] == int(retry_hdr)
        assert data["error"]

    html_429 = app_errors.render_error_page(429, retry_after=12).decode("utf-8")
    assert 'id="errCountdown"' in html_429
    assert 'data-retry-after="12"' in html_429
    assert 'role="status"' in html_429
    assert 'aria-live="polite"' in html_429
    assert 'data-wait-target="true"' in html_429


def test_http_500_sanitizes_exception_and_overrides_send_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_marker = "SECRET_INTERNAL_TOKEN_987654"

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError(f"DB connection failed with {secret_marker}")

    monkeypatch.setattr(app_routes_workspace, "list_faculties_and_programs", _boom)

    with _running_server(tmp_path) as (host, port, state):
        # 1. API GET crash -> 500 JSON hiding exception & traceback
        st_api, hdrs_api, raw_api = _http_request(
            host, port, "GET", "/api/catalog/programs", headers={"Accept": "text/html"}
        )
        api_text = raw_api.decode("utf-8")
        assert st_api == 500
        assert hdrs_api["content-type"].startswith("application/json")
        api_json = json.loads(api_text)
        assert api_json["code"] == "INTERNAL_ERROR"
        assert secret_marker not in api_text
        assert "Traceback" not in api_text

        # 2. API POST crash -> 500 JSON hiding exception & traceback
        monkeypatch.setattr(state, "run_solve", _boom)
        st_post, _, raw_post = _http_request(
            host,
            port,
            "POST",
            "/api/solve",
            headers={"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token},
            body=b"{}",
        )
        post_text = raw_post.decode("utf-8")
        assert st_post == 500
        assert json.loads(post_text)["code"] == "INTERNAL_ERROR"
        assert secret_marker not in post_text
        assert "Traceback" not in post_text

        # 3. HTML route crash -> 500 HTML hiding exception & traceback
        real_read_text = Path.read_text

        def _failing_index_read(self: Path, *args: Any, **kwargs: Any) -> str:
            if self.name == "index.html":
                raise RuntimeError(f"index failure {secret_marker}")
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", _failing_index_read)
        st_html, hdrs_html, raw_html = _http_request(
            host, port, "GET", "/", headers={"Accept": "text/html"}
        )
        html_text = raw_html.decode("utf-8")
        assert st_html == 500
        assert hdrs_html["content-type"].startswith("text/html")
        assert hdrs_html.get("x-frame-options") == "DENY"
        assert "HTTP 500" in html_text
        assert secret_marker not in html_text
        assert "Traceback" not in html_text
        monkeypatch.setattr(Path, "read_text", real_read_text)

        # 4. Raw malformed TCP request hits custom send_error (never Python default Error response)
        with socket.create_connection((host, port), timeout=3.0) as sock:
            sock.sendall(b"GARBAGE_MALFORMED_LINE\r\n\r\n")
            chunks: list[bytes] = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        raw_reply = b"".join(chunks).decode("utf-8", errors="replace")
        assert "400" in raw_reply.splitlines()[0]
        assert "Server: BKPlan" in raw_reply
        assert "Error response" not in raw_reply
        assert "BaseHTTP" not in raw_reply


def test_http_503_maintenance_mode_and_queue_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HCMUT_MAINTENANCE_MODE", "1")
    monkeypatch.setenv("HCMUT_MAINTENANCE_RETRY_AFTER", "45")

    with _running_server(tmp_path) as (host, port, state):
        # 1. GET / and GET /api/state and POST /api/solve return 503 with Retry-After: 45
        st_home, hdrs_home, raw_home = _http_request(
            host, port, "GET", "/", headers={"Accept": "text/html"}
        )
        home_text = raw_home.decode("utf-8")
        assert st_home == 503
        assert hdrs_home["content-type"].startswith("text/html")
        assert hdrs_home.get("retry-after") == "45"
        assert hdrs_home.get("x-frame-options") == "DENY"
        assert 'data-retry-after="45"' in home_text
        assert 'id="errCountdown"' in home_text

        st_api, hdrs_api, raw_api = _http_request(host, port, "GET", "/api/state")
        assert st_api == 503
        assert hdrs_api["content-type"].startswith("application/json")
        assert hdrs_api.get("retry-after") == "45"
        api_json = json.loads(raw_api.decode("utf-8"))
        assert api_json["code"] == "MAINTENANCE"
        assert api_json["retry_after"] == 45

        st_post, hdrs_post, raw_post = _http_request(
            host,
            port,
            "POST",
            "/api/solve",
            headers={"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token},
            body=b"{}",
        )
        assert st_post == 503
        assert hdrs_post.get("retry-after") == "45"
        assert json.loads(raw_post.decode("utf-8"))["code"] == "MAINTENANCE"

        # 2. CRITICAL: GET /health and HEAD /health MUST bypass maintenance mode (200 OK)
        st_hlth, hdrs_hlth, raw_hlth = _http_request(host, port, "GET", "/health")
        assert st_hlth == 200
        assert hdrs_hlth["content-type"].startswith("application/json")
        hlth_json = json.loads(raw_hlth.decode("utf-8"))
        assert hlth_json["status"] == "ok"
        assert hlth_json["maintenance"] is True

        st_head_hlth, _, raw_head_hlth = _http_request(host, port, "HEAD", "/health")
        assert st_head_hlth == 200
        assert raw_head_hlth == b""

        # 3. Disable maintenance mode -> /health reports maintenance: False; QueueFullError -> 503 + Retry-After: 5
        monkeypatch.delenv("HCMUT_MAINTENANCE_MODE")
        st_hlth2, _, raw_hlth2 = _http_request(host, port, "GET", "/health")
        assert st_hlth2 == 200
        assert json.loads(raw_hlth2.decode("utf-8"))["maintenance"] is False

        def _queue_full(*_args: Any, **_kwargs: Any) -> Any:
            raise app_queues.QueueFullError(app_queues.FifoSolveGate.SOLVE_BUSY_MSG)

        monkeypatch.setattr(state, "run_solve", _queue_full)
        st_qf, hdrs_qf, raw_qf = _http_request(
            host,
            port,
            "POST",
            "/api/solve",
            headers={"Content-Type": "application/json", "X-CSRF-Token": state.csrf_token},
            body=b"{}",
        )
        assert st_qf == 503
        assert hdrs_qf.get("retry-after") == "5"
        qf_json = json.loads(raw_qf.decode("utf-8"))
        assert qf_json["code"] == "QUEUE_FULL"
        assert qf_json["retry_after"] == 5
        assert qf_json["error"]


def test_client_error_fallback_contract_markers() -> None:
    index_html = INDEX_HTML.read_text(encoding="utf-8")
    styles_css = STYLES_CSS.read_text(encoding="utf-8")
    app_js = APP_JS.read_text(encoding="utf-8")

    for marker in (
        '<noscript id="noscriptFallback">',
        'id="appErrorOverlay"',
        'id="connectionStatusBar"',
        'id="assetFallbackGuard"',
        'id="appStylesheet"',
        'id="appMainScript"',
        'id="btnAppErrorResetStorage"',
        'id="btnConnectionRetry"',
        'id="btnClearCorruptShare"',
    ):
        assert marker in index_html, f"Missing marker in index.html: {marker}"

    for css_marker in (".app-error-overlay", ".connection-bar"):
        assert css_marker in styles_css, f"Missing marker in styles.css: {css_marker}"

    for js_marker in (
        "unhandledrejection",
        "window.__BKPLAN_APP_READY__",
        "inspectCorruptStorageKeys",
        "showAppErrorOverlay",
        "reportConnectionLost",
    ):
        assert js_marker in app_js, f"Missing marker in app.js: {js_marker}"

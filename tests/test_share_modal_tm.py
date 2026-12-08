"""Regression tests for the redesigned Share Preview Grid and no-login Share -> Tampermonkey flow."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"


def test_share_modal_grid_and_nologin_tm_markup_and_css_contracts():
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    styles_css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    docs_html = (WEB_DIR / "docs.html").read_text(encoding="utf-8")

    # 1. Required Share Modal view-switch & no-login Tampermonkey IDs exist in HTML & JS
    for dom_id in (
        "shareViewSwitch",
        "btnShareViewGrid",
        "btnShareViewList",
        "shareViewListCount",
        "sharePreviewWrap",
        "sharePreviewGrid",
        "sharePreviewDetail",
        "shareCourseListWrap",
        "btnShareToggleAllCourses",
        "shareTmCard",
        "shareTmInstallState",
        "shareTmNoLoginPill",
        "shareTmInstallLinks",
        "btnShareInstallTmExt",
        "btnShareInstallTmScript",
        "btnShareLaunchMybkTm",
        "btnShareCopyTmJson",
        "btnShareDownloadTmScript",
        "shareFriendMatchActions",
    ):
        assert f'id="{dom_id}"' in index_html, f"Missing HTML id={dom_id}"
        assert dom_id in app_js or dom_id in (
            "btnShareViewGrid",
            "btnShareViewList",
        ), f"Unused DOM id={dom_id} in app.js"

    # 2. Landing entry button advertises Share + Tampermonkey no-login entry cleanly
    assert 'id="btnOpenShareFromAuth"' in index_html
    assert "Nhập mã lịch &amp; Tampermonkey" in index_html

    # 3. Redesign CSS contracts: opaque card composite surface + hairline table grid + lunch divider
    assert ".share-preview-grid .spg-cell-bg.is-lunch-after" in styles_css
    assert "linear-gradient(var(--spg-tint), var(--spg-tint)), var(--card-bg)" in styles_css
    assert "border-left: 3px solid var(--spg-bar);" in styles_css
    for tone_cls in (
        ".spg-card.is-tone-0",
        ".spg-card.is-tone-1",
        ".spg-card.is-tone-2",
        ".spg-card.is-tone-3",
        ".spg-card.is-tone-4",
        ".spg-card.is-excluded",
        ".spg-card.is-focused",
        ".share-tm-card",
        ".share-view-switch",
        ".share-preview-detail",
    ):
        assert tone_cls in styles_css, f"Missing CSS rule {tone_cls}"

    # 4. Compare Plans modal cards also keep opaque backing
    assert "linear-gradient(var(--accent-soft), var(--accent-soft)), var(--card-bg)" in styles_css

    # 5. Cache-buster synchronized across all 3 static assets
    m_css = re.search(r"/static/styles\.css\?v=(\w+)", index_html)
    m_sfx = re.search(r"/static/sfx\.js\?v=(\w+)", index_html)
    m_app = re.search(r"/static/app\.js\?v=(\w+)", index_html)
    assert m_css and m_sfx and m_app
    assert m_css.group(1) == m_sfx.group(1) == m_app.group(1)

    # 6. Tier-3 docs updated under stable anchors
    assert "Chuyển trực tiếp mã chia sẻ sang Tampermonkey không cần đăng nhập" in docs_html
    assert "dùng Tampermonkey không cần đăng nhập" in docs_html


def test_share_to_tampermonkey_payload_roundtrips_with_real_userscript():
    """Verify buildTampermonkeyPayloadFromShare produces a payload accepted by bkplan-dkmh-highlighter.user.js."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    userscript_path = WEB_DIR / "bkplan-dkmh-highlighter.user.js"

    # Extract buildTampermonkeyPayloadFromShare and encodePayloadToBase64Url from app.js
    fn_match = re.search(
        r"function buildTampermonkeyPayloadFromShare\(decoded, selectedCodes = null\) \{[\s\S]*?\n  \}",
        app_js,
    )
    enc_match = re.search(
        r"function encodePayloadToBase64Url\(payload\) \{[\s\S]*?\n  \}",
        app_js,
    )
    assert fn_match, "buildTampermonkeyPayloadFromShare not found in app.js"
    assert enc_match, "encodePayloadToBase64Url not found in app.js"

    harness = f"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const userscriptSource = fs.readFileSync(process.argv[2], "utf8");

{enc_match.group(0)}
{fn_match.group(0)}

const decoded = {{
  version: 1,
  dotCode: "HK262_D2",
  label: "Phương án #1",
  courses: [
    {{
      code: "MT1005",
      group: "A01",
      credits: 4,
      name: "Giải tích 2",
      slots: [{{ day: 2, start: 2, end: 4, room: "H6-201", campus: "CS2" }}],
    }},
    {{
      code: "CO2039",
      group: "A01_A02",
      credits: 3,
      name: "Lập trình nâng cao",
      slots: [
        {{ day: 4, start: 5, end: 6, room: "H6-302", campus: "CS2" }},
        {{ day: 5, start: 8, end: 12, room: "H6-604", campus: "CS2" }},
      ],
    }},
    {{
      code: "SP1033",
      group: "A05",
      credits: 2,
      name: "Kinh tế chính trị Mác - Lênin",
      slots: [{{ day: 4, start: 8, end: 9, room: "B4-201", campus: "CS1" }}],
    }},
    {{
      code: "CUSTOM_BAD",
      group: "X1",
      credits: 1,
      name: "Non-HCMUT code should be skipped safely",
      slots: [{{ day: 6, start: 2, end: 3, room: "", campus: "" }}],
    }},
  ],
  blocks: [
    {{ title: "Đi làm thêm", day: 7, start_period: 2, end_period: 5, kind: "busy" }},
  ],
}};

// 1. Full payload conversion (skips non-HCMUT course code and private blocks)
const fullPayload = buildTampermonkeyPayloadFromShare(decoded);
assert(fullPayload, "Expected non-null payload");
assert.strictEqual(fullPayload.app, "bk-plan-dkmh-highlighter");
assert.strictEqual(fullPayload.version, 1);
assert.strictEqual(fullPayload.dot_code, "HK262_D2");
assert.strictEqual(fullPayload.targets.length, 3);
assert.strictEqual(fullPayload.targets[0].code, "MT1005");
assert.strictEqual(fullPayload.targets[0].to_group, "A01");
assert.strictEqual(fullPayload.targets[0].action, "new");
assert.strictEqual(fullPayload.targets[1].code, "CO2039");
assert.strictEqual(fullPayload.targets[1].to_group, "A01_A02");
assert.strictEqual(fullPayload.targets[1].schedule, "T4 (5–6), T5 (8–12)");

// 2. Subset selection conversion
const partialPayload = buildTampermonkeyPayloadFromShare(decoded, new Set(["CO2039", "SP1033"]));
assert(partialPayload);
assert.strictEqual(partialPayload.targets.length, 2);
assert.deepStrictEqual(partialPayload.targets.map((t) => t.code), ["CO2039", "SP1033"]);

// 3. Empty selection returns null
assert.strictEqual(buildTampermonkeyPayloadFromShare(decoded, new Set()), null);

// 4. Round-trip hash encoding through real bkplan-dkmh-highlighter.user.js on a mock MyBK DKMH window
const hashB64 = encodePayloadToBase64Url(fullPayload);
assert(hashB64 && hashB64.length > 20 && hashB64.length < 32768);

const stored = {{}};
const sandbox = {{
  console,
  setTimeout,
  clearTimeout,
  TextDecoder,
  atob: (s) => Buffer.from(s, "base64").toString("binary"),
  GM_getValue: (k, d) => (k in stored ? stored[k] : d),
  GM_setValue: (k, v) => {{ stored[k] = v; }},
  GM_addValueChangeListener: () => {{}},
  localStorage: {{
    _m: {{}},
    getItem(k) {{ return k in this._m ? this._m[k] : null; }},
    setItem(k, v) {{ this._m[k] = String(v); }},
  }},
  window: {{
    location: {{
      hostname: "mybk.hcmut.edu.vn",
      pathname: "/dkmh/dangKyMonHocForm.action",
      search: "",
      hash: "#bkplan=" + hashB64,
      origin: "https://mybk.hcmut.edu.vn",
    }},
    history: {{ replaceState: () => {{}} }},
    addEventListener: () => {{}},
    matchMedia: () => ({{ matches: false }}),
    innerHeight: 900,
    getComputedStyle: () => ({{ display: "block", visibility: "visible", opacity: "1" }}),
  }},
  document: {{
    documentElement: {{ dataset: {{}}, clientHeight: 900 }},
    head: {{ appendChild: () => {{}} }},
    body: {{ appendChild: () => {{}} }},
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: () => ({{
      className: "",
      style: {{}},
      dataset: {{}},
      classList: {{ add: () => {{}}, remove: () => {{}}, toggle: () => {{}}, contains: () => false }},
      setAttribute: () => {{}},
      getAttribute: () => "",
      appendChild: () => {{}},
      addEventListener: () => {{}},
      querySelector: () => null,
      querySelectorAll: () => [],
    }}),
  }},
  MutationObserver: function() {{ return {{ observe: () => {{}} }}; }},
}};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
sandbox.self = sandbox.window;
sandbox.globalThis = sandbox;

vm.runInNewContext(userscriptSource, sandbox);

const savedRaw = sandbox.localStorage.getItem("bkplan_dkmh_targets_v1");
assert(savedRaw, "Userscript should have adopted #bkplan hash payload into localStorage");
const saved = JSON.parse(savedRaw);
assert.strictEqual(saved.dotCode, "HK262_D2");
assert.deepStrictEqual(
  saved.targets.map((t) => [t.code, t.to_group, t.action]),
  [
    ["MT1005", "A01", "new"],
    ["CO2039", "A01_A02", "new"],
    ["SP1033", "A05", "new"],
  ]
);
console.log("SHARE_TM_ROUNDTRIP_OK");
"""
    proc = subprocess.run(
        [node_bin, "-", str(userscript_path)],
        input=harness,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    )
    assert "SHARE_TM_ROUNDTRIP_OK" in proc.stdout

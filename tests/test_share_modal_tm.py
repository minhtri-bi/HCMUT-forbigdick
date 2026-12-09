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
        "shareTmSetupStrip",
        "shareTmSetupAllowStep",
        "shareTmExtUrlCode",
        "btnShareCopyExtUrl",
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

    # 2. Landing entry button advertises Share + Tampermonkey no-login entry cleanly via minimalist label + full tooltip
    assert 'id="btnOpenShareFromAuth"' in index_html
    share_auth_m = re.search(
        r'<button[^>]*id="btnOpenShareFromAuth"[^>]*>[\s\S]*?</button>',
        index_html,
    )
    assert share_auth_m is not None
    assert "<span>Mã lịch</span>" in share_auth_m.group(0)
    assert "Tampermonkey" in share_auth_m.group(0) and 'title="' in share_auth_m.group(0)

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

    # 5. Cache-buster synchronized across all 3 static assets + TM version contract
    m_css = re.search(r"/static/styles\.css\?v=(\w+)", index_html)
    m_sfx = re.search(r"/static/sfx\.js\?v=(\w+)", index_html)
    m_app = re.search(r"/static/app\.js\?v=(\w+)", index_html)
    assert m_css and m_sfx and m_app
    assert m_css.group(1) == m_sfx.group(1) == m_app.group(1) == "20261209f"
    assert 'const TM_EXPECTED_VERSION = "1.2.5";' in app_js
    assert 'const TM_MIN_COMPAT_VERSION = "1.2.0";' in app_js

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
      slots: [
        {{ day: 4, start: 1, end: 2, room: "B4-201", campus: "CS1" }},
        {{ day: 8, start: 2, end: 4, room: "H6-101", campus: "CS2" }},
      ],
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

// 1. Full payload conversion (skips non-HCMUT course code and private blocks; source="share"; CN for day 8)
const fullPayload = buildTampermonkeyPayloadFromShare(decoded);
assert(fullPayload, "Expected non-null payload");
assert.strictEqual(fullPayload.app, "bk-plan-dkmh-highlighter");
assert.strictEqual(fullPayload.version, 1);
assert.strictEqual(fullPayload.source, "share");
assert.strictEqual(fullPayload.dot_code, "HK262_D2");
assert.strictEqual(fullPayload.targets.length, 3);
assert.strictEqual(fullPayload.targets[0].code, "MT1005");
assert.strictEqual(fullPayload.targets[0].to_group, "A01");
assert.strictEqual(fullPayload.targets[0].action, "new");
assert.strictEqual(fullPayload.targets[1].code, "CO2039");
assert.strictEqual(fullPayload.targets[1].to_group, "A01_A02");
assert.strictEqual(fullPayload.targets[1].schedule, "T4 (5–6), T5 (8–12)");
assert.strictEqual(fullPayload.targets[2].schedule, "T4 (1–2), CN (2–4)");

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


def test_share_codec_period1_sunday_decode_seq_and_slotless_node():
    """Verify Period 1, Sunday (day=8 -> CN), decodeSeq race guard, and slotless handling."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    app_js_path = WEB_DIR / "app.js"
    harness = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");

function sliceBetween(startMarker, endMarker) {
  const s = src.indexOf(startMarker);
  assert(s !== -1, `Start marker not found: ${startMarker}`);
  const e = src.indexOf(endMarker, s);
  assert(e !== -1, `End marker not found: ${endMarker}`);
  return src.slice(s, e);
}

const code = [
  sliceBetween("const SHARE_MAX_INPUT_LEN =", "function classifySharedCourses("),
  sliceBetween("function getShareCourseToneClass(", "function syncShareViewModeUi("),
  sliceBetween("async function runShareDecode(", "async function refreshShareExportCode("),
].join("\n\n");

const toasts = [];
const dom = {
  sharePreviewGrid: { style: {}, innerHTML: "" },
  sharePreviewMeta: { textContent: "" },
  sharePreviewDetail: { hidden: true, innerHTML: "" },
  inpShareCode: { value: "" },
  shareDecodeError: { hidden: true, textContent: "" },
  shareDecodeRecovery: { hidden: true },
  shareDecodedWrap: { hidden: true },
};

const sandbox = {
  TextEncoder,
  TextDecoder,
  btoa: (s) => Buffer.from(s, "binary").toString("base64"),
  atob: (s) => Buffer.from(s, "base64").toString("binary"),
  Uint8Array,
  PERIOD_TIMES: { 1: ["06:00", "06:50"], 2: ["07:00", "07:50"], 3: ["08:00", "08:50"] },
  CUSTOM_BLOCK_COLORS: new Set(["violet", "emerald", "amber", "rose", "cobalt", "slate"]),
  $: (id) => dom[id] || null,
  escapeHtml: (s) => String(s ?? ""),
  sfx: () => ({ playPop() {}, playError() {} }),
  showToast: (m, t) => toasts.push({ m, t }),
  renderDecodedShareView: () => {},
  state: {
    activeTerm: "HK262",
    workspaceMeta: { dot_dk_name: "HK262_D2", term: "HK262" },
    result: { candidates: [{ code: "PE1003", name: "Bóng đá", credits: 0 }], d1_courses: [] },
    customBlocks: [
      { title: "CLB CN", code: "", day: 8, start_period: 1, end_period: 2, room: "Sân", color: "emerald", kind: "custom", avoid_conflict: false },
    ],
    shareModal: { selectedCodes: new Set(["PE1003"]), focusedCode: "", viewMode: "grid", previewVisible: true, decoded: null, decodeSeq: 0 },
  },
};

const ctx = vm.createContext(sandbox);
vm.runInContext(
  code + "\nglobalThis.__api = { buildShareCourseTuplesFromPlan, encodeShareScheduleCode, decodeShareScheduleCode, renderSharePreviewGrid, runShareDecode };",
  ctx
);
const api = ctx.__api;

(async () => {
  // 1. Roundtrip Period 1 & Sunday (day=8) for both courses and custom blocks
  const plan = {
    rank: 1,
    total_credits: 3,
    day_schedule: {
      "2": [{ code: "PE1003", group: "L01", name: "Bóng đá", start: 1, end: 2, room: "Sân 1", campus: "CS2" }],
      "8": [{ code: "CO2013", group: "L02", name: "Hệ CSDL", start: 2, end: 4, room: "H6-201", campus: "CS2" }],
    },
    steps: [{ code: "CO2013", name: "Hệ CSDL", credits: 4, to_group: "L02" }],
  };
  const tuples = api.buildShareCourseTuplesFromPlan(plan);
  assert.strictEqual(tuples.length, 2);
  const enc = await api.encodeShareScheduleCode(plan, { includeCustom: true });
  const dec = await api.decodeShareScheduleCode(enc.code);
  assert.strictEqual(dec.courses.length, 2);
  assert.strictEqual(dec.courses[0].slots[0].start, 1);
  assert.strictEqual(dec.courses[1].slots[0].day, 8);
  assert.strictEqual(dec.blocks.length, 1);
  assert.strictEqual(dec.blocks[0].day, 8);
  assert.strictEqual(dec.blocks[0].start_period, 1);

  // 2. renderSharePreviewGrid includes dynamic CN column & starts at Period 1 (grid-row:2)
  api.renderSharePreviewGrid(dec, { items: [] }, new Map([["PE1003", 0], ["CO2013", 1]]));
  assert(dom.sharePreviewGrid.innerHTML.includes(">CN</div>"), "Expected CN day header");
  assert(dom.sharePreviewGrid.innerHTML.includes("grid-row:2 / span 2"), "Period 1 card must start at grid-row:2");
  assert(dom.sharePreviewMeta.textContent.includes("T2–CN · Tiết 1–4"), dom.sharePreviewMeta.textContent);

  // Without Sunday, CN column must be omitted
  const noSunDec = { ...dec, courses: [dec.courses[0]], blocks: [] };
  api.renderSharePreviewGrid(noSunDec, { items: [] }, new Map([["PE1003", 0]]));
  assert(!dom.sharePreviewGrid.innerHTML.includes(">CN</div>"), "CN column should be omitted without Sunday slots");

  // 3. Slotless course is NOT auto-selected & triggers notice
  const slotlessPayload = { v: 1, d: "HK262", l: "Test", c: [["CO4029", "L01", 4, "Đồ án", []], ["CO2013", "L01", 4, "CSDL", [[2, 2, 4, "H6", "CS2"]]]] };
  const b64 = Buffer.from(JSON.stringify(slotlessPayload), "utf8").toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  dom.inpShareCode.value = "BK1-" + b64;
  await api.runShareDecode();
  assert(!sandbox.state.shareModal.selectedCodes.has("CO4029"), "Slotless course must not be auto-selected");
  assert(sandbox.state.shareModal.selectedCodes.has("CO2013"), "Scheduled course should be selected");
  assert(toasts.some((t) => t.m.includes("chưa có khung tiết")), "Expected slotless notice toast");

  // 4. decodeSeq drops stale out-of-order decode resolution
  let resolveFirst = null;
  let callIdx = 0;
  ctx.__mockDecode = () => {
    callIdx += 1;
    if (callIdx === 1) return new Promise((r) => { resolveFirst = r; });
    return Promise.resolve({ version: 1, dotCode: "NEW", label: "Newest", courses: [{ code: "MT1003", group: "L01", credits: 4, name: "GT1", slots: [{ day: 2, start: 2, end: 4 }] }], blocks: [] });
  };
  vm.runInContext("decodeShareScheduleCode = __mockDecode;", ctx);
  const p1 = api.runShareDecode();
  const p2 = api.runShareDecode();
  await p2;
  assert.strictEqual(sandbox.state.shareModal.decoded.label, "Newest");
  resolveFirst({ version: 1, dotCode: "OLD", label: "Stale", courses: [], blocks: [] });
  await p1;
  assert.strictEqual(sandbox.state.shareModal.decoded.label, "Newest", "Stale decode overwrote newer decode");
  console.log("SHARE_CODEC_EDGE_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(app_js_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "SHARE_CODEC_EDGE_OK" in proc.stdout


def test_tm_allow_userscripts_setup_guide_and_autohide_contract():
    """Verify inline 3-step Allow User Scripts guide, browser detection, and auto-hide in Node."""
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    # 1. Both #tmHelperBar and #shareTmCard embed the inline 3-step Allow User Scripts strip
    for marker in (
        'id="tmSetupStrip"',
        'id="tmSetupAllowStep"',
        'id="tmExtUrlCode"',
        'id="btnCopyExtUrl"',
        'id="shareTmSetupStrip"',
        'id="shareTmSetupAllowStep"',
        'id="shareTmExtUrlCode"',
        'id="btnShareCopyExtUrl"',
        "Allow User Scripts",
        "chrome://extensions",
        "edge://extensions",
    ):
        assert marker in index_html, f"Missing setup guide marker in index.html: {marker}"

    for js_tok in (
        "detectBrowserExtensionsTarget",
        "edge://extensions",
        "chrome://extensions",
        "about:addons",
        "tmSetupStrip",
        "shareTmSetupStrip",
        "btnCopyExtUrl",
        "btnShareCopyExtUrl",
        "stripEl.hidden = Boolean(installedVer)",
    ):
        assert js_tok in app_js, f"Missing setup guide JS symbol: {js_tok}"

    # 2. Verify runtime behavior in Node across Chrome, Edge, Firefox & installed/uninstalled states
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    app_js_path = WEB_DIR / "app.js"
    harness = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");

const start = src.indexOf('const TM_MIN_COMPAT_VERSION =');
const end = src.indexOf('function encodePayloadToBase64Url(');
assert(start !== -1 && end > start, "TM badge section not found");
const code = src.slice(start, end);

function makeNode(extra = {}) {
  const cls = new Set();
  return {
    hidden: false,
    textContent: "",
    title: "",
    href: "",
    classList: {
      add: (...xs) => xs.forEach((x) => cls.add(x)),
      remove: (...xs) => xs.forEach((x) => cls.delete(x)),
      toggle: (x, f) => (f ? cls.add(x) : cls.delete(x)),
      contains: (x) => cls.has(x),
    },
    ...extra,
  };
}

function makeAllowStep() {
  const chromiumNodes = [makeNode(), makeNode()];
  const firefoxNodes = [makeNode({ hidden: true })];
  return {
    chromiumNodes,
    firefoxNodes,
    querySelectorAll(sel) {
      if (sel === "[data-tm-allow-chromium]") return chromiumNodes;
      if (sel === "[data-tm-allow-firefox]") return firefoxNodes;
      return [];
    },
  };
}

const dom = {
  tmInstallState: makeNode(),
  btnInstallTmExtension: makeNode(),
  btnInstallTampermonkey: makeNode(),
  btnTmMoreUpdate: makeNode(),
  tmHelperBar: makeNode(),
  tmSetupStrip: makeNode(),
  tmSetupAllowStep: makeAllowStep(),
  tmExtUrlCode: makeNode(),
  btnCopyExtUrl: makeNode(),
  shareTmInstallState: makeNode(),
  shareTmCard: makeNode(),
  shareTmInstallLinks: makeNode(),
  btnShareInstallTmExt: makeNode(),
  btnShareInstallTmScript: makeNode(),
  shareTmSetupStrip: makeNode(),
  shareTmSetupAllowStep: makeAllowStep(),
  shareTmExtUrlCode: makeNode(),
  btnShareCopyExtUrl: makeNode(),
};

const sandbox = {
  $: (id) => dom[id] || null,
  document: { documentElement: { dataset: {} } },
  navigator: { userAgent: "Mozilla/5.0 Chrome/135.0.0.0 Safari/537.36" },
};
const ctx = vm.createContext(sandbox);
vm.runInContext(
  code + "\nglobalThis.__tm = { detectBrowserExtensionsTarget, syncTampermonkeyInstallBadge };",
  ctx
);
const { detectBrowserExtensionsTarget, syncTampermonkeyInstallBadge } = ctx.__tm;

// Browser target detection (spread into outer realm for cross-context Object.prototype equality)
assert.deepStrictEqual(
  { ...detectBrowserExtensionsTarget("Mozilla/5.0 Chrome/135.0.0.0 Safari/537.36 Edg/135.0.0.0") },
  { url: "edge://extensions", label: "edge://extensions", needsAllowUserScripts: true, browser: "Edge" }
);
assert.deepStrictEqual(
  { ...detectBrowserExtensionsTarget("Mozilla/5.0 (Windows NT 10.0; rv:136.0) Gecko/20100101 Firefox/136.0") },
  { url: "about:addons", label: "about:addons", needsAllowUserScripts: false, browser: "Firefox" }
);
assert.deepStrictEqual(
  { ...detectBrowserExtensionsTarget("Mozilla/5.0 Chrome/135.0.0.0 Safari/537.36") },
  { url: "chrome://extensions", label: "chrome://extensions", needsAllowUserScripts: true, browser: "Chrome" }
);

// Uninstalled + Edge -> both strips visible, code shows edge://extensions, copy button visible
sandbox.navigator.userAgent = "Mozilla/5.0 Chrome/135.0.0.0 Edg/135.0.0.0";
sandbox.document.documentElement.dataset.bkplanTmVersion = "";
syncTampermonkeyInstallBadge();
assert.strictEqual(dom.tmSetupStrip.hidden, false);
assert.strictEqual(dom.shareTmSetupStrip.hidden, false);
assert.strictEqual(dom.tmExtUrlCode.textContent, "edge://extensions");
assert.strictEqual(dom.shareTmExtUrlCode.textContent, "edge://extensions");
assert.strictEqual(dom.btnCopyExtUrl.hidden, false);
assert.strictEqual(dom.btnShareCopyExtUrl.hidden, false);
assert.strictEqual(dom.tmSetupAllowStep.chromiumNodes[0].hidden, false);
assert.strictEqual(dom.tmSetupAllowStep.firefoxNodes[0].hidden, true);

// Uninstalled + Firefox -> strips visible, Chrome/Edge copy button hidden, Firefox note shown
sandbox.navigator.userAgent = "Mozilla/5.0 Gecko/20100101 Firefox/136.0";
syncTampermonkeyInstallBadge();
assert.strictEqual(dom.tmSetupStrip.hidden, false);
assert.strictEqual(dom.shareTmSetupStrip.hidden, false);
assert.strictEqual(dom.btnCopyExtUrl.hidden, true);
assert.strictEqual(dom.btnShareCopyExtUrl.hidden, true);
assert.strictEqual(dom.tmSetupAllowStep.chromiumNodes[0].hidden, true);
assert.strictEqual(dom.tmSetupAllowStep.firefoxNodes[0].hidden, false);
assert.strictEqual(dom.shareTmSetupAllowStep.firefoxNodes[0].hidden, false);

// Installed v1.2.5 -> BOTH setup strips auto-hide immediately!
sandbox.navigator.userAgent = "Mozilla/5.0 Chrome/135.0.0.0 Safari/537.36";
sandbox.document.documentElement.dataset.bkplanTmVersion = "1.2.5";
syncTampermonkeyInstallBadge();
assert.strictEqual(dom.tmSetupStrip.hidden, true);
assert.strictEqual(dom.shareTmSetupStrip.hidden, true);
console.log("TM_SETUP_GUIDE_NODE_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(app_js_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "TM_SETUP_GUIDE_NODE_OK" in proc.stdout

"""Wave 4.6 tests: modular web/tm/* assembly, invariants, WCAG AA HUD CSS, and Node VM runtime contracts."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"
TM_DIR = WEB_DIR / "tm"
USERSCRIPT_PATH = WEB_DIR / "bkplan-dkmh-highlighter.user.js"
APP_JS_PATH = WEB_DIR / "app.js"
BUNDLER_PATH = REPO_ROOT / "scripts" / "build_web_bundle.py"


def _load_bundler() -> Any:
    spec = importlib.util.spec_from_file_location("build_web_bundle_w46", BUNDLER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _srgb_luminance(hex_color: str) -> float:
    h = hex_color.strip().lstrip("#")
    assert len(h) == 6
    vals = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in vals]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _srgb_luminance(fg_hex)
    l2 = _srgb_luminance(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def test_wave46_tm_modular_assembly_ssot_and_package_data() -> None:
    """Verify web/tm/* manifest, package-data, byte-exact assembly, 1-.click(, and SSOT write guards."""
    bundler = _load_bundler()

    # 1. pyproject.toml ships web/tm/* in package-data
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_data = pyproject["tool"]["setuptools"]["package-data"]["hcmut_planner"]
    assert "web/tm/*" in pkg_data

    # 2. Check the real manifest and load the read-only guard before any feature.
    disk_files = sorted(p.name for p in TM_DIR.iterdir() if p.is_file())
    assert disk_files == sorted(bundler.WEB_TM_SOURCES)
    assert bundler.WEB_TM_JS_MODULES[0] == "01_readonly_guard.js"

    # 3. Byte-for-byte sync between assembled output and committed userscript
    assembled = bundler.assemble_tm_bundle(TM_DIR)
    actual = USERSCRIPT_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert actual == assembled

    # 4. Exactly ONE .click( across all modular sources, strictly inside 01_readonly_guard.js
    click_counts = {
        name: (TM_DIR / name).read_text(encoding="utf-8").count(".click(")
        for name in bundler.WEB_TM_SOURCES
    }
    assert click_counts["01_readonly_guard.js"] == 1
    for name, count in click_counts.items():
        if name != "01_readonly_guard.js":
            assert count == 0, f"Unexpected .click( in {name}: {count}"

    # 5. Unified write-guard regex SSOT (no local duplicates in safeReadOnlyInteract or DOM scanner modules)
    guard_src = (TM_DIR / "01_readonly_guard.js").read_text(encoding="utf-8")
    scanners_src = "".join(
        (TM_DIR / name).read_text(encoding="utf-8")
        for name in bundler.WEB_TM_JS_MODULES
        if name.startswith("04")
    )
    for ssot_sym in (
        "TM_WRITE_FN_RE",
        "TM_KET_QUA_DANG_KY_RE",
        "TM_NAV_MUTATION_KEYWORDS_RE",
        "TM_ENROLL_WORD_RE",
        "TM_WRITE_KEYWORDS_RE",
        "TM_ROW_MUTATION_KEYWORDS_RE",
    ):
        assert f"const {ssot_sym} =" in guard_src, f"Missing SSOT regex {ssot_sym}"
    for legacy_dup in (
        "const writeFnRe =",
        "const writeKeywordsRe =",
        "const navMutationKeywordsRe =",
        "const rowMutationRe =",
        "const navMutationRe =",
        "const unsafeActionRe =",
        "const unsafeWordRe =",
    ):
        assert legacy_dup not in guard_src, (
            f"Duplicate write guard left in 01_readonly_guard.js: {legacy_dup}"
        )
        assert legacy_dup not in scanners_src, (
            f"Duplicate write guard left in 04_dom_scanners.js: {legacy_dup}"
        )
    assert "TM_WRITE_FN_RE.test(" in scanners_src
    assert "TM_NAV_MUTATION_KEYWORDS_RE.test(" in scanners_src
    assert "TM_KET_QUA_DANG_KY_RE.test(" in scanners_src


def test_wave46_tm_bundler_invariants_reject_regressions() -> None:
    """Negative tests proving check_tm_bundle_invariants catches .click(, version, and CSS regressions."""
    bundler = _load_bundler()
    tm_ok = USERSCRIPT_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    app_ok = APP_JS_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")

    assert bundler.check_tm_bundle_invariants(tm_ok, app_ok) == []

    # 1. Second .click( anywhere is rejected
    tm_two_clicks = tm_ok + "\n// sneaky.click()\n"
    issues_two = bundler.check_tm_bundle_invariants(tm_two_clicks, app_ok)
    assert any(".click(" in msg for msg in issues_two)

    # 2. Sole .click( moved outside safeReadOnlyInteract() is rejected (even with comment/regex braces!)
    tm_escaped_click = tm_ok.replace("el.click();", "/* moved */", 1) + "\nbtn.click();\n"
    issues_escaped = bundler.check_tm_bundle_invariants(tm_escaped_click, app_ok)
    assert any("safeReadOnlyInteract" in msg for msg in issues_escaped)

    tm_comment_brace_bypass = (
        tm_ok.replace(
            "function safeReadOnlyInteract(el, purpose) {",
            "function safeReadOnlyInteract(el, purpose) {\n    // fake open brace {",
            1,
        )
        .replace("el.click();", "/* moved */", 1)
        .replace(
            "function isValidGroupCode(raw) {",
            "function isValidGroupCode(raw) {\n    evilBtn.click();",
            1,
        )
    )
    issues_brace_bypass = bundler.check_tm_bundle_invariants(tm_comment_brace_bypass, app_ok)
    assert any("safeReadOnlyInteract" in msg for msg in issues_brace_bypass)

    # A literal comment `// }` inside safeReadOnlyInteract() must NOT false-fail lexer-backed span check
    tm_comment_close_brace = tm_ok.replace("el.click();", "// }\n    el.click();", 1)
    assert bundler.check_tm_bundle_invariants(tm_comment_close_brace, app_ok) == []

    # 2b. Zero TDZ forward-references across web/tm/*.js
    assert bundler.find_tdz_forward_refs(TM_DIR, bundler.WEB_TM_JS_MODULES) == []

    # 3. 3-way version drift is rejected (both @version vs SCRIPT_VERSION and vs TM_EXPECTED_VERSION)
    tm_bad_meta = re.sub(r"@version\s+1\.2\.8", "@version      1.2.6", tm_ok, count=1)
    issues_meta = bundler.check_tm_bundle_invariants(tm_bad_meta, app_ok)
    assert any("3-way Tampermonkey version mismatch" in msg for msg in issues_meta)

    app_bad_ver = app_ok.replace(
        'const TM_EXPECTED_VERSION = "1.2.8";', 'const TM_EXPECTED_VERSION = "1.2.6";', 1
    )
    issues_app = bundler.check_tm_bundle_invariants(tm_ok, app_bad_ver)
    assert any("3-way Tampermonkey version mismatch" in msg for msg in issues_app)

    # 4. Legacy ocean-blue / slate color injected into HUD CSS is rejected
    tm_ocean = tm_ok.replace("background: #f4f4f5;", "background: #0b4ea2;", 1)
    issues_ocean = bundler.check_tm_bundle_invariants(tm_ocean, app_ok)
    assert any("legacy ocean-blue" in msg for msg in issues_ocean)

    # 5. Subpixel .5px or <11px font size in HUD CSS is rejected
    tm_subpx = tm_ok.replace("font-size: 12px;", "font-size: 11.5px;", 1)
    issues_subpx = bundler.check_tm_bundle_invariants(tm_subpx, app_ok)
    assert any(".5px" in msg for msg in issues_subpx)


def test_wave46_tm_css_wcag_aa_contrast_and_zero_ocean_blue() -> None:
    """Verify web/tm/styles.css eliminates legacy ocean-blue colors and meets WCAG AA >= 4.5:1."""
    css = (TM_DIR / "styles.css").read_text(encoding="utf-8")

    # Zero legacy ocean-blue or slate-navy colors
    for forbidden in (
        "#0b4ea2",
        "#1361c4",
        "#3b82f6",
        "#0f172a",
        "11, 78, 162",
        "59, 130, 246",
        "37, 99, 235",
        "15, 23, 42",
        "30, 41, 59",
    ):
        assert forbidden not in css.lower(), f"Legacy ocean-blue/slate color remains: {forbidden}"

    # Zero .5px or <11px fonts, zero italic, zero transition: all, zero external URLs
    assert "font-style: italic" not in css
    assert "transition: all" not in css
    assert "http://" not in css and "https://" not in css
    assert re.search(r"font-size\s*:\s*\d+\.5px", css) is None
    for m in re.finditer(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", css):
        assert float(m.group(1)) >= 11.0, f"Sub-11px font size in tm/styles.css: {m.group(0)}"

    # Extract explicit color/background pairs from CSS rules and assert WCAG AA >= 4.5:1
    def _rule_body(selector: str) -> str:
        pat = re.compile(re.escape(selector) + r"\s*\{([^}]+)\}")
        m = pat.search(css)
        assert m is not None, f"Missing CSS rule for {selector!r}"
        return m.group(1)

    def _prop_hex(body: str, prop: str) -> str:
        m = re.search(rf"(?:^|[;\s]){re.escape(prop)}\s*:\s*(#[0-9a-fA-F]{{6}})\b", body)
        assert m is not None, f"Missing hex {prop} in rule body:\n{body}"
        return m.group(1).lower()

    solid_rules = [
        ".bkplan-tm-btn-primary",
        ".bkplan-tm-badge-emerald-solid",
        ".bkplan-tm-sg-badge.is-emerald,\n.bkplan-tm-sg-badge.is-ok",
        ".bkplan-tm-sg-badge.is-amber",
        ".bkplan-tm-sg-badge.is-rose",
        ".bkplan-tm-code-btn",
        ".bkplan-tm-textarea",
        ".bkplan-tm-badge-emerald",
        ".bkplan-tm-badge-amber",
        ".bkplan-tm-badge-teal",
        ".bkplan-tm-badge-rose",
    ]
    for sel in solid_rules:
        body = _rule_body(sel)
        fg = _prop_hex(body, "color")
        bg = _prop_hex(body, "background")
        cr = _contrast_ratio(fg, bg)
        assert cr >= 4.5, f"{sel} contrast {cr:.2f}:1 ({fg} on {bg}) < 4.5:1 WCAG AA"

    # Surface text pairs against obsidian HUD/guide surfaces
    head_bg = _prop_hex(_rule_body(".bkplan-tm-head"), "background")
    guide_bg = _prop_hex(_rule_body("#${SEARCH_GUIDE_ID}"), "background")
    hud_bg = "#0a0a0d"
    surface_checks = [
        (".bkplan-tm-title-row", head_bg),
        (".bkplan-tm-sub", head_bg),
        (".bkplan-tm-sg-status", guide_bg),
        (".bkplan-tm-sg-status.is-ok", guide_bg),
        (".bkplan-tm-sg-status.is-warn", guide_bg),
        (".bkplan-tm-item-sub", hud_bg),
        (".bkplan-tm-toggle", hud_bg),
        (".bkplan-tm-empty", hud_bg),
    ]
    for sel, bg in surface_checks:
        fg = _prop_hex(_rule_body(sel), "color")
        cr = _contrast_ratio(fg, bg)
        assert cr >= 4.5, f"{sel} contrast {cr:.2f}:1 ({fg} on {bg}) < 4.5:1 WCAG AA"


def test_wave46_tm_runtime_guards_screen_scope_memoized_hud_and_allowlist() -> None:
    """Execute assembled userscript v1.2.8 in Node VM to verify Wave 4.6 runtime contracts."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const scriptSrc = fs.readFileSync(process.argv[1], "utf8");

function parseSimpleSelector(sel) {
  let rest = sel.trim();
  const spec = { tag: null, id: null, classes: [], attrs: [], lastChild: false };
  if (rest.endsWith(":last-child")) {
    spec.lastChild = true;
    rest = rest.slice(0, -":last-child".length);
  }
  rest = rest.replace(/\[([^\]]+)\]/g, (_, inner) => {
    const m = /^([a-zA-Z0-9_-]+)(?:(\*?=)["']?([^"'\]]*)["']?(?:\s+i)?)?$/.exec(inner.trim());
    if (m) spec.attrs.push({ name: m[1].toLowerCase(), op: m[2] || null, val: m[3] || "" });
    return "";
  });
  rest = rest.replace(/#([a-zA-Z0-9_-]+)/g, (_, id) => {
    spec.id = id;
    return "";
  });
  rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
    spec.classes.push(cls);
    return "";
  });
  if (rest && rest !== "*") spec.tag = rest.toUpperCase();
  return spec;
}

function matchesSimple(el, spec) {
  if (!el || el.nodeType !== 1) return false;
  if (spec.tag && el.tagName !== spec.tag) return false;
  if (spec.id && el.id !== spec.id) return false;
  for (const cls of spec.classes) if (!el.classList.contains(cls)) return false;
  for (const a of spec.attrs) {
    const raw = el.getAttribute(a.name);
    if (raw === null) return false;
    if (a.op === "=" && String(raw).toLowerCase() !== a.val.toLowerCase()) return false;
    if (a.op === "*=" && !String(raw).toLowerCase().includes(a.val.toLowerCase())) return false;
  }
  if (spec.lastChild) {
    if (!el.parentElement) return false;
    const sibs = el.parentElement.children;
    if (!sibs.length || sibs[sibs.length - 1] !== el) return false;
  }
  return true;
}

function splitSelectorParts(sel) {
  const parts = [];
  let cur = "";
  let depth = 0;
  for (let i = 0; i < sel.length; i++) {
    const ch = sel[i];
    if (ch === "[") depth += 1;
    else if (ch === "]" && depth > 0) depth -= 1;
    if (/\s/.test(ch) && depth === 0) {
      if (cur) {
        parts.push(cur);
        cur = "";
      }
    } else {
      cur += ch;
    }
  }
  if (cur) parts.push(cur);
  return parts;
}

function matchesSingleSelector(el, sel) {
  const parts = splitSelectorParts(sel.trim());
  if (!parts.length) return false;
  if (!matchesSimple(el, parseSimpleSelector(parts[parts.length - 1]))) return false;
  let cur = el.parentElement;
  for (let i = parts.length - 2; i >= 0; i--) {
    const spec = parseSimpleSelector(parts[i]);
    let found = false;
    while (cur) {
      if (matchesSimple(cur, spec)) {
        found = true;
        cur = cur.parentElement;
        break;
      }
      cur = cur.parentElement;
    }
    if (!found) return false;
  }
  return true;
}

function matchesSelectorList(el, selector) {
  for (const g of String(selector || "").split(",")) {
    if (g.trim() && matchesSingleSelector(el, g)) return true;
  }
  return false;
}

function createEnv(opts = {}) {
  const hostname = opts.hostname || "mybk.hcmut.edu.vn";
  const pathname = opts.pathname || "/dkmh/dangKyMonHoc.action";
  const origin = opts.origin || `https://${hostname}`;
  let nowMs = opts.nowMs || 1770000000000;
  let nextTimerId = 1;
  const timers = new Map();
  const clicks = [];
  const postedMessages = [];
  const windowListeners = new Map();
  const observers = [];
  const gmStore = new Map();
  const queryLog = [];
  if (opts.gmPayload) {
    gmStore.set("bkplan_dkmh_targets_v1", JSON.stringify(opts.gmPayload));
  }
  if (opts.gmCustomHosts !== undefined) {
    gmStore.set("bkplan_allowed_hosts_v1", opts.gmCustomHosts);
  }
  const lsStore = new Map();

  class TextNode {
    constructor(text) {
      this.nodeType = 3;
      this.nodeValue = String(text);
      this.textContent = String(text);
      this.parentElement = null;
    }
  }

  class Element {
    constructor(tag, attrs = {}, text = null) {
      this.nodeType = 1;
      this.tagName = String(tag).toUpperCase();
      this._attrs = new Map();
      this._classes = new Set();
      this.childNodes = [];
      this.parentElement = null;
      this.hidden = false;
      this.disabled = false;
      this.checked = false;
      this.value = "";
      this.scrollTop = 0;
      this.dataset = {};
      this._listeners = new Map();
      this._rect = { top: 100, bottom: 140, width: 140, height: 32 };
      this._clickCount = 0;
      this.classList = {
        add: (...cs) => cs.forEach((c) => c && this._classes.add(c)),
        remove: (...cs) => cs.forEach((c) => this._classes.delete(c)),
        contains: (c) => this._classes.has(c),
        toggle: (c, force) => {
          const want = force === undefined ? !this._classes.has(c) : Boolean(force);
          if (want) this._classes.add(c);
          else this._classes.delete(c);
          return want;
        },
      };
      for (const [k, v] of Object.entries(attrs)) this.setAttribute(k, v);
      if (text !== null) this.textContent = text;
    }
    get isConnected() {
      let c = this;
      while (c) {
        if (c === docEl) return true;
        c = c.parentElement;
      }
      return false;
    }
    get id() {
      return this._attrs.get("id") || "";
    }
    set id(v) {
      this._attrs.set("id", String(v));
    }
    get className() {
      return Array.from(this._classes).join(" ");
    }
    set className(v) {
      this._classes = new Set(String(v || "").split(/\s+/).filter(Boolean));
    }
    get children() {
      return this.childNodes.filter((n) => n.nodeType === 1);
    }
    get firstChild() {
      return this.childNodes[0] || null;
    }
    get nextSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.childNodes.indexOf(this);
      return idx >= 0 && idx + 1 < this.parentElement.childNodes.length
        ? this.parentElement.childNodes[idx + 1]
        : null;
    }
    get previousElementSibling() {
      if (!this.parentElement) return null;
      const ch = this.parentElement.children;
      const idx = ch.indexOf(this);
      return idx > 0 ? ch[idx - 1] : null;
    }
    get textContent() {
      return this.childNodes.map((n) => n.textContent || "").join("");
    }
    set textContent(v) {
      this.childNodes = [];
      if (v !== "" && v !== null && v !== undefined) {
        const tn = new TextNode(String(v));
        tn.parentElement = this;
        this.childNodes.push(tn);
      }
    }
    setAttribute(k, v) {
      const lk = String(k).toLowerCase();
      if (lk === "class") {
        this.className = v;
        return;
      }
      if (lk === "value") this.value = String(v);
      this._attrs.set(lk, String(v));
    }
    getAttribute(k) {
      const lk = String(k).toLowerCase();
      if (lk === "class") return this.className || null;
      return this._attrs.has(lk) ? this._attrs.get(lk) : null;
    }
    appendChild(child) {
      if (child.parentElement) child.parentElement.removeChild(child);
      child.parentElement = this;
      this.childNodes.push(child);
      return child;
    }
    insertBefore(child, ref) {
      if (child.parentElement) child.parentElement.removeChild(child);
      child.parentElement = this;
      const idx = ref ? this.childNodes.indexOf(ref) : -1;
      if (idx === -1) this.childNodes.push(child);
      else this.childNodes.splice(idx, 0, child);
      return child;
    }
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx >= 0) {
        this.childNodes.splice(idx, 1);
        child.parentElement = null;
      }
      return child;
    }
    remove() {
      if (this.parentElement) this.parentElement.removeChild(this);
    }
    contains(node) {
      let cur = node;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentElement;
      }
      return false;
    }
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelectorList(cur, sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
    _walk(out) {
      for (const ch of this.children) {
        out.push(ch);
        ch._walk(out);
      }
    }
    querySelectorAll(sel) {
      const all = [];
      this._walk(all);
      return all.filter((el) => matchesSelectorList(el, sel));
    }
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    }
    addEventListener(evt, fn) {
      if (!this._listeners.has(evt)) this._listeners.set(evt, []);
      this._listeners.get(evt).push(fn);
    }
    click() {
      this._clickCount += 1;
      clicks.push({ el: this, id: this.id, onclick: this.getAttribute("onclick") || "" });
      for (const fn of this._listeners.get("click") || []) fn({ target: this });
    }
    scrollIntoView() {}
    getClientRects() {
      return [this._rect];
    }
    getBoundingClientRect() {
      return this._rect;
    }
  }

  const docEl = new Element("html");
  docEl.clientHeight = 800;
  const head = new Element("head");
  const body = new Element("body");
  docEl.appendChild(head);
  docEl.appendChild(body);

  const doc = {
    readyState: "complete",
    documentElement: docEl,
    head,
    body,
    createElement: (tag) => new Element(tag),
    getElementById: (id) => docEl.querySelector("#" + id),
    querySelector: (sel) => {
      queryLog.push(sel);
      return docEl.querySelector(sel);
    },
    querySelectorAll: (sel) => {
      queryLog.push(sel);
      return docEl.querySelectorAll(sel);
    },
    addEventListener: () => {},
  };

  class FakeMutationObserver {
    constructor(cb) {
      this.cb = cb;
      observers.push(this);
    }
    observe() {}
    disconnect() {}
    takeRecords() {
      return [];
    }
  }

  const sandbox = {
    console,
    Date: { now: () => nowMs },
    Math,
    Number,
    String,
    Boolean,
    Array,
    Object,
    Set,
    Map,
    RegExp,
    JSON,
    parseInt,
    decodeURIComponent,
    atob: (s) => Buffer.from(s, "base64").toString("binary"),
    TextDecoder,
    Uint8Array,
    setTimeout: (fn, ms) => {
      const id = nextTimerId++;
      timers.set(id, { fn, due: nowMs + (Number(ms) || 0) });
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
    MutationObserver: FakeMutationObserver,
    document: doc,
    localStorage: {
      getItem: (k) => (lsStore.has(k) ? lsStore.get(k) : null),
      setItem: (k, v) => lsStore.set(k, String(v)),
    },
    GM_getValue: (k, fb) => (gmStore.has(k) ? gmStore.get(k) : fb),
    GM_setValue: (k, v) => gmStore.set(k, v),
    GM_addValueChangeListener: () => {},
    navigator: { clipboard: { writeText: () => Promise.resolve() } },
  };
  sandbox.window = {
    location: { hostname, pathname, origin, hash: "", search: "" },
    innerHeight: 800,
    getComputedStyle: () => ({ display: "block", visibility: "visible", opacity: "1" }),
    matchMedia: () => ({ matches: false }),
    history: { replaceState: () => {} },
    addEventListener: (evt, fn) => {
      if (!windowListeners.has(evt)) windowListeners.set(evt, []);
      windowListeners.get(evt).push(fn);
    },
    postMessage: (data, targetOrigin) => postedMessages.push({ data, targetOrigin }),
  };

  function advanceTimers(ms) {
    const target = nowMs + ms;
    while (true) {
      let pick = null;
      for (const [id, t] of timers.entries()) {
        if (t.due <= target && (!pick || t.due < pick.t.due)) pick = { id, t };
      }
      if (!pick) break;
      timers.delete(pick.id);
      nowMs = Math.max(nowMs, pick.t.due);
      pick.t.fn();
    }
    nowMs = target;
  }

  function triggerMutation(target, added = [], removed = []) {
    for (const obs of observers) obs.cb([{ target, addedNodes: added, removedNodes: removed }]);
  }

  function dispatchWindowMessage(data) {
    for (const fn of windowListeners.get("message") || []) {
      fn({ source: sandbox.window, origin, data });
    }
  }

  return {
    Element,
    doc,
    body,
    clicks,
    gmStore,
    postedMessages,
    queryLog,
    advanceTimers,
    pendingTimers: () => timers.size,
    triggerMutation,
    dispatchWindowMessage,
    boot: () => vm.runInNewContext(scriptSrc, sandbox, { filename: "bkplan-tm.user.js" }),
  };
}

// A. Unified write-guard SSOT blocks chuyenNhom / xoaKetQua / luuKetQua on Screen 1 & Screen 2
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
    },
  });
  const { Element, body, clicks, advanceTimers } = env;
  const tbl = new Element("table");
  const badDot1 = new Element("tr", {
    onclick: "chuyenNhom(1); getLichDangKyByDotDKId(this, 1, 2, false, '')",
  });
  badDot1.appendChild(new Element("td", {}, "HK262_D2"));
  const badDot2 = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 3, false, '')",
  });
  badDot2.appendChild(new Element("td", {}, "HK262_D2 chuyển nhóm"));
  tbl.appendChild(badDot1);
  tbl.appendChild(badDot2);
  body.appendChild(tbl);
  env.boot();
  advanceTimers(1000);
  assert.strictEqual(clicks.length, 0, "SSOT guard must block chuyenNhom on Screen 1");
}
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
    },
  });
  const { Element, body, clicks, advanceTimers } = env;
  for (const fn of ["xoaKetQua()", "luuKetQua()", "chuyenNhom()"]) {
    body.appendChild(
      new Element("button", { onclick: `${fn}; getDanhSachMonHocDangKy(this)` }, "ĐĂNG KÝ/ HIỆU CHỈNH")
    );
  }
  env.boot();
  advanceTimers(1000);
  assert.strictEqual(clicks.length, 0, "SSOT guard must block xoaKetQua/luuKetQua/chuyenNhom on Screen 2 CTA");
}

// B. Flexible custom BK Plan origin allowlist (accepts configured FQDN, rejects wildcard/onrender/HCMUT)
{
  const rawHosts =
    "bkplan.myuni.edu.vn, *.evil.com, legacy.onrender.com, mybk.hcmut.edu.vn, dkmh.hcmut.edu.vn, lms.hcmut.edu.vn, hcmut.edu.vn, https://bad.edu:8080/x";
  // Allowed configured custom host
  const okEnv = createEnv({
    hostname: "bkplan.myuni.edu.vn",
    pathname: "/",
    origin: "https://bkplan.myuni.edu.vn",
    gmCustomHosts: rawHosts,
  });
  okEnv.body.appendChild(new okEnv.Element("div", { id: "tmHelperBar" }));
  okEnv.boot();
  assert.strictEqual(okEnv.doc.documentElement.dataset.bkplanTmVersion, "1.2.8");
  okEnv.dispatchWindowMessage({
    type: "bkplan-tm-push",
    payload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      targets: [{ action: "new", code: "CO100A", to_group: "TN01" }],
    },
  });
  assert.strictEqual(okEnv.postedMessages.length, 1);
  assert.strictEqual(okEnv.postedMessages[0].data.type, "bkplan-tm-ack");
  assert.strictEqual(okEnv.postedMessages[0].data.version, "1.2.8");

  // Wildcard, retired onrender.com, and ALL *.hcmut.edu.vn domains must remain strictly blocked
  for (const badHost of [
    "sub.evil.com",
    "legacy.onrender.com",
    "mybk.hcmut.edu.vn",
    "dkmh.hcmut.edu.vn",
    "lms.hcmut.edu.vn",
    "hcmut.edu.vn",
    "evil.up.railway.app",
  ]) {
    const badEnv = createEnv({
      hostname: badHost,
      pathname: "/",
      origin: `https://${badHost}`,
      gmCustomHosts: rawHosts,
    });
    badEnv.body.appendChild(new badEnv.Element("div", { id: "tmHelperBar" }));
    badEnv.boot();
    assert.strictEqual(
      badEnv.doc.documentElement.dataset.bkplanTmVersion,
      undefined,
      `Host ${badHost} must NEVER activate BK Plan bridge`
    );
  }
}

// C. CNTN D.3 codes in manual plain-text HUD input + full guard reset on Clear -> Apply
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
    },
  });
  const { Element, doc, body, advanceTimers } = env;
  // Boot on Screen 3 first -> latches hasEnteredScreen3 = true
  const ig = new Element("div", { class: "input-group", id: "s3-ig" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);
  env.boot();
  advanceTimers(200);

  // Navigate back to Screen 1 DOM (remove search box, add open dot row)
  ig.remove();
  const tbl = new Element("table");
  const dotRow = new Element("tr", {
    id: "dot-open",
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  dotRow.appendChild(new Element("td", {}, "HK262_D2"));
  tbl.appendChild(dotRow);
  body.appendChild(tbl);

  // Clear button resets all session guards (including hasEnteredScreen3), then Apply parses CNTN D.3 plain-text codes
  const clearBtn = doc.querySelector("#bkplan-tm-hud .bkplan-tm-btn-ghost");
  const applyBtn = doc.querySelector("#bkplan-tm-hud .bkplan-tm-btn-primary");
  const ta = doc.querySelector("#bkplan-tm-hud .bkplan-tm-textarea");
  clearBtn.click();
  ta.value = "CO100A:TN01\nMT100B:L01->L02";
  applyBtn.click();
  advanceTimers(500);

  const codes = doc.querySelectorAll("#bkplan-tm-hud .bkplan-tm-code-btn").map((b) => b.textContent);
  assert.deepStrictEqual(codes, ["CO100A", "MT100B"], "Manual plain-text input must parse CNTN D.3 codes");
  assert.strictEqual(dotRow._clickCount, 1, "Clear + Apply must reset hasEnteredScreen3 & Screen 1 guards cleanly");
}

// D. Screen-scoped scanning + memoized HUD checklist (zero HUD teardown on unchanged Screen 3 mutations)
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [
        { action: "new", code: "CO2003", to_group: "L01" },
        { action: "new", code: "CO2013", to_group: "L02" },
      ],
    },
  });
  const { Element, doc, body, queryLog, advanceTimers, triggerMutation } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  env.boot();
  advanceTimers(200);

  const listEl = doc.querySelector("#bkplan-tm-hud .bkplan-tm-list");
  assert.strictEqual(listEl.children.length, 2);
  const row0Before = listEl.children[0];
  const row1Before = listEl.children[1];
  listEl.scrollTop = 42;

  // Trigger unrelated DOM mutation on Screen 3 -> must NOT scan Screen 1 dots / Screen 2 CTA AND must NOT rebuild HUD rows
  queryLog.length = 0;
  const noise = new Element("div", { id: "ajax-spinner" }, "loading...");
  body.appendChild(noise);
  triggerMutation(body, [noise], []);
  advanceTimers(250);

  const scannedScreen1Dot = queryLog.some((sel) => sel.includes("getLichDangKyByDotDKId"));
  const scannedScreen2Cta = queryLog.some((sel) => sel.includes("getDanhSachMonHocDangKy"));
  assert.strictEqual(scannedScreen1Dot, false, "Screen 3 mutation must NOT scan Screen 1 dot rows");
  assert.strictEqual(scannedScreen2Cta, false, "Screen 3 mutation must NOT scan Screen 2 CTA buttons");
  assert.strictEqual(listEl.children[0], row0Before, "Unchanged mutation must NOT tear down/recreate HUD row 0");
  assert.strictEqual(listEl.children[1], row1Before, "Unchanged mutation must NOT tear down/recreate HUD row 1");
  assert.strictEqual(listEl.scrollTop, 42, "Unchanged mutation must preserve HUD list scrollTop");

  // Real state change (CO2003 registered L01) DOES update HUD checklist and preserves scrollTop
  const panel = new Element("div", { class: "panel" });
  panel.appendChild(new Element("div", { class: "panel-title" }, "CO2003 - CTDL & GT"));
  const regTbl = new Element("table");
  const regTr = new Element("tr");
  regTr.appendChild(new Element("td", {}, "L01"));
  regTbl.appendChild(regTr);
  panel.appendChild(regTbl);
  body.appendChild(panel);
  triggerMutation(body, [panel], []);
  advanceTimers(250);

  assert.ok(
    listEl.textContent.includes("✓ Đã đúng nhóm"),
    `Expected checklist to reflect completed CO2003, got: ${listEl.textContent}`
  );
  assert.strictEqual(listEl.scrollTop, 42, "Checklist rebuild must preserve scrollTop");
}

// E. Week 53 rollover parity (53-3 includes week 53 and catches conflict on week 53)
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [
        {
          action: "new",
          code: "CO2003",
          to_group: "L01",
          slots: [{ day: 2, start: 2, end: 4, weeks: [53] }],
        },
      ],
    },
  });
  const { Element, doc, body } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  const extraPanel = new Element("div", { class: "panel" });
  extraPanel.appendChild(new Element("div", { class: "panel-title" }, "SP1031 - Triết học"));
  const tbl = new Element("table");
  const hTr = new Element("tr");
  hTr.appendChild(new Element("th", {}, "Nhóm"));
  hTr.appendChild(new Element("th", {}, "Thứ"));
  hTr.appendChild(new Element("th", {}, "Tiết"));
  hTr.appendChild(new Element("th", {}, "Tuần"));
  tbl.appendChild(hTr);
  const dTr = new Element("tr");
  dTr.appendChild(new Element("td", {}, "L01"));
  dTr.appendChild(new Element("td", {}, "2"));
  dTr.appendChild(new Element("td", {}, "2-4"));
  dTr.appendChild(new Element("td", {}, "53-3"));
  tbl.appendChild(dTr);
  extraPanel.appendChild(tbl);
  body.appendChild(extraPanel);

  env.boot();
  const hudWarn = doc.querySelector('#bkplan-tm-hud [data-tm-role="extra-warn"]');
  assert.ok(hudWarn && !hudWarn.hidden, "Expected week 53 rollover overlap warning");
  assert.ok(hudWarn.textContent.includes("SP1031"), `Unexpected warning: ${hudWarn.textContent}`);
}

// F. Screen 1 -> Screen 2 transition clears stale Screen 1 dot highlights & hidden S2 panel never hijacks S1
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "CO2003", to_group: "L01" }],
    },
  });
  const { Element, doc, body, advanceTimers, triggerMutation } = env;
  // Stale hidden Screen 2 panel already in DOM must NOT prevent Screen 1 detection
  const hiddenS2 = new Element("div", { id: "stale-s2" });
  hiddenS2.hidden = true;
  const stalePanel = new Element("div", { class: "panel" });
  stalePanel.appendChild(new Element("div", { class: "panel-title" }, "CO2003 - CTDL"));
  const staleTbl = new Element("table");
  const staleTr = new Element("tr");
  staleTr.appendChild(new Element("td", {}, "L01"));
  staleTbl.appendChild(staleTr);
  stalePanel.appendChild(staleTbl);
  hiddenS2.appendChild(stalePanel);
  body.appendChild(hiddenS2);

  const s1Wrap = new Element("div", { id: "s1-wrap" });
  const tbl = new Element("table");
  const r1 = new Element("tr", { id: "dot1", onclick: "getLichDangKyByDotDKId(this,1,1,true,'Closed')" });
  r1.appendChild(new Element("td", {}, "HK262_D2"));
  const r2 = new Element("tr", { id: "dot2", onclick: "getLichDangKyByDotDKId(this,1,2,true,'Closed')" });
  r2.appendChild(new Element("td", {}, "HK262_D1"));
  tbl.appendChild(r1);
  tbl.appendChild(r2);
  s1Wrap.appendChild(tbl);
  body.appendChild(s1Wrap);

  env.boot();
  assert.strictEqual(r1.classList.contains("bkplan-tm-dot-target"), true, "Visible Screen 1 must highlight target dot");
  assert.strictEqual(r2.classList.contains("bkplan-tm-row-dim"), true, "Unselected dot row should dim");
  assert.strictEqual(r1.querySelectorAll(".bkplan-tm-badge").length, 1);

  // Transition via AJAX to Screen 2 while leaving Screen 1 table hidden in DOM
  s1Wrap.hidden = true;
  const cta = new Element("button", { onclick: "getDanhSachMonHocDangKy(this)" }, "ĐĂNG KÝ/ HIỆU CHỈNH");
  body.appendChild(cta);
  triggerMutation(body, [cta], []);
  advanceTimers(200);

  assert.strictEqual(r1.classList.contains("bkplan-tm-dot-target"), false, "Leaving Screen 1 must strip stale dot target class");
  assert.strictEqual(r2.classList.contains("bkplan-tm-row-dim"), false, "Leaving Screen 1 must strip stale dot dim class");
  assert.strictEqual(r1.querySelectorAll(".bkplan-tm-badge").length, 0, "Leaving Screen 1 must strip stale dot badges");
}

// G. Leaving Screen 3 -> Screen 2 cancels armed stepMachine.advanceTimer
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [
        { action: "new", code: "CO2003", to_group: "L01" },
        { action: "new", code: "CO2013", to_group: "L02" },
      ],
    },
  });
  const { Element, body, advanceTimers, triggerMutation, pendingTimers } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);
  env.boot();
  advanceTimers(4000);
  assert.strictEqual(pendingTimers(), 0, "Expected no pending timers once initial status toast expires");

  // Complete CO2003 on Screen 3 -> arms 400ms advanceTimer
  const p = new Element("div", { class: "panel" });
  p.appendChild(new Element("div", { class: "panel-title" }, "CO2003"));
  const pt = new Element("table");
  const ptr = new Element("tr");
  ptr.appendChild(new Element("td", {}, "L01"));
  pt.appendChild(ptr);
  p.appendChild(pt);
  body.appendChild(p);
  triggerMutation(body, [p], []);
  advanceTimers(150);
  assert.strictEqual(pendingTimers(), 1, "Expected 400ms advanceTimer to be armed on Screen 3");

  // Navigate back to Screen 2 before 400ms elapses
  ig.remove();
  const cta = new Element("button", { onclick: "getDanhSachMonHocDangKy(this)" }, "ĐĂNG KÝ/ HIỆU CHỈNH");
  body.appendChild(cta);
  triggerMutation(body, [cta], [ig]);
  advanceTimers(150);
  assert.strictEqual(pendingTimers(), 0, "Leaving Screen 3 must cancel armed stepMachine.advanceTimer");
}

// H. HUD checklist checkbox stays synchronized with live completion across memoized re-highlights
{
  const env = createEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "CO2003", to_group: "L01" }],
    },
  });
  const { Element, doc, body, advanceTimers, triggerMutation } = env;
  const p = new Element("div", { class: "panel" });
  p.appendChild(new Element("div", { class: "panel-title" }, "CO2003"));
  const pt = new Element("table");
  const ptr = new Element("tr");
  ptr.appendChild(new Element("td", {}, "L01"));
  pt.appendChild(ptr);
  p.appendChild(pt);
  body.appendChild(p);
  env.boot();

  const chk = doc.querySelector("#bkplan-tm-hud .bkplan-tm-done-chk");
  assert.strictEqual(chk.checked, true);
  chk.checked = false;
  for (const fn of chk._listeners.get("change") || []) fn({ target: chk });
  const noise = new Element("div", {}, "x");
  body.appendChild(noise);
  triggerMutation(body, [noise], []);
  advanceTimers(200);
  const chkAfter = doc.querySelector("#bkplan-tm-hud .bkplan-tm-done-chk");
  const rowAfter = doc.querySelector("#bkplan-tm-hud .bkplan-tm-item");
  assert.strictEqual(rowAfter.classList.contains("is-done"), true);
  assert.strictEqual(chkAfter.checked, true, "Live-completed course checkbox must stay checked in sync with .is-done");
}

console.log("WAVE46_TM_RUNTIME_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(USERSCRIPT_PATH)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "WAVE46_TM_RUNTIME_OK" in proc.stdout


def test_wave47_tm_dot_code_generalization_and_fallback_ranking_node() -> None:
    """Exercise Unicode-safe dot parsing and backend-parity fallback ranking in Node."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const root = process.cwd();
const guard = fs.readFileSync(`${root}/src/hcmut_planner/web/tm/01_readonly_guard.js`, "utf8").replace(/\r\n/g, "\n");
const schedule = fs.readFileSync(`${root}/src/hcmut_planner/web/tm/02_schedule_and_codes.js`, "utf8").replace(/\r\n/g, "\n");
const scanners = fs.readFileSync(
  `${root}/src/hcmut_planner/web/tm/04b_dom_screen1_screen2.js`,
  "utf8"
).replace(/\r\n/g, "\n");
const userscript = fs.readFileSync(
  `${root}/src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js`,
  "utf8"
).replace(/\r\n/g, "\n");

function extractFunction(source, name) {
  const start = source.indexOf(`function ${name}(`);
  assert.ok(start >= 0, `Missing ${name}`);
  let depth = 0;
  let opened = false;
  for (let i = source.indexOf("{", start); i < source.length; i++) {
    if (source[i] === "{") {
      depth += 1;
      opened = true;
    } else if (source[i] === "}" && opened && --depth === 0) {
      return source.slice(start, i + 1);
    }
  }
  throw new Error(`Unclosed ${name}`);
}

const findDecl = guard.match(/  const DOT_CODE_FIND_RE =[\s\S]*?;\n/)[0];
const testDecl = guard.match(/  const DOT_CODE_TEST_RE =[\s\S]*?;\n/)[0];
const mainDecl = schedule.match(/  const MAIN_DOT_RE =[\s\S]*?;\n/)[0];
const source = [
  findDecl,
  testDecl,
  mainDecl,
  extractFunction(schedule, "normalizeDotCode"),
  extractFunction(scanners, "scoreFallbackDotCode"),
].join("\n") + `
globalThis.__dotCodeFindRe = DOT_CODE_FIND_RE;
globalThis.__dotCodeTestRe = DOT_CODE_TEST_RE;
globalThis.__mainDotRe = MAIN_DOT_RE;
globalThis.__normalizeDotCode = normalizeDotCode;
globalThis.__scoreFallbackDotCode = scoreFallbackDotCode;
`;
const context = {};
vm.runInNewContext(source, context);

function codesInDomRow(text) {
  context.__dotCodeFindRe.lastIndex = 0;
  return Array.from(String(text).matchAll(context.__dotCodeFindRe), (m) =>
    context.__normalizeDotCode(m[1])
  );
}

assert.strictEqual(context.__normalizeDotCode("HK262_Đ2"), "HK262_D2");
assert.strictEqual(context.__normalizeDotCode("HK262_Đ3"), "HK262_D3");
const detected = codesInDomRow(
  "HK262_Đ2 HK262_Đ3 HK262_D2_BS HK262_D2_HC HK262_DC HK262_HC2 HK262_BS2 HK262_NC"
);
assert.deepStrictEqual(detected, [
  "HK262_D2",
  "HK262_D3",
  "HK262_D2_BS",
  "HK262_D2_HC",
  "HK262_DC",
  "HK262_HC2",
  "HK262_BS2",
  "HK262_NC",
]);
assert.deepStrictEqual(codesInDomRow("HK262_Đ"), ["HK262_D"]);
assert.deepStrictEqual(codesInDomRow("DT262_D2"), ["DT262_D2"]);
assert.deepStrictEqual(codesInDomRow("DTQ262_D2"), []);
assert.deepStrictEqual(codesInDomRow("HK251_D1 HK273_D3"), ["HK251_D1", "HK273_D3"]);

const accepted = [
  "HK262_D2_BS",
  "HK262_D2_HC",
  "HK262_DC",
  "HK262_HC2",
  "HK262_BS2",
  "HK262_NC",
  "DT262_D2",
  "HK251_D1",
  "HK273_D3",
];
for (const code of accepted) assert.ok(context.__mainDotRe.test(code), code);

function score(code) {
  return context.__scoreFallbackDotCode(code, "");
}
const intraTerm = ["HK262_NC", "HK262_D1", "HK262_D1_HC", "HK262_D2", "HK262_D2_HC", "HK262_D3", "HK262_HC", "HK262_BS"];
for (let i = 1; i < intraTerm.length; i++) {
  assert.ok(score(intraTerm[i]) > score(intraTerm[i - 1]), `${intraTerm[i]} must outrank ${intraTerm[i - 1]}`);
}
assert.ok(score("HK263_D1") > score("HK262_BS"), "newer term must outrank older term");
for (const malformed of ["", "garbage", "DTQ262_D2", "HK262_UNKNOWN"]) {
  assert.strictEqual(score(malformed), -1, malformed);
}
const syntheticDomRows = ["", "<tr><td></td></tr>", "<tr><td>malformed</td></tr>", "<tr><td>HK262_NC</td></tr>"];
const candidates = syntheticDomRows.flatMap(codesInDomRow);
assert.deepStrictEqual(candidates, ["HK262_NC"]);

assert.strictEqual((userscript.match(/\.click\(/g) || []).length, 1);
const gateStart = userscript.indexOf("function safeReadOnlyInteract(");
const gateEnd = userscript.indexOf("\n  function ", gateStart + 1);
const clickAt = userscript.indexOf(".click(");
assert.ok(gateStart >= 0 && gateEnd > gateStart && clickAt > gateStart && clickAt < gateEnd);
console.log("WAVE47_TM_DOT_CODE_OK");
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        cwd=REPO_ROOT,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "WAVE47_TM_DOT_CODE_OK" in proc.stdout

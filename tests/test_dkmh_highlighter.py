"""Registration highlighter behavior and local launch guards."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

import pytest

from hcmut_planner.app import routes_workspace as app_routes_workspace
from hcmut_planner.app import schemas as app_schemas
from hcmut_planner.app.server import create_server
from hcmut_planner.mybk import security as mybk_security
from hcmut_planner.mybk.http_client import clear_shared_dkmh_cache


@pytest.fixture(autouse=True)
def _reset_shared_dkmh_cache():
    clear_shared_dkmh_cache()
    yield
    clear_shared_dkmh_cache()


def test_webapp_serves_readonly_tampermonkey_highlighter_and_ui_wiring(tmp_path: Path):
    server, _st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        with urlopen(f"{base}/static/bkplan-dkmh-highlighter.user.js") as resp:
            assert resp.status == 200
            ctype = resp.headers.get("Content-Type", "")
            assert "application/javascript" in ctype.lower()
            assert resp.headers.get("X-Content-Type-Options", "").lower() == "nosniff"
            body = resp.read().decode("utf-8")

        assert "// ==UserScript==" in body
        assert re.search(r"@version\s+1\.2\.7\b", body) is not None
        assert 'SCRIPT_VERSION = "1.2.7"' in body
        assert "@updateURL" in body and "@downloadURL" in body
        assert (
            re.search(
                r"@namespace\s+https://github\.com/minhtri-bi/HCMUT-forbigdick\b",
                body,
            )
            is not None
        )
        assert "*.up.railway.app" not in body
        for match_pat in (
            "https://mybk.hcmut.edu.vn/dkmh/*",
            "https://bk-app.up.railway.app/*",
            "http://127.0.0.1:*/*",
            "http://localhost:*/*",
        ):
            assert re.search(rf"@match\s+{re.escape(match_pat)}", body) is not None, (
                f"Missing @match {match_pat!r}"
            )
        for grant_name in ("GM_setValue", "GM_getValue", "GM_addValueChangeListener"):
            assert re.search(rf"@grant\s+{re.escape(grant_name)}\b", body) is not None, (
                f"Missing @grant {grant_name!r}"
            )
        assert "bk-plan-dkmh-highlighter" in body

        forbidden_tokens = (
            "GM_xmlhttpRequest",
            "GM.xmlHttpRequest",
            "GM_openInTab",
            "GM_download",
            "unsafeWindow",
            ".submit(",
            "dispatchEvent(",
            "fetch(",
            "XMLHttpRequest",
            "sendBeacon",
            "eval(",
            "new Function",
            ".innerHTML",
            "dangKy.action",
            "huyKetQuaDangKy",
        )
        for tok in forbidden_tokens:
            assert tok not in body, f"Forbidden token {tok!r} found in read-only userscript"

        m_header = re.search(r"// ==UserScript==[\s\S]*?// ==/UserScript==", body)
        assert m_header is not None
        assert "onrender.com" not in m_header.group(0), (
            "Legacy onrender.com must not appear in userscript metadata header"
        )
        m_hosts = re.search(r"ALLOWED_BKPLAN_HOSTS\s*=\s*new Set\([^\)]+\)", body)
        assert m_hosts is not None
        assert "onrender.com" not in m_hosts.group(0), (
            "Legacy onrender.com must not be an allowed BK Plan host"
        )
        assert re.search(r"https?://[^\s\"']*onrender\.com", body) is None

        # Strict single-gate read-only interaction contract for safeReadOnlyInteract
        assert body.count(".click(") == 1
        fn_marker = "function safeReadOnlyInteract("
        assert fn_marker in body
        fn_start = body.index(fn_marker)
        brace_start = body.index("{", fn_start)
        depth = 0
        fn_end = -1
        for idx in range(brace_start, len(body)):
            ch = body[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    fn_end = idx
                    break
        assert fn_end > brace_start
        click_pos = body.index(".click(")
        assert fn_start < click_pos < fn_end, (
            "The sole .click( call must reside strictly inside safeReadOnlyInteract()"
        )
        safe_fn_body = body[fn_start : fn_end + 1]
        safe_fn_low = safe_fn_body.lower()
        for guard_tok in (".gridTable", ".panel", "td:last-child"):
            assert guard_tok in safe_fn_body, (
                f"Missing DOM guard {guard_tok!r} in safeReadOnlyInteract"
            )
        for write_kw in ("dangky", "huy", "chon", "hieuchinh"):
            assert write_kw in safe_fn_low, (
                f"Missing write-action keyword guard {write_kw!r} in safeReadOnlyInteract"
            )
        for screen1_tok in (
            "open_screen1_dot_nav",
            "SCREEN1_DOT_ONCLICK_RE",
            "SCREEN1_DOT_LOCK_RE",
            "SCREEN1_NAV_COOLDOWN_MS",
            "autoClickedScreen1Keys",
            "getScreen1DotLockInfo",
            "findScreen1DotClickTarget",
            "DOT_CODE_TEST_RE",
        ):
            assert screen1_tok in body, f"Missing Screen 1 safeguard {screen1_tok!r} in userscript"
        assert "open_screen1_dot_nav" in safe_fn_body
        assert "SCREEN1_DOT_ONCLICK_RE" in safe_fn_body
        assert "DOT_CODE_TEST_RE" in safe_fn_body
        assert "getScreen1DotLockInfo" in safe_fn_body

        for screen2_tok in (
            "open_screen3_nav",
            "getDanhSachMonHocDangKy",
            "getClientRects",
            "autoClickedScreen2Keys",
            "isScreen2D1TableVisible",
        ):
            assert screen2_tok in body, f"Missing Screen 2 safeguard {screen2_tok!r} in userscript"
        assert "open_screen3_nav" in safe_fn_body
        assert "SCREEN2_CTA_ONCLICK_RE" in safe_fn_body

        for screen3_tok in (
            "scrollToSearchArea",
            "pendingScrollToSearch",
            "bkplan-tm-drop-btn",
        ):
            assert screen3_tok in body, f"Missing Screen 3 scroll safeguard {screen3_tok!r}"

        with urlopen(f"{base}/static/app.js") as resp:
            assert resp.status == 200
            app_js = resp.read().decode("utf-8")
        assert 'TM_EXPECTED_VERSION = "1.2.7"' in app_js

        with urlopen(f"{base}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")

        for marker in (
            "tmHelperBar",
            "tmInstallState",
            "tmSetupStrip",
            "btnCopyExtUrl",
            "shareTmSetupStrip",
            "btnShareCopyExtUrl",
            "btnLaunchMybkHighlight",
            "btnOpenLocalCachedDkmh",
            "btnInstallTmExtension",
            "chromewebstore.google.com/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo",
            "btnInstallTampermonkey",
            "btnCopyTampermonkey",
            "btnDownloadTampermonkey",
            "slotContextMenu",
            "customBlockModal",
            "btnAddCustomBlock",
            "btnShareSchedule",
            "shareScheduleModal",
            "friendMatchBar",
            "btnComparePlans",
            "comparePlansModal",
            "btnTabRoadmap",
            "viewRoadmap",
            "btnOpenExportPng",
            "exportPngModal",
            "backupModeBar",
            "btnMybkHealthPill",
            "mybkMonitorPopover",
            "/static/bkplan-dkmh-highlighter.user.js",
        ):
            assert marker in html
        assert re.search(r"/static/styles\.css\?v=\w+", html) is not None
        assert re.search(r"/static/app\.js\?v=\w+", html) is not None
    finally:
        server.shutdown()
        server.server_close()


def test_tampermonkey_v123_screen1_autonav_and_screen3_drop_scroll_behavior():
    """Execute the real userscript in a synthetic MyBK DOM via Node to verify v1.2.3 behavior."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")

    script_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "hcmut_planner"
        / "web"
        / "bkplan-dkmh-highlighter.user.js"
    )
    assert script_path.is_file()

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const scriptPath = process.argv[1];
const source = fs.readFileSync(scriptPath, "utf8");

function createDomEnv(initialPayload, opts = {}) {
  let nowMs = 1770000000000;
  let nextTimerId = 1;
  const timers = new Map();
  const clicks = [];
  const scrolls = [];
  const observers = [];
  const gmStore = new Map();
  const lsStore = new Map();

  if (initialPayload) {
    gmStore.set("bkplan_dkmh_targets_v1", JSON.stringify(initialPayload));
  }

  class TextNode {
    constructor(val) {
      this.nodeType = 3;
      this.nodeValue = String(val);
      this.parentElement = null;
    }
    get textContent() {
      return this.nodeValue;
    }
  }

  function parseSimpleSelector(part) {
    let rem = part.trim();
    const spec = { tag: null, id: null, classes: [], attrs: [], lastChild: false };
    if (rem.endsWith(":last-child")) {
      spec.lastChild = true;
      rem = rem.slice(0, -":last-child".length);
    }
    const attrRe = /\[([^\]]+)\]/g;
    let m;
    while ((m = attrRe.exec(rem)) !== null) {
      const raw = m[1].trim();
      const starEq = /^([a-zA-Z0-9_-]+)\*\s*=\s*["']([^"']*)["'](?:\s+([iI]))?$/.exec(raw);
      if (starEq) {
        spec.attrs.push({
          name: starEq[1],
          op: "*=",
          val: starEq[2],
          ci: Boolean(starEq[3]),
        });
        continue;
      }
      const eq = /^([a-zA-Z0-9_-]+)\s*=\s*["']([^"']*)["'](?:\s+([iI]))?$/.exec(raw);
      if (eq) {
        spec.attrs.push({ name: eq[1], op: "=", val: eq[2], ci: Boolean(eq[3]) });
        continue;
      }
      spec.attrs.push({ name: raw, op: "exists", val: "", ci: false });
    }
    rem = rem.replace(/\[[^\]]+\]/g, "");
    const idMatch = /#([A-Za-z0-9_-]+)/.exec(rem);
    if (idMatch) {
      spec.id = idMatch[1];
      rem = rem.replace(/#[A-Za-z0-9_-]+/, "");
    }
    const clsMatches = rem.match(/\.([A-Za-z0-9_-]+)/g) || [];
    for (const cm of clsMatches) spec.classes.push(cm.slice(1));
    rem = rem.replace(/\.[A-Za-z0-9_-]+/g, "").trim();
    if (rem && rem !== "*") spec.tag = rem.toUpperCase();
    return spec;
  }

  function matchesSimple(el, spec) {
    if (!el || el.nodeType !== 1) return false;
    if (spec.tag && el.tagName !== spec.tag) return false;
    if (spec.id && el.id !== spec.id) return false;
    for (const c of spec.classes) {
      if (!el.classList.contains(c)) return false;
    }
    for (const a of spec.attrs) {
      const v = el.getAttribute(a.name);
      if (a.op === "exists") {
        if (v === null) return false;
      } else if (v === null) {
        return false;
      } else {
        const lv = a.ci ? v.toLowerCase() : v;
        const rv = a.ci ? a.val.toLowerCase() : a.val;
        if (a.op === "=" && lv !== rv) return false;
        if (a.op === "*=" && !lv.includes(rv)) return false;
      }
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
    let bracketDepth = 0;
    for (let i = 0; i < sel.length; i++) {
      const ch = sel[i];
      if (ch === "[") bracketDepth += 1;
      else if (ch === "]" && bracketDepth > 0) bracketDepth -= 1;
      if (/\s/.test(ch) && bracketDepth === 0) {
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
    const groups = String(selector || "").split(",");
    for (const g of groups) {
      if (g.trim() && matchesSingleSelector(el, g)) return true;
    }
    return false;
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
      this.value = "";
      this.checked = false;
      this.style = {};
      this.dataset = {};
      this._listeners = new Map();
      this._rect = { top: 20, bottom: 60, left: 0, right: 200, width: 200, height: 40 };
      this._clickCount = 0;
      this._onClickHook = null;
      this.classList = {
        add: (...cls) => cls.forEach((c) => c && this._classes.add(c)),
        remove: (...cls) => cls.forEach((c) => this._classes.delete(c)),
        contains: (c) => this._classes.has(c),
        toggle: (c, force) => {
          const on = force === undefined ? !this._classes.has(c) : Boolean(force);
          if (on) this._classes.add(c);
          else this._classes.delete(c);
          return on;
        },
      };
      for (const [k, v] of Object.entries(attrs)) {
        if (k === "class") this.className = v;
        else if (k === "id") this.id = v;
        else if (k === "disabled") this.disabled = Boolean(v);
        else if (k === "value") this.value = String(v);
        else this.setAttribute(k, v);
      }
      if (text !== null && text !== undefined) this.textContent = text;
    }

    get id() {
      return this._attrs.get("id") || "";
    }
    set id(v) {
      if (v) this._attrs.set("id", String(v));
      else this._attrs.delete("id");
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
      const kids = this.parentElement.children;
      const idx = kids.indexOf(this);
      return idx > 0 ? kids[idx - 1] : null;
    }
    get isConnected() {
      let cur = this;
      while (cur) {
        if (cur === doc.documentElement) return true;
        cur = cur.parentElement;
      }
      return false;
    }
    get textContent() {
      return this.childNodes.map((n) => (n.nodeType === 3 ? n.nodeValue : n.textContent)).join("");
    }
    set textContent(v) {
      this.childNodes = [];
      const s = String(v === undefined || v === null ? "" : v);
      if (s) {
        const t = new TextNode(s);
        t.parentElement = this;
        this.childNodes.push(t);
      }
    }
    getAttribute(k) {
      const key = String(k).toLowerCase();
      if (key === "class") return this.className || null;
      return this._attrs.has(key) ? this._attrs.get(key) : null;
    }
    setAttribute(k, v) {
      const key = String(k).toLowerCase();
      if (key === "class") {
        this.className = v;
        return;
      }
      this._attrs.set(key, String(v));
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
      if (!ref) {
        this.childNodes.push(child);
        return child;
      }
      const idx = this.childNodes.indexOf(ref);
      if (idx === -1) this.childNodes.push(child);
      else this.childNodes.splice(idx, 0, child);
      return child;
    }
    removeChild(child) {
      const idx = this.childNodes.indexOf(child);
      if (idx !== -1) {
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
    matches(sel) {
      return matchesSelectorList(this, sel);
    }
    closest(sel) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelectorList(cur, sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }
    _walkElements(out) {
      for (const ch of this.children) {
        out.push(ch);
        ch._walkElements(out);
      }
    }
    querySelectorAll(sel) {
      const all = [];
      this._walkElements(all);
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
      clicks.push({
        el: this,
        tag: this.tagName,
        id: this.id,
        onclick: this.getAttribute("onclick") || "",
        text: this.textContent.trim(),
      });
      const fns = this._listeners.get("click") || [];
      for (const fn of fns) fn({ target: this });
      if (typeof this._onClickHook === "function") this._onClickHook(this);
    }
    scrollIntoView(scrollOpts) {
      scrolls.push({
        el: this,
        id: this.id,
        className: this.className,
        text: this.textContent.trim(),
        opts: scrollOpts || {},
      });
    }
    getClientRects() {
      return this._rect.width > 0 && this._rect.height > 0 ? [this._rect] : [];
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
    querySelector: (sel) => docEl.querySelector(sel),
    querySelectorAll: (sel) => docEl.querySelectorAll(sel),
    addEventListener: () => {},
  };

  function FakeDate(...args) {
    if (args.length === 0) return new Date(nowMs);
    return new Date(...args);
  }
  FakeDate.now = () => nowMs;
  FakeDate.parse = Date.parse;
  FakeDate.UTC = Date.UTC;
  FakeDate.prototype = Date.prototype;

  const setTimeoutFn = (fn, delay = 0) => {
    const id = nextTimerId++;
    timers.set(id, { id, fn, at: nowMs + Math.max(0, Number(delay) || 0) });
    return id;
  };
  const clearTimeoutFn = (id) => timers.delete(id);

  function advanceTimers(ms) {
    const target = nowMs + ms;
    for (let guard = 0; guard < 200; guard++) {
      let next = null;
      for (const t of timers.values()) {
        if (t.at <= target && (!next || t.at < next.at || (t.at === next.at && t.id < next.id))) {
          next = t;
        }
      }
      if (!next) break;
      timers.delete(next.id);
      nowMs = next.at;
      next.fn();
    }
    nowMs = target;
  }

  class FakeMutationObserver {
    constructor(cb) {
      this._cb = cb;
    }
    observe() {
      observers.push(this);
    }
    disconnect() {}
  }

  function triggerMutation(target, addedNodes = [], removedNodes = []) {
    for (const obs of observers) {
      obs._cb([{ target, addedNodes, removedNodes }]);
    }
  }

  const win = {
    location: {
      hostname: opts.hostname || "mybk.hcmut.edu.vn",
      pathname: opts.pathname || "/dkmh/dangKyMonHocForm.action",
      search: "",
      hash: "",
      origin: "https://mybk.hcmut.edu.vn",
    },
    innerHeight: 800,
    getComputedStyle: (el) => ({
      display: el.style.display || "block",
      visibility: el.style.visibility || "visible",
      opacity: el.style.opacity || "1",
    }),
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
    postMessage: () => {},
    history: { replaceState: () => {} },
    document: doc,
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
  };

  const sandbox = {
    window: win,
    document: doc,
    navigator: {},
    localStorage: {
      getItem: (k) => (lsStore.has(k) ? lsStore.get(k) : null),
      setItem: (k, v) => lsStore.set(k, String(v)),
      removeItem: (k) => lsStore.delete(k),
    },
    MutationObserver: FakeMutationObserver,
    GM_getValue: (k, fb) => (gmStore.has(k) ? gmStore.get(k) : fb),
    GM_setValue: (k, v) => gmStore.set(k, v),
    GM_addValueChangeListener: () => {},
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
    Date: FakeDate,
    WeakSet,
    Set,
    Map,
    Array,
    Object,
    String,
    Number,
    Boolean,
    RegExp,
    JSON,
    Math,
    Uint8Array,
    TextDecoder,
    atob,
    decodeURIComponent,
    console,
  };
  win.window = win;

  return {
    Element,
    doc,
    body,
    clicks,
    scrolls,
    advanceTimers,
    triggerMutation,
    boot: () => vm.runInNewContext(source, sandbox, { filename: scriptPath }),
  };
}

// 1. Screen 1 fast read-only auto-click on HK262_D2 ONCE, no loop, closed dot ignored
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    plan_label: "Phương án #1",
    dot_code: "HK262_D2",
    dot_label: "HK262_D2",
    updated_at: 1770000000000,
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, clicks, advanceTimers, triggerMutation } = env;
  const panel = new Element("div", { class: "panel" });
  const heading = new Element("div", { class: "panel-heading" });
  heading.appendChild(new Element("h3", { class: "panel-title" }, "Danh sách đợt đăng ký"));
  panel.appendChild(heading);

  const tbl = new Element("table");
  const tr1 = new Element("tr", {
    id: "dot-d1",
    onclick: "getLichDangKyByDotDKId(this, 101, 501, true, 'Đã đóng')",
  });
  tr1.appendChild(new Element("td", {}, "1"));
  tr1.appendChild(new Element("td", {}, "HK262_D1"));
  tr1.appendChild(new Element("td", {}, "Đợt 1 HK262"));

  const tr2 = new Element("tr", {
    id: "dot-d2",
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  tr2.appendChild(new Element("td", {}, "2"));
  tr2.appendChild(new Element("td", {}, "HK262_D2"));
  tr2.appendChild(new Element("td", {}, "Đăng ký môn học Đợt 2 HK262"));

  const tr3 = new Element("tr", {
    id: "dot-hc",
    onclick: "getLichDangKyByDotDKId(this, 103, 503, false, '')",
  });
  tr3.appendChild(new Element("td", {}, "3"));
  tr3.appendChild(new Element("td", {}, "HK262_HC"));
  tr3.appendChild(new Element("td", {}, "Hiệu chỉnh HK262"));

  tbl.appendChild(tr1);
  tbl.appendChild(tr2);
  tbl.appendChild(tr3);
  panel.appendChild(tbl);
  body.appendChild(panel);

  env.boot();
  assert.strictEqual(tr2.classList.contains("bkplan-tm-dot-target"), true);
  assert.ok(tr2.textContent.includes("Đang mở đợt HK262_D2 (Chỉ đọc)"), tr2.textContent);
  assert.strictEqual(clicks.length, 0, "Should wait briefly before firing read-only nav click");

  advanceTimers(300);
  assert.strictEqual(tr2._clickCount, 1, "Target HK262_D2 dot row must be clicked ONCE");
  assert.strictEqual(tr1._clickCount, 0);
  assert.strictEqual(tr3._clickCount, 0);

  // MutationObserver updates even past cooldown must NOT re-click the same row
  const noise = new Element("div", {}, "clock");
  body.appendChild(noise);
  triggerMutation(body, [noise], []);
  advanceTimers(5000);
  assert.strictEqual(tr2._clickCount, 1, "Must never loop/re-click already opened Screen 1 dot");
  assert.ok(tr2.textContent.includes("ĐỢT BK PLAN · BẤM VÀO ĐÂY"), tr2.textContent);
}

// 2. Screen 1 closed/locked dot (khong_dk=true) is highlighted but NEVER auto-clicked
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, advanceTimers } = env;
  const tbl = new Element("table");
  const trClosed = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 102, 502, true, 'Chưa mở')",
  });
  trClosed.appendChild(new Element("td", {}, "HK262_D2"));
  trClosed.appendChild(new Element("td", {}, "Đợt 2 HK262"));
  tbl.appendChild(trClosed);
  body.appendChild(tbl);

  env.boot();
  advanceTimers(1000);
  assert.strictEqual(trClosed.classList.contains("bkplan-tm-dot-target"), true);
  assert.strictEqual(trClosed._clickCount, 0, "Closed/locked Screen 1 dot must NOT be auto-clicked");
  assert.ok(trClosed.textContent.includes("Chưa mở"), trClosed.textContent);
}

// 3. Screen 1 must NOT click when already on Screen 2 or Screen 3
{
  const env2 = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, advanceTimers } = env2;
  const tbl = new Element("table");
  const trDot = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  trDot.appendChild(new Element("td", {}, "HK262_D2"));
  tbl.appendChild(trDot);
  body.appendChild(tbl);
  const s2Btn = new Element(
    "button",
    { onclick: "getDanhSachMonHocDangKy(this)" },
    "ĐĂNG KÝ/ HIỆU CHỈNH"
  );
  body.appendChild(s2Btn);

  env2.boot();
  advanceTimers(1000);
  assert.strictEqual(trDot._clickCount, 0, "Screen 1 dot must not click when Screen 2 is visible");
  assert.strictEqual(s2Btn._clickCount, 1, "Screen 2 read-only CTA should click once");

  const env3 = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const tbl3 = new env3.Element("table");
  const trDot3 = new env3.Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  trDot3.appendChild(new env3.Element("td", {}, "HK262_D2"));
  tbl3.appendChild(trDot3);
  env3.body.appendChild(tbl3);
  const ig = new env3.Element("div", { class: "input-group" });
  ig.appendChild(new env3.Element("input", { id: "msmh", name: "msmh" }));
  env3.body.appendChild(ig);

  env3.boot();
  env3.advanceTimers(1000);
  assert.strictEqual(trDot3._clickCount, 0, "Screen 1 dot must not click when Screen 3 is visible");
}

// 4. Security rejection: write keywords, write fns, gridTable, td:last-child, registered panel
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [{ step: "Bước 1", action: "new", code: "SP1033", to_group: "A01" }],
  });
  const { Element, body, clicks, advanceTimers } = env;

  const badTable = new Element("table");
  const trChon = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 2, false, '')",
  });
  trChon.appendChild(new Element("td", {}, "HK262_D2"));
  trChon.appendChild(new Element("td", {}, "Chọn"));

  const trDoi = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 3, false, '')",
  });
  trDoi.appendChild(new Element("td", {}, "HK262_D2"));
  trDoi.appendChild(new Element("td", {}, "Đổi nhóm"));

  const trLastCell = new Element("tr");
  trLastCell.appendChild(new Element("td", {}, "HK262_D2"));
  const tdLast = new Element("td");
  const badLink = new Element("a", { onclick: "getLichDangKyByDotDKId(this, 1, 4, false, '')" }, "Mở");
  tdLast.appendChild(badLink);
  trLastCell.appendChild(tdLast);

  badTable.appendChild(trChon);
  badTable.appendChild(trDoi);
  badTable.appendChild(trLastCell);
  body.appendChild(badTable);

  const gridTbl = new Element("table", { class: "gridTable" });
  const trGrid = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 5, false, '')",
  });
  trGrid.appendChild(new Element("td", {}, "HK262_D2"));
  gridTbl.appendChild(trGrid);
  body.appendChild(gridTbl);

  const regPanel = new Element("div", { class: "panel" });
  regPanel.appendChild(new Element("div", { class: "panel-title" }, "CO2003 - Cấu trúc dữ liệu"));
  const regTbl = new Element("table");
  const trReg = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 1, 6, false, '')",
  });
  trReg.appendChild(new Element("td", {}, "HK262_D2"));
  regTbl.appendChild(trReg);
  regPanel.appendChild(regTbl);
  body.appendChild(regPanel);

  env.boot();
  advanceTimers(1000);
  assert.strictEqual(clicks.length, 0, "Zero clicks allowed on write/unsafe Screen 1 candidates");
}

// 5. Screen 3 drop_d1 scroll-down -> HUD ↓ button -> manual delete -> immediate jump-up to search & hard-stop before Chọn
{
  const env = createDomEnv({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    targets: [
      { step: "Bước 1", action: "drop_d1", code: "CO1005", from_group: "L01", to_group: "" },
      { step: "Bước 2", action: "new", code: "SP1033", to_group: "A01" },
    ],
  });
  const { Element, doc, body, scrolls, advanceTimers, triggerMutation } = env;

  const searchWrapper = new Element("div", { id: "search-section" });
  const inputGroup = new Element("div", { class: "input-group" });
  // Simulate search bar scrolled off-screen above viewport after scrolling down to drop panel
  inputGroup._rect = { top: -420, bottom: -380, left: 0, right: 300, width: 300, height: 40 };
  const searchInput = new Element("input", { id: "msmh", name: "msmh" });
  const searchBtn = new Element("button", { onclick: "searchMonHoc()" }, "Tìm");
  inputGroup.appendChild(searchInput);
  inputGroup.appendChild(searchBtn);
  searchWrapper.appendChild(inputGroup);

  const resultsTbl = new Element("table", { id: "search-results" });
  searchWrapper.appendChild(resultsTbl);
  body.appendChild(searchWrapper);

  // Registered panel at bottom of page (CO1005 to be manually dropped)
  const dropPanel = new Element("div", { class: "panel", id: "reg-co1005" });
  dropPanel.appendChild(new Element("div", { class: "panel-title" }, "CO1005 - Nhập môn điện toán"));
  const dropTbl = new Element("table");
  const dropTr = new Element("tr");
  dropTr.appendChild(new Element("td", {}, "L01"));
  const dropActionTd = new Element("td");
  const huyBtn = new Element("button", { onclick: "huyMon(1)" }, "Hủy");
  dropActionTd.appendChild(huyBtn);
  dropTr.appendChild(dropActionTd);
  dropTbl.appendChild(dropTr);
  dropPanel.appendChild(dropTbl);
  body.appendChild(dropPanel);

  let chonBtn = null;
  searchBtn._onClickHook = () => {
    if (searchInput.value === "SP1033") {
      const courseTr = new Element("tr", {
        id: "course-sp1033",
        onclick: "getThongTinNhomLopMonHoc(this, 777)",
      });
      courseTr.appendChild(new Element("td", {}, "1"));
      courseTr.appendChild(new Element("td", {}, "SP1033"));
      courseTr.appendChild(new Element("td", {}, "Kinh tế chính trị"));
      courseTr._onClickHook = () => {
        const hostTr = new Element("tr");
        const hostTd = new Element("td");
        const grid = new Element("table", { class: "gridTable" });
        const secTr = new Element("tr");
        for (const txt of ["A01", "10/50", "CN", "C1", "GV", "Lý thuyết", "CS1", "T2"]) {
          secTr.appendChild(new Element("td", {}, txt));
        }
        const chonTd = new Element("td");
        chonBtn = new Element("button", { onclick: "chonNhom(777)" }, "Chọn");
        chonTd.appendChild(chonBtn);
        secTr.appendChild(chonTd);
        grid.appendChild(secTr);
        hostTd.appendChild(grid);
        hostTr.appendChild(hostTd);
        resultsTbl.appendChild(hostTr);
        triggerMutation(resultsTbl, [hostTr], []);
      };
      resultsTbl.appendChild(courseTr);
      triggerMutation(resultsTbl, [courseTr], []);
    }
  };

  env.boot();
  advanceTimers(100);

  // Step 1: drop_d1 scrolled down to CO1005 panel, NEVER clicked Hủy, NEVER submitted search yet
  assert.ok(
    scrolls.some((s) => s.el === dropPanel),
    "Expected automatic scroll down to CO1005 drop_d1 panel"
  );
  assert.strictEqual(huyBtn._clickCount, 0, "Must NEVER auto-click Hủy");
  assert.strictEqual(searchBtn._clickCount, 0, "Must not search next course before drop completes");

  // HUD quick ↓ drop button exists and scrolls to CO1005 panel on click
  const hudDropBtn = doc.querySelector(".bkplan-tm-drop-btn");
  assert.ok(hudDropBtn, "Expected quick ↓ button on drop_d1 row in HUD checklist");
  assert.strictEqual(hudDropBtn.textContent.trim(), "↓");
  const prevScrollCount = scrolls.length;
  hudDropBtn.click();
  assert.strictEqual(scrolls.length, prevScrollCount + 1);
  assert.strictEqual(scrolls[scrolls.length - 1].el, dropPanel);

  // Simulate user manually clicking Hủy -> MyBK removes CO1005 panel
  scrolls.length = 0;
  dropPanel.remove();
  triggerMutation(body, [], [dropPanel]);

  // Advance past debounce (120ms) + settle (400ms), BEFORE search results expand
  const origHook = searchBtn._onClickHook;
  let searchResultInjected = false;
  searchBtn._onClickHook = () => {
    // Capture scroll state right when search fires (before any gridTable exists!)
    const guideEl = doc.getElementById("bkplan-tm-search-guide");
    assert.ok(
      scrolls.some((s) => s.el === guideEl || s.el === inputGroup),
      "Expected immediate scroll-up to #bkplan-tm-search-guide right after drop_d1 completion"
    );
    searchResultInjected = true;
    origHook();
  };

  advanceTimers(700);
  assert.strictEqual(searchInput.value, "SP1033");
  assert.strictEqual(searchBtn._clickCount, 1);
  assert.strictEqual(searchResultInjected, true);

  // Let debounce + expand_course_row + highlightExpandedGridTables settle
  advanceTimers(400);
  assert.ok(chonBtn, "Expected expanded gridTable with Chọn button");
  assert.strictEqual(chonBtn._clickCount, 0, "Must HARD-STOP before Chọn button (0 clicks)");
  const highlightedSec = doc.querySelector("tr.bkplan-tm-sec-target");
  assert.ok(highlightedSec, "Expected target section A01 to be highlighted");
}

console.log("ALL_V123_BEHAVIOR_CHECKS_PASSED");
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(script_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "ALL_V123_BEHAVIOR_CHECKS_PASSED" in proc.stdout


def test_local_open_dkmh_highlighter_endpoint_guards_and_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # 1. sanitize_playwright_storage_state normalizes cookies & filters unsafe/expired entries
    future_exp = time.time() + 3600
    sanitized = mybk_security.sanitize_playwright_storage_state(
        {
            "cookies": [
                {
                    "name": "JSESSIONID",
                    "value": "sess-abc",
                    "expires": None,
                    "sameSite": "Bogus",
                },
                {
                    "name": "TGC",
                    "value": "tgt-xyz",
                    "domain": "sso.hcmut.edu.vn",
                    "path": "/cas",
                    "expires": future_exp,
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Strict",
                },
                {
                    "name": "EVIL",
                    "value": "bad",
                    "domain": "evil.example.com",
                },
                {
                    "name": "EXPIRED",
                    "value": "old",
                    "domain": "mybk.hcmut.edu.vn",
                    "expires": 100.0,
                },
                {"name": "", "value": "no-name"},
            ],
            "origins": [{"origin": "https://mybk.hcmut.edu.vn", "localStorage": []}],
        }
    )
    assert len(sanitized["cookies"]) == 2
    ck0, ck1 = sanitized["cookies"]
    assert ck0["name"] == "JSESSIONID"
    assert ck0["domain"] == "mybk.hcmut.edu.vn"
    assert ck0["path"] == "/"
    assert ck0["expires"] == -1
    assert ck0["sameSite"] == "Lax"
    assert ck0["httpOnly"] is False
    assert ck0["secure"] is False
    assert ck1["name"] == "TGC"
    assert ck1["domain"] == "sso.hcmut.edu.vn"
    assert ck1["path"] == "/cas"
    assert ck1["expires"] == pytest.approx(future_exp)
    assert ck1["sameSite"] == "Strict"
    assert ck1["httpOnly"] is True
    assert ck1["secure"] is True
    assert len(sanitized["origins"]) == 1

    sample_payload = {
        "app": "bk-plan-dkmh-highlighter",
        "version": 1,
        "plan_label": "P" * 240,
        "dot_code": "  hk262_d2  ",
        "dot_label": "  HK262_D2 — Đợt 2  ",
        "updated_at": 1733550000123,
        "targets": [
            {
                "step": i + 1,
                "action": "swap_d1" if i == 0 else "unknown_action",
                "code": f"co{1000 + i}",
                "name": "Mon hoc " * 30,
                "from_group": "L01",
                "to_group": "L02",
                "tight": i == 0,
                "schedule": "T2 (2-4)",
            }
            for i in range(65)
        ],
    }

    def _open_with_csrf(base: str):
        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with opener.open(f"{base}/") as resp:
            html = resp.read().decode("utf-8")
        m_csrf = re.search(r'name="csrf-token" content="([^"]+)"', html)
        assert m_csrf is not None
        return opener, m_csrf.group(1)

    # 2. PUBLIC_DEMO mode -> allow_local_dkmh_browser is False and POST returns 403 PUBLIC_DEMO
    demo_srv, _ = create_server(
        host="0.0.0.0", port=0, root_dir=tmp_path / "demo", public_demo=True
    )
    demo_base = f"http://127.0.0.1:{demo_srv.server_address[1]}"
    demo_th = threading.Thread(target=demo_srv.serve_forever, daemon=True)
    demo_th.start()
    try:
        opener, csrf = _open_with_csrf(demo_base)
        with opener.open(f"{demo_base}/api/state") as resp:
            demo_state = json.loads(resp.read().decode("utf-8"))
        assert demo_state["allow_local_dkmh_browser"] is False

        req_demo = Request(
            f"{demo_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_demo:
            opener.open(req_demo)
        assert exc_demo.value.code == 403
        err_demo = json.loads(exc_demo.value.read().decode("utf-8"))
        assert err_demo["code"] == "PUBLIC_DEMO"
    finally:
        demo_srv.shutdown()
        demo_th.join()
        demo_srv.server_close()

    # 3. CLOUD_MODE -> allow_local_dkmh_browser is False and POST returns 400 LOCAL_ONLY
    cloud_srv, _ = create_server(
        host="0.0.0.0", port=0, root_dir=tmp_path / "cloud", cloud_mode=True
    )
    cloud_base = f"http://127.0.0.1:{cloud_srv.server_address[1]}"
    cloud_th = threading.Thread(target=cloud_srv.serve_forever, daemon=True)
    cloud_th.start()
    try:
        opener, csrf = _open_with_csrf(cloud_base)
        with opener.open(f"{cloud_base}/api/state") as resp:
            cloud_state = json.loads(resp.read().decode("utf-8"))
        assert cloud_state["allow_local_dkmh_browser"] is False

        req_cloud = Request(
            f"{cloud_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_cloud:
            opener.open(req_cloud)
        assert exc_cloud.value.code == 400
        err_cloud = json.loads(exc_cloud.value.read().decode("utf-8"))
        assert err_cloud["code"] == "LOCAL_ONLY"
    finally:
        cloud_srv.shutdown()
        cloud_th.join()
        cloud_srv.server_close()

    # 4. Local server: missing session -> 400 NO_MYBK_SESSION; with session -> 200 sanitized
    local_srv, local_st = create_server(host="127.0.0.1", port=0, root_dir=tmp_path / "local")
    local_base = f"http://127.0.0.1:{local_srv.server_address[1]}"
    local_th = threading.Thread(target=local_srv.serve_forever, daemon=True)
    local_th.start()
    try:
        with urlopen(f"{local_base}/api/state") as resp:
            local_state = json.loads(resp.read().decode("utf-8"))
        assert local_state["allow_local_dkmh_browser"] is True

        req_no_sess = Request(
            f"{local_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": local_st.csrf_token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_no_sess:
            urlopen(req_no_sess)
        assert exc_no_sess.value.code == 400
        err_no_sess = json.loads(exc_no_sess.value.read().decode("utf-8"))
        assert err_no_sess["code"] == "NO_MYBK_SESSION"

        # Seed valid RAM MyBK cookies & monkeypatch browser launcher
        local_st.mybk_storage_state = {
            "cookies": [
                {
                    "name": "JSESSIONID",
                    "value": "cached-jsid-123",
                    "domain": "mybk.hcmut.edu.vn",
                    "path": "/dkmh",
                }
            ],
            "origins": [],
        }

        # Invalid payload app -> 400
        req_bad = Request(
            f"{local_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": {"app": "wrong", "version": 1, "targets": []}}).encode(
                "utf-8"
            ),
            headers={"Content-Type": "application/json", "X-CSRF-Token": local_st.csrf_token},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_bad:
            urlopen(req_bad)
        assert exc_bad.value.code == 400

        captured_call: dict[str, object] = {}

        def _fake_open_browser(
            storage_state, payload, userscript_source, target_url=mybk_security.URL_DKMH
        ):
            captured_call["storage_state"] = storage_state
            captured_call["payload"] = payload
            captured_call["userscript_source"] = userscript_source
            captured_call["target_url"] = target_url
            return {
                "ok": True,
                "reused": False,
                "url": target_url,
                "targets_count": len(payload["targets"]),
            }

        monkeypatch.setattr(
            app_routes_workspace, "open_dkmh_with_cached_session_browser", _fake_open_browser
        )

        req_ok = Request(
            f"{local_base}/api/local/open-dkmh-highlighter",
            data=json.dumps({"payload": sample_payload}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-CSRF-Token": local_st.csrf_token},
            method="POST",
        )
        with urlopen(req_ok) as resp:
            assert resp.status == 200
            ok_data = json.loads(resp.read().decode("utf-8"))

        assert ok_data["ok"] is True
        assert ok_data["reused"] is False
        assert ok_data["url"] == mybk_security.URL_DKMH
        assert ok_data["targets_count"] == 60

        clean_p = captured_call["payload"]
        assert isinstance(clean_p, dict)
        assert clean_p["app"] == "bk-plan-dkmh-highlighter"
        assert clean_p["version"] == 1
        assert len(clean_p["plan_label"]) == 200
        assert clean_p["dot_code"] == "HK262_D2"
        assert clean_p["dot_label"] == "HK262_D2 — Đợt 2"
        assert clean_p["updated_at"] == 1733550000123

        capped_dot = app_schemas._sanitize_dkmh_highlighter_payload(
            {
                "app": "bk-plan-dkmh-highlighter",
                "version": 1,
                "dot_code": "d" * 60,
                "dot_label": "L" * 160,
                "targets": [],
            }
        )
        assert capped_dot["dot_code"] == "D" * 40
        assert capped_dot["dot_label"] == "L" * 120
        assert len(clean_p["targets"]) == 60
        assert clean_p["targets"][0]["code"] == "CO1000"
        assert clean_p["targets"][0]["action"] == "swap_d1"
        assert clean_p["targets"][0]["tight"] is True
        assert clean_p["targets"][1]["action"] == "new"
        assert len(clean_p["targets"][0]["name"]) <= 140
        assert "// ==UserScript==" in str(captured_call["userscript_source"])
    finally:
        local_srv.shutdown()
        local_th.join()
        local_srv.server_close()

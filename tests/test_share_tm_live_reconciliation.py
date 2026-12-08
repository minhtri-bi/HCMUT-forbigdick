"""Regression tests for Share -> Tampermonkey v1.2.4 live D1 reconciliation and security fixes.

Covers:
- H-SEC-2: strict @match (no wildcard *.up.railway.app), isBkPlanOrigin allowlist,
  strict isMybkDkmhSurface host/path check, updated_at future-timestamp clamping
- M-TM-1: #bkplan= hash timestamp clamping & non-clobbering cross-tab GM_setValue
- M-TM-2: safeReadOnlyInteract expand_course_row unblocked for Vietnamese course titles
  ("Cơ học lưu chất", "Chuyển đổi số") while preserving write guards & deadlock recovery
- M-TM-3: doneCodes reconciliation on adoptIncomingPayload and HUD Apply
- L-TM-1: Unicode word-boundary guards for Vietnamese write keywords on Screen 2 & 3
- Share -> TM v1.2.4 Live D1 Reconciliation: source="share", groupsMatch (L01 <-> L01_L01,
  non-matching L01 vs L01_L02), dynamic keep_d1 / swap_d1 upgrade, drop_d1 -> swap_d1 -> new
  ordering, extra/clashing registered D1 warning strip (T2 & CN), Screen 1 term-prefix match
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
USERSCRIPT_PATH = WEB_DIR / "bkplan-dkmh-highlighter.user.js"

# Shared minimal DOM + VM harness builder for executing the real userscript in Node.
_NODE_HARNESS_PRELUDE = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const scriptPath = process.argv[2];
const source = fs.readFileSync(scriptPath, "utf8");

function encodeBase64UrlUtf8(obj) {
  const b64 = Buffer.from(JSON.stringify(obj), "utf8").toString("base64");
  return b64.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function createDomEnv(opts = {}) {
  let nowMs = opts.nowMs || 1770000000000;
  let nextTimerId = 1;
  const timers = new Map();
  const clicks = [];
  const scrolls = [];
  const observers = [];
  const winListeners = new Map();
  const postedMessages = [];
  const gmStore = new Map();
  const gmListeners = [];
  const gmSetCalls = [];
  const lsStore = new Map();

  if (opts.gmPayload !== undefined) {
    gmStore.set(
      "bkplan_dkmh_targets_v1",
      typeof opts.gmPayload === "string" ? opts.gmPayload : JSON.stringify(opts.gmPayload)
    );
  }
  if (opts.lsState !== undefined) {
    lsStore.set(
      "bkplan_dkmh_targets_v1",
      typeof opts.lsState === "string" ? opts.lsState : JSON.stringify(opts.lsState)
    );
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
    for (let guard = 0; guard < 250; guard++) {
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

  const hostname = opts.hostname || "mybk.hcmut.edu.vn";
  const pathname = opts.pathname || "/dkmh/dangKyMonHocForm.action";
  const origin = opts.origin || `https://${hostname}`;

  const win = {
    location: {
      hostname,
      pathname,
      search: opts.search || "",
      hash: opts.hash || "",
      origin,
    },
    innerHeight: 800,
    getComputedStyle: (el) => ({
      display: el.style.display || "block",
      visibility: el.style.visibility || "visible",
      opacity: el.style.opacity || "1",
    }),
    matchMedia: () => ({ matches: false }),
    addEventListener: (evt, fn) => {
      if (!winListeners.has(evt)) winListeners.set(evt, []);
      winListeners.get(evt).push(fn);
    },
    postMessage: (data, targetOrigin) => {
      postedMessages.push({ data, targetOrigin });
    },
    history: {
      replaceState: (_s, _t, nextUrl) => {
        if (typeof nextUrl === "string") {
          win.location.hash = "";
        }
      },
    },
    document: doc,
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
  };

  function dispatchWindowMessage(data, msgOrigin = origin) {
    const fns = winListeners.get("message") || [];
    for (const fn of fns) {
      fn({ source: win, origin: msgOrigin, data });
    }
  }

  function triggerGmChange(key, newVal) {
    const oldVal = gmStore.has(key) ? gmStore.get(key) : null;
    const serialized = typeof newVal === "string" ? newVal : JSON.stringify(newVal);
    gmStore.set(key, serialized);
    for (const entry of gmListeners) {
      if (entry.key === key) entry.cb(key, oldVal, serialized, true);
    }
  }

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
    GM_setValue: (k, v) => {
      gmSetCalls.push({ key: k, value: v });
      gmStore.set(k, v);
    },
    GM_addValueChangeListener: (k, cb) => gmListeners.push({ key: k, cb }),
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
    atob: (s) => Buffer.from(s, "base64").toString("binary"),
    decodeURIComponent,
    console,
  };
  win.window = win;

  return {
    Element,
    doc,
    body,
    win,
    clicks,
    scrolls,
    gmStore,
    gmSetCalls,
    lsStore,
    postedMessages,
    getNow: () => nowMs,
    advanceTimers,
    triggerMutation,
    dispatchWindowMessage,
    triggerGmChange,
    boot: () => vm.runInNewContext(source, sandbox, { filename: scriptPath }),
  };
}

function makeRegisteredPanel(Element, titleText, groupCode, scheduleRows = [], panelId = "") {
  const panel = new Element("div", { class: "panel panel-default", id: panelId });
  const heading = new Element("div", { class: "panel-heading" });
  heading.appendChild(new Element("h4", { class: "panel-title" }, titleText));
  panel.appendChild(heading);

  const tbl = new Element("table");
  const tr = new Element("tr");
  tr.appendChild(new Element("td", {}, groupCode));
  tr.appendChild(new Element("td", {}, "30/50"));
  const actTd = new Element("td");
  const huyBtn = new Element("button", { onclick: "huyMon(1)" }, "Hủy");
  actTd.appendChild(huyBtn);
  tr.appendChild(actTd);
  tbl.appendChild(tr);

  if (scheduleRows.length > 0) {
    const schedHostTr = new Element("tr");
    const schedHostTd = new Element("td", { colspan: "3" });
    const innerTbl = new Element("table", { class: "table" });
    const hdr = new Element("tr");
    for (const h of ["Thứ", "Tiết", "Phòng", "CS"]) {
      hdr.appendChild(new Element("th", {}, h));
    }
    innerTbl.appendChild(hdr);
    for (const sr of scheduleRows) {
      const str = new Element("tr");
      str.appendChild(new Element("td", {}, sr.day));
      str.appendChild(new Element("td", {}, sr.periods));
      str.appendChild(new Element("td", {}, sr.room || "H6-201"));
      str.appendChild(new Element("td", {}, sr.campus || "CS2"));
      innerTbl.appendChild(str);
    }
    schedHostTd.appendChild(innerTbl);
    schedHostTr.appendChild(schedHostTd);
    tbl.appendChild(schedHostTr);
  }

  panel.appendChild(tbl);
  return { panel, huyBtn };
}
"""


def _run_node_test(body_js: str) -> str:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not available in PATH")
    script = _NODE_HARNESS_PRELUDE + "\n" + body_js
    proc = subprocess.run(
        [node_bin, "-", str(USERSCRIPT_PATH)],
        input=script,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node harness failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc.stdout


def test_userscript_v124_static_security_and_readonly_invariants() -> None:
    """Verify v1.2.4 headers, single .click( gate, no wildcard @match, CSS hygiene, and Unicode regexes."""
    body = USERSCRIPT_PATH.read_text(encoding="utf-8")

    # 1. Version & update URLs
    assert re.search(r"@version\s+1\.2\.4\b", body) is not None
    assert 'SCRIPT_VERSION = "1.2.4"' in body
    assert (
        re.search(
            r"@updateURL\s+https://bk-app\.up\.railway\.app/static/bkplan-dkmh-highlighter\.user\.js\b",
            body,
        )
        is not None
    )
    assert (
        re.search(
            r"@downloadURL\s+https://bk-app\.up\.railway\.app/static/bkplan-dkmh-highlighter\.user\.js\b",
            body,
        )
        is not None
    )

    # 2. H-SEC-2: strict @match (NO wildcard *.up.railway.app!)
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

    # 3. Forbidden tokens absent
    for tok in (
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
        "onrender.com",
    ):
        assert tok not in body, f"Forbidden token {tok!r} present in userscript"

    # 4. Exactly ONE .click( call residing strictly inside safeReadOnlyInteract()
    assert body.count(".click(") == 1
    fn_marker = "function safeReadOnlyInteract("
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
    assert fn_start < click_pos < fn_end
    safe_fn_body = body[fn_start : fn_end + 1]
    safe_fn_low = safe_fn_body.lower()
    for guard_tok in (".gridTable", ".panel", "td:last-child", "getThongTinNhomLopMonHoc"):
        assert guard_tok in safe_fn_body
    for write_kw in ("dangky", "huy", "chon", "hieuchinh"):
        assert write_kw in safe_fn_low

    # 5. L-TM-1: No ASCII \b word boundaries around Vietnamese diacritic write keywords
    assert r"\b(chon|chọn" not in body

    # 6. Injected CSS hygiene (no .5px, no < 11px, no italic, no transition: all, balanced braces)
    m_style = re.search(r"style\.textContent\s*=\s*`([\s\S]*?)`;", body)
    assert m_style is not None
    css = m_style.group(1)
    assert "font-style: italic" not in css
    assert "transition: all" not in css
    assert "http://" not in css and "https://" not in css
    assert re.search(r"font-size\s*:\s*\d+\.5px", css) is None
    for fs_m in re.finditer(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", css):
        assert float(fs_m.group(1)) >= 11.0, (
            f"Font size below 11px in userscript CSS: {fs_m.group(0)}"
        )
    css_without_interp = re.sub(r"\$\{[^}]+\}", "", css)
    assert css_without_interp.count("{") == css_without_interp.count("}")


def test_h_sec_2_and_m_tm_1_origin_allowlist_clamping_and_hash_safety() -> None:
    """Verify H-SEC-2 origin/surface isolation, updated_at clamping, and M-TM-1 #bkplan= safety."""
    out = _run_node_test(
        r"""
// 1. Rogue *.up.railway.app host with #tmHelperBar MUST NOT activate BK Plan bridge
{
  const env = createDomEnv({
    hostname: "evil.up.railway.app",
    pathname: "/",
    origin: "https://evil.up.railway.app",
  });
  env.body.appendChild(new env.Element("div", { id: "tmHelperBar" }));
  env.body.appendChild(new env.Element("div", { id: "viewSteps" }));
  env.boot();

  assert.strictEqual(
    env.doc.documentElement.dataset.bkplanTmVersion,
    undefined,
    "evil.up.railway.app must NOT activate BK Plan bridge"
  );
  env.dispatchWindowMessage({
    type: "bkplan-tm-push",
    payload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      updated_at: 9999999999999,
      targets: [{ action: "drop_d1", code: "CO1005", from_group: "L01" }],
    },
  });
  assert.strictEqual(env.gmSetCalls.length, 0, "evil host must NEVER write GM_setValue");
}

// 2. Rogue host with .panel .panel-title MUST NOT activate MyBK surface or exfiltrate GM storage
{
  const secretPlan = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    plan_label: "Secret Student Plan",
    dot_code: "HK262_D2",
    updated_at: 1770000000000,
    targets: [{ action: "new", code: "CO2003", to_group: "L01" }],
  };
  const env = createDomEnv({
    hostname: "evil.up.railway.app",
    pathname: "/dkmh/fake",
    origin: "https://evil.up.railway.app",
    gmPayload: secretPlan,
  });
  const panel = new env.Element("div", { class: "panel" });
  panel.appendChild(new env.Element("div", { class: "panel-title" }, "CO2003 - Fake"));
  env.body.appendChild(panel);
  env.boot();

  assert.strictEqual(env.doc.getElementById("bkplan-tm-hud"), null, "HUD must not mount on rogue host");
  assert.strictEqual(
    env.lsStore.get("bkplan_dkmh_targets_v1"),
    undefined,
    "GM plan must NEVER leak into rogue host localStorage"
  );
}

// 3. mybk.hcmut.edu.vn outside /dkmh/ MUST NOT activate MyBK surface
{
  const env = createDomEnv({
    hostname: "mybk.hcmut.edu.vn",
    pathname: "/app/home",
    origin: "https://mybk.hcmut.edu.vn",
  });
  const panel = new env.Element("div", { class: "panel" });
  panel.appendChild(new env.Element("div", { class: "panel-title" }, "Dashboard"));
  env.body.appendChild(panel);
  env.boot();
  assert.strictEqual(env.doc.getElementById("bkplan-tm-hud"), null);
}

// 4. Legitimate bk-app.up.railway.app activates bridge, clamps future updated_at <= now + 60000, preserves source="share"
{
  const env = createDomEnv({
    hostname: "bk-app.up.railway.app",
    pathname: "/",
    origin: "https://bk-app.up.railway.app",
    nowMs: 1770000000000,
  });
  env.body.appendChild(new env.Element("div", { id: "tmHelperBar" }));
  env.boot();

  assert.strictEqual(env.doc.documentElement.dataset.bkplanTmVersion, "1.2.4");
  env.dispatchWindowMessage({
    type: "bkplan-tm-push",
    payload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      source: "share",
      dot_code: "HK262",
      updated_at: 9999999999999,
      targets: [{ action: "new", code: "CO2003", to_group: "L01" }],
    },
  });
  assert.strictEqual(env.gmSetCalls.length, 1);
  const saved = JSON.parse(env.gmSetCalls[0].value);
  assert.strictEqual(saved.source, "share");
  assert.ok(
    saved.updated_at <= env.getNow() + 60000,
    `Expected clamped updated_at <= ${env.getNow() + 60000}, got ${saved.updated_at}`
  );
  assert.strictEqual(saved.updated_at, env.getNow() + 60000);
}

// 4b. Localhost and 127.0.0.1 are also allowed in isBkPlanOrigin(), and omitted source defaults to "plan"
{
  for (const localHost of ["127.0.0.1", "localhost"]) {
    const env = createDomEnv({
      hostname: localHost,
      pathname: "/",
      origin: `http://${localHost}:8765`,
      nowMs: 1770000000000,
    });
    env.body.appendChild(new env.Element("div", { id: "viewSteps" }));
    env.boot();
    assert.strictEqual(env.doc.documentElement.dataset.bkplanTmVersion, "1.2.4");
    env.dispatchWindowMessage({
      type: "bkplan-tm-push",
      payload: {
        app: "bk-plan-dkmh-highlighter",
        version: 1,
        dot_code: "HK262_D2",
        targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
      },
    });
    assert.strictEqual(env.gmSetCalls.length, 1);
    const saved = JSON.parse(env.gmSetCalls[0].value);
    assert.strictEqual(saved.source, "plan", "Omitted source must default to 'plan' for v1.2.0-1.2.3 compat");
  }
}

// 5. M-TM-1: #bkplan= hash clamps updated_at <= now and does NOT clobber cross-tab GM_setValue when a different plan exists
{
  const existingPlan = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "plan",
    planLabel: "Existing Plan A",
    dotCode: "HK262_D2",
    updated_at: 1770000000000,
    targets: [{ action: "new", code: "SP1033", to_group: "A01", from_group: "" }],
    doneCodes: {},
    prefs: { dimUnrelated: true, autoScroll: true, autoStepSearch: true, collapsed: false },
  };
  const incomingHashPayload = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "share",
    plan_label: "Other Share Plan B",
    dot_code: "HK262_D2",
    updated_at: 9999999999999,
    targets: [{ action: "new", code: "CO2013", to_group: "L02" }],
  };
  const env = createDomEnv({
    nowMs: 1770000005000,
    lsState: existingPlan,
    gmPayload: existingPlan,
    hash: "#bkplan=" + encodeBase64UrlUtf8(incomingHashPayload),
  });
  env.boot();

  // Adopted into THIS tab's localStorage with clamped timestamp <= nowMs
  const lsSaved = JSON.parse(env.lsStore.get("bkplan_dkmh_targets_v1"));
  assert.strictEqual(lsSaved.targets[0].code, "CO2013");
  assert.strictEqual(lsSaved.source, "share");
  assert.ok(
    lsSaved.updated_at <= env.getNow(),
    `Hash updated_at must be <= now (${env.getNow()}), got ${lsSaved.updated_at}`
  );
  // Cross-tab GM_setValue MUST NOT be clobbered silently!
  assert.strictEqual(env.gmSetCalls.length, 0, "Hash with different existing plan must NOT call GM_setValue");
  const gmStill = JSON.parse(env.gmStore.get("bkplan_dkmh_targets_v1"));
  assert.strictEqual(gmStill.targets[0].code, "SP1033");
}

// 6. M-TM-1: #bkplan= hash when localStorage has NO existing targets DOES persist to GM_setValue (clamped <= now)
{
  const incomingHashPayload = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "share",
    plan_label: "Fresh Share Plan",
    dot_code: "HK262",
    updated_at: 9999999999999,
    targets: [{ action: "new", code: "CO2013", to_group: "L02" }],
  };
  const env = createDomEnv({
    nowMs: 1770000010000,
    hash: "#bkplan=" + encodeBase64UrlUtf8(incomingHashPayload),
  });
  env.boot();

  assert.strictEqual(env.gmSetCalls.length, 1, "Empty state #bkplan= should persist to GM_setValue");
  const gmSaved = JSON.parse(env.gmSetCalls[0].value);
  assert.ok(gmSaved.updated_at <= env.getNow());
  assert.strictEqual(gmSaved.source, "share");
}

console.log("HSEC2_MTM1_OK");
"""
    )
    assert "HSEC2_MTM1_OK" in out


def test_m_tm_2_expand_course_row_deadlock_and_l_tm_1_unicode_boundaries() -> None:
    """Verify Vietnamese course titles expand cleanly, write rows stay blocked, deadlock recovers, and L-TM-1 works."""
    out = _run_node_test(
        r"""
// 1. Courses "Cơ học lưu chất" & "Chuyển đổi số" expand cleanly via safeReadOnlyInteract
{
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      targets: [
        { action: "new", code: "ME2005", to_group: "L01", name: "Cơ học lưu chất" },
        { action: "new", code: "CO3099", to_group: "L02", name: "Chuyển đổi số" },
      ],
    },
  });
  const { Element, body, advanceTimers, triggerMutation } = env;
  const ig = new Element("div", { class: "input-group" });
  const inp = new Element("input", { id: "msmh", name: "msmh" });
  // L-TM-1 test: a sibling button with Vietnamese write keyword ("Đổi tìm" / "Hủy") MUST NOT be selected as search button!
  const badBtnDoi = new Element("button", { id: "bad-doi" }, "Đổi tìm");
  const badBtnHuy = new Element("button", { id: "bad-huy" }, "Hủy tìm");
  const badBtnDk = new Element("button", { id: "bad-dk" }, "Đăng ký tìm");
  const goodSearchBtn = new Element("button", { id: "good-search", onclick: "searchMonHoc()" }, "Tìm");
  ig.appendChild(inp);
  ig.appendChild(badBtnDoi);
  ig.appendChild(badBtnHuy);
  ig.appendChild(badBtnDk);
  ig.appendChild(goodSearchBtn);
  body.appendChild(ig);

  const resTbl = new Element("table", { id: "res-tbl" });
  body.appendChild(resTbl);

  const rowLuuChat = new Element("tr", {
    id: "row-me2005",
    onclick: "getThongTinNhomLopMonHoc(this, 5001)",
  });
  rowLuuChat.appendChild(new Element("td", {}, "1"));
  rowLuuChat.appendChild(new Element("td", {}, "ME2005"));
  rowLuuChat.appendChild(new Element("td", {}, "Cơ học lưu chất (Tự chọn)"));
  resTbl.appendChild(rowLuuChat);

  env.boot();
  advanceTimers(200);

  assert.strictEqual(badBtnDoi._clickCount, 0, "L-TM-1 must reject button containing Vietnamese 'Đổi'");
  assert.strictEqual(badBtnHuy._clickCount, 0, "L-TM-1 must reject button containing Vietnamese 'Hủy'");
  assert.strictEqual(badBtnDk._clickCount, 0, "L-TM-1 must reject button containing Vietnamese 'Đăng ký'");
  assert.strictEqual(rowLuuChat._clickCount, 1, "Cơ học lưu chất row MUST expand cleanly!");

  // Mark ME2005 done on DOM and inject CO3099 "Chuyển đổi số"
  const { panel: mePanel } = makeRegisteredPanel(Element, "ME2005 - Cơ học lưu chất", "L01");
  body.appendChild(mePanel);
  rowLuuChat.remove();
  const rowChuyenDoi = new Element("tr", {
    id: "row-co3099",
    onclick: "getThongTinNhomLopMonHoc(this, 5002)",
  });
  rowChuyenDoi.appendChild(new Element("td", {}, "2"));
  rowChuyenDoi.appendChild(new Element("td", {}, "CO3099"));
  rowChuyenDoi.appendChild(new Element("td", {}, "Chuyển đổi số"));
  resTbl.appendChild(rowChuyenDoi);
  triggerMutation(body, [mePanel, rowChuyenDoi], [rowLuuChat]);

  advanceTimers(900);
  assert.strictEqual(rowChuyenDoi._clickCount, 1, "Chuyển đổi số row MUST expand cleanly!");
}

// 2. Write guards remain 100% enforced on expand_course_row AND deadlock reverts cleanly when rejected
{
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      targets: [{ action: "new", code: "ME2005", to_group: "L01" }],
    },
  });
  const { Element, doc, body, clicks, advanceTimers } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  // Row with write keyword in onclick/attribute MUST be rejected AND not deadlock UI on "Đang mở nhóm lớp..."
  const tbl = new Element("table");
  const unsafeRow = new Element("tr", {
    id: "row-unsafe",
    title: "hủy môn",
    onclick: "getThongTinNhomLopMonHoc(this, 10)",
  });
  unsafeRow.appendChild(new Element("td", {}, "1"));
  unsafeRow.appendChild(new Element("td", {}, "ME2005"));
  unsafeRow.appendChild(new Element("td", {}, "Cơ học lưu chất"));
  tbl.appendChild(unsafeRow);
  body.appendChild(tbl);

  // Also test row with dangKyNhom in onclick and row inside .gridTable
  const gridTbl = new Element("table", { class: "gridTable" });
  const gridRow = new Element("tr", { onclick: "getThongTinNhomLopMonHoc(this, 11)" });
  gridRow.appendChild(new Element("td", {}, "1"));
  gridRow.appendChild(new Element("td", {}, "ME2005"));
  gridTbl.appendChild(gridRow);
  body.appendChild(gridTbl);

  env.boot();
  advanceTimers(300);

  assert.strictEqual(clicks.length, 0, "Unsafe expand_course_row candidates must get 0 clicks");
  const statusEl = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="status"]');
  assert.ok(statusEl, "Expected search guide status line");
  assert.ok(
    !statusEl.textContent.includes("Đang mở nhóm lớp"),
    `Expected fallback message instead of deadlocked 'Đang mở nhóm lớp...', got: ${statusEl.textContent}`
  );
  assert.ok(statusEl.classList.contains("is-warn"), "Expected warn tone on expand fallback");
}

// 3. L-TM-1 Screen 2: reject CTA containing Vietnamese "Đổi" / "Hủy" / "Xóa"
{
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
    },
  });
  const { Element, body, advanceTimers } = env;
  const badCta = new Element(
    "button",
    { onclick: "getDanhSachMonHocDangKy(this)" },
    "Đổi đăng ký"
  );
  const badCtaXoa = new Element(
    "button",
    { onclick: "getDanhSachMonHocDangKy(this)" },
    "Xóa tất cả"
  );
  const goodCta = new Element(
    "button",
    { onclick: "getDanhSachMonHocDangKy(this)" },
    "ĐĂNG KÝ/ HIỆU CHỈNH"
  );
  body.appendChild(badCta);
  body.appendChild(badCtaXoa);
  body.appendChild(goodCta);

  env.boot();
  advanceTimers(500);
  assert.strictEqual(badCta._clickCount, 0, "Must reject Screen 2 button with Vietnamese 'Đổi'");
  assert.strictEqual(badCtaXoa._clickCount, 0, "Must reject Screen 2 button with Vietnamese 'Xóa'");
  assert.strictEqual(goodCta._clickCount, 1, "Legitimate ĐĂNG KÝ/ HIỆU CHỈNH button should click once");
}

console.log("MTM2_LTM1_OK");
"""
    )
    assert "MTM2_LTM1_OK" in out


def test_m_tm_3_done_codes_reconciliation() -> None:
    """Verify stale doneCodes are purged when target (action/from/to) or dotCode changes."""
    out = _run_node_test(
        r"""
const initialLs = {
  app: "bk-plan-dkmh-highlighter",
  version: 1,
  source: "plan",
  planLabel: "Plan A",
  dotCode: "HK262_D2",
  dotLabel: "HK262_D2",
  updated_at: 1770000000000,
  targets: [
    { action: "new", code: "CO2003", from_group: "", to_group: "L01" },
    { action: "new", code: "CO2013", from_group: "", to_group: "L01" },
    { action: "new", code: "SP1033", from_group: "", to_group: "A01" },
  ],
  doneCodes: { CO2003: true, CO2013: true, SP1033: true },
  prefs: { dimUnrelated: true, autoScroll: true, autoStepSearch: true, collapsed: false },
};

const env = createDomEnv({ nowMs: 1770000001000, lsState: initialLs });
env.boot();

// 1. Live sync updates CO2013 group L01 -> L02 and removes SP1033, keeps CO2003 L01 on same dotCode
env.triggerGmChange("bkplan_dkmh_targets_v1", {
  app: "bk-plan-dkmh-highlighter",
  version: 1,
  source: "plan",
  plan_label: "Plan B",
  dot_code: "HK262_D2",
  updated_at: 1770000002000,
  targets: [
    { action: "new", code: "CO2003", from_group: "", to_group: "L01" },
    { action: "new", code: "CO2013", from_group: "", to_group: "L02" },
  ],
});

let saved = JSON.parse(env.lsStore.get("bkplan_dkmh_targets_v1"));
assert.strictEqual(saved.doneCodes.CO2003, true, "Unchanged target CO2003 done state should be preserved");
assert.strictEqual(saved.doneCodes.CO2013, undefined, "Changed group CO2013 done state MUST be deleted");
assert.strictEqual(saved.doneCodes.SP1033, undefined, "Removed target SP1033 done state MUST be deleted");

// 2. Live sync changes dotCode -> ALL doneCodes must be cleared even if CO2003 group looks identical
env.triggerGmChange("bkplan_dkmh_targets_v1", {
  app: "bk-plan-dkmh-highlighter",
  version: 1,
  source: "plan",
  plan_label: "Next Term Plan",
  dot_code: "HK263_D1",
  updated_at: 1770000003000,
  targets: [{ action: "new", code: "CO2003", from_group: "", to_group: "L01" }],
});
saved = JSON.parse(env.lsStore.get("bkplan_dkmh_targets_v1"));
assert.deepStrictEqual(saved.doneCodes, {}, "Changing dotCode MUST clear all doneCodes");

// 3. HUD Apply button also reconciles doneCodes cleanly
// Re-seed doneCodes by toggling HUD checkbox on CO2003
const chk = env.doc.querySelector(".bkplan-tm-done-chk");
assert.ok(chk, "Expected HUD done checkbox");
chk.checked = true;
const changeFns = chk._listeners.get("change") || [];
changeFns.forEach((fn) => fn({ target: chk }));
saved = JSON.parse(env.lsStore.get("bkplan_dkmh_targets_v1"));
assert.strictEqual(saved.doneCodes.CO2003, true);

// Now paste CO2003 with a different group L05 into HUD textarea and click Apply
const ta = env.doc.querySelector(".bkplan-tm-textarea");
const applyBtn = env.doc.querySelector("#bkplan-tm-hud .bkplan-tm-btn-primary");
assert.ok(ta && applyBtn);
ta.value = "CO2003:L05";
applyBtn.click();
saved = JSON.parse(env.lsStore.get("bkplan_dkmh_targets_v1"));
assert.strictEqual(saved.doneCodes.CO2003, undefined, "HUD Apply with changed group MUST clear stale doneCodes");

console.log("MTM3_DONE_CODES_OK");
"""
    )
    assert "MTM3_DONE_CODES_OK" in out


def test_share_live_d1_reconciliation_groups_match_conflicts_and_screen1() -> None:
    """Verify full Share -> TM v1.2.4 live D1 reconciliation across Screen 1, Screen 2, and Screen 3."""
    out = _run_node_test(
        r"""
const sharePayload = {
  app: "bk-plan-dkmh-highlighter",
  version: 1,
  source: "share",
  plan_label: "Lịch bạn A (Mã chia sẻ · 12 TC)",
  dot_code: "HK262",
  dot_label: "HK262",
  updated_at: 1770000000000,
  targets: [
    // Deliberately list `new` BEFORE courses that will upgrade to `swap_d1` to test drop->swap->new ordering!
    { step: "Bước 1", action: "new", code: "SP1033", name: "KTCT", from_group: "", to_group: "A01", schedule: "CN (2–4)" },
    { step: "Bước 2", action: "new", code: "CO2003", name: "CTDL & GT", from_group: "", to_group: "L01", schedule: "T4 (5–6)" },
    { step: "Bước 3", action: "new", code: "CO2013", name: "Hệ CSDL", from_group: "", to_group: "L02", schedule: "T2 (1–3)" },
    { step: "Bước 4", action: "new", code: "CO3005", name: "Ngôn ngữ LT", from_group: "", to_group: "L01", schedule: "T5 (7–9)" },
  ],
};

// --- PART A: Screen 1 term-only dotCode ("HK262") prefers open HK262_* over newer open HK263_D1 ---
{
  const env = createDomEnv({ gmPayload: sharePayload });
  const { Element, body, advanceTimers } = env;
  const tbl = new Element("table");

  const tr262Closed = new Element("tr", {
    id: "dot-262-d1",
    onclick: "getLichDangKyByDotDKId(this, 1, 10, true, 'Đã đóng')",
  });
  tr262Closed.appendChild(new Element("td", {}, "HK262_D1"));

  const tr262Open = new Element("tr", {
    id: "dot-262-d2",
    onclick: "getLichDangKyByDotDKId(this, 2, 11, false, '')",
  });
  tr262Open.appendChild(new Element("td", {}, "HK262_D2"));

  const tr263Open = new Element("tr", {
    id: "dot-263-d1",
    onclick: "getLichDangKyByDotDKId(this, 3, 12, false, '')",
  });
  tr263Open.appendChild(new Element("td", {}, "HK263_D1"));

  tbl.appendChild(tr262Closed);
  tbl.appendChild(tr262Open);
  tbl.appendChild(tr263Open);
  body.appendChild(tbl);

  env.boot();
  advanceTimers(400);
  assert.strictEqual(tr262Open.classList.contains("bkplan-tm-dot-target"), true);
  assert.strictEqual(tr262Open._clickCount, 1, "Term-only HK262 MUST prefer open HK262_D2");
  assert.strictEqual(tr263Open._clickCount, 0, "Must NOT click newer term HK263_D1 when HK262_D2 is open");
  assert.strictEqual(tr262Closed._clickCount, 0);
}

// --- PART A2: Screen 1 term-only HK262 when ALL HK262_* are closed does NOT auto-click HK263_D1 ---
{
  const env = createDomEnv({ gmPayload: sharePayload });
  const { Element, body, advanceTimers } = env;
  const tbl = new Element("table");
  const tr262Closed = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 2, 11, true, 'Chưa mở')",
  });
  tr262Closed.appendChild(new Element("td", {}, "HK262_D2"));
  const tr263Open = new Element("tr", {
    onclick: "getLichDangKyByDotDKId(this, 3, 12, false, '')",
  });
  tr263Open.appendChild(new Element("td", {}, "HK263_D1"));
  tbl.appendChild(tr262Closed);
  tbl.appendChild(tr263Open);
  body.appendChild(tbl);

  env.boot();
  advanceTimers(400);
  assert.strictEqual(tr262Closed.classList.contains("bkplan-tm-dot-target"), true);
  assert.strictEqual(tr262Closed._clickCount, 0);
  assert.strictEqual(tr263Open._clickCount, 0, "Must not auto-click wrong term HK263_D1");
}

// --- PART B: Screen 2 CTA reflects reconciled counts (1 mới · 2 đổi Đ1, skipping CO2003 L01<->L01_L01) ---
{
  const env = createDomEnv({
    gmPayload: sharePayload,
    lsState: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      source: "share",
      planLabel: sharePayload.plan_label,
      dotCode: "HK262",
      updated_at: 1770000000000,
      targets: sharePayload.targets,
      doneCodes: {},
      prefs: { dimUnrelated: true, autoScroll: false, autoStepSearch: false, collapsed: false },
    },
  });
  const { Element, doc, body } = env;
  // CO2003 registered L01_L01 -> matches L01 via groupsMatch => keep_d1 (auto-skipped)
  body.appendChild(makeRegisteredPanel(Element, "CO2003 - CTDL & GT", "L01_L01").panel);
  // CO2013 registered L01 -> differs from L02 => upgraded to swap_d1 (L01 -> L02)
  body.appendChild(makeRegisteredPanel(Element, "CO2013 - Hệ CSDL", "L01").panel);
  // CO3005 registered L01_L02 -> non-symmetric subgroup does NOT match L01 => upgraded to swap_d1 (L01_L02 -> L01)
  body.appendChild(makeRegisteredPanel(Element, "CO3005 - Ngôn ngữ LT", "L01_L02").panel);

  const ctaWrap = new Element("div");
  const ctaBtn = new Element("button", { onclick: "getDanhSachMonHocDangKy(this)" }, "ĐĂNG KÝ/ HIỆU CHỈNH");
  ctaWrap.appendChild(ctaBtn);
  body.appendChild(ctaWrap);

  env.boot();
  const callout = doc.getElementById("bkplan-tm-screen2-callout");
  assert.ok(callout, "Expected Screen 2 CTA callout");
  assert.ok(callout.textContent.includes("còn 3 bước"), `Expected 3 remaining steps, got: ${callout.textContent}`);
  assert.ok(callout.textContent.includes("1 mới"), `Expected 1 mới, got: ${callout.textContent}`);
  assert.ok(callout.textContent.includes("2 đổi Đ1"), `Expected 2 đổi Đ1, got: ${callout.textContent}`);
}

// --- PART C: Screen 3 live reconciliation, step order (swap_d1 -> new), gridTable amber old row, extra/clashing D1 warnings ---
{
  const env = createDomEnv({ gmPayload: sharePayload });
  const { Element, doc, body, advanceTimers, triggerMutation } = env;

  const searchWrap = new Element("div", { id: "search-wrap" });
  const ig = new Element("div", { class: "input-group" });
  const inp = new Element("input", { id: "msmh", name: "msmh" });
  const searchBtn = new Element("button", { onclick: "searchMonHoc()" }, "Tìm");
  ig.appendChild(inp);
  ig.appendChild(searchBtn);
  searchWrap.appendChild(ig);

  const resTbl = new Element("table", { id: "search-results" });
  searchWrap.appendChild(resTbl);
  body.appendChild(searchWrap);

  // Registered D1 panels on Screen 3:
  const { panel: pCo2003 } = makeRegisteredPanel(Element, "CO2003 - CTDL & GT", "L01_L01");
  const { panel: pCo2013 } = makeRegisteredPanel(Element, "CO2013 - Hệ CSDL", "L01");
  const { panel: pCo3005 } = makeRegisteredPanel(Element, "CO3005 - Ngôn ngữ LT", "L01_L02");
  // Extra D1 courses NOT in share payload:
  // 1. MT1007 clashes on T2 (1-3) with CO2013
  const { panel: pMt1007, huyBtn: huyMt1007 } = makeRegisteredPanel(
    Element,
    "MT1007 - Đại số tuyến tính",
    "L03",
    [{ day: "Thứ 2", periods: "1 2 3", room: "H6-101", campus: "CS2" }],
    "reg-mt1007"
  );
  // 2. PH1005 clashes on CN (2-4) with SP1033
  const { panel: pPh1005, huyBtn: huyPh1005 } = makeRegisteredPanel(
    Element,
    "PH1005 - Thí nghiệm VL",
    "L04",
    [{ day: "Chủ nhật", periods: "- 2 3 4", room: "B4-202", campus: "CS1" }],
    "reg-ph1005"
  );
  // 3. PE1003 non-clashing extra D1 course
  const { panel: pPe1003, huyBtn: huyPe1003 } = makeRegisteredPanel(
    Element,
    "PE1003 - Cầu lông",
    "L09",
    [{ day: "Thứ 6", periods: "7 8", room: "Sân", campus: "CS2" }],
    "reg-pe1003"
  );

  body.appendChild(pCo2003);
  body.appendChild(pCo2013);
  body.appendChild(pCo3005);
  body.appendChild(pMt1007);
  body.appendChild(pPh1005);
  body.appendChild(pPe1003);

  let chonL02Btn = null;
  let co2013Row = null;
  let co2013Grid = null;

  searchBtn._onClickHook = () => {
    while (resTbl.firstChild) resTbl.removeChild(resTbl.firstChild);
    if (inp.value === "CO2013") {
      co2013Row = new Element("tr", {
        id: "course-co2013",
        onclick: "getThongTinNhomLopMonHoc(this, 2013)",
      });
      co2013Row.appendChild(new Element("td", {}, "1"));
      co2013Row.appendChild(new Element("td", {}, "CO2013"));
      co2013Row.appendChild(new Element("td", {}, "Hệ cơ sở dữ liệu"));
      co2013Row._onClickHook = () => {
        const hostTr = new Element("tr");
        const hostTd = new Element("td");
        co2013Grid = new Element("table", { class: "gridTable" });

        // Old registered group L01 row -> MUST highlight amber (.bkplan-tm-sec-swap-old)!
        const trOld = new Element("tr", { id: "sec-l01" });
        for (const txt of ["L01", "20/50", "CN", "C1", "GV1", "LT", "CS2", "T3"]) {
          trOld.appendChild(new Element("td", {}, txt));
        }
        trOld.appendChild(new Element("td", {}, "Đã đăng ký"));

        // Target group L02_L02 (matches target L02 via symmetric groupsMatch!) -> MUST highlight emerald!
        const trNew = new Element("tr", { id: "sec-l02" });
        for (const txt of ["L02_L02", "15/50", "CN", "C1", "GV2", "LT", "CS2", "T2"]) {
          trNew.appendChild(new Element("td", {}, txt));
        }
        const chonTd = new Element("td");
        chonL02Btn = new Element("button", { onclick: "chonNhom(2013)" }, "Chọn");
        chonTd.appendChild(chonL02Btn);
        trNew.appendChild(chonTd);

        co2013Grid.appendChild(trOld);
        co2013Grid.appendChild(trNew);
        hostTd.appendChild(co2013Grid);
        hostTr.appendChild(hostTd);
        resTbl.appendChild(hostTr);
        triggerMutation(resTbl, [hostTr], []);
      };
      resTbl.appendChild(co2013Row);
      triggerMutation(resTbl, [co2013Row], []);
    }
  };

  env.boot();
  advanceTimers(500);

  // 1. First step MUST be CO2013 (swap_d1 comes before new SP1033; CO2003 keep_d1 auto-skipped!)
  assert.strictEqual(inp.value, "CO2013", `Expected first search to be CO2013 (swap_d1), got ${inp.value}`);
  const sgBadge = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="badge"]');
  assert.ok(sgBadge, "Expected Screen 3 search guide badge");
  assert.ok(
    sgBadge.textContent.includes("Bước 1/3") &&
      sgBadge.textContent.includes("CO2013") &&
      sgBadge.textContent.includes("ĐỔI Đ1: L01 → L02"),
    `Unexpected Screen 3 badge: ${sgBadge.textContent}`
  );
  assert.strictEqual(sgBadge.classList.contains("is-amber"), true);

  // 2. Course search row for CO2013 has swap highlight & badge
  assert.ok(co2013Row.classList.contains("bkplan-tm-row-swap"));
  assert.ok(co2013Row.textContent.includes("⇄ Đổi Đ1: L01 → L02"), co2013Row.textContent);

  // 3. Expanded gridTable highlights L02_L02 (emerald target via groupsMatch) and L01 (amber old group!)
  const secNew = doc.getElementById("sec-l02");
  const secOld = doc.getElementById("sec-l01");
  assert.strictEqual(secNew.classList.contains("bkplan-tm-sec-target"), true);
  assert.ok(secNew.textContent.includes("★ ĐÚNG NHÓM BK PLAN"), secNew.textContent);
  assert.strictEqual(secOld.classList.contains("bkplan-tm-sec-swap-old"), true);
  assert.ok(secOld.textContent.includes("⇄ Nhóm Đ1 cũ (đổi sang L02)"), secOld.textContent);
  assert.strictEqual(chonL02Btn._clickCount, 0, "Must NEVER click Chọn!");

  // 4. Registered D1 panels reflect reconciled states
  assert.ok(pCo2003.textContent.includes("✓ Đã đúng nhóm"), `CO2003 panel: ${pCo2003.textContent}`);
  assert.ok(pCo2013.textContent.includes("⇄ Cần đổi → L02"), `CO2013 panel: ${pCo2013.textContent}`);
  assert.ok(pCo3005.textContent.includes("⇄ Cần đổi → L01"), `CO3005 panel: ${pCo3005.textContent}`);
  assert.ok(pMt1007.textContent.includes("Trùng giờ") && pMt1007.textContent.includes("CO2013"));
  assert.ok(pPh1005.textContent.includes("Trùng giờ") && pPh1005.textContent.includes("SP1033"));

  // 5. Extra & clashing D1 amber warning strip rendered in BOTH HUD and Screen 3 Search Guide
  const hudWarn = doc.querySelector('#bkplan-tm-hud [data-tm-role="extra-warn"]');
  const sgWarn = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="extra-warn"]');
  assert.ok(hudWarn && !hudWarn.hidden, "Expected visible amber extra-D1 warning in HUD");
  assert.ok(sgWarn && !sgWarn.hidden, "Expected visible amber extra-D1 warning in Screen 3 guide");
  for (const warnNode of [hudWarn, sgWarn]) {
    assert.ok(warnNode.textContent.includes("MT1007"), warnNode.textContent);
    assert.ok(warnNode.textContent.includes("T2 (1–3)"), warnNode.textContent);
    assert.ok(warnNode.textContent.includes("CO2013"), warnNode.textContent);
    assert.ok(warnNode.textContent.includes("PH1005"), warnNode.textContent);
    assert.ok(warnNode.textContent.includes("CN (2–4)"), warnNode.textContent);
    assert.ok(warnNode.textContent.includes("SP1033"), warnNode.textContent);
    assert.ok(warnNode.textContent.includes("PE1003"), warnNode.textContent);
  }
  // Zero auto-clicks on any Hủy button!
  assert.strictEqual(huyMt1007._clickCount, 0);
  assert.strictEqual(huyPh1005._clickCount, 0);
  assert.strictEqual(huyPe1003._clickCount, 0);

  // 6. Simulate student manually completing CO2013 swap (L01 -> L02_L02) -> settles and advances to CO3005!
  const pCo2013New = makeRegisteredPanel(Element, "CO2013 - Hệ CSDL", "L02_L02").panel;
  pCo2013.remove();
  body.appendChild(pCo2013New);
  triggerMutation(body, [pCo2013New], [pCo2013]);

  advanceTimers(800);
  assert.strictEqual(
    inp.value,
    "CO3005",
    `Expected calm advance to next swap_d1 step CO3005, got ${inp.value}`
  );
  assert.ok(pCo2013New.textContent.includes("✓ Đã đúng nhóm"));
}

// --- PART D: Share step ordering strictly drop_d1 -> swap_d1 -> new (stable within each bucket) ---
{
  const mixedShare = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "share",
    dot_code: "HK262",
    targets: [
      { action: "new", code: "SP1033", to_group: "A01" },
      { action: "new", code: "CO2013", to_group: "L02" },
      { action: "drop_d1", code: "CO1005", from_group: "L01", to_group: "" },
      { action: "new", code: "CO3005", to_group: "L03" },
      { action: "new", code: "MT1005", to_group: "A02" },
    ],
  };
  const env = createDomEnv({ gmPayload: mixedShare });
  const { Element, doc, body, advanceTimers } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  body.appendChild(makeRegisteredPanel(Element, "CO1005 - Nhập môn ĐT", "L01").panel);
  body.appendChild(makeRegisteredPanel(Element, "CO2013 - Hệ CSDL", "L01").panel);
  body.appendChild(makeRegisteredPanel(Element, "CO3005 - Ngôn ngữ LT", "L01").panel);

  env.boot();
  advanceTimers(200);

  // HUD list items should be ordered: drop_d1 (CO1005) -> swap_d1 (CO2013, CO3005) -> new (SP1033, MT1005)
  const hudCodes = doc
    .querySelectorAll("#bkplan-tm-hud .bkplan-tm-code-btn")
    .map((b) => b.textContent.trim());
  assert.deepStrictEqual(
    hudCodes,
    ["CO1005", "CO2013", "CO3005", "SP1033", "MT1005"],
    `Expected drop_d1 -> swap_d1 -> new order, got: ${JSON.stringify(hudCodes)}`
  );
  const sgBadge = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="badge"]');
  assert.ok(sgBadge.textContent.includes("CO1005") && sgBadge.textContent.includes("HỦY Đ1"));
}

// --- PART E: All-completed share launch shows done banner + extra-D1 warning and fires 0 searches ---
{
  const doneShare = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "share",
    dot_code: "HK262",
    targets: [
      { action: "new", code: "CO2003", to_group: "L01", schedule: "T2 (2–4)" },
    ],
  };
  const env = createDomEnv({ gmPayload: doneShare });
  const { Element, doc, body, clicks, advanceTimers } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  body.appendChild(makeRegisteredPanel(Element, "CO2003 - CTDL & GT", "L01_L01").panel);
  body.appendChild(
    makeRegisteredPanel(
      Element,
      "MT1007 - Đại số tuyến tính",
      "L03",
      [{ day: "Thứ 2", periods: "2 3 4" }]
    ).panel
  );

  env.boot();
  advanceTimers(300);
  assert.strictEqual(clicks.length, 0, "All-completed share launch must fire 0 search clicks");
  const sgBadge = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="badge"]');
  const sgWarn = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="extra-warn"]');
  assert.ok(sgBadge && sgBadge.textContent.includes("Đã đúng 1/1 môn"), sgBadge && sgBadge.textContent);
  assert.ok(sgWarn && !sgWarn.hidden && sgWarn.textContent.includes("MT1007"));
}

// --- PART F: Regression for Sunday nested-table cell & Vietnamese words ending in 't' (no ghost T2 clash) ---
{
  const sundayRegressionPayload = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "share",
    dot_code: "HK262",
    targets: [
      { action: "new", code: "CO2013", to_group: "L02", schedule: "T2 (1–3)" },
      { action: "new", code: "SP1033", to_group: "A01", schedule: "CN (2–4)" },
    ],
  };
  const env = createDomEnv({ gmPayload: sundayRegressionPayload });
  const { Element, doc, body, advanceTimers } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  // 1. Sunday panel with NO leading dash ("2 3 4") inside nested table — MUST report ONLY CN (2–4) with SP1033, NOT ghost T2!
  const { panel: pPh1005 } = makeRegisteredPanel(
    Element,
    "PH1005 - Thí nghiệm Vật lý",
    "L04",
    [{ day: "Chủ nhật", periods: "2 3 4", room: "H6-201", campus: "CS2" }],
    "reg-ph1005-nodash"
  );
  body.appendChild(pPh1005);

  // 2. Extra panel whose table cells contain Vietnamese words ending in 't' ("Tiết 2 3 4", "Lý thuyết 2 3", "Đợt 2 3-4")
  //    MUST produce 0 schedule slots and ZERO false T2 clash!
  const pTextTrap = new Element("div", { class: "panel panel-default", id: "reg-ch1003" });
  const trapHead = new Element("div", { class: "panel-heading" });
  trapHead.appendChild(new Element("h4", { class: "panel-title" }, "CH1003 - Hóa đại cương"));
  pTextTrap.appendChild(trapHead);
  const trapTbl = new Element("table");
  const trapTr = new Element("tr");
  trapTr.appendChild(new Element("td", {}, "L05"));
  trapTr.appendChild(new Element("td", {}, "Tiết 2 3 4"));
  trapTr.appendChild(new Element("td", {}, "Lý thuyết 2 3"));
  trapTr.appendChild(new Element("td", {}, "Đợt 2 3-4"));
  trapTbl.appendChild(trapTr);
  pTextTrap.appendChild(trapTbl);
  body.appendChild(pTextTrap);

  env.boot();
  advanceTimers(200);

  // PH1005 panel badge & HUD/Guide warnings MUST cite ONLY CN (2–4) with SP1033, never T2 or CO2013!
  assert.ok(
    pPh1005.textContent.includes("Trùng giờ CN (2–4) với SP1033"),
    `Expected CN (2–4) clash on PH1005 panel, got: ${pPh1005.textContent}`
  );
  assert.ok(
    !pPh1005.textContent.includes("T2") && !pPh1005.textContent.includes("CO2013"),
    `Bogus T2 ghost clash on PH1005 panel: ${pPh1005.textContent}`
  );

  // CH1003 text-trap panel MUST NOT get a clash badge!
  assert.ok(
    !pTextTrap.textContent.includes("Trùng giờ"),
    `Vietnamese words ending in 't' must produce 0 slots/clashes, got: ${pTextTrap.textContent}`
  );

  const hudWarn = doc.querySelector('#bkplan-tm-hud [data-tm-role="extra-warn"]');
  const sgWarn = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="extra-warn"]');
  for (const warnNode of [hudWarn, sgWarn]) {
    assert.ok(warnNode && !warnNode.hidden, "Expected extra-D1 warning visible");
    assert.ok(
      warnNode.textContent.includes("PH1005 (L04) trùng CN (2–4) với SP1033"),
      `Expected exact Sunday clash, got: ${warnNode.textContent}`
    );
    assert.ok(
      !warnNode.textContent.includes("trùng T2") && !warnNode.textContent.includes("CH1003 (L05) trùng"),
      `Unexpected ghost T2 or CH1003 clash in warning: ${warnNode.textContent}`
    );
    // CH1003 should appear ONLY in the non-clashing "Đ1 còn thêm" list
    assert.ok(warnNode.textContent.includes("Đ1 còn thêm: CH1003 (L05)"), warnNode.textContent);
  }
}

console.log("SHARE_LIVE_RECONCILIATION_OK");
"""
    )
    assert "SHARE_LIVE_RECONCILIATION_OK" in out

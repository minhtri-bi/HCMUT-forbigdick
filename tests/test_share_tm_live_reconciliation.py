"""Regression tests for Share -> Tampermonkey v1.2.5 live D1 reconciliation, stability, and security fixes.

Covers:
- H-SEC-2: strict @match (no wildcard *.up.railway.app), isBkPlanOrigin allowlist,
  strict isMybkDkmhSurface host/path check, updated_at future-timestamp clamping
- M-TM-1: #bkplan= hash timestamp clamping & non-clobbering cross-tab GM_setValue
- M-TM-2: safeReadOnlyInteract expand_course_row unblocked for Vietnamese course titles
  ("Cơ học lưu chất", "Chuyển đổi số") while preserving write guards & deadlock recovery
- M-TM-3: doneCodes reconciliation on adoptIncomingPayload and HUD Apply
- L-TM-1: Unicode word-boundary guards for Vietnamese write keywords on Screen 2 & 3
- Share -> TM live D1 reconciliation: source="share", groupsMatch (L01 <-> L01_L01,
  non-matching L01 vs L01_L02), dynamic keep_d1 / swap_d1 upgrade, drop_d1 -> swap_d1 -> new
  ordering, extra/clashing registered D1 warning strip (T2 & CN), Screen 1 term-prefix match
- TM v1.2.5 stability fixes:
  - Fix A: MutationObserver takeRecords() flushed before isApplying = false + Text node (nodeType === 3) handling
  - Fix B: No Screen 2 re-scroll hijack, logical session-key Set guards across AJAX DOM replacements,
    passive user-scroll pause guard (wheel/touch/keys) vs forced manual scroll, sticky hasEnteredScreen3 guard
  - Fix C: Nested .panel wrapper isolation (isLeafCoursePanel + direct title/row/table ownership)
  - Fix D: Duplicate legacy script takeover & rose HUD alert + subtitle warning, idempotent modern re-boot abort
  - CSS hygiene for .tm-setup-strip and /docs#dkmh-steps Allow User Scripts documentation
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
      this.takeRecordsCount = 0;
      this.onTakeRecords = null;
    }
    observe() {
      observers.push(this);
    }
    takeRecords() {
      this.takeRecordsCount += 1;
      if (typeof this.onTakeRecords === "function") {
        this.onTakeRecords(this);
      }
      return [];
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

  function dispatchWindowEvent(evt, payload = {}) {
    const fns = winListeners.get(evt) || [];
    for (const fn of fns) {
      fn(payload);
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
    TextNode,
    doc,
    body,
    win,
    clicks,
    scrolls,
    observers,
    timers,
    gmStore,
    gmSetCalls,
    lsStore,
    postedMessages,
    getNow: () => nowMs,
    advanceTimers,
    triggerMutation,
    dispatchWindowMessage,
    dispatchWindowEvent,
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


def test_userscript_v125_static_security_and_readonly_invariants() -> None:
    """Verify v1.2.5 headers, single .click( gate, no wildcard @match, CSS hygiene, styles.css, and docs.html."""
    body = USERSCRIPT_PATH.read_text(encoding="utf-8")

    # 1. Version & update URLs
    assert re.search(r"@version\s+1\.2\.6\b", body) is not None
    assert 'SCRIPT_VERSION = "1.2.6"' in body
    assert (
        re.search(
            r"@namespace\s+https://github\.com/minhtri-bi/HCMUT-forbigdick\b",
            body,
        )
        is not None
    )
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

    # 3. Forbidden tokens absent + no legacy onrender.com URLs or host allowlist entries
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
    ):
        assert tok not in body, f"Forbidden token {tok!r} present in userscript"

    m_header = re.search(r"// ==UserScript==[\s\S]*?// ==/UserScript==", body)
    assert m_header is not None
    assert "onrender.com" not in m_header.group(0), "Legacy onrender.com must not appear in header"
    m_hosts = re.search(r"ALLOWED_BKPLAN_HOSTS\s*=\s*new Set\([^\)]+\)", body)
    assert m_hosts is not None
    assert "onrender.com" not in m_hosts.group(0), "Legacy onrender.com must not be allowed host"
    assert re.search(r"https?://[^\s\"']*onrender\.com", body) is None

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
    for guard_tok in (
        ".gridTable",
        ".panel",
        ".modal",
        '[role="dialog"]',
        "td:last-child",
        "getThongTinNhomLopMonHoc",
    ):
        assert guard_tok in safe_fn_body
    for write_kw in ("dangky", "huy", "chon", "hieuchinh", "chuyennhom"):
        assert write_kw in safe_fn_low

    # 5. L-TM-1: No ASCII \b word boundaries around Vietnamese diacritic write keywords
    assert r"\b(chon|chọn" not in body

    # 6. Injected CSS hygiene (no .5px, no < 11px, no italic, no transition: all, balanced braces)
    m_style = re.search(r"style\.textContent\s*=\s*`([\s\S]*?)`;", body)
    assert m_style is not None
    css = m_style.group(1)
    assert ".bkplan-tm-dup-warn" in css
    assert ".bkplan-tm-swap-btn-target" in css
    assert ".bkplan-tm-d1-swap-active" in css
    assert ".bkplan-tm-swap-cta-target" in css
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

    # 7. styles.css Allow User Scripts setup strip selectors + strict CSS hygiene
    styles_css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    for sel in (
        ".tm-setup-strip",
        ".tm-setup-strip[hidden]",
        ".tm-setup-steps",
        ".tm-setup-step",
        ".tm-setup-num",
        ".tm-setup-code",
        ".tm-setup-copy-btn",
        "@media (max-width: 640px)",
    ):
        assert sel in styles_css, f"Missing setup strip selector {sel!r} in styles.css"
    assert "font-style: italic" not in styles_css
    assert "transition: all" not in styles_css
    assert "http://" not in styles_css and "https://" not in styles_css
    assert re.search(r"font-size\s*:\s*\d+\.5px", styles_css) is None
    for fs_m in re.finditer(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", styles_css):
        assert float(fs_m.group(1)) >= 11.0, f"Font size below 11px in styles.css: {fs_m.group(0)}"
    assert styles_css.count("{") == styles_css.count("}")

    # 8. docs.html #dkmh-steps Allow User Scripts & duplicate legacy script guidance
    docs_html = (WEB_DIR / "docs.html").read_text(encoding="utf-8")
    for anchor in (
        "quickstart",
        "planner-modes",
        "rubric",
        "dkmh-steps",
        "excluded",
        "gpa",
        "bkalendar",
        "changelog",
    ):
        assert f'id="{anchor}"' in docs_html, f"Missing docs anchor #{anchor}"
    dkmh_doc = docs_html[docs_html.index('id="dkmh-steps"') : docs_html.index('id="excluded"')]
    assert "Allow User Scripts" in dkmh_doc
    assert "Chi tiết (Details)" in dkmh_doc
    assert "chrome://extensions" in dkmh_doc and "edge://extensions" in dkmh_doc
    assert "Developer Mode" in dkmh_doc
    assert "@updateURL" in dkmh_doc and "@downloadURL" in dkmh_doc
    assert "Tampermonkey Dashboard" in dkmh_doc and "onrender.com" in dkmh_doc
    assert "Đổi nhóm lớp" in dkmh_doc and "Chuyển nhóm" in dkmh_doc
    assert re.search(r"font-size\s*:\s*\d+\.5px", docs_html) is None
    assert re.search(r"font-size\s*:\s*(?:[0-9]|10)px", docs_html) is None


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

  assert.strictEqual(env.doc.documentElement.dataset.bkplanTmVersion, "1.2.6");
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
    assert.strictEqual(env.doc.documentElement.dataset.bkplanTmVersion, "1.2.6");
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
    """Verify full Share -> TM v1.2.5 live D1 reconciliation across Screen 1, Screen 2, and Screen 3."""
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


def test_v125_nested_panel_wrapper_isolation() -> None:
    """Verify Fix C: 2 outer .panel wrappers around leaf course .panels have zero cross-course pollution."""
    out = _run_node_test(
        r"""
const payload = {
  app: "bk-plan-dkmh-highlighter",
  version: 1,
  source: "share",
  dot_code: "HK262_D2",
  updated_at: 1770000000000,
  targets: [
    { action: "drop_d1", code: "CO1005", from_group: "L01", to_group: "" },
    { action: "new", code: "CO2003", to_group: "L01", schedule: "T4 (5–6)" },
    { action: "new", code: "CO2013", to_group: "L02", schedule: "T3 (1–3)" },
    { action: "new", code: "SP1033", to_group: "A01", schedule: "T5 (7–9)" },
  ],
};

const env = createDomEnv({ gmPayload: payload });
const { Element, doc, body, scrolls, advanceTimers } = env;

// Screen 3 search bar
const ig = new Element("div", { class: "input-group" });
ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
body.appendChild(ig);

// Real MyBK DOM: 2 outer .panel wrappers around leaf course .panels!
const outerPanel1 = new Element("div", { class: "panel panel-primary", id: "outer-panel-1" });
const outerHeading = new Element("div", { class: "panel-heading" });
outerHeading.appendChild(new Element("h4", { class: "panel-title" }, "Danh sách đã đăng ký"));
outerPanel1.appendChild(outerHeading);
const outerBody1 = new Element("div", { class: "panel-body" });
// Outer panel 2 has NO own .panel-title (real MyBK trap where querySelector(".panel-title") used to grab first child!)
const outerPanel2 = new Element("div", { class: "panel panel-default", id: "outer-panel-2" });
const outerBody2 = new Element("div", { class: "panel-body" });

// Leaf 1: CO1005 (drop_d1, L01, Thứ 2 1-3)
const { panel: leafCo1005 } = makeRegisteredPanel(
  Element,
  "CO1005 - Nhập môn điện toán",
  "L01",
  [{ day: "Thứ 2", periods: "1 2 3", room: "H6-101", campus: "CS2" }],
  "leaf-co1005"
);

// Leaf 2: CO2003 (reconciles to keep_d1 via L01_L01 <-> L01, Thứ 4 5-6)
const { panel: leafCo2003 } = makeRegisteredPanel(
  Element,
  "CO2003 - CTDL & GT",
  "L01_L01",
  [{ day: "Thứ 4", periods: "5 6", room: "H6-202", campus: "CS2" }],
  "leaf-co2003"
);

// Leaf 3: MT1007 (extra D1 course NOT in plan, L03, Thứ 5 7-9 -> clashes ONLY with SP1033!)
const { panel: leafMt1007 } = makeRegisteredPanel(
  Element,
  "MT1007 - Đại số tuyến tính",
  "L03",
  [{ day: "Thứ 5", periods: "7 8 9", room: "H6-303", campus: "CS2" }],
  "leaf-mt1007"
);

// Leaf 4: CO2013 single-cell group row (tds.length === 1) -> must still be recognized as L02!
const leafCo2013 = new Element("div", { class: "panel panel-default", id: "leaf-co2013" });
const head2013 = new Element("div", { class: "panel-heading" });
head2013.appendChild(new Element("h4", { class: "panel-title" }, "CO2013 - Hệ CSDL"));
leafCo2013.appendChild(head2013);
const tbl2013 = new Element("table");
const tr2013 = new Element("tr");
tr2013.appendChild(new Element("td", {}, "L02"));
tbl2013.appendChild(tr2013);
leafCo2013.appendChild(tbl2013);

outerBody2.appendChild(leafCo1005);
outerBody2.appendChild(leafCo2003);
outerBody2.appendChild(leafMt1007);
outerBody2.appendChild(leafCo2013);
outerPanel2.appendChild(outerBody2);
outerBody1.appendChild(outerPanel2);
outerPanel1.appendChild(outerBody1);
body.appendChild(outerPanel1);

// Also pre-tag outerPanel2 with stray bkplan-tm-d1-drop to ensure it gets cleaned up!
outerPanel2.classList.add("bkplan-tm-d1-drop");

env.boot();
advanceTimers(250);

// 1. Only leaf CO1005 gets bkplan-tm-d1-drop; outer wrappers MUST NOT!
assert.strictEqual(outerPanel1.classList.contains("bkplan-tm-d1-drop"), false, "outerPanel1 must NOT get drop class");
assert.strictEqual(outerPanel2.classList.contains("bkplan-tm-d1-drop"), false, "outerPanel2 must NOT get drop class");
assert.strictEqual(leafCo1005.classList.contains("bkplan-tm-d1-drop"), true, "leafCo1005 MUST get drop class");

// 2. scrollToDropPanel (findRegisteredPanelByCode) MUST scroll strictly to leafCo1005, NEVER outer wrappers!
assert.ok(scrolls.length >= 1, "Expected automatic scroll to CO1005 leaf drop panel");
assert.strictEqual(scrolls[0].el, leafCo1005, "Scroll target must be leafCo1005, not outer wrapper");

// 3. No cross-course group pollution: CO2003 & single-cell CO2013 both recognized cleanly as done
assert.ok(leafCo2003.textContent.includes("✓ Đã đúng nhóm"), `leafCo2003: ${leafCo2003.textContent}`);
assert.ok(leafCo2013.textContent.includes("✓ Đã đúng nhóm"), `leafCo2013: ${leafCo2013.textContent}`);
assert.ok(!leafCo2003.textContent.includes("CẦN HỦY"), "CO2003 must not get drop badge");

// 4. No cross-course schedule pollution: MT1007 clashes ONLY with SP1033 on T5 (7-9), never T2/CO1005 or T4/CO2003
assert.ok(
  leafMt1007.textContent.includes("Trùng giờ T5 (7–9) với SP1033"),
  `Expected T5 (7–9) SP1033 clash on MT1007, got: ${leafMt1007.textContent}`
);
assert.ok(
  !leafMt1007.textContent.includes("T2") && !leafMt1007.textContent.includes("CO2003"),
  `Cross-course schedule pollution detected on MT1007: ${leafMt1007.textContent}`
);

// 5. HUD header shows 2/4 xong (CO2003 + CO2013 done; CO1005 drop + SP1033 new remaining)
const sub = doc.querySelector("#bkplan-tm-hud .bkplan-tm-sub");
assert.ok(sub && sub.textContent.includes("2/4 xong"), `Unexpected HUD subtitle: ${sub && sub.textContent}`);

console.log("V125_NESTED_PANELS_OK");
"""
    )
    assert "V125_NESTED_PANELS_OK" in out


def test_v125_mutation_observer_take_records_and_text_node_isolation() -> None:
    """Verify Fix A: takeRecords() runs before isApplying = false and Text nodes inside own UI never loop."""
    out = _run_node_test(
        r"""
const payload = {
  app: "bk-plan-dkmh-highlighter",
  version: 1,
  dot_code: "HK262_D2",
  updated_at: 1770000000000,
  targets: [{ action: "new", code: "CO2003", to_group: "L01" }],
};

const env = createDomEnv({ gmPayload: payload });
const { Element, TextNode, doc, body, observers, timers, advanceTimers, triggerMutation } = env;

// Screen 2 button with callout + a course row so own badges exist in DOM
const ctaWrap = new Element("div");
const ctaBtn = new Element("button", { onclick: "getDanhSachMonHocDangKy(this)" }, "ĐĂNG KÝ/ HIỆU CHỈNH");
ctaWrap.appendChild(ctaBtn);
body.appendChild(ctaWrap);

// Disable auto-nav so no unrelated 350ms click timer clouds timer counts
env.lsStore.set(
  "bkplan_dkmh_targets_v1",
  JSON.stringify({
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "plan",
    dotCode: "HK262_D2",
    updated_at: 1770000000000,
    targets: payload.targets,
    doneCodes: {},
    prefs: { dimUnrelated: true, autoScroll: false, autoStepSearch: false, collapsed: false },
  })
);

env.boot();
advanceTimers(4000);
assert.strictEqual(timers.size, 0, "Expected 0 pending timers after initial status fade");
assert.strictEqual(observers.length, 1, "Expected exactly 1 MutationObserver");
const obs = observers[0];
assert.ok(obs.takeRecordsCount >= 1, `Expected takeRecords() called during initial applyHighlights, got ${obs.takeRecordsCount}`);

// 1. Prove takeRecords() is called STRICTLY BEFORE isApplying = false:
//    During takeRecords(), synchronously invoke the observer callback with an external node.
//    Because isApplying MUST still be true inside takeRecords(), the callback MUST ignore it and schedule 0 timers!
let probeFired = false;
const externalProbe = new Element("div", { id: "probe-during-takerecords" }, "external");
obs.onTakeRecords = (self) => {
  probeFired = true;
  self._cb([{ target: body, addedNodes: [externalProbe], removedNodes: [] }]);
};

const realChange = new Element("div", { id: "real-change" }, "mybk update");
body.appendChild(realChange);
triggerMutation(body, [realChange], []);
assert.strictEqual(timers.size, 1, "Real external mutation should schedule 1 debounced highlight");
const beforeCount = obs.takeRecordsCount;
advanceTimers(150);
obs.onTakeRecords = null;

assert.strictEqual(probeFired, true, "takeRecords() hook must have run");
assert.ok(obs.takeRecordsCount > beforeCount, "takeRecords() count must increment on applyHighlights");
assert.strictEqual(
  timers.size,
  0,
  `takeRecords() must run BEFORE isApplying = false (expected 0 follow-up timers, got ${timers.size})`
);

// 2. TextNode (nodeType === 3) mutations inside HUD, .bkplan-tm-badge, and #bkplan-tm-screen2-callout MUST NOT trigger scheduleHighlights()
const hud = doc.getElementById("bkplan-tm-hud");
const callout = doc.getElementById("bkplan-tm-screen2-callout");
assert.ok(hud && callout, "Expected HUD and Screen 2 callout");

const txtInHud = new TextNode("HUD text update");
txtInHud.parentElement = hud;
triggerMutation(body, [txtInHud], []);
assert.strictEqual(timers.size, 0, "TextNode inside HUD must NOT re-trigger scheduleHighlights");

const txtInCallout = new TextNode("Callout text update");
txtInCallout.parentElement = callout;
triggerMutation(callout, [txtInCallout], []);
triggerMutation(ctaWrap, [txtInCallout], []);
assert.strictEqual(timers.size, 0, "TextNode inside #bkplan-tm-screen2-callout must NOT re-trigger");

const standaloneBadge = new Element("span", { class: "bkplan-tm-badge bkplan-tm-badge-emerald" });
const tdHost = new Element("td");
tdHost.appendChild(standaloneBadge);
body.appendChild(tdHost);
const txtInBadge = new TextNode("★ BK Plan");
txtInBadge.parentElement = standaloneBadge;
triggerMutation(standaloneBadge, [txtInBadge], []);
triggerMutation(tdHost, [txtInBadge], []);
assert.strictEqual(timers.size, 0, "TextNode inside .bkplan-tm-badge must NOT re-trigger");

// 3. Detached external TextNode on body DOES trigger scheduleHighlights (not blindly ignored)
const extText = new TextNode("MyBK AJAX text");
extText.parentElement = tdHost;
triggerMutation(tdHost, [extText], []);
assert.strictEqual(timers.size, 1, "External TextNode change should still schedule highlight");

console.log("V125_OBSERVER_TEXTNODE_OK");
"""
    )
    assert "V125_OBSERVER_TEXTNODE_OK" in out


def test_v125_scroll_ajax_stability_and_screen3_sticky_latch() -> None:
    """Verify Fix B: no Screen 2 re-scroll hijack, AJAX Set guards, wheel pause vs manual forceScroll, and sticky Screen 3."""
    out = _run_node_test(
        r"""
// --- PART 1: Screen 2 CTA scrolls ONCE, never re-scrolls on subsequent applyHighlights when off-screen, and respects wheel pause ---
{
  const env = createDomEnv({
    nowMs: 1770000000000,
    lsState: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      source: "plan",
      dotCode: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
      doneCodes: {},
      prefs: { dimUnrelated: true, autoScroll: true, autoStepSearch: false, collapsed: false },
    },
  });
  const { Element, body, scrolls, advanceTimers, triggerMutation, dispatchWindowEvent } = env;
  const wrap = new Element("div");
  const ctaBtn = new Element("button", { onclick: "getDanhSachMonHocDangKy(this)" }, "ĐĂNG KÝ/ HIỆU CHỈNH");
  // Place CTA off-screen below fold
  ctaBtn._rect = { top: 1200, bottom: 1240, left: 0, right: 200, width: 200, height: 40 };
  wrap.appendChild(ctaBtn);
  body.appendChild(wrap);

  env.boot();
  assert.strictEqual(scrolls.length, 1, "Initial Screen 2 landing should scroll CTA into view once");

  // User manually scrolls with mouse wheel -> 250ms & 650ms follow-up scroll checks MUST be suppressed!
  dispatchWindowEvent("wheel", {});
  advanceTimers(800);
  assert.strictEqual(scrolls.length, 1, "Wheel scroll MUST suppress 250ms/650ms follow-up Screen 2 scrolls");

  // Wait past 5000ms user-scroll cooldown and trigger external DOM mutation while CTA is STILL off-screen
  advanceTimers(6000);
  const ajaxNoise = new Element("div", {}, "ajax tick");
  body.appendChild(ajaxNoise);
  triggerMutation(body, [ajaxNoise], []);
  advanceTimers(300);
  assert.strictEqual(
    scrolls.length,
    1,
    `Screen 2 CTA must NEVER re-scroll on subsequent applyHighlights (got ${scrolls.length})`
  );
}

// --- PART 2: Replacing table.gridTable & drop .panel DOM nodes via AJAX does NOT re-scroll same step ---
{
  const env = createDomEnv({
    nowMs: 1770000000000,
    lsState: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      source: "plan",
      dotCode: "HK262_D2",
      updated_at: 1770000000000,
      targets: [
        { action: "drop_d1", code: "CO1005", from_group: "L01", to_group: "" },
        { action: "new", code: "SP1033", to_group: "A01" },
      ],
      doneCodes: {},
      prefs: { dimUnrelated: true, autoScroll: true, autoStepSearch: false, collapsed: false },
    },
  });
  const { Element, doc, body, scrolls, advanceTimers, triggerMutation } = env;

  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  function buildGrid(id) {
    const resTbl = new Element("table", { id: "res-" + id });
    const courseTr = new Element("tr", { onclick: "getThongTinNhomLopMonHoc(this, 1)" });
    courseTr.appendChild(new Element("td", {}, "1"));
    courseTr.appendChild(new Element("td", {}, "SP1033"));
    courseTr.appendChild(new Element("td", {}, "KTCT"));
    const hostTr = new Element("tr");
    const hostTd = new Element("td");
    const grid = new Element("table", { class: "gridTable", id: "grid-" + id });
    const secTr = new Element("tr", { id: "sec-" + id });
    for (const txt of ["A01", "10/50", "CN", "C1", "GV", "LT", "CS1", "T2"]) {
      secTr.appendChild(new Element("td", {}, txt));
    }
    grid.appendChild(secTr);
    hostTd.appendChild(grid);
    hostTr.appendChild(hostTd);
    resTbl.appendChild(courseTr);
    resTbl.appendChild(hostTr);
    return { resTbl, secTr };
  }

  let { panel: dropPanel1 } = makeRegisteredPanel(Element, "CO1005 - NMDT", "L01", [], "drop-1");
  let { resTbl: res1, secTr: sec1 } = buildGrid("1");
  body.appendChild(dropPanel1);
  body.appendChild(res1);

  env.boot();
  advanceTimers(200);
  const initialDropScrolls = scrolls.filter((s) => s.el === dropPanel1).length;
  const initialGridScrolls = scrolls.filter((s) => s.el === sec1).length;
  assert.strictEqual(initialDropScrolls, 1, "Expected 1 initial scroll to drop panel");
  assert.strictEqual(initialGridScrolls, 1, "Expected 1 initial scroll to gridTable target row");
  const totalAfterBoot = scrolls.length;

  // Simulate MyBK AJAX replacing BOTH dropPanel and table.gridTable with brand-new DOM nodes!
  dropPanel1.remove();
  res1.remove();
  const { panel: dropPanel2 } = makeRegisteredPanel(Element, "CO1005 - NMDT", "L01", [], "drop-2");
  const { resTbl: res2 } = buildGrid("2");
  body.appendChild(dropPanel2);
  body.appendChild(res2);
  triggerMutation(body, [dropPanel2, res2], [dropPanel1, res1]);
  advanceTimers(300);

  assert.strictEqual(
    scrolls.length,
    totalAfterBoot,
    `Replacing drop .panel & table.gridTable DOM nodes for same step must NOT re-scroll (before=${totalAfterBoot}, after=${scrolls.length})`
  );

  // Explicit manual HUD ↓ drop button (forceScroll = true) MUST still scroll immediately!
  const dropBtn = doc.querySelector(".bkplan-tm-drop-btn");
  assert.ok(dropBtn, "Expected manual HUD drop scroll button");
  dropBtn.click();
  assert.strictEqual(scrolls.length, totalAfterBoot + 1, "Manual forceScroll button must still scroll");
  assert.strictEqual(scrolls[scrolls.length - 1].el, dropPanel2);
}

// --- PART 3: Passive wheel/keydown pause guard blocks auto-scroll during cooldown while forceScroll works ---
{
  const env = createDomEnv({
    nowMs: 1770000000000,
    lsState: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      source: "plan",
      dotCode: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "drop_d1", code: "CO1005", from_group: "L01", to_group: "" }],
      doneCodes: {},
      prefs: { dimUnrelated: true, autoScroll: true, autoStepSearch: false, collapsed: false },
    },
  });
  const { Element, doc, body, scrolls, advanceTimers, triggerMutation, dispatchWindowEvent } = env;
  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  env.boot();
  advanceTimers(200);
  assert.strictEqual(scrolls.length, 0);

  // User scrolls with wheel, then CO1005 drop panel appears via AJAX within 5s cooldown
  dispatchWindowEvent("wheel", {});
  const { panel: dropPanel } = makeRegisteredPanel(Element, "CO1005 - NMDT", "L01", [], "drop-late");
  body.appendChild(dropPanel);
  triggerMutation(body, [dropPanel], []);
  advanceTimers(300);
  assert.strictEqual(scrolls.length, 0, "Auto-scroll MUST pause during 5s wheel cooldown");

  // Manual forceScroll button (HUD ↓) works immediately even during cooldown!
  const dropBtn = doc.querySelector(".bkplan-tm-drop-btn");
  assert.ok(dropBtn, "Expected HUD ↓ drop button");
  dropBtn.click();
  assert.strictEqual(scrolls.length, 1, "Manual forceScroll button MUST scroll even during wheel cooldown");
  assert.strictEqual(scrolls[0].el, dropPanel);

  // Keydown ArrowDown inside INPUT must NOT trigger scroll cooldown; outside INPUT DOES trigger cooldown
  const inputEl = doc.getElementById("msmh");
  advanceTimers(6000);
  dispatchWindowEvent("keydown", { key: "ArrowDown", target: inputEl });
  // Trigger a new plan so drop scroll key is fresh
  env.triggerGmChange("bkplan_dkmh_targets_v1", {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    updated_at: env.getNow() + 1000,
    targets: [{ action: "drop_d1", code: "CO1005", from_group: "L01", to_group: "" }],
  });
  advanceTimers(200);
  assert.strictEqual(
    scrolls.length,
    2,
    "ArrowDown inside <input> must NOT pause auto-scroll"
  );
}

// --- PART 4: Sticky hasEnteredScreen3 prevents Screen 1/2 bounce-back on transient Screen 3 AJAX reload ---
{
  const env = createDomEnv({
    nowMs: 1770000000000,
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
    },
  });
  const { Element, body, clicks, scrolls, advanceTimers, triggerMutation } = env;

  // Start on Screen 3 with search input present
  const ig = new Element("div", { class: "input-group", id: "s3-ig" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  // Hidden/background Screen 1 dot row and Screen 2 CTA also in DOM
  const dotTbl = new Element("table");
  const dotRow = new Element("tr", {
    id: "dot-s1",
    onclick: "getLichDangKyByDotDKId(this, 102, 502, false, '')",
  });
  dotRow.appendChild(new Element("td", {}, "HK262_D2"));
  dotTbl.appendChild(dotRow);
  body.appendChild(dotTbl);

  const s2Wrap = new Element("div");
  const s2Cta = new Element("button", { id: "s2-cta", onclick: "getDanhSachMonHocDangKy(this)" }, "ĐĂNG KÝ/ HIỆU CHỈNH");
  s2Wrap.appendChild(s2Cta);
  body.appendChild(s2Wrap);

  env.boot();
  advanceTimers(200);
  assert.strictEqual(dotRow._clickCount, 0);
  assert.strictEqual(s2Cta._clickCount, 0);

  // Same-plan stale/equal GM sync MUST NOT reset hasEnteredScreen3!
  env.triggerGmChange("bkplan_dkmh_targets_v1", {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    dot_code: "HK262_D2",
    updated_at: 1770000000000,
    targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
  });

  // Simulate brief Screen 3 AJAX reload removing #msmh temporarily!
  const scrollsBefore = scrolls.length;
  ig.remove();
  triggerMutation(body, [], [ig]);
  advanceTimers(2000);

  assert.strictEqual(dotRow._clickCount, 0, "hasEnteredScreen3 MUST block Screen 1 dot bounce-back click");
  assert.strictEqual(s2Cta._clickCount, 0, "hasEnteredScreen3 MUST block Screen 2 CTA bounce-back click");
  assert.strictEqual(scrolls.length, scrollsBefore, "hasEnteredScreen3 MUST block Screen 1/2 bounce-back scroll");
}

console.log("V125_SCROLL_AJAX_SCREEN3_OK");
"""
    )
    assert "V125_SCROLL_AJAX_SCREEN3_OK" in out


def test_v125_duplicate_legacy_script_takeover_and_modern_idempotency() -> None:
    """Verify Fix D: legacy unversioned/older DOM nodes are replaced with rose alert + subtitle warning, and 2nd v1.2.5 aborts."""
    out = _run_node_test(
        r"""
// --- PART 1: Pre-existing legacy (unversioned) #bkplan-tm-style & #bkplan-tm-hud takeover ---
{
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      plan_label: "Phương án #1",
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "SP1033", to_group: "A01" }],
    },
  });
  const { Element, doc, body, observers, advanceTimers } = env;

  // Simulate v1.0/v1.1 legacy script having already mounted style + HUD without data-bkplan-tm-version
  const legacyStyle = new Element("style", { id: "bkplan-tm-style" }, "/* old v1.0 */");
  doc.head.appendChild(legacyStyle);
  const legacyHud = new Element("aside", { id: "bkplan-tm-hud" }, "Old Legacy HUD");
  body.appendChild(legacyHud);

  env.boot();
  advanceTimers(200);

  // 1. Active version stamped on <html>
  assert.strictEqual(doc.documentElement.dataset.bkplanTmActiveVersion, "1.2.6");

  // 2. Style and HUD replaced by v1.2.5 tagged nodes
  const newStyle = doc.getElementById("bkplan-tm-style");
  const newHud = doc.getElementById("bkplan-tm-hud");
  assert.ok(newStyle && newStyle !== legacyStyle, "Legacy style MUST be replaced");
  assert.strictEqual(newStyle.getAttribute("data-bkplan-tm-version"), "1.2.6");
  assert.ok(newHud && newHud !== legacyHud, "Legacy HUD MUST be replaced");
  assert.strictEqual(newHud.getAttribute("data-bkplan-tm-version"), "1.2.6");

  // 3. Persistent rose alert banner visible at top of .bkplan-tm-body
  const dupWarn = newHud.querySelector('.bkplan-tm-dup-warn[role="alert"]');
  assert.ok(dupWarn && !dupWarn.hidden, "Expected visible rose duplicate-script alert banner");
  assert.strictEqual(
    newHud.querySelector(".bkplan-tm-body").children[0],
    dupWarn,
    "Duplicate warning banner must be first child at top of hudBodyEl"
  );
  assert.ok(
    dupWarn.textContent.includes("Phát hiện bản script BK Plan cũ (v1.0/v1.1)") &&
      dupWarn.textContent.includes("@namespace onrender.com"),
    `Unexpected dup-warn copy: ${dupWarn.textContent}`
  );

  // 4. Subtitle includes " · ⚠ Trùng bản cũ" even when HUD is collapsed!
  const sub = newHud.querySelector(".bkplan-tm-sub");
  assert.ok(sub && sub.textContent.includes(" · ⚠ Trùng bản cũ"), `Subtitle: ${sub && sub.textContent}`);
  const collapseBtn = newHud.querySelector(".bkplan-tm-collapse-btn");
  collapseBtn.click();
  assert.strictEqual(newHud.classList.contains("is-collapsed"), true);
  assert.ok(sub.textContent.includes(" · ⚠ Trùng bản cũ"), "Collapsed HUD subtitle must retain duplicate warning");

  // 5. Booting a SECOND v1.2.5 instance aborts cleanly (same HUD node, no extra observer)
  const obsCountBefore = observers.length;
  env.boot();
  assert.strictEqual(doc.getElementById("bkplan-tm-hud"), newHud, "2nd v1.2.5 boot must NOT replace HUD");
  assert.strictEqual(observers.length, obsCountBefore, "2nd v1.2.5 boot must NOT attach duplicate observer");
}

// --- PART 2: Older versioned (1.2.4) DOM nodes are also taken over with warning ---
{
  const env = createDomEnv({});
  const { Element, doc, body } = env;
  const oldHud = new Element("aside", { id: "bkplan-tm-hud", "data-bkplan-tm-version": "1.2.4" }, "v1.2.4");
  body.appendChild(oldHud);

  env.boot();
  const curHud = doc.getElementById("bkplan-tm-hud");
  assert.ok(curHud && curHud !== oldHud, "Older v1.2.4 HUD must be replaced by v1.2.5");
  assert.strictEqual(curHud.getAttribute("data-bkplan-tm-version"), "1.2.6");
  const dupWarn = curHud.querySelector(".bkplan-tm-dup-warn");
  assert.ok(dupWarn && !dupWarn.hidden, "Taking over older v1.2.4 HUD should display duplicate warning");
}

// --- PART 3: Clean single v1.2.5 boot hides dup-warn and omits warning from subtitle ---
{
  const env = createDomEnv({});
  const { doc } = env;
  env.boot();
  const hud = doc.getElementById("bkplan-tm-hud");
  const dupWarn = hud.querySelector(".bkplan-tm-dup-warn");
  const sub = hud.querySelector(".bkplan-tm-sub");
  assert.strictEqual(dupWarn.hidden, true, "Clean boot must keep dup-warn hidden");
  assert.ok(!sub.textContent.includes("Trùng bản cũ"), `Clean boot subtitle should not warn: ${sub.textContent}`);
}

console.log("V125_DUPLICATE_TAKEOVER_OK");
"""
    )
    assert "V125_DUPLICATE_TAKEOVER_OK" in out


def test_v125_swap_panel_jump_and_doi_nhom_lop_modal() -> None:
    """Verify read-only swap_d1 jump-to-⇄, Đổi nhóm lớp modal highlight/scroll, no modal scraping, and modal click rejection."""
    out = _run_node_test(
        r"""
// --- PART A: Registered panel WITH ⇄ button jumps straight to ⇄, highlights "Đổi nhóm lớp" modal, never clicks ⇄ or Chuyển nhóm ---
{
  const payload = {
    app: "bk-plan-dkmh-highlighter",
    version: 1,
    source: "share",
    dot_code: "HK262_D2",
    updated_at: 1770000000000,
    targets: [
      { action: "new", code: "SP1033", name: "KTCT", to_group: "A01" },
      { action: "new", code: "CO2017", name: "Hệ điều hành", to_group: "L04_L07" },
    ],
  };

  const env = createDomEnv({ nowMs: 1770000000000, gmPayload: payload });
  const { Element, doc, body, clicks, scrolls, advanceTimers, triggerMutation } = env;

  // Screen 3 search bar (scrolled above viewport once down at registered panels)
  const searchWrap = new Element("div", { id: "search-wrap" });
  const ig = new Element("div", { class: "input-group", id: "search-ig" });
  ig._rect = { top: -400, bottom: -360, left: 0, right: 300, width: 300, height: 40 };
  const inp = new Element("input", { id: "msmh", name: "msmh" });
  const searchBtn = new Element("button", { id: "btn-search-mybk", onclick: "searchMonHoc()" }, "Tìm");
  ig.appendChild(inp);
  ig.appendChild(searchBtn);
  searchWrap.appendChild(ig);
  body.appendChild(searchWrap);

  // Registered panel for CO2017 WITH Bootstrap 3 .panel-heading blue ⇄ swap icon + red trash icon
  const regPanel = new Element("div", { class: "panel panel-default", id: "reg-co2017" });
  const regHead = new Element("div", { class: "panel-heading" });
  regHead.appendChild(new Element("h4", { class: "panel-title" }, "CO2017 - Hệ điều hành"));
  const actionsWrap = new Element("span", { class: "pull-right" });
  const swapBtn = new Element("a", {
    id: "btn-swap-co2017",
    onclick: "openDoiNhom(2017)",
    title: "Đổi nhóm lớp",
  });
  swapBtn.appendChild(new Element("i", { class: "fa fa-exchange" }));
  const trashBtn = new Element("a", {
    id: "btn-trash-co2017",
    class: "btn-danger",
    onclick: "huyMon(2017)",
    title: "Hủy môn",
  });
  trashBtn.appendChild(new Element("i", { class: "fa fa-trash" }));
  actionsWrap.appendChild(swapBtn);
  actionsWrap.appendChild(trashBtn);
  regHead.appendChild(actionsWrap);
  regPanel.appendChild(regHead);

  const regTbl = new Element("table");
  const regTr = new Element("tr");
  regTr.appendChild(new Element("td", {}, "A01_A02"));
  regTr.appendChild(new Element("td", {}, "38/40"));
  regTbl.appendChild(regTr);
  regPanel.appendChild(regTbl);
  body.appendChild(regPanel);

  env.boot();
  advanceTimers(300);

  // 1. Share reconciled CO2017 (A01_A02 -> L04_L07) to swap_d1 and ordered it BEFORE SP1033 (new).
  //    Because CO2017 panel has a ⇄ swap button:
  //    - scrolls directly to swapBtn (NOT searching #msmh!)
  //    - 0 clicks on searchBtn, swapBtn, trashBtn!
  assert.strictEqual(inp.value, "", "Must NOT fill #msmh when registered panel exposes ⇄ swap button");
  assert.strictEqual(clicks.length, 0, "Must fire 0 clicks on panel-based swap_d1 step");
  assert.strictEqual(swapBtn._clickCount, 0, "Must NEVER auto-click ⇄ swap icon");
  assert.strictEqual(trashBtn._clickCount, 0, "Must NEVER auto-click trash icon");
  assert.ok(
    scrolls.some((s) => s.el === swapBtn),
    "Expected automatic scroll straight to ⇄ swap button"
  );
  assert.strictEqual(swapBtn.classList.contains("bkplan-tm-swap-btn-target"), true);
  assert.strictEqual(trashBtn.classList.contains("bkplan-tm-swap-btn-target"), false);
  assert.strictEqual(regPanel.classList.contains("bkplan-tm-d1-swap-active"), true);

  // 2. Guide button & HUD checklist ⇄ quick-scroll button show swap copy & force-scroll cleanly
  const sgBtnSearch = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="btn-search"]');
  const sgStatus = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="status"]');
  assert.ok(sgBtnSearch && sgBtnSearch.textContent.includes("Cuộn tới nút ⇄ đổi nhóm"), sgBtnSearch && sgBtnSearch.textContent);
  assert.ok(sgStatus && sgStatus.textContent.includes("bấm nút ⇄"), sgStatus && sgStatus.textContent);

  const hudSwapBtn = doc.querySelector("#bkplan-tm-hud .bkplan-tm-swap-btn");
  assert.ok(hudSwapBtn, "Expected ⇄ quick-scroll button in HUD checklist");
  assert.strictEqual(hudSwapBtn.textContent.trim(), "⇄");
  assert.ok(
    (hudSwapBtn.getAttribute("title") || "").includes("Cuộn tới nút ⇄ đổi nhóm CO2017 → L04_L07"),
    hudSwapBtn.getAttribute("title")
  );
  const scrollsBeforeManual = scrolls.length;
  hudSwapBtn.click();
  assert.strictEqual(scrolls.length, scrollsBeforeManual + 1, "HUD ⇄ button must force-scroll");
  assert.strictEqual(scrolls[scrolls.length - 1].el, swapBtn);

  // 3. Simulate student manually clicking ⇄ -> opens MyBK "Đổi nhóm lớp" Bootstrap modal matching live screenshot!
  const modal = new Element("div", { class: "modal fade in", role: "dialog", id: "swap-modal" });
  const dialog = new Element("div", { class: "modal-dialog" });
  const content = new Element("div", { class: "modal-content" });
  const mHeader = new Element("div", { class: "modal-header" });
  mHeader.appendChild(new Element("h4", { class: "modal-title" }, "Đổi nhóm lớp"));
  content.appendChild(mHeader);

  const mBody = new Element("div", { class: "modal-body" });
  // Real MyBK modal wraps course table inside a blue .panel titled "CO2017 - Hệ điều hành"
  const mPanel = new Element("div", { class: "panel panel-primary", id: "modal-inner-panel" });
  const mPanelHead = new Element("div", { class: "panel-heading" });
  mPanelHead.appendChild(new Element("h4", { class: "panel-title" }, "CO2017 - Hệ điều hành"));
  mPanel.appendChild(mPanelHead);

  const mTbl = new Element("table", { class: "table" });
  const hdrTr = new Element("tr");
  for (const h of ["Nhóm lớp", "Số SV tối đa", "Số SV đăng ký", "Ngày", "Tiết", "Phòng", "Đăng ký"]) {
    hdrTr.appendChild(new Element("th", {}, h));
  }
  mTbl.appendChild(hdrTr);

  // Group 1: A01_A01 (2 rows: primary + continuation)
  const trA01 = new Element("tr", { id: "m-a01-1" });
  for (const v of ["A01_A01", "40", "35", "Thứ 2", "2 3 4", "H6-201"]) {
    trA01.appendChild(new Element("td", {}, v));
  }
  const tdA01Btn = new Element("td");
  const btnA01 = new Element("button", { onclick: "chuyenNhom(2017, 101)" }, "Chuyển nhóm");
  tdA01Btn.appendChild(btnA01);
  trA01.appendChild(tdA01Btn);
  const trA01Cont = new Element("tr", { id: "m-a01-2" });
  for (const v of ["Thứ 5", "7 8", "H6-301"]) trA01Cont.appendChild(new Element("td", {}, v));
  mTbl.appendChild(trA01);
  mTbl.appendChild(trA01Cont);

  // Group 2: A01_A02 (current registered group with ✓ checkmark)
  const trA02 = new Element("tr", { id: "m-a02" });
  for (const v of ["A01_A02", "40", "38", "Thứ 3", "2 3 4", "H6-202", "✓"]) {
    trA02.appendChild(new Element("td", {}, v));
  }
  mTbl.appendChild(trA02);

  // Group 3: CC01_CC01 (40/40 full, blank action cell)
  const trCc01 = new Element("tr", { id: "m-cc01" });
  for (const v of ["CC01_CC01", "40", "40", "Thứ 4", "2 3 4", "H6-203", ""]) {
    trCc01.appendChild(new Element("td", {}, v));
  }
  mTbl.appendChild(trCc01);

  // Group 4: L04_L07 (target! 22/40 with [Chuyển nhóm] + Thứ 6 continuation + Sunday CN continuation)
  const trL04 = new Element("tr", { id: "m-l04-1" });
  for (const v of ["L04_L07", "40", "22", "Thứ 2", "7 8 9", "H6-401"]) {
    trL04.appendChild(new Element("td", {}, v));
  }
  const tdL04Btn = new Element("td");
  const btnChuyenL04 = new Element(
    "button",
    { id: "btn-chuyen-l04", onclick: "chuyenNhom(2017, 407)" },
    "Chuyển nhóm"
  );
  tdL04Btn.appendChild(btnChuyenL04);
  trL04.appendChild(tdL04Btn);
  const trL04Cont1 = new Element("tr", { id: "m-l04-2" });
  for (const v of ["Thứ 6", "2 3", "H6-402"]) trL04Cont1.appendChild(new Element("td", {}, v));
  const trL04Cont2 = new Element("tr", { id: "m-l04-3" });
  for (const v of ["CN", "4 5", "H6-409"]) trL04Cont2.appendChild(new Element("td", {}, v));
  mTbl.appendChild(trL04);
  mTbl.appendChild(trL04Cont1);
  mTbl.appendChild(trL04Cont2);

  mPanel.appendChild(mTbl);
  mBody.appendChild(mPanel);
  content.appendChild(mBody);
  dialog.appendChild(content);
  modal.appendChild(dialog);
  body.appendChild(modal);

  scrolls.length = 0;
  clicks.length = 0;
  triggerMutation(body, [modal], []);
  advanceTimers(300);

  // 4. Open modal MUST NOT pollute liveRegisteredMap (CO2017 must STILL be 0/2 xong, NOT marked done by modal's L04_L07!)
  const hudSub = doc.querySelector("#bkplan-tm-hud .bkplan-tm-sub");
  assert.ok(
    hudSub && hudSub.textContent.includes("0/2 xong"),
    `Modal groups must NOT pollute liveRegisteredMap (got subtitle: ${hudSub && hudSub.textContent})`
  );

  // 5. Target L04_L07 (primary + Thứ 6 + Sunday CN continuations) highlighted emerald + [Chuyển nhóm] highlighted
  assert.strictEqual(trL04.classList.contains("bkplan-tm-sec-target"), true);
  assert.strictEqual(trL04.classList.contains("bkplan-tm-sec-pair-top"), true);
  assert.strictEqual(trL04Cont1.classList.contains("bkplan-tm-sec-target"), true);
  assert.strictEqual(trL04Cont2.classList.contains("bkplan-tm-sec-target"), true);
  assert.strictEqual(trL04Cont2.classList.contains("bkplan-tm-sec-pair-bot"), true);
  assert.ok(trL04.textContent.includes("★ ĐÚNG NHÓM BK PLAN"), trL04.textContent);
  assert.strictEqual(btnChuyenL04.classList.contains("bkplan-tm-swap-cta-target"), true);
  assert.strictEqual(btnA01.classList.contains("bkplan-tm-swap-cta-target"), false);

  // 6. Current group A01_A02 highlighted amber; unrelated A01_A01 & CC01_CC01 dimmed
  assert.strictEqual(trA02.classList.contains("bkplan-tm-sec-swap-old"), true);
  assert.ok(trA02.textContent.includes("⇄ Nhóm hiện tại (đổi sang L04_L07)"), trA02.textContent);
  assert.strictEqual(trA01.classList.contains("bkplan-tm-row-dim"), true);
  assert.strictEqual(trA01Cont.classList.contains("bkplan-tm-row-dim"), true);
  assert.strictEqual(trCc01.classList.contains("bkplan-tm-row-dim"), true);

  // 7. Auto-scrolled inside modal ONCE to L04_L07, NEVER clicked [Chuyển nhóm] (0 clicks!), guide shows awaiting_user status
  assert.strictEqual(scrolls.length, 1, "Modal should scroll once to target row L04_L07");
  assert.strictEqual(scrolls[0].el, trL04);
  assert.strictEqual(btnChuyenL04._clickCount, 0, "Must NEVER auto-click [Chuyển nhóm]!");
  assert.strictEqual(clicks.length, 0, "Zero auto-clicks allowed inside swap modal!");
  assert.ok(
    sgStatus.textContent.includes("Đang mở bảng Đổi nhóm CO2017") &&
      sgStatus.textContent.includes("Chuyển nhóm") &&
      sgStatus.textContent.includes("L04_L07"),
    `Unexpected modal status: ${sgStatus.textContent}`
  );

  // Subsequent external mutation does NOT re-scroll modal
  const tick = new Element("div", {}, "tick");
  body.appendChild(tick);
  triggerMutation(body, [tick], []);
  advanceTimers(300);
  assert.strictEqual(scrolls.length, 1, "Modal target row must NOT re-scroll on subsequent mutations");

  // 8. Simulate student manually clicking [Chuyển nhóm] -> modal closes, CO2017 panel updates to L04_L07 ->
  //    auto-advances and scrolls smoothly BACK UP to top search bar for next `new` course SP1033!
  scrolls.length = 0;
  modal.remove();
  regTr.children[0].textContent = "L04_L07";
  triggerMutation(body, [], [modal]);
  advanceTimers(700);

  assert.strictEqual(inp.value, "SP1033", `Expected advance to new course SP1033, got ${inp.value}`);
  assert.strictEqual(searchBtn._clickCount, 1, "Expected read-only search submit for SP1033");
  const guideEl = doc.getElementById("bkplan-tm-search-guide");
  assert.ok(
    scrolls.some((s) => s.el === guideEl || s.el === ig),
    "Expected automatic scroll back up to search bar after completing panel swap_d1"
  );
}

// --- PART B: Structural Bootstrap 3 fallback (unlabeled button before trash) + Full modal target warning ---
{
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "swap_d1", code: "CO2017", from_group: "A01_A02", to_group: "CC01_CC01" }],
    },
  });
  const { Element, doc, body, clicks, advanceTimers } = env;

  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  // Panel with UNLABELED action button immediately preceding trash icon in .panel-heading
  const panel = new Element("div", { class: "panel panel-default" });
  const head = new Element("div", { class: "panel-heading" });
  head.appendChild(new Element("h4", { class: "panel-title" }, "CO2017 - Hệ điều hành"));
  const unlabeledSwap = new Element("a", { id: "unlabeled-swap", onclick: "openModal(2017)" });
  unlabeledSwap.appendChild(new Element("i", { class: "custom-icon-blue" }));
  const trash = new Element("a", { id: "trash-2017", onclick: "huyMon(2017)" });
  trash.appendChild(new Element("i", { class: "fa fa-trash" }));
  head.appendChild(unlabeledSwap);
  head.appendChild(trash);
  panel.appendChild(head);
  const tbl = new Element("table");
  const tr = new Element("tr");
  tr.appendChild(new Element("td", {}, "A01_A02"));
  tbl.appendChild(tr);
  panel.appendChild(tbl);
  body.appendChild(panel);

  // Also open a modal where target CC01_CC01 is 40/40 full with blank action cell
  const modal = new Element("div", { class: "modal", role: "dialog" });
  modal.appendChild(new Element("h4", { class: "modal-title" }, "Đổi nhóm lớp - CO2017"));
  const mTbl = new Element("table");
  const mHdr = new Element("tr");
  for (const h of ["Nhóm lớp", "Số SV tối đa", "Số SV đăng ký", "Ngày", "Tiết", "Phòng", "Đăng ký"]) {
    mHdr.appendChild(new Element("th", {}, h));
  }
  mTbl.appendChild(mHdr);
  const trFull = new Element("tr", { id: "full-cc01" });
  for (const v of ["CC01_CC01", "40", "40", "Thứ 4", "2 3 4", "H6-203", ""]) {
    trFull.appendChild(new Element("td", {}, v));
  }
  mTbl.appendChild(trFull);
  modal.appendChild(mTbl);
  body.appendChild(modal);

  env.boot();
  advanceTimers(300);

  assert.strictEqual(unlabeledSwap.classList.contains("bkplan-tm-swap-btn-target"), true, "Priority 2 structural fallback must highlight preceding button");
  assert.strictEqual(trash.classList.contains("bkplan-tm-swap-btn-target"), false);
  assert.ok(trFull.textContent.includes("⚠ ĐÃ ĐẦY"), `Full modal target must show ⚠ ĐÃ ĐẦY: ${trFull.textContent}`);
  const sgStatus = doc.querySelector('#bkplan-tm-search-guide [data-sg-role="status"]');
  assert.ok(sgStatus && sgStatus.textContent.includes("đã đầy (40/40)"), sgStatus && sgStatus.textContent);
  assert.strictEqual(clicks.length, 0);
}

// --- PART C: safeReadOnlyInteract() hard-rejects elements inside .modal / [role="dialog"] and chuyenNhom ---
for (const trapMode of ["modal", "dialog", "chuyenNhom"]) {
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "new", code: "CO2017", to_group: "L04_L07" }],
    },
  });
  const { Element, body, clicks, advanceTimers } = env;

  const ig = new Element("div", { class: "input-group" });
  ig.appendChild(new Element("input", { id: "msmh", name: "msmh" }));
  ig.appendChild(new Element("button", { onclick: "searchMonHoc()" }, "Tìm"));
  body.appendChild(ig);

  const tbl = new Element("table");
  const trapRow = new Element("tr", {
    id: "trap-" + trapMode,
    onclick:
      trapMode === "chuyenNhom"
        ? "getThongTinNhomLopMonHoc(this, 998); chuyenNhom(1)"
        : "getThongTinNhomLopMonHoc(this, 999)",
  });
  trapRow.appendChild(new Element("td", {}, "1"));
  trapRow.appendChild(new Element("td", {}, "CO2017"));
  trapRow.appendChild(new Element("td", {}, "Hệ điều hành"));
  tbl.appendChild(trapRow);

  if (trapMode === "modal") {
    const modal = new Element("div", { class: "modal" });
    modal.appendChild(tbl);
    body.appendChild(modal);
  } else if (trapMode === "dialog") {
    const dlg = new Element("div", { role: "dialog" });
    dlg.appendChild(tbl);
    body.appendChild(dlg);
  } else {
    body.appendChild(tbl);
  }

  env.boot();
  advanceTimers(300);

  assert.strictEqual(
    trapRow._clickCount,
    0,
    `safeReadOnlyInteract MUST reject ${trapMode} trap row`
  );
  assert.strictEqual(clicks.length, 0, `Zero clicks allowed for ${trapMode} trap`);
}

// --- PART D: Bug 1 regression — swap button with onclick="chuyenNhomLop(2017)" & title="Chuyển nhóm lớp" MUST NOT be misclassified as trash ---
{
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "swap_d1", code: "CO2017", from_group: "A01_A02", to_group: "L04_L07" }],
    },
  });
  const { Element, body, clicks, scrolls, advanceTimers } = env;

  const ig = new Element("div", { class: "input-group" });
  const inp = new Element("input", { id: "msmh", name: "msmh" });
  const searchBtn = new Element("button", { onclick: "searchMonHoc()" }, "Tìm");
  ig.appendChild(inp);
  ig.appendChild(searchBtn);
  body.appendChild(ig);

  const panel = new Element("div", { class: "panel panel-default" });
  const head = new Element("div", { class: "panel-heading" });
  head.appendChild(new Element("h4", { class: "panel-title" }, "CO2017 - Hệ điều hành"));
  const swapBtn = new Element("a", {
    id: "btn-chuyen-nhom-lop",
    onclick: "chuyenNhomLop(2017)",
    title: "Chuyển nhóm lớp",
  });
  swapBtn.appendChild(new Element("i", { class: "fa fa-exchange" }));
  const trashBtn = new Element("a", {
    id: "btn-huy-mon",
    onclick: "huyMon(2017)",
    title: "Hủy môn",
  });
  trashBtn.appendChild(new Element("i", { class: "fa fa-trash" }));
  head.appendChild(swapBtn);
  head.appendChild(trashBtn);
  panel.appendChild(head);
  const tbl = new Element("table");
  const tr = new Element("tr");
  tr.appendChild(new Element("td", {}, "A01_A02"));
  tbl.appendChild(tr);
  panel.appendChild(tbl);
  body.appendChild(panel);

  env.boot();
  advanceTimers(300);

  assert.strictEqual(
    swapBtn.classList.contains("bkplan-tm-swap-btn-target"),
    true,
    "chuyenNhomLop / Chuyển nhóm lớp button MUST be highlighted as swap target (never classified as trash!)"
  );
  assert.strictEqual(trashBtn.classList.contains("bkplan-tm-swap-btn-target"), false);
  assert.strictEqual(panel.classList.contains("bkplan-tm-d1-swap-active"), true);
  assert.ok(scrolls.some((s) => s.el === swapBtn), "Must jump straight to chuyenNhomLop ⇄ button");
  assert.strictEqual(inp.value, "", "Must NOT fall back to typing in #msmh when chuyenNhomLop button exists");
  assert.strictEqual(clicks.length, 0, "Zero auto-clicks allowed");
}

// --- PART E: Bug 2 regression — Bootstrap 3 .panel-title collapse links with "Chuyển đổi số" or "Swap & Routing" MUST NOT false-match as ⇄ ---
for (const tc of [
  { code: "CO3099", title: "CO3099 - Chuyển đổi số", href: "#c3099" },
  { code: "CO3011", title: "CO3011 - Swap & Routing", href: "#c3011" },
]) {
  const env = createDomEnv({
    gmPayload: {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      dot_code: "HK262_D2",
      updated_at: 1770000000000,
      targets: [{ action: "swap_d1", code: tc.code, from_group: "L01", to_group: "L02" }],
    },
  });
  const { Element, body, advanceTimers } = env;

  const ig = new Element("div", { class: "input-group" });
  const inp = new Element("input", { id: "msmh", name: "msmh" });
  const searchBtn = new Element("button", { onclick: "searchMonHoc()" }, "Tìm");
  ig.appendChild(inp);
  ig.appendChild(searchBtn);
  body.appendChild(ig);

  const panel = new Element("div", { class: "panel panel-default" });
  const head = new Element("div", { class: "panel-heading" });
  const h4 = new Element("h4", { class: "panel-title" });
  const collapseLink = new Element(
    "a",
    { "data-toggle": "collapse", href: tc.href },
    tc.title
  );
  h4.appendChild(collapseLink);
  head.appendChild(h4);
  panel.appendChild(head);
  const tbl = new Element("table");
  const tr = new Element("tr");
  tr.appendChild(new Element("td", {}, "L01"));
  tbl.appendChild(tr);
  panel.appendChild(tbl);
  body.appendChild(panel);

  env.boot();
  advanceTimers(300);

  assert.strictEqual(
    collapseLink.classList.contains("bkplan-tm-swap-btn-target"),
    false,
    `Collapse link ${tc.title} must NOT be highlighted as swap button`
  );
  assert.strictEqual(
    inp.value,
    tc.code,
    `Course ${tc.title} without ⇄ icon MUST fall back cleanly to #msmh search`
  );
  assert.strictEqual(searchBtn._clickCount, 1, `Expected fallback search submit for ${tc.code}`);
}

console.log("V125_SWAP_MODAL_OK");
"""
    )
    assert "V125_SWAP_MODAL_OK" in out

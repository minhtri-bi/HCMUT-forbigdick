// ==UserScript==
// @name         BK Plan — Trợ lý tô sáng MyBK DKMH (Chỉ đọc 100%)
// @namespace    https://hcmut-forbigdick.onrender.com
// @version      1.1.0
// @description  Chỉ đọc 100%: tự nhận cấu hình từ BK Plan, tô sáng môn và đúng nhóm lớp theo phương án BK Plan trên mybk.hcmut.edu.vn/dkmh/*, làm mờ môn/nhóm khác và hiện bảng checklist copy mã môn. Không bao giờ tự bấm đăng ký/hủy hay gửi yêu cầu mạng.
// @match        https://mybk.hcmut.edu.vn/dkmh/*
// @match        https://hcmut-forbigdick.onrender.com/*
// @match        http://127.0.0.1:*/*
// @match        http://localhost:*/*
// @grant        GM_setValue
// @grant        GM_getValue
// @grant        GM_addValueChangeListener
// @run-at       document-idle
// ==/UserScript==

(() => {
  "use strict";

  const APP_ID = "bk-plan-dkmh-highlighter";
  const SCRIPT_VERSION = "1.1.0";
  const STORAGE_KEY = "bkplan_dkmh_targets_v1";
  const HUD_ID = "bkplan-tm-hud";
  const STYLE_ID = "bkplan-tm-style";
  const DEBOUNCE_MS = 120;
  const MAX_HASH_PAYLOAD_CHARS = 32768;
  const MAX_TARGETS = 60;

  const COURSE_CODE_EXACT_RE = /^[A-Z]{2}\d{4}$/;
  const COURSE_CODE_FIND_RE = /\b([A-Z]{2}\d{4})\b/;
  const GROUP_CODE_RE = /^[A-Za-z][A-Za-z0-9_/-]{1,19}$/;
  const SEATS_RE = /^(\d+)\s*\/\s*(\d+)$/;

  const ROW_CLASSES = [
    "bkplan-tm-row-new",
    "bkplan-tm-row-swap",
    "bkplan-tm-row-keep",
    "bkplan-tm-row-dim",
    "bkplan-tm-sec-target",
    "bkplan-tm-sec-swap-old",
    "bkplan-tm-sec-pair-top",
    "bkplan-tm-sec-pair-bot",
    "bkplan-tm-d1-swap",
    "bkplan-tm-d1-keep",
  ];

  const DEFAULT_PREFS = {
    dimUnrelated: true,
    autoScroll: true,
    collapsed: false,
  };

  let state = createEmptyState();
  let seenCodes = new Set();
  let debounceTimer = null;
  let isApplying = false;
  let statusTimer = null;
  let scrolledTables = typeof WeakSet !== "undefined" ? new WeakSet() : null;

  // HUD element refs
  let hudEl = null;
  let hudSubtitleEl = null;
  let hudBodyEl = null;
  let hudCollapseBtn = null;
  let textareaEl = null;
  let statusEl = null;
  let listEl = null;
  let dimCheckboxEl = null;
  let scrollCheckboxEl = null;

  /* ---- Safe GM_* Storage Wrappers (Graceful Fallback in Local Browser Contexts) ---- */

  function safeGmGetValue(key, fallbackVal) {
    try {
      if (typeof GM_getValue === "function") {
        return GM_getValue(key, fallbackVal);
      }
    } catch {
      // Fallback cleanly when GM storage is unavailable.
    }
    return fallbackVal;
  }

  function safeGmSetValue(key, value) {
    try {
      if (typeof GM_setValue === "function") {
        GM_setValue(key, value);
        return true;
      }
    } catch {
      // Ignore storage errors outside Tampermonkey/Violentmonkey.
    }
    return false;
  }

  function safeGmAddValueChangeListener(key, listener) {
    try {
      if (typeof GM_addValueChangeListener === "function") {
        GM_addValueChangeListener(key, listener);
        return true;
      }
    } catch {
      // Ignore when GM change listener is unavailable.
    }
    return false;
  }

  /* ---- Utilities ---- */

  function createEmptyState() {
    return {
      planLabel: "",
      rawInput: "",
      updatedAt: 0,
      targets: [],
      prefs: Object.assign({}, DEFAULT_PREFS),
      doneCodes: {},
    };
  }

  function normalizeCode(raw) {
    const clean = String(raw || "").trim().toUpperCase();
    return COURSE_CODE_EXACT_RE.test(clean) ? clean : "";
  }

  function normalizeGroup(raw) {
    return String(raw || "")
      .trim()
      .toUpperCase()
      .replace(/[\s/_-]+/g, "_")
      .replace(/^_+|_+$/g, "");
  }

  function normalizeAction(raw, hasFromGroup) {
    const s = String(raw || "").trim().toLowerCase();
    if (s === "swap_d1" || s.includes("đổi") || s.includes("doi") || s === "swap") {
      return "swap_d1";
    }
    if (s === "keep_d1" || s.includes("giữ") || s.includes("giu") || s === "keep") {
      return "keep_d1";
    }
    if (s === "new" || s.includes("mới") || s.includes("moi") || s === "add") {
      return "new";
    }
    return hasFromGroup ? "swap_d1" : "new";
  }

  function prefersReducedMotion() {
    try {
      return Boolean(
        typeof window !== "undefined" &&
          typeof window.matchMedia === "function" &&
          window.matchMedia("(prefers-reduced-motion: reduce)").matches
      );
    } catch {
      return false;
    }
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function getDirectCells(tr) {
    const cells = [];
    const children = tr ? tr.children : [];
    for (let i = 0; i < children.length; i++) {
      if (children[i].tagName === "TD") cells.push(children[i]);
    }
    return cells;
  }

  function getCellOwnText(td) {
    if (!td) return "";
    let out = "";
    const nodes = td.childNodes;
    for (let i = 0; i < nodes.length; i++) {
      const n = nodes[i];
      if (n.nodeType === 3) {
        out += n.nodeValue || "";
      } else if (n.nodeType === 1 && !n.classList.contains("bkplan-tm-badge")) {
        out += n.textContent || "";
      }
    }
    return out.trim();
  }

  function copyTextToClipboard(text, onDone) {
    const str = String(text || "");
    if (!str) return;
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard
        .writeText(str)
        .then(() => onDone(true))
        .catch(() => onDone(fallbackCopyText(str)));
      return;
    }
    onDone(fallbackCopyText(str));
  }

  function fallbackCopyText(text) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "readonly");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      ta.style.pointerEvents = "none";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = Boolean(document.execCommand && document.execCommand("copy"));
      ta.remove();
      return ok;
    } catch {
      return false;
    }
  }

  function decodeBase64UrlToUtf8(encoded) {
    if (!encoded || encoded.length > MAX_HASH_PAYLOAD_CHARS) return "";
    if (!/^[A-Za-z0-9_-]+$/.test(encoded)) return "";
    let b64 = encoded.replace(/-/g, "+").replace(/_/g, "/");
    const pad = b64.length % 4;
    if (pad === 2) b64 += "==";
    else if (pad === 3) b64 += "=";
    else if (pad === 1) return "";
    try {
      const bin = atob(b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) {
        bytes[i] = bin.charCodeAt(i);
      }
      if (typeof TextDecoder === "function") {
        return new TextDecoder("utf-8").decode(bytes);
      }
      let pct = "";
      for (let i = 0; i < bytes.length; i++) {
        pct += "%" + ("00" + bytes[i].toString(16)).slice(-2);
      }
      return decodeURIComponent(pct);
    } catch {
      return "";
    }
  }

  /* ---- Payload Sanitization & Persistence ---- */

  function sanitizeTarget(raw) {
    if (!raw || typeof raw !== "object") return null;
    const code = normalizeCode(raw.code);
    if (!code) return null;
    const rawFrom = String(raw.from_group || raw.from || "").trim();
    const fromGroup = rawFrom && !rawFrom.startsWith("(") ? rawFrom : "";
    const toGroup = String(raw.to_group || raw.to || raw.group || "").trim();
    const hasSwapDiff = Boolean(
      fromGroup && toGroup && normalizeGroup(fromGroup) !== normalizeGroup(toGroup)
    );
    const action = normalizeAction(raw.action, hasSwapDiff);
    return {
      step: String(raw.step || "").trim().slice(0, 40),
      action,
      code,
      name: String(raw.name || "").trim().slice(0, 140),
      from_group: fromGroup.slice(0, 32),
      to_group: toGroup.slice(0, 32),
      tight: Boolean(raw.tight),
      schedule: String(raw.schedule || "").trim().slice(0, 180),
    };
  }

  function dedupeTargets(list) {
    const priority = { swap_d1: 3, new: 2, keep_d1: 1 };
    const byCode = new Map();
    const order = [];
    const cap = Math.min(Array.isArray(list) ? list.length : 0, MAX_TARGETS * 2);
    for (let i = 0; i < cap; i++) {
      const item = sanitizeTarget(list[i]);
      if (!item) continue;
      if (!byCode.has(item.code)) {
        if (order.length >= MAX_TARGETS) continue;
        byCode.set(item.code, item);
        order.push(item.code);
      } else {
        const prev = byCode.get(item.code);
        if ((priority[item.action] || 0) >= (priority[prev.action] || 0)) {
          byCode.set(item.code, item);
        }
      }
    }
    return order.map((c) => byCode.get(c));
  }

  function normalizeV1Payload(raw) {
    if (!raw) return null;
    let obj = raw;
    if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (!trimmed || trimmed.length > MAX_HASH_PAYLOAD_CHARS * 2) return null;
      try {
        obj = JSON.parse(trimmed);
      } catch {
        return null;
      }
    }
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null;
    if (obj.app && obj.app !== APP_ID) return null;
    if (!Array.isArray(obj.targets)) return null;
    const targets = dedupeTargets(obj.targets);
    const rawTs = Number(obj.updated_at || obj.updatedAt);
    const updatedAt = Number.isFinite(rawTs) && rawTs > 0 ? Math.floor(rawTs) : Date.now();
    const label = String(obj.plan_label || obj.planLabel || "Phương án BK Plan")
      .trim()
      .slice(0, 200);
    return {
      app: APP_ID,
      version: 1,
      plan_label: label,
      updated_at: updatedAt,
      targets,
    };
  }

  function buildCanonicalPayloadFromState() {
    return {
      app: APP_ID,
      version: 1,
      plan_label: state.planLabel || "Phương án BK Plan",
      updated_at: state.updatedAt || Date.now(),
      targets: state.targets,
    };
  }

  function loadState() {
    const fallback = createEmptyState();
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return fallback;
      if (parsed.app && parsed.app !== APP_ID) return fallback;

      const prefs = parsed.prefs && typeof parsed.prefs === "object" ? parsed.prefs : {};
      const doneCodes =
        parsed.doneCodes && typeof parsed.doneCodes === "object" ? parsed.doneCodes : {};
      const targets = Array.isArray(parsed.targets) ? dedupeTargets(parsed.targets) : [];
      const planLabel = String(parsed.planLabel || parsed.plan_label || "").trim().slice(0, 200);
      const rawTs = Number(parsed.updated_at || parsed.updatedAt);
      const updatedAt = Number.isFinite(rawTs) && rawTs > 0 ? Math.floor(rawTs) : 0;

      let rawInput = typeof parsed.rawInput === "string" ? parsed.rawInput : "";
      if (!rawInput && targets.length > 0) {
        rawInput = JSON.stringify(
          {
            app: APP_ID,
            version: 1,
            plan_label: planLabel || "Phương án BK Plan",
            updated_at: updatedAt || Date.now(),
            targets,
          },
          null,
          2
        );
      }

      return {
        planLabel,
        rawInput,
        updatedAt,
        targets,
        prefs: {
          dimUnrelated: prefs.dimUnrelated !== false,
          autoScroll: prefs.autoScroll !== false,
          collapsed: Boolean(prefs.collapsed),
        },
        doneCodes: Object.assign({}, doneCodes),
      };
    } catch {
      return fallback;
    }
  }

  function saveState() {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          app: APP_ID,
          version: 1,
          planLabel: state.planLabel,
          plan_label: state.planLabel,
          updated_at: state.updatedAt,
          rawInput: state.rawInput,
          targets: state.targets,
          prefs: state.prefs,
          doneCodes: state.doneCodes,
        })
      );
    } catch {
      // Ignore storage errors (private browsing / quota).
    }
  }

  function adoptIncomingPayload(norm, options) {
    const opts = options || {};
    state.planLabel = norm.plan_label;
    state.updatedAt = norm.updated_at;
    state.targets = norm.targets;
    state.rawInput = JSON.stringify(norm, null, 2);
    // Reset per-table scroll memory so newly synced plan scrolls cleanly to its target
    scrolledTables = typeof WeakSet !== "undefined" ? new WeakSet() : null;
    if (textareaEl) {
      textareaEl.value = state.rawInput;
    }
    saveState();
    if (opts.persistGm) {
      safeGmSetValue(STORAGE_KEY, JSON.stringify(norm));
    }
    if (hudEl) {
      applyHighlights();
    }
  }

  function readHashPayload() {
    const hash = String(window.location.hash || "");
    if (!hash || hash.indexOf("bkplan=") === -1) return null;
    const m = /(?:^#|&)bkplan=([A-Za-z0-9_-]+)/.exec(hash);
    if (!m || !m[1] || m[1].length > MAX_HASH_PAYLOAD_CHARS) return null;
    const decoded = decodeBase64UrlToUtf8(m[1]);
    if (!decoded) return null;
    return normalizeV1Payload(decoded);
  }

  function stripBkplanHash() {
    try {
      if (window.history && typeof window.history.replaceState === "function") {
        window.history.replaceState(
          null,
          "",
          window.location.pathname + window.location.search
        );
      }
    } catch {
      // Ignore history API restrictions.
    }
  }

  /* ---- Manual Input Parser (BK Plan v1 JSON + Plain Text) ---- */

  function parseUserInput(rawText) {
    const text = String(rawText || "").trim();
    if (!text) {
      return { ok: true, planLabel: "", targets: [], format: "empty" };
    }

    // 1. Try BK Plan v1 JSON payload
    if (text.startsWith("{") || text.startsWith("[")) {
      try {
        const obj = JSON.parse(text);
        if (Array.isArray(obj)) {
          const targets = dedupeTargets(obj);
          if (targets.length > 0) {
            return { ok: true, planLabel: "Danh sách JSON", targets, format: "json" };
          }
          return { ok: false, error: "JSON không chứa mã môn hợp lệ (vd: SP1033)." };
        }
        if (obj && typeof obj === "object") {
          if (obj.app && obj.app !== APP_ID) {
            return {
              ok: false,
              error: `JSON không đúng định dạng ${APP_ID}.`,
            };
          }
          const rawTargets = Array.isArray(obj.targets) ? obj.targets : [];
          const targets = dedupeTargets(rawTargets);
          if (targets.length === 0) {
            return { ok: false, error: "Cấu hình BK Plan chưa có môn nào để tô sáng." };
          }
          return {
            ok: true,
            planLabel: String(obj.plan_label || obj.planLabel || "Phương án BK Plan").trim(),
            targets,
            format: "json",
          };
        }
      } catch {
        return {
          ok: false,
          error: "JSON chưa hợp lệ — hãy bấm 'Copy cấu hình' lại từ BK Plan.",
        };
      }
    }

    // 2. Manual plain-text line parser: SP1033:A01, SP1033:A04->A01, SP1033: A04 -> A01, MT1005 A02
    const lines = text.split(/\r?\n/);
    const parsedTargets = [];
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line || line.startsWith("#") || line.startsWith("//")) continue;

      const swapMatch =
        /^([A-Za-z]{2}\d{4})\s*[:\s]\s*([A-Za-z0-9_/-]+)\s*(?:->|→)\s*([A-Za-z0-9_/-]+)/.exec(line);
      if (swapMatch) {
        parsedTargets.push({
          step: "",
          action: "swap_d1",
          code: swapMatch[1].toUpperCase(),
          name: "",
          from_group: swapMatch[2].toUpperCase(),
          to_group: swapMatch[3].toUpperCase(),
          tight: false,
          schedule: "",
        });
        continue;
      }

      const singleMatch = /^([A-Za-z]{2}\d{4})\s*[:\s]\s*([A-Za-z0-9_/-]+)/.exec(line);
      if (singleMatch) {
        parsedTargets.push({
          step: "",
          action: "new",
          code: singleMatch[1].toUpperCase(),
          name: "",
          from_group: "",
          to_group: singleMatch[2].toUpperCase(),
          tight: false,
          schedule: "",
        });
        continue;
      }

      const codeOnly = /^([A-Za-z]{2}\d{4})$/.exec(line);
      if (codeOnly) {
        parsedTargets.push({
          step: "",
          action: "new",
          code: codeOnly[1].toUpperCase(),
          name: "",
          from_group: "",
          to_group: "",
          tight: false,
          schedule: "",
        });
      }
    }

    const targets = dedupeTargets(parsedTargets);
    if (targets.length === 0) {
      return {
        ok: false,
        error: "Không đọc được môn nào. Dán JSON từ BK Plan hoặc gõ mỗi dòng dạng SP1033:A01.",
      };
    }
    return { ok: true, planLabel: "Danh sách thủ công", targets, format: "text" };
  }

  /* ---- BK Plan Origin Bridge (Never Mounts HUD on BK Plan) ---- */

  function isBkPlanOrigin() {
    if (window.location.hostname === "mybk.hcmut.edu.vn") return false;
    return Boolean(document.getElementById("tmHelperBar") || document.getElementById("viewSteps"));
  }

  function bootBkPlanBridge() {
    try {
      document.documentElement.dataset.bkplanTmVersion = SCRIPT_VERSION;
    } catch {
      // Ignore dataset write errors.
    }

    window.addEventListener("message", (ev) => {
      if (!ev || ev.source !== window || ev.origin !== window.location.origin) return;
      if (!ev.data || typeof ev.data !== "object" || ev.data.type !== "bkplan-tm-push") return;
      const normalized = normalizeV1Payload(ev.data.payload);
      if (!normalized) return;
      safeGmSetValue(STORAGE_KEY, JSON.stringify(normalized));
      try {
        window.postMessage(
          {
            type: "bkplan-tm-ack",
            version: SCRIPT_VERSION,
            count: normalized.targets.length,
            updated_at: normalized.updated_at,
          },
          window.location.origin
        );
      } catch {
        // Ignore postMessage errors.
      }
    });
  }

  /* ---- MyBK DOM Highlighting (100% Read-Only Visual Layer) ---- */

  function isMybkDkmhSurface() {
    if (
      window.location.hostname === "mybk.hcmut.edu.vn" &&
      window.location.pathname.startsWith("/dkmh/")
    ) {
      return true;
    }
    if (isBkPlanOrigin()) return false;
    return Boolean(
      document.querySelector(
        'table.gridTable, tr[onclick*="getThongTinNhomLopMonHoc"], .panel .panel-title'
      )
    );
  }

  function clearRowHighlight(tr) {
    if (!tr || !tr.classList) return;
    for (let i = 0; i < ROW_CLASSES.length; i++) {
      tr.classList.remove(ROW_CLASSES[i]);
    }
    const badges = tr.querySelectorAll(".bkplan-tm-badge");
    for (let i = 0; i < badges.length; i++) {
      if (badges[i].closest("tr") === tr) {
        badges[i].remove();
      }
    }
  }

  function appendBadge(container, text, variantClass) {
    if (!container) return;
    const badge = el("span", "bkplan-tm-badge " + (variantClass || ""), text);
    container.appendChild(badge);
  }

  function extractCourseCodeFromRow(tr) {
    const tds = getDirectCells(tr);
    for (let i = 0; i < tds.length; i++) {
      const txt = getCellOwnText(tds[i]).toUpperCase();
      if (COURSE_CODE_EXACT_RE.test(txt)) {
        return { code: txt, codeCell: tds[i], tds };
      }
    }
    return null;
  }

  function resolveGridTableCourseCode(table) {
    if (!table) return "";

    const hostTr = table.parentElement ? table.parentElement.closest("tr") : null;
    if (hostTr) {
      let sib = hostTr.previousElementSibling;
      let steps = 0;
      while (sib && steps < 4) {
        if (sib.tagName === "TR") {
          const onclick = sib.getAttribute("onclick") || "";
          const extracted = extractCourseCodeFromRow(sib);
          if (extracted && (onclick.includes("getThongTinNhomLopMonHoc") || steps === 0)) {
            return extracted.code;
          }
        }
        sib = sib.previousElementSibling;
        steps += 1;
      }
    }

    let wrapper = table.parentElement;
    let climb = 0;
    while (wrapper && climb < 3) {
      let prev = wrapper.previousElementSibling;
      let pSteps = 0;
      while (prev && pSteps < 3) {
        const m = COURSE_CODE_FIND_RE.exec((prev.textContent || "").toUpperCase());
        if (m) return m[1];
        prev = prev.previousElementSibling;
        pSteps += 1;
      }
      wrapper = wrapper.parentElement;
      climb += 1;
    }

    const panel = table.closest(".panel");
    if (panel) {
      const titleEl = panel.querySelector(".panel-title, .panel-heading, h1, h2, h3, h4");
      if (titleEl) {
        const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
        if (m) return m[1];
      }
    }

    let cur = table;
    for (let d = 0; cur && d < 4; d++, cur = cur.parentElement) {
      const idTxt = String(cur.id || "").toUpperCase();
      const m = COURSE_CODE_FIND_RE.exec(idTxt);
      if (m) return m[1];
    }
    return "";
  }

  function isPairedScheduleRow(tr) {
    if (!tr || tr.tagName !== "TR") return false;
    const directTds = getDirectCells(tr);
    if (directTds.length >= 8) return false;
    const nestedTable = tr.querySelector("table");
    if (!nestedTable) return false;
    return nestedTable.querySelectorAll("td").length >= 4;
  }

  function highlightCourseSearchRows(targetMap, hasTargets, dimOn, nextSeen) {
    const rows = document.querySelectorAll('tr[onclick*="getThongTinNhomLopMonHoc"]');
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (hudEl && hudEl.contains(row)) continue;
      clearRowHighlight(row);

      const info = extractCourseCodeFromRow(row);
      if (!info) continue;
      const target = targetMap.get(info.code);
      if (target) {
        nextSeen.add(info.code);
        const badgeHost = info.tds.length >= 3 ? info.tds[2] : info.codeCell;
        if (target.action === "swap_d1") {
          row.classList.add("bkplan-tm-row-swap");
          const label =
            target.from_group && target.to_group
              ? `⇄ Đổi Đ1: ${target.from_group} → ${target.to_group}`
              : `⇄ Đổi Đ1 → ${target.to_group || "?"}`;
          appendBadge(badgeHost, label, "bkplan-tm-badge-amber");
          if (target.tight) {
            appendBadge(badgeHost, "⚡ Sát chỗ", "bkplan-tm-badge-rose");
          }
        } else if (target.action === "keep_d1") {
          row.classList.add("bkplan-tm-row-keep");
          appendBadge(
            badgeHost,
            target.to_group ? `✓ Giữ Đ1: ${target.to_group}` : "✓ Giữ Đ1",
            "bkplan-tm-badge-teal"
          );
        } else {
          row.classList.add("bkplan-tm-row-new");
          appendBadge(
            badgeHost,
            target.to_group ? `★ BK Plan · Nhóm ${target.to_group}` : "★ BK Plan",
            "bkplan-tm-badge-emerald"
          );
          if (target.tight) {
            appendBadge(badgeHost, "⚡ Sát chỗ", "bkplan-tm-badge-amber");
          }
        }
      } else if (hasTargets && dimOn) {
        row.classList.add("bkplan-tm-row-dim");
      }
    }
  }

  function highlightExpandedGridTables(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen) {
    const tables = document.querySelectorAll("table.gridTable");
    for (let t = 0; t < tables.length; t++) {
      const table = tables[t];
      if (hudEl && hudEl.contains(table)) continue;

      const allTrs = table.querySelectorAll("tr");
      const outerRows = [];
      for (let r = 0; r < allTrs.length; r++) {
        if (allTrs[r].closest("table") === table) {
          outerRows.push(allTrs[r]);
          clearRowHighlight(allTrs[r]);
        }
      }

      if (!hasTargets) continue;
      const ownerCode = resolveGridTableCourseCode(table);
      const target = ownerCode ? targetMap.get(ownerCode) : null;
      if (!target) continue;

      nextSeen.add(ownerCode);
      const normTo = normalizeGroup(target.to_group);
      const normFrom = normalizeGroup(target.from_group);
      let scrollTargetRow = null;

      for (let i = 0; i < outerRows.length; i++) {
        const row = outerRows[i];
        const tds = getDirectCells(row);
        if (tds.length < 8) continue;

        const rawGroup = getCellOwnText(tds[0]);
        if (!GROUP_CODE_RE.test(rawGroup)) continue;
        const normGroup = normalizeGroup(rawGroup);

        const seatText = getCellOwnText(tds[1]);
        const seatMatch = SEATS_RE.exec(seatText);
        const isFull = seatMatch
          ? Number(seatMatch[2]) === 0 || Number(seatMatch[1]) >= Number(seatMatch[2])
          : false;

        const nextRow = i + 1 < outerRows.length ? outerRows[i + 1] : null;
        const pairedRow = isPairedScheduleRow(nextRow) ? nextRow : null;

        if (normTo && normGroup === normTo) {
          row.classList.add("bkplan-tm-sec-target", "bkplan-tm-sec-pair-top");
          if (pairedRow) {
            pairedRow.classList.add("bkplan-tm-sec-target", "bkplan-tm-sec-pair-bot");
          }
          appendBadge(tds[0], "★ ĐÚNG NHÓM BK PLAN", "bkplan-tm-badge-emerald-solid");
          if (isFull) {
            appendBadge(tds[1], "⚠ ĐÃ ĐẦY", "bkplan-tm-badge-rose");
          }
          if (!scrollTargetRow) scrollTargetRow = row;
        } else if (target.action === "swap_d1" && normFrom && normGroup === normFrom) {
          row.classList.add("bkplan-tm-sec-swap-old", "bkplan-tm-sec-pair-top");
          if (pairedRow) {
            pairedRow.classList.add("bkplan-tm-sec-swap-old", "bkplan-tm-sec-pair-bot");
          }
          appendBadge(
            tds[0],
            `⇄ Nhóm Đ1 cũ (đổi sang ${target.to_group || "?"})`,
            "bkplan-tm-badge-amber"
          );
        } else if (dimOn) {
          row.classList.add("bkplan-tm-row-dim");
          if (pairedRow) pairedRow.classList.add("bkplan-tm-row-dim");
        }

        if (pairedRow) i += 1;
      }

      if (scrollTargetRow && autoScrollOn && scrolledTables && !scrolledTables.has(table)) {
        scrolledTables.add(table);
        try {
          scrollTargetRow.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "center",
          });
        } catch {
          // Ignore scroll errors on detached elements.
        }
      }
    }
  }

  function highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen) {
    const panels = document.querySelectorAll(".panel");
    for (let p = 0; p < panels.length; p++) {
      const panel = panels[p];
      if (hudEl && hudEl.contains(panel)) continue;

      const titleEl = panel.querySelector(".panel-title");
      if (!titleEl) continue;

      const oldTitleBadges = titleEl.querySelectorAll(".bkplan-tm-badge");
      for (let b = 0; b < oldTitleBadges.length; b++) oldTitleBadges[b].remove();

      const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
      const code = m ? m[1] : "";

      const rows = panel.querySelectorAll("table tr");
      for (let r = 0; r < rows.length; r++) {
        if (rows[r].closest("table.gridTable")) continue;
        clearRowHighlight(rows[r]);
      }

      if (!hasTargets || !code) continue;
      const target = targetMap.get(code);
      if (!target) continue;

      nextSeen.add(code);
      const normFrom = normalizeGroup(target.from_group);
      const normTo = normalizeGroup(target.to_group);
      let matchedAnyRow = false;

      for (let r = 0; r < rows.length; r++) {
        const row = rows[r];
        if (row.closest("table.gridTable")) continue;
        const tds = getDirectCells(row);
        if (tds.length === 0) continue;

        const firstTxt = getCellOwnText(tds[0]);
        if (!GROUP_CODE_RE.test(firstTxt)) continue;
        const normGrp = normalizeGroup(firstTxt);

        if (target.action === "swap_d1" && (!normFrom || normGrp === normFrom)) {
          row.classList.add("bkplan-tm-d1-swap");
          appendBadge(tds[0], `⇄ Cần đổi → ${target.to_group || "?"}`, "bkplan-tm-badge-amber");
          matchedAnyRow = true;
        } else if (target.action === "keep_d1" && (!normTo || normGrp === normTo)) {
          row.classList.add("bkplan-tm-d1-keep");
          appendBadge(tds[0], "✓ Giữ nguyên Đ1", "bkplan-tm-badge-emerald");
          matchedAnyRow = true;
        }
      }

      if (matchedAnyRow || target.action === "swap_d1" || target.action === "keep_d1") {
        if (target.action === "swap_d1") {
          appendBadge(titleEl, `⇄ Cần đổi → ${target.to_group || "?"}`, "bkplan-tm-badge-amber");
        } else if (target.action === "keep_d1") {
          appendBadge(titleEl, "✓ Giữ nguyên Đ1", "bkplan-tm-badge-emerald");
        }
      }
    }
  }

  function applyHighlights() {
    if (isApplying) return;
    isApplying = true;
    try {
      const targetMap = new Map();
      for (let i = 0; i < state.targets.length; i++) {
        targetMap.set(state.targets[i].code, state.targets[i]);
      }
      const hasTargets = targetMap.size > 0;
      const dimOn = Boolean(state.prefs.dimUnrelated);
      const autoScrollOn = Boolean(state.prefs.autoScroll);
      const nextSeen = new Set();

      highlightCourseSearchRows(targetMap, hasTargets, dimOn, nextSeen);
      highlightExpandedGridTables(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen);
      highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen);

      seenCodes = nextSeen;
      renderChecklist();
    } finally {
      isApplying = false;
    }
  }

  function scheduleHighlights() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      applyHighlights();
    }, DEBOUNCE_MS);
  }

  /* ---- Floating Liquid-Glass HUD (Strictly createElement + textContent) ---- */

  function setStatus(message, tone) {
    if (!statusEl) return;
    statusEl.textContent = message || "";
    statusEl.classList.remove("is-ok", "is-err", "is-info");
    if (tone) statusEl.classList.add("is-" + tone);
    statusEl.hidden = !message;
    if (statusTimer) {
      clearTimeout(statusTimer);
      statusTimer = null;
    }
    if (message && tone !== "err") {
      statusTimer = setTimeout(() => {
        if (statusEl) {
          statusEl.textContent = "";
          statusEl.hidden = true;
        }
      }, 3600);
    }
  }

  function updateHudHeader() {
    if (!hudEl || !hudSubtitleEl || !hudBodyEl || !hudCollapseBtn) return;
    const total = state.targets.length;
    let doneCount = 0;
    for (let i = 0; i < total; i++) {
      if (state.doneCodes[state.targets[i].code]) doneCount += 1;
    }
    if (total > 0) {
      const prefix = state.planLabel ? `${state.planLabel} · ` : "";
      hudSubtitleEl.textContent = `${prefix}${doneCount}/${total} xong`;
    } else {
      hudSubtitleEl.textContent = "Chưa nạp phương án";
    }

    const collapsed = Boolean(state.prefs.collapsed);
    hudEl.classList.toggle("is-collapsed", collapsed);
    hudBodyEl.hidden = collapsed;
    hudCollapseBtn.textContent = collapsed ? "+" : "−";
    hudCollapseBtn.setAttribute("aria-expanded", String(!collapsed));
    hudCollapseBtn.setAttribute(
      "title",
      collapsed ? "Mở rộng bảng BK Plan" : "Thu gọn bảng BK Plan"
    );
  }

  function renderChecklist() {
    if (!listEl) return;
    updateHudHeader();

    while (listEl.firstChild) {
      listEl.removeChild(listEl.firstChild);
    }

    if (state.targets.length === 0) {
      const empty = el(
        "div",
        "bkplan-tm-empty",
        "Bấm 'Mở MyBK & Tự tô sáng' từ BK Plan (Trợ lý ĐKMH) hoặc dán JSON vào ô trên để tô sáng."
      );
      listEl.appendChild(empty);
      return;
    }

    for (let i = 0; i < state.targets.length; i++) {
      const item = state.targets[i];
      const isDone = Boolean(state.doneCodes[item.code]);
      const isSeen = seenCodes.has(item.code);

      const row = el("div", "bkplan-tm-item" + (isDone ? " is-done" : ""));

      const chk = el("input", "bkplan-tm-done-chk");
      chk.setAttribute("type", "checkbox");
      chk.checked = isDone;
      chk.setAttribute("aria-label", `Đánh dấu đã xong ${item.code}`);
      chk.addEventListener("change", () => {
        state.doneCodes[item.code] = Boolean(chk.checked);
        saveState();
        row.classList.toggle("is-done", Boolean(chk.checked));
        updateHudHeader();
      });
      row.appendChild(chk);

      const codeBtn = el("button", "bkplan-tm-code-btn", item.code);
      codeBtn.setAttribute("type", "button");
      codeBtn.setAttribute("title", `Bấm để copy mã ${item.code} vào clipboard`);
      codeBtn.addEventListener("click", () => {
        copyTextToClipboard(item.code, (ok) => {
          setStatus(
            ok ? `Đã copy mã ${item.code} — dán vào ô tìm môn MyBK` : `Mã môn: ${item.code}`,
            ok ? "ok" : "info"
          );
        });
      });
      row.appendChild(codeBtn);

      const info = el("div", "bkplan-tm-item-info");
      const topLine = el("div", "bkplan-tm-item-top");

      const grpText =
        item.action === "swap_d1"
          ? `${item.from_group || "Đ1"} → ${item.to_group || "?"}`
          : item.action === "keep_d1"
            ? `Giữ ${item.to_group || "Đ1"}`
            : item.to_group || "Mới";
      const grpCls =
        item.action === "swap_d1"
          ? "bkplan-tm-pill is-amber"
          : item.action === "keep_d1"
            ? "bkplan-tm-pill is-teal"
            : "bkplan-tm-pill is-emerald";
      topLine.appendChild(el("span", grpCls, grpText));

      if (item.tight) {
        topLine.appendChild(el("span", "bkplan-tm-pill is-rose", "⚡ Sát chỗ"));
      }
      if (isSeen) {
        topLine.appendChild(el("span", "bkplan-tm-seen", "● Đã thấy"));
      }
      info.appendChild(topLine);

      if (item.name || item.schedule) {
        const subText = item.name || item.schedule;
        const sub = el("div", "bkplan-tm-item-sub", subText);
        if (item.schedule && item.name) {
          sub.setAttribute("title", `${item.name} — ${item.schedule}`);
        }
        info.appendChild(sub);
      }

      row.appendChild(info);
      listEl.appendChild(row);
    }
  }

  function injectStyles() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      /* BK Plan Read-Only MyBK DKMH Highlighter v${SCRIPT_VERSION} */
      tr.bkplan-tm-row-new > td {
        background-color: rgba(16, 185, 129, 0.14) !important;
        transition: background-color 150ms ease-out, opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-swap > td {
        background-color: rgba(245, 158, 11, 0.16) !important;
        transition: background-color 150ms ease-out, opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-keep > td {
        background-color: rgba(20, 184, 166, 0.11) !important;
        transition: background-color 150ms ease-out, opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-dim {
        opacity: 0.42 !important;
        transition: opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-dim:hover {
        opacity: 1 !important;
      }

      tr.bkplan-tm-sec-target > td {
        background-color: rgba(16, 185, 129, 0.16) !important;
        box-shadow: inset 0 0 0 1px rgba(16, 185, 129, 0.25);
      }
      tr.bkplan-tm-sec-target.bkplan-tm-sec-pair-top > td {
        border-top: 2px solid #059669 !important;
      }
      tr.bkplan-tm-sec-target.bkplan-tm-sec-pair-bot > td {
        border-bottom: 2px solid #059669 !important;
      }
      tr.bkplan-tm-sec-target > td:first-child {
        box-shadow: inset 4px 0 0 #059669 !important;
      }

      tr.bkplan-tm-sec-swap-old > td,
      tr.bkplan-tm-d1-swap > td {
        background-color: rgba(245, 158, 11, 0.17) !important;
      }
      tr.bkplan-tm-sec-swap-old.bkplan-tm-sec-pair-top > td {
        border-top: 2px solid #d97706 !important;
      }
      tr.bkplan-tm-sec-swap-old.bkplan-tm-sec-pair-bot > td {
        border-bottom: 2px solid #d97706 !important;
      }
      tr.bkplan-tm-sec-swap-old > td:first-child,
      tr.bkplan-tm-d1-swap > td:first-child {
        box-shadow: inset 4px 0 0 #d97706 !important;
      }

      tr.bkplan-tm-d1-keep > td {
        background-color: rgba(16, 185, 129, 0.1) !important;
      }
      tr.bkplan-tm-d1-keep > td:first-child {
        box-shadow: inset 4px 0 0 #0d9488 !important;
      }

      .bkplan-tm-badge {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        margin-left: 6px;
        padding: 2px 7px;
        border-radius: 9999px;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
        font-size: 11px;
        font-weight: 700;
        line-height: 1.35;
        letter-spacing: 0.01em;
        vertical-align: middle;
        white-space: nowrap;
      }
      .bkplan-tm-badge-emerald {
        background: #d1fae5;
        color: #065f46;
        border: 1px solid #34d399;
      }
      .bkplan-tm-badge-emerald-solid {
        background: #059669;
        color: #ffffff;
        border: 1px solid #047857;
        box-shadow: 0 2px 8px rgba(5, 150, 105, 0.35);
      }
      .bkplan-tm-badge-amber {
        background: #fef3c7;
        color: #92400e;
        border: 1px solid #f59e0b;
      }
      .bkplan-tm-badge-teal {
        background: #ccfbf1;
        color: #115e59;
        border: 1px solid #2dd4bf;
      }
      .bkplan-tm-badge-rose {
        background: #ffe4e6;
        color: #9f1239;
        border: 1px solid #fb7185;
      }

      /* Floating Liquid-Glass HUD */
      #${HUD_ID} {
        position: fixed;
        right: 16px;
        bottom: 16px;
        z-index: 2147483000;
        width: 344px;
        max-width: calc(100vw - 24px);
        max-height: calc(100vh - 32px);
        display: flex;
        flex-direction: column;
        border-radius: 16px;
        background: rgba(15, 23, 42, 0.9);
        -webkit-backdrop-filter: blur(20px) saturate(165%);
        backdrop-filter: blur(20px) saturate(165%);
        border: 1px solid rgba(148, 163, 184, 0.28);
        box-shadow:
          inset 0 1px 0 rgba(255, 255, 255, 0.14),
          0 18px 42px -12px rgba(2, 6, 23, 0.62);
        color: #f1f5f9;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
        font-size: 12.5px;
        line-height: 1.4;
        overflow: hidden;
      }
      #${HUD_ID}.is-collapsed {
        width: auto;
        min-width: 248px;
      }
      #${HUD_ID} * {
        box-sizing: border-box;
      }

      .bkplan-tm-head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        padding: 10px 12px;
        background: rgba(30, 41, 59, 0.62);
        border-bottom: 1px solid rgba(148, 163, 184, 0.18);
      }
      #${HUD_ID}.is-collapsed .bkplan-tm-head {
        border-bottom: none;
      }
      .bkplan-tm-head-info {
        min-width: 0;
        display: flex;
        flex-direction: column;
        gap: 2px;
      }
      .bkplan-tm-title-row {
        display: flex;
        align-items: center;
        gap: 6px;
        font-weight: 700;
        font-size: 13px;
        color: #f8fafc;
        white-space: nowrap;
      }
      .bkplan-tm-shield-dot {
        width: 8px;
        height: 8px;
        border-radius: 9999px;
        background: #10b981;
        box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.24);
        flex-shrink: 0;
      }
      .bkplan-tm-sub {
        font-size: 11px;
        color: #94a3b8;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .bkplan-tm-collapse-btn {
        width: 28px;
        height: 28px;
        border-radius: 8px;
        border: 1px solid rgba(148, 163, 184, 0.28);
        background: rgba(255, 255, 255, 0.08);
        color: #f8fafc;
        font-size: 16px;
        font-weight: 700;
        line-height: 1;
        cursor: pointer;
        flex-shrink: 0;
        transition: background-color 140ms ease-out, border-color 140ms ease-out;
      }
      .bkplan-tm-collapse-btn:hover {
        background: rgba(255, 255, 255, 0.16);
        border-color: rgba(148, 163, 184, 0.5);
      }

      .bkplan-tm-body {
        display: flex;
        flex-direction: column;
        gap: 10px;
        padding: 10px 12px 12px;
        overflow-y: auto;
        min-height: 0;
      }
      #${HUD_ID}.is-collapsed .bkplan-tm-body,
      #${HUD_ID} [hidden] {
        display: none !important;
      }

      .bkplan-tm-textarea {
        width: 100%;
        min-height: 58px;
        max-height: 110px;
        resize: vertical;
        padding: 7px 9px;
        border-radius: 10px;
        border: 1px solid rgba(148, 163, 184, 0.28);
        background: rgba(2, 6, 23, 0.55);
        color: #e2e8f0;
        font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
        font-size: 11.5px;
        line-height: 1.4;
      }
      .bkplan-tm-textarea:focus {
        outline: 2px solid #3b82f6;
        outline-offset: 1px;
      }

      .bkplan-tm-actions {
        display: flex;
        align-items: center;
        gap: 7px;
      }
      .bkplan-tm-btn {
        padding: 6px 11px;
        border-radius: 9px;
        border: 1px solid transparent;
        font-family: inherit;
        font-size: 12px;
        font-weight: 600;
        cursor: pointer;
        transition: background-color 140ms ease-out, border-color 140ms ease-out, transform 100ms ease-out;
      }
      .bkplan-tm-btn:active {
        transform: scale(0.98);
      }
      .bkplan-tm-btn-primary {
        flex: 1 1 auto;
        background: #0b4ea2;
        border-color: rgba(96, 165, 250, 0.4);
        color: #ffffff;
      }
      .bkplan-tm-btn-primary:hover {
        background: #1361c4;
      }
      .bkplan-tm-btn-ghost {
        background: rgba(255, 255, 255, 0.06);
        border-color: rgba(148, 163, 184, 0.25);
        color: #cbd5e1;
      }
      .bkplan-tm-btn-ghost:hover {
        background: rgba(255, 255, 255, 0.14);
        color: #ffffff;
      }

      .bkplan-tm-status {
        padding: 6px 9px;
        border-radius: 8px;
        font-size: 11.5px;
        font-weight: 600;
        background: rgba(59, 130, 246, 0.16);
        border: 1px solid rgba(96, 165, 250, 0.35);
        color: #bfdbfe;
      }
      .bkplan-tm-status.is-ok {
        background: rgba(16, 185, 129, 0.16);
        border-color: rgba(52, 211, 153, 0.4);
        color: #a7f3d0;
      }
      .bkplan-tm-status.is-err {
        background: rgba(244, 63, 94, 0.16);
        border-color: rgba(251, 113, 133, 0.42);
        color: #fecdd3;
      }

      .bkplan-tm-list {
        display: flex;
        flex-direction: column;
        gap: 6px;
        max-height: 220px;
        overflow-y: auto;
        padding-right: 2px;
      }
      .bkplan-tm-empty {
        padding: 9px 10px;
        border-radius: 10px;
        background: rgba(255, 255, 255, 0.04);
        border: 1px dashed rgba(148, 163, 184, 0.25);
        color: #94a3b8;
        font-size: 11.5px;
      }
      .bkplan-tm-item {
        display: flex;
        align-items: flex-start;
        gap: 7px;
        padding: 7px 8px;
        border-radius: 10px;
        background: rgba(255, 255, 255, 0.055);
        border: 1px solid rgba(148, 163, 184, 0.16);
        transition: background-color 140ms ease-out, opacity 140ms ease-out;
      }
      .bkplan-tm-item.is-done {
        opacity: 0.55;
      }
      .bkplan-tm-done-chk {
        margin: 3px 0 0;
        width: 15px;
        height: 15px;
        accent-color: #10b981;
        cursor: pointer;
        flex-shrink: 0;
      }
      .bkplan-tm-code-btn {
        padding: 2px 7px;
        border-radius: 7px;
        border: 1px solid rgba(96, 165, 250, 0.38);
        background: rgba(11, 78, 162, 0.35);
        color: #e0f2fe;
        font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
        font-variant-numeric: tabular-nums slashed-zero;
        font-size: 11.5px;
        font-weight: 700;
        cursor: pointer;
        flex-shrink: 0;
        transition: background-color 140ms ease-out, border-color 140ms ease-out;
      }
      .bkplan-tm-code-btn:hover {
        background: rgba(37, 99, 235, 0.65);
        border-color: rgba(147, 197, 253, 0.65);
      }
      .bkplan-tm-item-info {
        min-width: 0;
        flex: 1 1 auto;
        display: flex;
        flex-direction: column;
        gap: 3px;
      }
      .bkplan-tm-item-top {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 4px;
      }
      .bkplan-tm-pill {
        display: inline-flex;
        align-items: center;
        padding: 1px 6px;
        border-radius: 9999px;
        font-size: 10.5px;
        font-weight: 700;
        white-space: nowrap;
      }
      .bkplan-tm-pill.is-emerald {
        background: rgba(16, 185, 129, 0.2);
        color: #6ee7b7;
      }
      .bkplan-tm-pill.is-amber {
        background: rgba(245, 158, 11, 0.22);
        color: #fcd34d;
      }
      .bkplan-tm-pill.is-teal {
        background: rgba(20, 184, 166, 0.2);
        color: #5eead4;
      }
      .bkplan-tm-pill.is-rose {
        background: rgba(244, 63, 94, 0.24);
        color: #fda4af;
      }
      .bkplan-tm-seen {
        font-size: 10.5px;
        font-weight: 700;
        color: #34d399;
        white-space: nowrap;
      }
      .bkplan-tm-item-sub {
        font-size: 11px;
        color: #cbd5e1;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }

      .bkplan-tm-toggles {
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 8px;
        padding-top: 8px;
        border-top: 1px solid rgba(148, 163, 184, 0.16);
      }
      .bkplan-tm-toggle {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        font-size: 11.5px;
        color: #cbd5e1;
        cursor: pointer;
        user-select: none;
      }
      .bkplan-tm-toggle input {
        width: 14px;
        height: 14px;
        margin: 0;
        accent-color: #3b82f6;
        cursor: pointer;
      }

      @media (prefers-reduced-motion: reduce) {
        tr.bkplan-tm-row-new > td,
        tr.bkplan-tm-row-swap > td,
        tr.bkplan-tm-row-keep > td,
        tr.bkplan-tm-row-dim,
        .bkplan-tm-btn,
        .bkplan-tm-collapse-btn,
        .bkplan-tm-code-btn,
        .bkplan-tm-item {
          transition: none !important;
          transform: none !important;
        }
      }
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function mountHud() {
    if (document.getElementById(HUD_ID)) return;

    hudEl = el("aside");
    hudEl.id = HUD_ID;
    hudEl.setAttribute("aria-label", "BK Plan Trợ lý tô sáng MyBK DKMH");

    const head = el("div", "bkplan-tm-head");
    const headInfo = el("div", "bkplan-tm-head-info");
    const titleRow = el("div", "bkplan-tm-title-row");
    titleRow.appendChild(el("span", "bkplan-tm-shield-dot"));
    titleRow.appendChild(el("span", "", "BK Plan · Chỉ đọc 100%"));
    headInfo.appendChild(titleRow);
    hudSubtitleEl = el("div", "bkplan-tm-sub", "Chưa nạp phương án");
    headInfo.appendChild(hudSubtitleEl);
    head.appendChild(headInfo);

    hudCollapseBtn = el("button", "bkplan-tm-collapse-btn", "−");
    hudCollapseBtn.setAttribute("type", "button");
    hudCollapseBtn.addEventListener("click", () => {
      state.prefs.collapsed = !state.prefs.collapsed;
      saveState();
      updateHudHeader();
    });
    head.appendChild(hudCollapseBtn);
    hudEl.appendChild(head);

    hudBodyEl = el("div", "bkplan-tm-body");

    textareaEl = el("textarea", "bkplan-tm-textarea");
    textareaEl.setAttribute("rows", "3");
    textareaEl.setAttribute("spellcheck", "false");
    textareaEl.setAttribute(
      "placeholder",
      "Dán JSON từ BK Plan (Trợ lý ĐKMH) hoặc gõ mỗi dòng:\nSP1033:A01\nMT1005:A04->A01"
    );
    textareaEl.value = state.rawInput || "";
    hudBodyEl.appendChild(textareaEl);

    const actions = el("div", "bkplan-tm-actions");
    const applyBtn = el("button", "bkplan-tm-btn bkplan-tm-btn-primary", "Áp dụng tô sáng");
    applyBtn.setAttribute("type", "button");
    applyBtn.addEventListener("click", () => {
      const res = parseUserInput(textareaEl.value);
      if (!res.ok) {
        setStatus(res.error, "err");
        return;
      }
      state.rawInput = textareaEl.value;
      state.planLabel = res.planLabel;
      state.targets = res.targets;
      state.updatedAt = Date.now();
      scrolledTables = typeof WeakSet !== "undefined" ? new WeakSet() : null;
      saveState();
      if (res.targets.length > 0) {
        safeGmSetValue(STORAGE_KEY, JSON.stringify(buildCanonicalPayloadFromState()));
      } else {
        safeGmSetValue(STORAGE_KEY, "");
      }
      applyHighlights();
      if (res.targets.length > 0) {
        setStatus(`Đã áp dụng tô sáng ${res.targets.length} môn (${res.planLabel}).`, "ok");
      } else {
        setStatus("Đã xóa cấu hình tô sáng.", "info");
      }
    });
    actions.appendChild(applyBtn);

    const clearBtn = el("button", "bkplan-tm-btn bkplan-tm-btn-ghost", "Xóa");
    clearBtn.setAttribute("type", "button");
    clearBtn.addEventListener("click", () => {
      textareaEl.value = "";
      state.rawInput = "";
      state.planLabel = "";
      state.targets = [];
      state.doneCodes = {};
      state.updatedAt = Date.now();
      saveState();
      safeGmSetValue(STORAGE_KEY, "");
      applyHighlights();
      setStatus("Đã xóa danh sách tô sáng.", "info");
    });
    actions.appendChild(clearBtn);
    hudBodyEl.appendChild(actions);

    statusEl = el("div", "bkplan-tm-status");
    statusEl.hidden = true;
    statusEl.setAttribute("role", "status");
    statusEl.setAttribute("aria-live", "polite");
    hudBodyEl.appendChild(statusEl);

    listEl = el("div", "bkplan-tm-list");
    hudBodyEl.appendChild(listEl);

    const toggles = el("div", "bkplan-tm-toggles");

    const dimLabel = el("label", "bkplan-tm-toggle");
    dimCheckboxEl = el("input");
    dimCheckboxEl.setAttribute("type", "checkbox");
    dimCheckboxEl.checked = Boolean(state.prefs.dimUnrelated);
    dimCheckboxEl.addEventListener("change", () => {
      state.prefs.dimUnrelated = Boolean(dimCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    dimLabel.appendChild(dimCheckboxEl);
    dimLabel.appendChild(el("span", "", "Làm mờ môn khác"));
    toggles.appendChild(dimLabel);

    const scrollLabel = el("label", "bkplan-tm-toggle");
    scrollCheckboxEl = el("input");
    scrollCheckboxEl.setAttribute("type", "checkbox");
    scrollCheckboxEl.checked = Boolean(state.prefs.autoScroll);
    scrollCheckboxEl.addEventListener("change", () => {
      state.prefs.autoScroll = Boolean(scrollCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    scrollLabel.appendChild(scrollCheckboxEl);
    scrollLabel.appendChild(el("span", "", "Tự cuộn tới nhóm đúng"));
    toggles.appendChild(scrollLabel);

    hudBodyEl.appendChild(toggles);
    hudEl.appendChild(hudBodyEl);
    document.body.appendChild(hudEl);

    renderChecklist();
  }

  /* ---- MutationObserver & Live Sync Listeners ---- */

  function isOwnMutationNode(node) {
    if (!node || node.nodeType !== 1) return false;
    if (node.id === HUD_ID || node.id === STYLE_ID) return true;
    if (node.classList && node.classList.contains("bkplan-tm-badge")) return true;
    if (hudEl && hudEl.contains(node)) return true;
    return false;
  }

  function startObserver() {
    if (typeof MutationObserver === "undefined" || !document.body) return;
    const observer = new MutationObserver((mutations) => {
      if (isApplying) return;
      for (let i = 0; i < mutations.length; i++) {
        const m = mutations[i];
        if (hudEl && hudEl.contains(m.target)) continue;
        let externalChange = false;
        for (let a = 0; a < m.addedNodes.length; a++) {
          if (!isOwnMutationNode(m.addedNodes[a])) {
            externalChange = true;
            break;
          }
        }
        if (!externalChange) {
          for (let r = 0; r < m.removedNodes.length; r++) {
            if (!isOwnMutationNode(m.removedNodes[r])) {
              externalChange = true;
              break;
            }
          }
        }
        if (externalChange) {
          scheduleHighlights();
          return;
        }
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });
  }

  function startMybkLiveSyncListeners() {
    // 1. Cross-tab Tampermonkey live sync (BK Plan -> open MyBK tab without reload)
    safeGmAddValueChangeListener(STORAGE_KEY, (_key, _oldVal, newVal) => {
      if (!newVal) return;
      const norm = normalizeV1Payload(newVal);
      if (!norm || norm.targets.length === 0) return;
      if (norm.updated_at && norm.updated_at < state.updatedAt) return;
      adoptIncomingPayload(norm, { persistGm: false });
      setStatus(`Đã đồng bộ tự động từ BK Plan · ${norm.targets.length} môn`, "ok");
    });

    // 2. Local Edge session reuse live sync via same-origin window.postMessage
    window.addEventListener("message", (ev) => {
      if (!ev || ev.source !== window || ev.origin !== window.location.origin) return;
      if (!ev.data || typeof ev.data !== "object" || ev.data.type !== "bkplan-local-sync") return;
      const norm = normalizeV1Payload(ev.data.payload);
      if (!norm || norm.targets.length === 0) return;
      adoptIncomingPayload(norm, { persistGm: false });
      setStatus(`Đã đồng bộ tự động từ BK Plan · ${norm.targets.length} môn`, "ok");
    });
  }

  function bootMybkSurface() {
    // Source 3: localStorage (handles both persisted state wrapper & raw v1 JSON seeder)
    state = loadState();
    let initialStatus = "";

    // Source 1: #bkplan=<base64url> in URL hash (highest priority on initial navigation)
    const hashPayload = readHashPayload();
    if (hashPayload && hashPayload.targets.length > 0) {
      adoptIncomingPayload(hashPayload, { persistGm: true });
      stripBkplanHash();
      initialStatus = `Đã tự nhận cấu hình từ BK Plan · Đang tô sáng ${hashPayload.targets.length} môn`;
    } else {
      // Source 2: Cross-origin Tampermonkey GM storage (survives CAS SSO redirects!)
      const gmRaw = safeGmGetValue(STORAGE_KEY, null);
      const gmPayload = normalizeV1Payload(gmRaw);
      if (
        gmPayload &&
        gmPayload.targets.length > 0 &&
        (gmPayload.updated_at > state.updatedAt || state.targets.length === 0)
      ) {
        adoptIncomingPayload(gmPayload, { persistGm: false });
        initialStatus = `Đã tự nhận cấu hình từ BK Plan · Đang tô sáng ${gmPayload.targets.length} môn`;
      } else if (state.targets.length > 0) {
        initialStatus = `Đã nạp sẵn cấu hình · Đang tô sáng ${state.targets.length} môn`;
      }
    }

    injectStyles();
    mountHud();
    applyHighlights();
    startObserver();
    startMybkLiveSyncListeners();
    if (initialStatus) {
      setStatus(initialStatus, "ok");
    }
  }

  /* ---- Entrypoint ---- */

  function boot() {
    if (!document.body) return;
    if (isBkPlanOrigin()) {
      bootBkPlanBridge();
      return;
    }
    if (isMybkDkmhSurface()) {
      bootMybkSurface();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();

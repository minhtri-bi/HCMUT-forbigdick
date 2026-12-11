  const ROW_CLASSES = [
    "bkplan-tm-row-new",
    "bkplan-tm-row-swap",
    "bkplan-tm-row-keep",
    "bkplan-tm-row-drop",
    "bkplan-tm-row-dim",
    "bkplan-tm-dot-target",
    "bkplan-tm-sec-target",
    "bkplan-tm-sec-swap-old",
    "bkplan-tm-sec-pair-top",
    "bkplan-tm-sec-pair-bot",
    "bkplan-tm-d1-swap",
    "bkplan-tm-d1-keep",
    "bkplan-tm-d1-drop",
  ];

  const DEFAULT_PREFS = {
    dimUnrelated: true,
    autoScroll: true,
    autoStepSearch: true,
    collapsed: false,
  };

  let state = createEmptyState();
  let seenCodes = new Set();
  let seenRegisteredCodes = new Set();
  let liveRegisteredMap = new Map();
  let liveRegisteredSchedules = new Map();
  let liveEffectiveTargets = [];
  let liveExtraConflicts = [];
  let debounceTimer = null;
  let isApplying = false;
  let statusTimer = null;
  let mutationObserver = null;
  let lastUserScrollAt = 0;
  let userScrollListenersAttached = false;
  let hasEnteredScreen3 = false;
  let duplicateLegacyScriptDetected = false;
  let lastChecklistSig = "";
  let hasScreen1DotHighlights = false;
  let hasScreen2CtaHighlight = false;
  let lastActiveScreen = "";

  let autoClickedScreen1Keys = new Set();
  let autoClickedScreen2Keys = new Set();
  let autoScrolledDotKeys = new Set();
  let autoScrolledScreen2Keys = new Set();
  let autoScrolledGridKeys = new Set();
  let autoScrolledDropKeys = new Set();
  let autoScrolledSwapKeys = new Set();
  let autoScrolledSwapModalKeys = new Set();
  let autoScrolledSearchKeys = new Set();
  let lastScreen1NavClickAt = 0;
  let lastScreen2NavClickAt = 0;
  let screen2MissingHintShown = false;

  // Screen 3 sequential guided search state machine (non-spam, hard-stops at manual "Chọn")
  const stepMachine = {
    code: "",
    phase: "idle", // "idle" | "searched" | "expanded" | "awaiting_user" | "blocked_full_or_missing" | "done_all"
    statusText: "",
    statusTone: "info", // "info" | "ok" | "warn"
    advanceTimer: null,
    waitingAdvanceFrom: "",
    pendingScrollToSearch: false,
    lastStepUsedBottomPanel: false,
    expandFailedCode: "",
    searchFailedCode: "",
  };

  // HUD & Guide element refs
  let hudEl = null;
  let hudSubtitleEl = null;
  let hudBodyEl = null;
  let hudCollapseBtn = null;
  let hudDupWarnEl = null;
  let textareaEl = null;
  let statusEl = null;
  let hudWarnEl = null;
  let listEl = null;
  let dimCheckboxEl = null;
  let scrollCheckboxEl = null;
  let autoStepCheckboxEl = null;

  /* ---- Safe GM_* Storage Wrappers ---- */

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
      // Ignore storage errors outside userscript managers.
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

  function compareSemver(a, b) {
    const pa = String(a || "")
      .trim()
      .replace(/^v/i, "")
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const pb = String(b || "")
      .trim()
      .replace(/^v/i, "")
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const len = Math.max(3, pa.length, pb.length);
    for (let i = 0; i < len; i++) {
      const va = pa[i] || 0;
      const vb = pb[i] || 0;
      if (va !== vb) return va > vb ? 1 : -1;
    }
    return 0;
  }

  function getPlanSessionKey() {
    const dot = normalizeDotCode(state.dotCode || "");
    const ts = Number(state.updatedAt) || 0;
    const targetsSig = Array.isArray(state.targets)
      ? state.targets.map((t) => `${t.code}:${targetCoreKey(t)}`).join(",")
      : "";
    return `${dot}|${ts}|${targetsSig}`;
  }

  function resetAutoSessionGuards() {
    autoClickedScreen1Keys = new Set();
    autoClickedScreen2Keys = new Set();
    autoScrolledDotKeys = new Set();
    autoScrolledScreen2Keys = new Set();
    autoScrolledGridKeys = new Set();
    autoScrolledDropKeys = new Set();
    autoScrolledSwapKeys = new Set();
    autoScrolledSwapModalKeys = new Set();
    autoScrolledSearchKeys = new Set();
    seenCodes = new Set();
    seenRegisteredCodes = new Set();
    liveRegisteredMap = new Map();
    liveRegisteredSchedules = new Map();
    liveEffectiveTargets = [];
    liveExtraConflicts = [];
    lastChecklistSig = "";
    lastUserScrollAt = 0;
    lastScreen1NavClickAt = 0;
    lastScreen2NavClickAt = 0;
    screen2MissingHintShown = false;
    hasEnteredScreen3 = false;
  }

  function markUserScroll() {
    lastUserScrollAt = Date.now();
  }

  function attachUserScrollListeners() {
    if (userScrollListenersAttached) return;
    userScrollListenersAttached = true;
    const passiveOpts = { passive: true };
    try {
      window.addEventListener("wheel", markUserScroll, passiveOpts);
      window.addEventListener("touchstart", markUserScroll, passiveOpts);
      window.addEventListener("touchmove", markUserScroll, passiveOpts);
      window.addEventListener(
        "keydown",
        (ev) => {
          if (!ev) return;
          const target = ev.target;
          const tag = target && target.tagName ? String(target.tagName).toUpperCase() : "";
          if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
          if (target && target.isContentEditable) return;
          const key = ev.key || "";
          if (
            key === "ArrowUp" ||
            key === "ArrowDown" ||
            key === "PageUp" ||
            key === "PageDown" ||
            key === "Home" ||
            key === "End" ||
            key === " " ||
            key === "Spacebar"
          ) {
            markUserScroll();
          }
        },
        passiveOpts
      );
    } catch {
      // Ignore listener errors in restricted environments.
    }
  }

  function canAutoScrollNow() {
    if (!state.prefs.autoScroll) return false;
    if (!lastUserScrollAt) return true;
    return Date.now() - lastUserScrollAt >= USER_SCROLL_COOLDOWN_MS;
  }

  function createEmptyState() {
    return {
      source: "plan",
      planLabel: "",
      dotCode: "",
      dotLabel: "",
      rawInput: "",
      updatedAt: 0,
      targets: [],
      prefs: Object.assign({}, DEFAULT_PREFS),
      doneCodes: {},
    };
  }

  function normalizeSource(raw) {
    return String(raw || "").trim().toLowerCase() === "share" ? "share" : "plan";
  }

  function clampUpdatedAt(rawVal, fallbackToNow) {
    const now = Date.now();
    const rawTs = Number(rawVal);
    if (Number.isFinite(rawTs) && rawTs > 0) {
      return Math.min(Math.floor(rawTs), now + MAX_FUTURE_TS_SKEW_MS);
    }
    return fallbackToNow ? now : 0;
  }


  function reconcileDoneCodes(prevDotCode, prevTargets, nextDotCode, nextTargets, currentDone) {
    if (normalizeDotCode(prevDotCode) !== normalizeDotCode(nextDotCode)) {
      return {};
    }
    const prevByCode = new Map();
    if (Array.isArray(prevTargets)) {
      for (let i = 0; i < prevTargets.length; i++) {
        if (prevTargets[i] && prevTargets[i].code) {
          prevByCode.set(prevTargets[i].code, targetCoreKey(prevTargets[i]));
        }
      }
    }
    const nextByCode = new Map();
    if (Array.isArray(nextTargets)) {
      for (let i = 0; i < nextTargets.length; i++) {
        if (nextTargets[i] && nextTargets[i].code) {
          nextByCode.set(nextTargets[i].code, targetCoreKey(nextTargets[i]));
        }
      }
    }
    const out = {};
    const src = currentDone && typeof currentDone === "object" ? currentDone : {};
    const keys = Object.keys(src);
    for (let i = 0; i < keys.length; i++) {
      const code = keys[i];
      if (!src[code]) continue;
      if (!prevByCode.has(code) || !nextByCode.has(code)) continue;
      if (prevByCode.get(code) === nextByCode.get(code)) {
        out[code] = true;
      }
    }
    return out;
  }

  function hasSamePlanTargets(existingState, incomingNorm) {
    if (!existingState || !incomingNorm) return false;
    if (normalizeDotCode(existingState.dotCode) !== normalizeDotCode(incomingNorm.dot_code)) {
      return false;
    }
    const a = Array.isArray(existingState.targets) ? existingState.targets : [];
    const b = Array.isArray(incomingNorm.targets) ? incomingNorm.targets : [];
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      if (
        normalizeCode(a[i] && a[i].code) !== normalizeCode(b[i] && b[i].code) ||
        targetCoreKey(a[i]) !== targetCoreKey(b[i])
      ) {
        return false;
      }
    }
    return true;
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

  function createNode(tag, className, text) {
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
    const rawTo = String(raw.to_group || raw.to || raw.group || "").trim();
    const toGroup = rawTo && !rawTo.startsWith("(") ? rawTo : "";
    const hasSwapDiff = Boolean(fromGroup && toGroup && !groupsMatch(fromGroup, toGroup));
    const action = normalizeAction(raw.action, hasSwapDiff);
    const rawSlots = Array.isArray(raw.slots) ? raw.slots.slice(0, 16) : [];
    const cleanSlots = [];
    for (let i = 0; i < rawSlots.length; i++) {
      const s = rawSlots[i];
      if (!s || typeof s !== "object") continue;
      const d = Number(s.day);
      const stP = Number(s.start);
      const enP = Number(s.end);
      if (
        Number.isInteger(d) &&
        d >= 2 &&
        d <= 8 &&
        Number.isInteger(stP) &&
        Number.isInteger(enP) &&
        stP >= 1 &&
        enP <= 16 &&
        stP <= enP
      ) {
        const wks = Array.isArray(s.weeks)
          ? s.weeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
          : [];
        cleanSlots.push({ day: d, start: stP, end: enP, weeks: wks });
      }
    }
    return {
      step: String(raw.step || "").trim().slice(0, 40),
      action,
      code,
      name: String(raw.name || "").trim().slice(0, 140),
      from_group: fromGroup.slice(0, 32),
      to_group: action === "drop_d1" ? "" : toGroup.slice(0, 32),
      tight: Boolean(raw.tight),
      schedule: String(raw.schedule || "").trim().slice(0, 180),
      slots: action === "drop_d1" ? [] : cleanSlots,
    };
  }

  function dedupeTargets(list) {
    const priority = { drop_d1: 4, swap_d1: 3, new: 2, keep_d1: 1 };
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
    const updatedAt = clampUpdatedAt(
      obj.updated_at !== undefined ? obj.updated_at : obj.updatedAt,
      true
    );
    const source = normalizeSource(obj.source);
    const label = String(obj.plan_label || obj.planLabel || "Phương án BK Plan")
      .trim()
      .slice(0, 200);
    const dotCode = normalizeDotCode(obj.dot_code || obj.dotCode || "");
    const dotLabel = String(obj.dot_label || obj.dotLabel || dotCode || "")
      .trim()
      .slice(0, 120);
    return {
      app: APP_ID,
      version: 1,
      source,
      plan_label: label,
      dot_code: dotCode,
      dot_label: dotLabel,
      updated_at: updatedAt,
      targets,
    };
  }

  function buildCanonicalPayloadFromState() {
    return {
      app: APP_ID,
      version: 1,
      source: state.source || "plan",
      plan_label: state.planLabel || "Phương án BK Plan",
      dot_code: state.dotCode || "",
      dot_label: state.dotLabel || state.dotCode || "",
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
      const source = normalizeSource(parsed.source);
      const planLabel = String(parsed.planLabel || parsed.plan_label || "").trim().slice(0, 200);
      const dotCode = normalizeDotCode(parsed.dotCode || parsed.dot_code || "");
      const dotLabel = String(parsed.dotLabel || parsed.dot_label || dotCode || "")
        .trim()
        .slice(0, 120);
      const updatedAt = clampUpdatedAt(
        parsed.updated_at !== undefined ? parsed.updated_at : parsed.updatedAt,
        false
      );

      let rawInput = typeof parsed.rawInput === "string" ? parsed.rawInput : "";
      if (!rawInput && targets.length > 0) {
        rawInput = JSON.stringify(
          {
            app: APP_ID,
            version: 1,
            source,
            plan_label: planLabel || "Phương án BK Plan",
            dot_code: dotCode,
            dot_label: dotLabel,
            updated_at: updatedAt || Date.now(),
            targets,
          },
          null,
          2
        );
      }

      return {
        source,
        planLabel,
        dotCode,
        dotLabel,
        rawInput,
        updatedAt,
        targets,
        prefs: {
          dimUnrelated: prefs.dimUnrelated !== false,
          autoScroll: prefs.autoScroll !== false,
          autoStepSearch: prefs.autoStepSearch !== false,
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
          source: state.source || "plan",
          planLabel: state.planLabel,
          plan_label: state.planLabel,
          dotCode: state.dotCode,
          dot_code: state.dotCode,
          dotLabel: state.dotLabel,
          dot_label: state.dotLabel,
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

  function resetStepMachine(nextCode, opts) {
    if (stepMachine.advanceTimer) {
      clearTimeout(stepMachine.advanceTimer);
      stepMachine.advanceTimer = null;
    }
    stepMachine.code = nextCode || "";
    stepMachine.phase = "idle";
    stepMachine.statusText = "";
    stepMachine.statusTone = "info";
    stepMachine.waitingAdvanceFrom = "";
    stepMachine.pendingScrollToSearch = Boolean(opts && opts.scrollToSearch);
    stepMachine.lastStepUsedBottomPanel = false;
    stepMachine.expandFailedCode = "";
    stepMachine.searchFailedCode = "";
  }

  function adoptIncomingPayload(norm, options) {
    const opts = options || {};
    const prevDotCode = state.dotCode;
    const prevTargets = state.targets;
    const isDifferentPlan =
      !hasSamePlanTargets(state, norm) ||
      (Number(norm.updated_at) || 0) > (Number(state.updatedAt) || 0);
    state.doneCodes = reconcileDoneCodes(
      prevDotCode,
      prevTargets,
      norm.dot_code || "",
      norm.targets,
      state.doneCodes
    );
    state.source = normalizeSource(norm.source);
    state.planLabel = norm.plan_label;
    state.dotCode = norm.dot_code || "";
    state.dotLabel = norm.dot_label || norm.dot_code || "";
    state.updatedAt = norm.updated_at;
    state.targets = norm.targets;
    state.rawInput = JSON.stringify(norm, null, 2);
    if (isDifferentPlan) {
      resetAutoSessionGuards();
      resetStepMachine("");
    }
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
    const norm = normalizeV1Payload(decoded);
    if (norm) {
      norm.updated_at = Math.min(norm.updated_at, Date.now());
    }
    return norm;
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
      return {
        ok: true,
        source: "plan",
        planLabel: "",
        dotCode: "",
        dotLabel: "",
        targets: [],
        format: "empty",
      };
    }

    if (text.startsWith("{") || text.startsWith("[")) {
      try {
        const obj = JSON.parse(text);
        if (Array.isArray(obj)) {
          const targets = dedupeTargets(obj);
          if (targets.length > 0) {
            return {
              ok: true,
              source: "plan",
              planLabel: "Danh sách JSON",
              dotCode: "",
              dotLabel: "",
              targets,
              format: "json",
            };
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
          const dotCode = normalizeDotCode(obj.dot_code || obj.dotCode || "");
          const dotLabel = String(obj.dot_label || obj.dotLabel || dotCode || "")
            .trim()
            .slice(0, 120);
          return {
            ok: true,
            source: normalizeSource(obj.source),
            planLabel: String(obj.plan_label || obj.planLabel || "Phương án BK Plan").trim(),
            dotCode,
            dotLabel,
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

    const lines = text.split(/\r?\n/);
    const parsedTargets = [];
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line || line.startsWith("#") || line.startsWith("//")) continue;

      const swapMatch =
        /^([A-Za-z]{2}\d{3}[0-9A-Za-z])\s*[:\s]\s*([A-Za-z0-9_/-]+)\s*(?:->|→)\s*([A-Za-z0-9_/-]+)/.exec(
          line
        );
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

      const singleMatch = /^([A-Za-z]{2}\d{3}[0-9A-Za-z])\s*[:\s]\s*([A-Za-z0-9_/-]+)/.exec(line);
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

      const codeOnly = /^([A-Za-z]{2}\d{3}[0-9A-Za-z])$/.exec(line);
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
    return {
      ok: true,
      source: "plan",
      planLabel: "Danh sách thủ công",
      dotCode: state.dotCode || "",
      dotLabel: state.dotLabel || "",
      targets,
      format: "text",
    };
  }

  /* ---- BK Plan Origin Bridge (Never Mounts HUD on BK Plan) ---- */

  const CUSTOM_BKPLAN_HOST_RE = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

  function parseCustomBkPlanHosts(raw) {
    const hosts = [];
    if (!raw) return hosts;
    let items = [];
    if (Array.isArray(raw)) {
      items = raw;
    } else if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (!trimmed) return hosts;
      if (trimmed.startsWith("[")) {
        try {
          const parsed = JSON.parse(trimmed);
          if (Array.isArray(parsed)) items = parsed;
        } catch {
          items = [];
        }
      } else {
        items = trimmed.split(/[\s,;]+/);
      }
    }
    for (let i = 0; i < items.length && hosts.length < 16; i++) {
      const h = String(items[i] || "")
        .trim()
        .toLowerCase();
      if (!h || h.length > 253) continue;
      if (
        h.includes("*") ||
        h.includes("/") ||
        h.includes(":") ||
        h === "onrender.com" ||
        h.endsWith(".onrender.com") ||
        h === "hcmut.edu.vn" ||
        h.endsWith(".hcmut.edu.vn")
      ) {
        continue;
      }
      if (CUSTOM_BKPLAN_HOST_RE.test(h) || h === "localhost" || h === "127.0.0.1") {
        hosts.push(h);
      }
    }
    return hosts;
  }

  function getAllowedBkPlanHosts() {
    const hosts = new Set(ALLOWED_BKPLAN_HOSTS);
    const extras = parseCustomBkPlanHosts(safeGmGetValue(CUSTOM_HOSTS_STORAGE_KEY, ""));
    for (let i = 0; i < extras.length; i++) {
      hosts.add(extras[i]);
    }
    return hosts;
  }

  function isBkPlanOrigin() {
    const host = String((window.location && window.location.hostname) || "").toLowerCase();
    if (!getAllowedBkPlanHosts().has(host)) return false;
    return Boolean(
      document.getElementById("tmHelperBar") ||
        document.getElementById("viewSteps") ||
        document.getElementById("shareTmCard")
    );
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

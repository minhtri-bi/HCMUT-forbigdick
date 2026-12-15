  const CUSTOM_BLOCKS_STORAGE_KEY = "bkplan_custom_blocks_v1";

  const state = {
    hasWorkspace: false,
    hasCache: false,
    hasMybkSession: false,
    mybkSessionAgeSeconds: null,
    studentName: "",
    forceAccountSwitch: false,
    loginContext: "default",
    scanScreenMode: "hidden",
    scanAutoEnterTimer: null,
    scanNameBlurTimer: null,
    scanScreenRenderedName: "",
    lastScanMeta: null,
    lastScanError: "",
    workspaceMeta: null,
    filter: null,
    result: null,
    railMode: "plans",
    stageView: "calendar",
    lastPlannerView: "calendar",
    mobileTab: "calendar",
    mobileDay: "ALL",
    mobileCalendarGrid: false,
    publicDemo: false,
    isDemoWorkspace: false,
    cloudMode: false,
    allowInteractiveBrowser: true,
    allowLocalDkmhBrowser: false,
    creditFilter: "ALL",
    clusterQuery: "",
    candidateRoleFilter: "all",
    candidateQuery: "",
    excludedQuery: "",
    excludedCategory: "all",
    conflictsCollapsed: true,
    conflictsExpandedAll: false,
    railCollapsed: false,
    selectedRank: 1,
    demandIndex: 0,
    pinnedCodes: new Set(),
    excludedCodes: new Set(),
    forceIncludeCodes: new Set(),
    zeroCreditBuckets: new Set(),
    lockedGroups: {},
    blockedSections: [],
    anchorPlanCourses: [],
    anchorMode: "none",
    stepsSortMode: "hot",
    stepsKeepExpanded: false,
    updatesData: null,
    compareModal: { rankA: 1, rankB: 2 },
    pngModal: { ratio: "16:9", theme: "dark" },
    friendTargets: [],
    friendMatchMode: "off",
    shareModal: {
      tab: "export",
      decoded: null,
      viewMode: "grid",
      selectedCodes: new Set(),
      focusedCode: "",
      previewVisible: true,
      openedFromHash: false,
      lastRawCode: "",
      dialogOpen: false,
      exportSeq: 0,
      decodeSeq: 0,
    },
    customBlocks: [],
    slotCtx: null,
    cbModal: {
      tab: "custom",
      editId: null,
      day: 2,
      startPeriod: 2,
      endPeriod: 3,
      color: "violet",
      sourceGrid: "timetable",
      replacingCourse: null,
    },
    variantsCache: new Map(),
    activeVariantByRank: {},
    solveSeq: 0,
    loginMode: "credentials",
    landingLoginMode: "credentials",
    quickRefreshCodes: [],
    activeScanOnlyCodes: [],
    tkbOnlyScan: false,
    activeScanTkbOnly: false,
    scanPollTimer: null,
    scanEventSource: null,
    scanPollInFlight: false,
    scanPollErrors: 0,
    scanRunToken: 0,
    handledDoneScanToken: 0,
    scanInlineMode: false,
    lastScanPartialFailed: [],
    sessionKeepAliveTimer: null,
    lastSessionPingAt: 0,
    isPingingSession: false,
    solveDebounceTimer: null,
    isSolving: false,
    workspaceEpoch: 0,
    workspaceVersion: null,
    pendingSolve: null,
    activeModal: null,
    modalTrigger: null,
    catalogPrograms: null,
    catalogLoading: false,
    catalogFacultyId: "ALL",
    catalogQuery: "",
    catalogMajorKey: null,
    catalogSemesterTouched: false,
    catalogUpdatesResult: null,
    catalogUpdatesChecking: false,
    catalogUpdatesError: null,
    catalogUpdatesFetchingKeys: new Set(),
    tctdModal: {
      mode: "recommended",
      query: "",
      faculty: "",
      includeIneligible: false,
      activeCombo: "",
      items: [],
      faculties: [],
      audit: null,
      quickPicks: [],
      customCodeCandidate: null,
      totalMatched: 0,
      isQlcnStudent: false,
      programKnown: false,
      isDemo: false,
      hasLiveSession: false,
      loading: false,
      submitting: false,
      error: "",
      selected: new Map(),
      debounceTimer: null,
      reqSeq: 0,
    },
    smartProfileDismissed: false,
    smartProfileWorkspaceKey: null,
    hasCurrentTkb: false,
    currentTkbCount: 0,
    activeTerm: "",
    googleClientId: "",
    dkmhGoogleUrl: "",
    examSchedule: null,
    calExport: {
      source: "current_tkb",
      planScope: "current_week",
      pasteExpanded: false,
      colorMode: "rainbow",
      previewView: "grid",
      userEditedName: false,
      userEditedSemester: false,
      userEditedDkmhStart: false,
      userEditedDkmhEnd: false,
      preview: null,
      previewKey: "",
      loading: false,
      pushing: false,
      previewTimer: null,
      gsiLoadPromise: null,
      pushedCalendars: {},
    },
    gpa: {
      initializedKey: null,
      dataFingerprint: null,
      calcMode: "components",
      compactCards: false,
      expandedCardIds: new Set(),
      targetCumGpa4: 3.2,
      activeCourses: [],
      retakeSelections: {},
      showBRetakes: false,
      auditFilter: "all",
      programPickerOpen: false,
      programPickerSaving: false,
      programPickerFacultyId: "ALL",
      programPickerQuery: "",
      programPickerMajorKey: null,
      nextId: 1,
    },
  };

  const $ = (id) => document.getElementById(id);

  function getRuntimeDomById(id) {
    return $(id);
  }

  function getRuntimeScheduleState() {
    return state;
  }

  function isCascadeSkipped() {
    return Boolean(state.skipNextCascade);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function foldVi(str) {
    return String(str ?? "")
      .toLowerCase()
      .replaceAll("đ", "d")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "");
  }

  const VI_DIACRITIC_RE =
    /[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]/i;

  function splitUnicodeWords(text) {
    return String(text ?? "")
      .normalize("NFC")
      .toLowerCase()
      .split(/[^\p{L}\p{N}]+/u)
      .filter(Boolean);
  }

  function matchesCourseSearch(rawQuery, item) {
    const qNorm = String(rawQuery ?? "").trim().normalize("NFC").toLowerCase();
    if (!qNorm) return 1;
    const tokens = qNorm.split(/\s+/).filter(Boolean);
    if (!tokens.length) return 1;

    const code = String(item?.code ?? "").trim().normalize("NFC").toLowerCase();
    const nameRaw = String(item?.name ?? "").trim().normalize("NFC").toLowerCase();
    const nameFold = foldVi(nameRaw);
    const nameWords = splitUnicodeWords(nameRaw);
    const nameWordsFold = nameWords.map((w) => foldVi(w));
    const extraRaw = String(item?.extra ?? "").trim().normalize("NFC").toLowerCase();
    const extraFold = extraRaw ? foldVi(extraRaw) : "";
    const extraParts = extraFold ? extraFold.split(/\s+/).filter(Boolean) : [];
    const extraWords = extraRaw ? splitUnicodeWords(extraRaw) : [];
    const extraWordsFold = extraWords.length ? extraWords.map((w) => foldVi(w)) : [];

    let totalScore = 0;
    for (const tok of tokens) {
      const tokFold = foldVi(tok);
      const hasDiacritic = VI_DIACRITIC_RE.test(tok);
      let tokScore = 0;

      if (!hasDiacritic && code) {
        if (code === tokFold) tokScore = Math.max(tokScore, 120);
        else if (code.startsWith(tokFold)) tokScore = Math.max(tokScore, 95);
        else if (code.includes(tokFold)) tokScore = Math.max(tokScore, 75);
      }

      if (hasDiacritic) {
        if (nameWords[0]?.startsWith(tok)) {
          tokScore = Math.max(tokScore, 85);
        } else if (nameWords.some((w) => w.startsWith(tok))) {
          tokScore = Math.max(tokScore, 60);
        }
        if (extraRaw) {
          if (extraWords.some((w) => w.startsWith(tok))) {
            tokScore = Math.max(tokScore, 55);
          } else if (extraRaw.includes(tok)) {
            tokScore = Math.max(tokScore, 50);
          }
        }
      } else {
        if (nameWordsFold[0]?.startsWith(tokFold)) {
          tokScore = Math.max(tokScore, 80);
        } else if (nameWordsFold.some((w) => w.startsWith(tokFold))) {
          tokScore = Math.max(tokScore, 55);
        }
        if (extraFold) {
          if (extraParts.some((p) => p === tokFold)) {
            tokScore = Math.max(tokScore, 90);
          } else if (
            extraParts.some((p) => p.startsWith(tokFold)) ||
            extraWordsFold.some((w) => w.startsWith(tokFold))
          ) {
            tokScore = Math.max(tokScore, 70);
          } else if (extraFold.includes(tokFold)) {
            tokScore = Math.max(tokScore, 50);
          }
        }
      }

      if (tokScore === 0) return 0;
      totalScore += tokScore;
    }

    if (tokens.length > 1) {
      const qHasDiac = VI_DIACRITIC_RE.test(qNorm);
      if (qHasDiac ? nameRaw.startsWith(qNorm) : nameFold.startsWith(foldVi(qNorm))) {
        totalScore += 40;
      } else if (qHasDiac ? nameRaw.includes(qNorm) : nameFold.includes(foldVi(qNorm))) {
        totalScore += 20;
      }
    }
    return totalScore;
  }

  const EXCLUDED_CATEGORY_ORDER = [
    "user_hidden",
    "time_conflict",
    "filtered",
    "no_section",
    "prereq_gate",
    "active",
    "completed",
    "grad_cond",
  ];

  const FORCE_INCLUDABLE_EXCLUDED_CATS = new Set(["completed", "prereq_gate", "filtered"]);

  function parseExtraCourseCodesInput(raw) {
    const items = Array.isArray(raw) ? raw : String(raw || "").split(/[\s,;]+/);
    const out = [];
    const seen = new Set();
    for (const item of items) {
      const code = String(item || "").trim().toUpperCase();
      const valid =
        typeof isValidCourseCode === "function"
          ? isValidCourseCode(code)
          : /^[A-Z]{2}\d{3}[A-Z0-9]$/.test(code);
      if (valid && !seen.has(code)) {
        seen.add(code);
        out.push(code);
        if (out.length >= 20) break;
      }
    }
    return out;
  }

  const EXCLUDED_CATEGORY_LABELS = {
    all: "Tất cả",
    user_hidden: "Đã ẩn bởi bạn",
    time_conflict: "Trùng lịch / Giờ bận",
    filtered: "Bộ lọc hiện tại",
    no_section: "Không mở / Full",
    prereq_gate: "Tiên quyết / TCTL",
    active: "Đang học",
    completed: "Đã đạt / Xong",
    grad_cond: "Điều kiện TN",
  };

  function inferExcludedCategory(item) {
    const rawCat = String(item?.category || "").trim();
    if (EXCLUDED_CATEGORY_ORDER.includes(rawCat)) return rawCat;
    const code = String(item?.code || "").trim();
    if (code && state.excludedCodes.has(code)) return "user_hidden";
    const r = foldVi(item?.reason || "");
    if (r.includes("lua chon cua ban") || r.includes("da loai tru")) return "user_hidden";
    if (r.includes("dang hoc")) return "active";
    if (
      r.includes("da dat") ||
      r.includes("da qua") ||
      r.includes("da hoan thanh") ||
      r.includes("da du")
    ) {
      return "completed";
    }
    if (
      r.includes("tien quyet") ||
      r.includes("tctl") ||
      r.includes("tin chi tich luy") ||
      r.includes("bac sv") ||
      r.includes("sv_n")
    ) {
      return "prereq_gate";
    }
    if (
      r.includes("khong mo lop") ||
      r.includes("khong co lop") ||
      r.includes("du si so") ||
      r.includes("full")
    ) {
      return "no_section";
    }
    if (r.includes("tot nghiep") || r.includes("cong tac xa hoi") || r.includes("sinh hoat")) {
      return "grad_cond";
    }
    if (r.includes("trung gio") || r.includes("trung lich")) {
      return "time_conflict";
    }
    return "filtered";
  }

  function formatYearVi(level) {
    const map = { SV_N1: "Năm 1", SV_N2: "Năm 2", SV_N3: "Năm 3", SV_N4: "Năm 4" };
    return map[level] || level || "SV";
  }

  function friendlyWorkload(w) {
    if (w <= 1) return "Rất nhẹ";
    if (w === 2) return "Nhẹ";
    if (w === 3) return "Vừa sức";
    if (w === 4) return "Khá nặng";
    return "Nặng";
  }

  /* ---- Toast Notifications ---- */
  function dismissToastEl(toast) {
    if (!toast || !toast.isConnected || toast.dataset.leaving === "1") return;
    toast.dataset.leaving = "1";
    if (prefersReducedMotion()) {
      toast.remove();
      return;
    }
    toast.classList.add("is-leaving");
    const finalize = () => {
      if (toast.isConnected) toast.remove();
    };
    toast.addEventListener("transitionend", finalize, { once: true });
    setTimeout(finalize, 180);
  }

  function showToast(message, type = "info") {
    const region = $("toastRegion");
    if (!region) return;
    if (type === "error") {
      const existing = Array.from(region.querySelectorAll(".toast.is-error:not(.is-leaving) span")).some(
        (el) => el.textContent === String(message)
      );
      if (existing) return;
    } else {
      region.querySelectorAll(".toast:not(.is-error)").forEach((el) => dismissToastEl(el));
    }
    const toast = document.createElement("div");
    const toneCls = type === "error" ? "is-error" : type === "warn" ? "is-warn" : "";
    toast.className = `toast ${toneCls}`.trim();
    toast.innerHTML = `<span>${escapeHtml(message)}</span><button type="button" class="toast-close" aria-label="Đóng">×</button>`;
    toast.querySelector(".toast-close")?.addEventListener("click", () => dismissToastEl(toast));
    region.appendChild(toast);
    if (type === "error" && state.scanScreenMode !== "error") {
      sfx()?.playError();
    }
    if (type !== "error") {
      setTimeout(() => {
        dismissToastEl(toast);
      }, 2200);
    }
  }

  /* ---- URL Hash Sync ---- */
  function extractShareCodeFromUrl() {
    const rawHash = (window.location.hash || "").replace(/^#/, "");
    if (rawHash) {
      const m = rawHash.match(/(?:^|&)share=([^&]+)/i);
      if (m && m[1]) {
        try {
          return decodeURIComponent(m[1]).trim();
        } catch {
          return m[1].trim();
        }
      }
    }
    const rawSearch = (window.location.search || "").replace(/^\?/, "");
    if (rawSearch) {
      const sp = new URLSearchParams(rawSearch);
      const qVal = sp.get("share");
      if (qVal && qVal.trim()) return qVal.trim();
    }
    return "";
  }

  function clearShareHashFromUrl() {
    const rawHash = (window.location.hash || "").replace(/^#/, "");
    const rawSearch = (window.location.search || "").replace(/^\?/, "");
    let nextSearch = window.location.search || "";
    if (rawSearch && /(?:^|&)share=/i.test(rawSearch)) {
      const sp = new URLSearchParams(rawSearch);
      sp.delete("share");
      nextSearch = sp.toString() ? `?${sp.toString()}` : "";
    }
    let nextHash = window.location.hash || "";
    if (rawHash && /(?:^|&)share=/i.test(rawHash)) {
      const hp = new URLSearchParams(rawHash);
      hp.delete("share");
      nextHash = hp.toString() ? `#${hp.toString()}` : "";
    }
    const nextUrl = `${window.location.pathname}${nextSearch}${nextHash}`;
    if (nextUrl !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
      history.replaceState(null, "", nextUrl);
    }
  }

  function syncUrlHash() {
    if (!state.hasWorkspace) return;
    if (extractShareCodeFromUrl()) return;
    const params = new URLSearchParams();
    if (state.stageView !== "calendar") params.set("view", state.stageView);
    if (state.selectedRank > 1) params.set("rank", String(state.selectedRank));
    if (state.creditFilter !== "ALL") params.set("tc", state.creditFilter);
    if (state.clusterQuery.trim()) params.set("q", state.clusterQuery.trim());
    const nextHash = params.toString() ? `#${params.toString()}` : "";
    const curHash = window.location.hash || "";
    if (curHash !== nextHash) {
      history.replaceState(null, "", nextHash || window.location.pathname + window.location.search);
    }
  }

  function applyHashToState() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) return;
    const params = new URLSearchParams(raw);
    if (params.has("share") && !params.has("view") && !params.has("rank") && !params.has("tc") && !params.has("q")) {
      return;
    }
    const view = params.get("view");
    state.stageView =
      view && ["calendar", "steps", "excluded", "roadmap", "gpa", "bkalendar"].includes(view)
        ? view
        : "calendar";
    if (!["gpa", "bkalendar"].includes(state.stageView)) {
      state.lastPlannerView = state.stageView;
    }
    if (state.stageView === "gpa") state.mobileTab = "gpa";
    else if (state.stageView === "bkalendar") state.mobileTab = "bkalendar";
    else if (state.stageView === "steps") state.mobileTab = "steps";
    else if (state.stageView === "excluded") state.mobileTab = "excluded";
    else if (state.stageView === "roadmap") state.mobileTab = "roadmap";
    else if (state.mobileTab === "gpa" || state.mobileTab === "bkalendar" || state.mobileTab === "excluded" || state.mobileTab === "roadmap") state.mobileTab = "calendar";
    const rank = Number(params.get("rank") || "1");
    if (Number.isFinite(rank) && rank >= 1) state.selectedRank = rank;
    state.creditFilter = params.get("tc") || "ALL";
    state.clusterQuery = params.get("q") || "";
    if ($("inpClusterSearch")) $("inpClusterSearch").value = state.clusterQuery;
  }

  /* ---- Client Error Recovery, Reconnect & Storage Health ---- */
  const RECONNECT_BACKOFF_MS = [2000, 4000, 8000, 15000];
  let appErrorOverlayDepth = 0;
  let appErrorOverlayOpen = false;

  const errRecovery = {
    connState: "",
    connectionLost: false,
    bootFailed: false,
    initialShareHandled: false,
    initialShareCode: "",
    healthReconnectTimer: null,
    healthProbeInFlight: false,
    healthProbeAbort: null,
    healthBackoffIndex: 0,
    recoveredHideTimer: null,
    liveAnnounceTimer: null,
    liveClearTimer: null,
    overlayDismissible: false,
    overlayTriggerEl: null,
    overlayInertSiblings: [],
    pendingResetScope: "corrupt",
    corruptStorageKeys: [],
  };

  function isLocalLoopbackHost() {
    const host = String(window.location?.hostname || "").toLowerCase();
    return host === "127.0.0.1" || host === "localhost" || host === "::1" || host === "[::1]";
  }

  function announceStatus(message, { urgent = false } = {}) {
    const region = $("appLiveRegion");
    const text = String(message || "").trim();
    if (!region || !text) return;
    if (errRecovery.liveAnnounceTimer) {
      clearTimeout(errRecovery.liveAnnounceTimer);
      errRecovery.liveAnnounceTimer = null;
    }
    if (errRecovery.liveClearTimer) {
      clearTimeout(errRecovery.liveClearTimer);
      errRecovery.liveClearTimer = null;
    }
    region.setAttribute("role", urgent ? "alert" : "status");
    region.setAttribute("aria-live", urgent ? "assertive" : "polite");
    region.textContent = "";
    errRecovery.liveAnnounceTimer = setTimeout(() => {
      errRecovery.liveAnnounceTimer = null;
      region.textContent = text;
      errRecovery.liveClearTimer = setTimeout(() => {
        errRecovery.liveClearTimer = null;
        region.textContent = "";
      }, 4500);
    }, 45);
  }

  function parseRetryAfterSeconds(res, data) {
    const bodyVal = Number(data?.retry_after ?? data?.retry_after_s);
    if (Number.isFinite(bodyVal) && bodyVal > 0) {
      return Math.ceil(bodyVal);
    }
    const rawHeader = res?.headers?.get?.("Retry-After");
    if (!rawHeader) return null;
    const trimmed = String(rawHeader).trim();
    if (/^\d+$/.test(trimmed)) {
      const secs = Number(trimmed);
      return secs > 0 ? secs : null;
    }
    const parsedMs = Date.parse(trimmed);
    if (Number.isFinite(parsedMs)) {
      const diff = Math.ceil((parsedMs - Date.now()) / 1000);
      return diff > 0 ? diff : null;
    }
    return null;
  }

  function buildDisconnectMessage(mode, retryAfter = null) {
    if (mode === "offline") {
      return "Thiết bị đang ngoại tuyến. Các thay đổi cục bộ vẫn được giữ nguyên — kết nối sẽ tự khôi phục khi có mạng.";
    }
    if (mode === "maintenance") {
      return retryAfter
        ? `Máy chủ BK Plan đang bảo trì tạm thời (dự kiến khoảng ${retryAfter} giây). Hệ thống sẽ tự kiểm tra lại.`
        : "Máy chủ BK Plan đang bảo trì tạm thời. Hệ thống sẽ tự kiểm tra lại sau giây lát.";
    }
    if (isLocalLoopbackHost()) {
      return "Không kết nối được tới máy chủ BK Plan cục bộ (127.0.0.1). Có thể cửa sổ ứng dụng trên máy đã đóng — hãy mở lại BK Plan rồi thử kết nối lại.";
    }
    return "Không kết nối được tới máy chủ BK Plan. Đường truyền mạng có thể vừa gián đoạn — hệ thống đang tự thử kết nối lại.";
  }

  function inspectCorruptStorageKeys() {
    const corrupt = [];
    let len = 0;
    try {
      len = localStorage.length;
    } catch {
      return corrupt;
    }
    const isPlainObj = (val) => Boolean(val && typeof val === "object" && !Array.isArray(val));
    const checkKey = (key) => {
      let raw = null;
      try {
        raw = localStorage.getItem(key);
      } catch {
        return;
      }
      if (raw == null || raw === "") return;
      let parsed = null;
      try {
        parsed = JSON.parse(raw);
      } catch {
        corrupt.push(key);
        return;
      }
      if (key === CUSTOM_THEME_STORAGE_KEY) {
        const cv = isPlainObj(parsed) ? String(parsed.canvas || "").trim() : "";
        const ac = isPlainObj(parsed) ? String(parsed.accent || "").trim() : "";
        if (!HEX6_RE.test(cv) || !HEX6_RE.test(ac)) {
          corrupt.push(key);
        }
      } else if (key === CUSTOM_BLOCKS_STORAGE_KEY) {
        if (!Array.isArray(parsed)) {
          corrupt.push(key);
        }
      } else if (key.startsWith("hcmut_gpa_studio_v1_") || key.startsWith("hcmut_d2_checks::")) {
        if (!isPlainObj(parsed)) {
          corrupt.push(key);
        }
      }
    };

    const keys = [];
    for (let i = 0; i < len; i += 1) {
      try {
        const k = localStorage.key(i);
        if (k) keys.push(k);
      } catch {
        // Ignore storage read errors.
      }
    }
    for (const k of keys) {
      if (
        k === CUSTOM_THEME_STORAGE_KEY ||
        k === CUSTOM_BLOCKS_STORAGE_KEY ||
        k.startsWith("hcmut_gpa_studio_v1_") ||
        k.startsWith("hcmut_d2_checks::")
      ) {
        checkKey(k);
      }
    }
    return corrupt;
  }

  const CONN_STATE_META = Object.freeze({
    offline: {
      badge: "Ngoại tuyến",
      urgent: true,
      retryLabel: "Thử kết nối lại",
      showRetry: true,
      showDismiss: true,
    },
    disconnected: {
      badge: "Mất kết nối",
      urgent: true,
      retryLabel: "Thử kết nối lại",
      showRetry: true,
      showDismiss: true,
    },
    reconnecting: {
      badge: "Đang kết nối lại",
      urgent: false,
      retryLabel: "Đang kiểm tra...",
      showRetry: true,
      showDismiss: false,
    },
    maintenance: {
      badge: "Đang bảo trì",
      urgent: false,
      retryLabel: "Thử kết nối lại",
      showRetry: true,
      showDismiss: true,
    },
    session_stale: {
      badge: "Phiên cũ",
      urgent: true,
      retryLabel: "Tải lại trang",
      showRetry: true,
      showDismiss: false,
    },
    storage_corrupt: {
      badge: "Dữ liệu cục bộ lỗi",
      urgent: false,
      retryLabel: "Dọn dữ liệu lỗi",
      showRetry: true,
      showDismiss: true,
    },
    recovered: {
      badge: "Đã kết nối lại",
      urgent: false,
      retryLabel: "",
      showRetry: false,
      showDismiss: true,
    },
  });

  function setConnectionBarState(mode, { text = "", retryAfter = null, announce = true } = {}) {
    const bar = $("connectionStatusBar");
    const badgeEl = $("connectionStatusBadge");
    const textEl = $("connectionStatusText");
    const retryBtn = $("btnConnectionRetry");
    const dismissBtn = $("btnConnectionDismiss");
    if (!bar) return;

    if (errRecovery.recoveredHideTimer) {
      clearTimeout(errRecovery.recoveredHideTimer);
      errRecovery.recoveredHideTimer = null;
    }

    const wasHidden = bar.hidden;
    errRecovery.connState = mode;

    const meta = CONN_STATE_META[mode] || CONN_STATE_META.disconnected;
    const finalText = text || buildDisconnectMessage(mode, retryAfter);

    bar.dataset.connState = mode;
    bar.setAttribute("role", meta.urgent ? "alert" : "status");
    bar.setAttribute("aria-live", meta.urgent ? "assertive" : "polite");
    if (badgeEl) badgeEl.textContent = meta.badge;
    if (textEl) textEl.textContent = finalText;
    if (retryBtn) {
      const isActionBypassProbe = mode === "session_stale" || mode === "storage_corrupt";
      retryBtn.hidden = !meta.showRetry;
      retryBtn.disabled = mode === "reconnecting" || (errRecovery.healthProbeInFlight && !isActionBypassProbe);
      if (meta.showRetry) {
        retryBtn.textContent =
          errRecovery.healthProbeInFlight && !isActionBypassProbe ? "Đang kiểm tra..." : meta.retryLabel;
      }
    }
    if (dismissBtn) {
      dismissBtn.hidden = !meta.showDismiss;
    }

    bar.hidden = false;

    if (announce && wasHidden) {
      announceStatus(`${meta.badge}. ${finalText}`, { urgent: meta.urgent });
    }

    if (mode === "recovered") {
      errRecovery.recoveredHideTimer = setTimeout(() => {
        errRecovery.recoveredHideTimer = null;
        if (errRecovery.connState === "recovered") {
          hideConnectionBar();
        }
      }, 2500);
    }
  }

  function hideConnectionBar() {
    const bar = $("connectionStatusBar");
    if (errRecovery.recoveredHideTimer) {
      clearTimeout(errRecovery.recoveredHideTimer);
      errRecovery.recoveredHideTimer = null;
    }
    if (bar) {
      bar.hidden = true;
      bar.dataset.connState = "";
    }
    errRecovery.connState = "";
  }

  function stopHealthReconnectLoop() {
    if (errRecovery.healthReconnectTimer) {
      clearTimeout(errRecovery.healthReconnectTimer);
      errRecovery.healthReconnectTimer = null;
    }
    if (errRecovery.healthProbeAbort) {
      try {
        errRecovery.healthProbeAbort.abort();
      } catch {
        // Ignore abort errors.
      }
      errRecovery.healthProbeAbort = null;
    }
  }

  function scheduleNextHealthProbe(overrideDelayMs = null) {
    if (errRecovery.healthReconnectTimer) {
      clearTimeout(errRecovery.healthReconnectTimer);
      errRecovery.healthReconnectTimer = null;
    }
    if (document.hidden || (!errRecovery.connectionLost && !errRecovery.bootFailed)) {
      return;
    }
    const idx = Math.max(0, Math.min(errRecovery.healthBackoffIndex, RECONNECT_BACKOFF_MS.length - 1));
    const delay = overrideDelayMs != null ? Math.max(1000, Number(overrideDelayMs)) : RECONNECT_BACKOFF_MS[idx];
    errRecovery.healthReconnectTimer = setTimeout(() => {
      errRecovery.healthReconnectTimer = null;
      probeServerHealth({ manual: false });
    }, delay);
  }

  function syncRetryButtonsBusy(busy) {
    const barBtn = $("btnConnectionRetry");
    if (
      barBtn &&
      !barBtn.hidden &&
      errRecovery.connState !== "session_stale" &&
      errRecovery.connState !== "storage_corrupt"
    ) {
      barBtn.disabled = busy;
      barBtn.textContent = busy ? "Đang kiểm tra..." : "Thử kết nối lại";
    }
    const ovBtn = $("btnAppErrorRetry");
    if (ovBtn && !ovBtn.hidden) {
      ovBtn.disabled = busy;
      ovBtn.textContent = busy ? "Đang kiểm tra..." : "Thử kết nối lại";
    }
  }

  function markConnectionRecoveredIfNeeded() {
    if (!errRecovery.connectionLost) return;
    errRecovery.connectionLost = false;
    errRecovery.healthBackoffIndex = 0;
    stopHealthReconnectLoop();
    if (errRecovery.connState !== "session_stale") {
      setConnectionBarState("recovered", {
        text: "Đã khôi phục kết nối với máy chủ BK Plan.",
      });
    }
  }

  function reportConnectionLost({ reason = "disconnected", detail = "", retryAfter = null } = {}) {
    if (errRecovery.connState === "session_stale" && reason !== "maintenance") {
      return;
    }
    errRecovery.connectionLost = true;
    const mode =
      reason === "maintenance"
        ? "maintenance"
        : reason === "offline" || navigator.onLine === false
          ? "offline"
          : "disconnected";
    setConnectionBarState(mode, {
      text: detail || buildDisconnectMessage(mode, retryAfter),
      retryAfter,
    });
    if (mode !== "offline" && !errRecovery.healthProbeInFlight && !errRecovery.healthReconnectTimer) {
      const initialDelay =
        mode === "maintenance" && retryAfter ? Math.min(retryAfter * 1000, 15000) : null;
      scheduleNextHealthProbe(initialDelay);
    }
  }

  function reportSessionStale(message = CSRF_RELOAD_MESSAGE) {
    setConnectionBarState("session_stale", {
      text: `${message} Các khối lịch cá nhân đã lưu cục bộ vẫn được giữ nguyên.`,
    });
  }

  async function probeServerHealth({ manual = false } = {}) {
    if (errRecovery.healthProbeInFlight) return false;
    if (!manual && document.hidden) return false;
    if (errRecovery.healthReconnectTimer) {
      clearTimeout(errRecovery.healthReconnectTimer);
      errRecovery.healthReconnectTimer = null;
    }

    errRecovery.healthProbeInFlight = true;
    syncRetryButtonsBusy(true);
    if (manual && errRecovery.connState && errRecovery.connState !== "session_stale") {
      setConnectionBarState("reconnecting", {
        text: "Đang kiểm tra kết nối tới máy chủ BK Plan...",
        announce: true,
      });
    }

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    errRecovery.healthProbeAbort = controller;
    let abortedByTimeout = false;
    const timeoutId = controller
      ? setTimeout(() => {
          abortedByTimeout = true;
          try {
            controller.abort();
          } catch {
            // Ignore abort errors.
          }
        }, 6000)
      : null;

    let ok = false;
    let inMaintenance = false;
    let retryAfter = null;
    let externallyAborted = false;
    try {
      const res = await fetch("/health", {
        cache: "no-store",
        signal: controller ? controller.signal : undefined,
      });
      let data = {};
      try {
        data = await res.json();
      } catch {
        data = {};
      }
      if (res.ok) {
        if (data && data.maintenance === true) {
          inMaintenance = true;
          retryAfter = parseRetryAfterSeconds(res, data);
        } else {
          ok = true;
        }
      } else if (res.status === 503) {
        inMaintenance = true;
        retryAfter = parseRetryAfterSeconds(res, data);
      }
    } catch {
      if (controller && controller.signal?.aborted && !abortedByTimeout) {
        externallyAborted = true;
      }
      ok = false;
    } finally {
      if (timeoutId) clearTimeout(timeoutId);
      if (errRecovery.healthProbeAbort === controller) {
        errRecovery.healthProbeAbort = null;
      }
      errRecovery.healthProbeInFlight = false;
      syncRetryButtonsBusy(false);
    }

    if (externallyAborted) {
      return false;
    }

    if (ok) {
      stopHealthReconnectLoop();
      const prevBackoff = errRecovery.healthBackoffIndex;

      if (errRecovery.bootFailed) {
        try {
          await refreshState();
          errRecovery.bootFailed = false;
          errRecovery.connectionLost = false;
          errRecovery.healthBackoffIndex = 0;
          hideAppErrorOverlay(false);
          runPostBootTasks();
          startMybkMonitorStream();
          setConnectionBarState("recovered", {
            text: "Đã kết nối lại và tải xong dữ liệu BK Plan.",
          });
          return true;
        } catch (bootErr) {
          errRecovery.bootFailed = true;
          errRecovery.connectionLost = true;
          errRecovery.healthBackoffIndex = Math.min(
            prevBackoff + 1,
            RECONNECT_BACKOFF_MS.length - 1
          );
          if (bootErr?.status === 503 && bootErr?.code === "MAINTENANCE") {
            setConnectionBarState("maintenance", { retryAfter: bootErr.retryAfter });
          } else {
            setConnectionBarState("disconnected", { text: bootErr?.message || "" });
          }
          scheduleNextHealthProbe();
          return false;
        }
      }

      errRecovery.healthBackoffIndex = 0;
      errRecovery.connectionLost = false;

      if (typeof ensureMybkMonitorStreamRunning === "function") {
        ensureMybkMonitorStreamRunning();
      }
      if (errRecovery.connState !== "session_stale") {
        setConnectionBarState("recovered", {
          text: "Đã khôi phục kết nối với máy chủ BK Plan.",
        });
      }
      return true;
    }

    errRecovery.connectionLost = true;
    errRecovery.healthBackoffIndex = Math.min(
      errRecovery.healthBackoffIndex + 1,
      RECONNECT_BACKOFF_MS.length - 1
    );
    if (inMaintenance) {
      setConnectionBarState("maintenance", { retryAfter });
    } else {
      const nextMode = navigator.onLine === false ? "offline" : "disconnected";
      setConnectionBarState(nextMode, { announce: manual });
    }
    if (errRecovery.bootFailed && appErrorOverlayOpen) {
      const overlayMode = inMaintenance ? "maintenance" : navigator.onLine === false ? "offline" : "disconnected";
      const overlayDesc = buildDisconnectMessage(overlayMode, retryAfter);
      if ($("appErrorBadge")) {
        $("appErrorBadge").textContent = inMaintenance
          ? "Đang bảo trì"
          : navigator.onLine === false
            ? "Ngoại tuyến"
            : "Mất kết nối máy chủ";
      }
      if ($("appErrorDesc")) $("appErrorDesc").textContent = overlayDesc;
      if ($("appErrorOverlay")) {
        $("appErrorOverlay").dataset.errorKind = inMaintenance ? "maintenance" : "boot";
      }
      if (manual) {
        announceStatus(`Chưa kết nối lại được. ${overlayDesc}`, { urgent: false });
      }
    }
    if (navigator.onLine !== false || inMaintenance) {
      scheduleNextHealthProbe(inMaintenance && retryAfter ? Math.min(retryAfter * 1000, 15000) : null);
    }
    return false;
  }

  function setAppShellSiblingsInert(active) {
    const shell = document.querySelector(".app-shell");
    if (!shell) return;
    if (active) {
      if (errRecovery.overlayInertSiblings.length) return;
      const overlay = $("appErrorOverlay");
      const liveRegion = $("appLiveRegion");
      const marked = [];
      for (const child of Array.from(shell.children)) {
        if (child === overlay || child === liveRegion) continue;
        if (!child.inert) {
          child.inert = true;
          marked.push(child);
        }
      }
      errRecovery.overlayInertSiblings = marked;
    } else {
      for (const child of errRecovery.overlayInertSiblings) {
        child.inert = false;
      }
      errRecovery.overlayInertSiblings = [];
    }
  }

  function hideStorageResetConfirm(restoreFocusToBtn = false) {
    const confirmBox = $("appErrorResetConfirm");
    if (confirmBox) confirmBox.hidden = true;
    if (restoreFocusToBtn) {
      const btn = $("btnAppErrorResetStorage");
      if (btn && !btn.hidden) btn.focus();
    }
  }

  function openStorageResetConfirm() {
    const confirmBox = $("appErrorResetConfirm");
    const confirmText = $("appErrorResetConfirmText");
    const keepBtn = $("btnAppErrorResetKeep");
    const confirmBtn = $("btnAppErrorResetConfirm");
    if (!confirmBox || !confirmText || !confirmBtn) return;

    const corrupt = inspectCorruptStorageKeys();
    errRecovery.corruptStorageKeys = corrupt;
    if (errRecovery.pendingResetScope === "corrupt" && corrupt.length > 0) {
      const keyPreview = corrupt.slice(0, 4).join(", ") + (corrupt.length > 4 ? ` (+${corrupt.length - 4})` : "");
      confirmText.textContent = `Thao tác này chỉ xóa ${corrupt.length} khóa cấu hình bị lỗi (${keyPreview}) và giữ nguyên mọi dữ liệu hợp lệ khác. Bạn không thể hoàn tác khóa đã lỗi.`;
      confirmBtn.textContent = "Xóa khóa bị lỗi";
    } else {
      confirmText.textContent =
        "Thao tác này chỉ xóa cấu hình giao diện và khối tự tạo lưu cục bộ (bkplan_*), không ảnh hưởng dữ liệu trên MyBK. Bạn có muốn tiếp tục?";
      confirmBtn.textContent = "Xóa cấu hình bkplan_*";
    }
    confirmBox.hidden = false;
    if (keepBtn && typeof keepBtn.focus === "function") {
      keepBtn.focus();
    }
  }

  function executeScopedStorageReset() {
    const corrupt = inspectCorruptStorageKeys();
    let removed = 0;
    try {
      if (errRecovery.pendingResetScope === "corrupt" && corrupt.length > 0) {
        for (const k of corrupt) {
          localStorage.removeItem(k);
          removed += 1;
        }
      } else {
        const toRemove = [];
        for (let i = 0; i < localStorage.length; i += 1) {
          const k = localStorage.key(i);
          if (k && k.startsWith("bkplan_")) toRemove.push(k);
        }
        for (const k of toRemove) {
          localStorage.removeItem(k);
          removed += 1;
        }
      }
    } catch {
      showToast("Trình duyệt không cho phép xóa bộ nhớ cục bộ trong chế độ hiện tại.", "error");
      return;
    }

    hideStorageResetConfirm(false);
    errRecovery.corruptStorageKeys = inspectCorruptStorageKeys();

    if (errRecovery.pendingResetScope === "corrupt" && !errRecovery.bootFailed) {
      if (errRecovery.connState === "storage_corrupt") {
        hideConnectionBar();
      }
      hideAppErrorOverlay(true);
      const msg =
        removed > 0
          ? `Đã xóa ${removed} khóa cấu hình bị lỗi. Dữ liệu hợp lệ khác vẫn được giữ nguyên.`
          : "Không còn khóa dữ liệu cục bộ bị lỗi.";
      showToast(msg, "info");
      announceStatus(msg);
      return;
    }

    window.location.reload();
  }

  function showAppErrorOverlay({
    kind = "runtime",
    badge = "Sự cố ứng dụng",
    title = "Không thể tiếp tục thao tác trên BK Plan",
    desc = "Đã xảy ra lỗi ngoài dự kiến. Dữ liệu đã lưu cục bộ vẫn được giữ nguyên — hãy tải lại trang để tiếp tục.",
    detail = "",
    showRetry = false,
    showReload = true,
    showResetStorage = false,
    resetScope = "corrupt",
    dismissible = false,
    force = false,
  } = {}) {
    if (appErrorOverlayDepth > 0) return;
    if (appErrorOverlayOpen && kind === "runtime" && !force) return;

    appErrorOverlayDepth += 1;
    try {
      const overlay = $("appErrorOverlay");
      if (!overlay) return;
      if (!overlay.hidden && overlay.dataset.errorKind === "asset") return;

      if (!appErrorOverlayOpen) {
        errRecovery.overlayTriggerEl = document.activeElement;
      }
      errRecovery.overlayDismissible = Boolean(dismissible);
      errRecovery.pendingResetScope = resetScope === "bkplan_all" ? "bkplan_all" : "corrupt";

      overlay.dataset.errorKind = kind;
      if ($("appErrorBadge")) $("appErrorBadge").textContent = String(badge || "Sự cố ứng dụng");
      if ($("appErrorTitle")) $("appErrorTitle").textContent = String(title || "Đã xảy ra lỗi");
      if ($("appErrorDesc")) $("appErrorDesc").textContent = String(desc || "");

      const detailEl = $("appErrorDetail");
      const cleanDetail = String(detail || "").trim().slice(0, 280);
      if (detailEl) {
        detailEl.textContent = cleanDetail;
        detailEl.hidden = !cleanDetail;
      }

      const noteEl = $("appErrorResetNote");
      const corrupt = inspectCorruptStorageKeys();
      errRecovery.corruptStorageKeys = corrupt;
      const shouldOfferReset = Boolean(showResetStorage || corrupt.length > 0);
      if (noteEl) {
        if (shouldOfferReset && corrupt.length > 0 && errRecovery.pendingResetScope === "corrupt") {
          const preview = corrupt.slice(0, 3).join(", ") + (corrupt.length > 3 ? ` (+${corrupt.length - 3})` : "");
          noteEl.textContent = `Phát hiện ${corrupt.length} khóa dữ liệu cục bộ bị hỏng định dạng (${preview}). Chỉ xóa khi bạn chọn đặt lại.`;
          noteEl.hidden = false;
        } else {
          noteEl.textContent = "";
          noteEl.hidden = true;
        }
      }

      hideStorageResetConfirm(false);

      const retryBtn = $("btnAppErrorRetry");
      const reloadBtn = $("btnAppErrorReload");
      const resetBtn = $("btnAppErrorResetStorage");
      const dismissBtn = $("btnAppErrorDismiss");

      if (retryBtn) {
        retryBtn.hidden = !showRetry;
        retryBtn.disabled = errRecovery.healthProbeInFlight;
        retryBtn.textContent = errRecovery.healthProbeInFlight ? "Đang kiểm tra..." : "Thử kết nối lại";
      }
      if (reloadBtn) reloadBtn.hidden = !showReload;
      if (resetBtn) {
        resetBtn.hidden = !shouldOfferReset;
        resetBtn.textContent =
          corrupt.length > 0 && errRecovery.pendingResetScope === "corrupt"
            ? "Đặt lại dữ liệu lỗi"
            : "Đặt lại cấu hình cục bộ";
      }
      if (dismissBtn) dismissBtn.hidden = !dismissible;

      setAppShellSiblingsInert(true);
      overlay.hidden = false;
      appErrorOverlayOpen = true;

      const focusTarget =
        (retryBtn && !retryBtn.hidden ? retryBtn : null) ||
        (reloadBtn && !reloadBtn.hidden ? reloadBtn : null) ||
        (dismissBtn && !dismissBtn.hidden ? dismissBtn : null) ||
        $("appErrorTitle");
      if (focusTarget && typeof focusTarget.focus === "function") {
        focusTarget.focus();
      }
    } finally {
      appErrorOverlayDepth -= 1;
    }
  }

  function hideAppErrorOverlay(restoreFocus = true) {
    const overlay = $("appErrorOverlay");
    if (!overlay || overlay.hidden) {
      appErrorOverlayOpen = false;
      return;
    }
    if (overlay.dataset.errorKind === "asset") return;
    hideStorageResetConfirm(false);
    overlay.hidden = true;
    appErrorOverlayOpen = false;
    errRecovery.overlayDismissible = false;
    setAppShellSiblingsInert(false);
    if (
      restoreFocus &&
      errRecovery.overlayTriggerEl &&
      errRecovery.overlayTriggerEl.isConnected &&
      typeof errRecovery.overlayTriggerEl.focus === "function"
    ) {
      errRecovery.overlayTriggerEl.focus();
    }
    errRecovery.overlayTriggerEl = null;
  }

  function openCorruptStorageDialog() {
    const corrupt = inspectCorruptStorageKeys();
    errRecovery.corruptStorageKeys = corrupt;
    if (!corrupt.length) {
      hideConnectionBar();
      showToast("Không phát hiện khóa dữ liệu cục bộ bị lỗi.", "info");
      return;
    }
    showAppErrorOverlay({
      kind: "storage",
      badge: "Dữ liệu cục bộ lỗi",
      title: "Phát hiện khóa cấu hình cục bộ bị hỏng",
      desc: "Một số dữ liệu lưu trên trình duyệt không đọc được định dạng JSON. Bạn có thể chọn xóa riêng các khóa bị lỗi hoặc giữ nguyên để tự kiểm tra.",
      showRetry: false,
      showReload: false,
      showResetStorage: true,
      resetScope: "corrupt",
      dismissible: true,
      force: true,
    });
  }

  function isBenignGlobalError(message, filename, errObj) {
    const msg = String(message || "");
    if (/ResizeObserver loop (limit exceeded|completed with undelivered notifications)/i.test(msg)) {
      return true;
    }
    if (msg === "Script error." && !filename && !errObj) {
      return true;
    }
    return false;
  }

  function createNetworkError(origErr) {
    const isOffline = navigator.onLine === false;
    const msg = buildDisconnectMessage(isOffline ? "offline" : "disconnected");
    const netErr = new Error(msg);
    netErr.isNetworkError = true;
    netErr.cause = origErr;
    reportConnectionLost({ reason: isOffline ? "offline" : "disconnected", detail: msg });
    return netErr;
  }

  function buildHttpErrorFallback(status, code, retryAfter) {
    if (status === 429) {
      return retryAfter
        ? `Bạn gửi yêu cầu quá nhanh. Vui lòng đợi ${retryAfter} giây rồi thử lại.`
        : "Bạn gửi yêu cầu quá nhanh. Vui lòng đợi giây lát rồi thử lại.";
    }
    if (status === 502 || status === 504) {
      return `Máy chủ hoặc cổng kết nối phản hồi quá chậm (HTTP ${status}). Vui lòng thử lại sau vài giây.`;
    }
    if (status === 503) {
      if (code === "MAINTENANCE") {
        return retryAfter
          ? `Máy chủ BK Plan đang bảo trì tạm thời. Vui lòng thử lại sau khoảng ${retryAfter} giây.`
          : "Máy chủ BK Plan đang bảo trì tạm thời. Vui lòng thử lại sau giây lát.";
      }
      return "Hệ thống đang tạm quá tải. Vui lòng thử lại sau vài giây.";
    }
    if (status === 413) {
      return "Dữ liệu gửi lên vượt quá giới hạn 2 MB. Hãy chọn tệp nhỏ hơn rồi thử lại.";
    }
    if (status === 401) {
      return "Phiên đăng nhập MyBK đã hết hạn. Vui lòng đăng nhập lại để tiếp tục.";
    }
    return `Máy chủ trả về lỗi HTTP ${status}. Vui lòng thử lại.`;
  }

  function createCsrfError(status = 403, code = "CSRF_INVALID") {
    showToast(CSRF_RELOAD_MESSAGE, "error");
    reportSessionStale(CSRF_RELOAD_MESSAGE);
    const csrfErr = new Error(CSRF_RELOAD_MESSAGE);
    csrfErr.status = status;
    csrfErr.code = code || "CSRF_INVALID";
    csrfErr.isSessionStale = true;
    return csrfErr;
  }

  function showRuntimeCrashOverlay(title, desc, detail) {
    showAppErrorOverlay({
      kind: "runtime",
      badge: "Lỗi thực thi",
      title,
      desc,
      detail,
      showRetry: false,
      showReload: true,
      showResetStorage: true,
      resetScope: inspectCorruptStorageKeys().length > 0 ? "corrupt" : "bkplan_all",
      dismissible: true,
    });
  }


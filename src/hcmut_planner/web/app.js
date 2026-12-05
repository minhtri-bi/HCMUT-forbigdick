/* Lịch Bách Khoa — Minimal, Calm, Calendar-First Client */

(() => {
  let csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

  const PERIOD_TIMES = {
    1: ["06:00", "06:50"],
    2: ["07:00", "07:50"],
    3: ["08:00", "08:50"],
    4: ["09:00", "09:50"],
    5: ["10:00", "10:50"],
    6: ["11:00", "11:50"],
    7: ["12:00", "12:50"],
    8: ["13:00", "13:50"],
    9: ["14:00", "14:50"],
    10: ["15:00", "15:50"],
    11: ["16:00", "16:50"],
    12: ["17:00", "17:50"],
    13: ["18:00", "18:50"],
    14: ["19:00", "19:50"],
  };

  const ROLE_NAMES = {
    d1_keep: "Đợt 1 giữ nguyên",
    d1_swap: "Đợt 1 đổi nhóm",
    focus: "Môn mới (Đợt 2)",
    retake: "Học cải thiện",
    light: "Môn nhẹ",
  };

  const QUICK_PRESETS = {
    light: {
      max_workload: 2,
      tier2_mode: "balanced",
      rank_mode: "light_load",
      min_credits: 14,
      max_credits: 16,
      forbid_same_day_switch: true,
      label: "Nhẹ nhàng (≤ mức 2 · 14–16 TC)",
    },
    balanced: {
      max_workload: 3,
      tier2_mode: "balanced",
      rank_mode: "balanced",
      min_credits: 14,
      max_credits: 18,
      forbid_same_day_switch: false,
      label: "Cân bằng (≤ mức 3 · 14–18 TC)",
    },
    gpa: {
      max_workload: 3,
      tier2_mode: "prefer_retake",
      rank_mode: "gpa_boost",
      retake_min_grade: "C+",
      min_credits: 14,
      max_credits: 18,
      forbid_same_day_switch: false,
      label: "Kéo GPA (ưu tiên cải thiện ≤ C+)",
    },
  };

  const state = {
    hasWorkspace: false,
    hasCache: false,
    hasMybkSession: false,
    forceAccountSwitch: false,
    workspaceMeta: null,
    filter: null,
    result: null,
    railMode: "plans",
    stageView: "calendar",
    mobileTab: "calendar",
    mobileDay: "ALL",
    mobileCalendarGrid: false,
    mobileFiltersOpen: false,
    publicDemo: false,
    cloudMode: false,
    allowInteractiveBrowser: true,
    creditFilter: "ALL",
    clusterQuery: "",
    candidateRoleFilter: "all",
    candidateQuery: "",
    excludedQuery: "",
    selectedRank: 1,
    pinnedCodes: new Set(),
    excludedCodes: new Set(),
    loginMode: "credentials",
    landingLoginMode: "credentials",
    quickRefreshCodes: [],
    scanPollTimer: null,
    solveDebounceTimer: null,
    isSolving: false,
    activeModal: null,
    modalTrigger: null,
  };

  const $ = (id) => document.getElementById(id);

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
  function showToast(message, type = "info") {
    const region = $("toastRegion");
    if (!region) return;
    if (type !== "error") {
      region.querySelectorAll(".toast:not(.is-error)").forEach((el) => el.remove());
    }
    const toast = document.createElement("div");
    toast.className = `toast ${type === "error" ? "is-error" : ""}`;
    toast.innerHTML = `<span>${escapeHtml(message)}</span><button type="button" class="toast-close" aria-label="Đóng">×</button>`;
    toast.querySelector(".toast-close")?.addEventListener("click", () => toast.remove());
    region.appendChild(toast);
    if (type !== "error") {
      setTimeout(() => {
        if (toast.isConnected) toast.remove();
      }, 2200);
    }
  }

  /* ---- URL Hash Sync ---- */
  function syncUrlHash() {
    if (!state.hasWorkspace) return;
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
    const view = params.get("view");
    state.stageView = view && ["calendar", "steps", "excluded"].includes(view) ? view : "calendar";
    const rank = Number(params.get("rank") || "1");
    if (Number.isFinite(rank) && rank >= 1) state.selectedRank = rank;
    state.creditFilter = params.get("tc") || "ALL";
    state.clusterQuery = params.get("q") || "";
    if ($("inpClusterSearch")) $("inpClusterSearch").value = state.clusterQuery;
  }

  /* ---- API Helpers ---- */
  async function apiGet(url) {
    const res = await fetch(url, { cache: "no-store" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function apiPost(url, payload) {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify(payload),
    });
    const contentType = res.headers.get("content-type") || "";
    if (contentType.includes("text/csv")) {
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { blob: await res.blob(), disposition: res.headers.get("content-disposition") || "" };
    }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function downloadCsvBlob(blob, fallbackName, disposition) {
    const match = /filename="([^"]+)"/.exec(disposition || "");
    const fname = match ? match[1] : fallbackName;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast(`Đã tải xuống ${fname}`);
  }

  /* ---- Populate Official HCMUT Prefix Select ---- */
  function renderPrefixOptions(selectedPrefix) {
    const sel = $("selPrefix");
    if (!sel) return;
    const avail = state.workspaceMeta?.available_prefixes || [];
    const seen = new Set();
    const opts = [];
    for (const item of avail) {
      seen.add(item.code);
      const shortLabel = String(item.label || "").replace(/\s*\([^)]*\)/g, "").trim() || item.label;
      opts.push(
        `<option value="${escapeHtml(item.code)}">Lớp ${escapeHtml(item.code)} · ${escapeHtml(shortLabel)} (${item.count})</option>`
      );
    }
    if (selectedPrefix && !seen.has(selectedPrefix)) {
      opts.unshift(`<option value="${escapeHtml(selectedPrefix)}">Lớp ${escapeHtml(selectedPrefix)}</option>`);
    }
    opts.push(`<option value="">Tất cả nhóm lớp</option>`);
    sel.innerHTML = opts.join("");
    sel.value = selectedPrefix ?? "";
  }

  /* ---- Filter Controls <-> State ---- */
  function syncRetakeSubRow() {
    const mode = $("selTier2Mode")?.value || "balanced";
    if ($("retakeSubRow")) {
      $("retakeSubRow").hidden = mode === "new_only";
    }
  }

  function syncPresetChips(flt) {
    if (!flt) return;
    const maxW = Number(flt.max_workload ?? 3);
    const forbidSwitch = Boolean(flt.forbid_same_day_switch);
    const rankMode = flt.rank_mode || "balanced";
    const effTier2 =
      !flt.allow_retake && (!flt.tier2_mode || flt.tier2_mode === "balanced")
        ? "new_only"
        : flt.tier2_mode || "balanced";

    let activePreset = null;
    if (
      rankMode === "gpa_boost" ||
      ((effTier2 === "prefer_retake" || effTier2 === "retake_only") && rankMode === "balanced")
    ) {
      activePreset = "gpa";
    } else if (maxW <= 2 && forbidSwitch && (rankMode === "light_load" || rankMode === "balanced")) {
      activePreset = "light";
    } else if (maxW === 3 && effTier2 === "balanced" && !forbidSwitch && rankMode === "balanced") {
      activePreset = "balanced";
    }

    document.querySelectorAll("#quickPresets [data-preset]").forEach((btn) => {
      const on = btn.dataset.preset === activePreset;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
  }

  function applyFilterToControls(flt) {
    if (!flt) return;
    $("selFocus").value = flt.focus_track || "data";
    $("inpMinTc").value = flt.min_credits ?? 14;
    $("inpMaxTc").value = flt.max_credits ?? 18;
    $("selMaxWorkload").value = String(flt.max_workload ?? 3);
    if ($("selRankMode")) {
      $("selRankMode").value = flt.rank_mode || "balanced";
    }
    const chosenPref =
      Array.isArray(flt.allowed_prefixes) && flt.allowed_prefixes.length
        ? flt.allowed_prefixes[0]
        : "";
    renderPrefixOptions(chosenPref);
    $("inpMaxD1Edits").value = flt.max_d1_edits ?? 2;
    $("inpMinGap").value = flt.min_gap_periods ?? 2;

    const effTier2 = !flt.allow_retake && (!flt.tier2_mode || flt.tier2_mode === "balanced")
      ? "new_only"
      : flt.tier2_mode || "balanced";
    $("selTier2Mode").value = effTier2;
    $("selRetakeMinGrade").value = flt.retake_min_grade || "C+";
    $("selMaxRetakes").value = flt.max_retakes != null ? String(flt.max_retakes) : "";
    syncRetakeSubRow();

    $("chkExcludeProjects").checked = Boolean(flt.exclude_projects);
    $("chkKeepD1").checked = !flt.allow_d1_edits || flt.max_d1_edits === 0;
    $("chkForbidSwitch").checked = Boolean(flt.forbid_same_day_switch);
    $("chkExcludeFull").checked = Boolean(flt.exclude_full);
    $("chkAssumePassed").checked = Boolean(flt.assume_current_term_passed);
    $("chkStrictRules").checked = Boolean(
      flt.enforce_tctl_gate || flt.exclude_unmet_kn_specialty || flt.exclude_political_skip
    );

    state.pinnedCodes = new Set(flt.pinned_codes || []);
    state.excludedCodes = new Set(flt.excluded_codes || []);
    renderPinChips();
    syncPresetChips(flt);
  }

  function readFilterFromControls() {
    const prefVal = ($("selPrefix")?.value || "").trim().toUpperCase();
    const keepD1 = $("chkKeepD1").checked;
    const tier2Mode = $("selTier2Mode")?.value || "balanced";
    const retakeMinGrade = $("selRetakeMinGrade")?.value || "C+";
    const maxRetakesRaw = $("selMaxRetakes")?.value ?? "";
    const maxRetakes = maxRetakesRaw === "" ? null : Number(maxRetakesRaw);
    const strictRules = $("chkStrictRules").checked;
    const minTc = Number($("inpMinTc").value);
    const maxTc = Number($("inpMaxTc").value);
    const safeMin = Number.isFinite(minTc) ? minTc : 14;
    const safeMax = Number.isFinite(maxTc) ? maxTc : 18;
    return {
      focus_track: $("selFocus").value,
      rank_mode: $("selRankMode")?.value || "balanced",
      min_credits: Math.min(safeMin, safeMax),
      max_credits: Math.max(1, safeMax, safeMin),
      allowed_prefixes: prefVal ? [prefVal] : [],
      max_workload: Number($("selMaxWorkload").value) || 3,
      allow_d1_edits: !keepD1,
      max_d1_edits: keepD1 ? 0 : Math.max(1, Number($("inpMaxD1Edits").value) || 2),
      min_gap_periods: Number($("inpMinGap").value) || 2,
      exclude_projects: $("chkExcludeProjects").checked,
      tier2_mode: tier2Mode,
      retake_min_grade: retakeMinGrade,
      max_retakes: maxRetakes,
      allow_retake: tier2Mode !== "new_only",
      prefer_retake_over_hard_specialty: tier2Mode === "prefer_retake",
      exclude_full: $("chkExcludeFull").checked,
      assume_current_term_passed: $("chkAssumePassed").checked,
      enforce_tctl_gate: strictRules,
      exclude_unmet_kn_specialty: strictRules,
      exclude_political_skip: strictRules,
      forbid_same_day_switch: $("chkForbidSwitch").checked,
      pinned_codes: Array.from(state.pinnedCodes),
      excluded_codes: Array.from(state.excludedCodes),
      max_clusters: 60,
      time_limit_seconds: 8.0,
    };
  }

  function renderPinChips() {
    const box = $("pinBox");
    const wrap = $("pinChips");
    const items = [];
    for (const code of state.pinnedCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-emerald" data-unpin="${escapeHtml(code)}">Ghim: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.excludedCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-crimson" data-unexclude="${escapeHtml(code)}">Bỏ: ${escapeHtml(code)} ×</button>`
      );
    }
    box.hidden = items.length === 0;
    wrap.innerHTML = items.join("");
  }

  function scheduleAutoSolve(delayMs = 0) {
    if (state.solveDebounceTimer) clearTimeout(state.solveDebounceTimer);
    if (delayMs <= 0) {
      runSolve();
      return;
    }
    state.solveDebounceTimer = setTimeout(() => {
      runSolve();
    }, delayMs);
  }

  /* ---- D2 Checklist Storage ---- */
  function stepStorageKey(plan) {
    const dot = state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || "HK";
    return `hcmut_d2_checks::${dot}::${plan.cluster_id}`;
  }

  function readStepChecks(plan) {
    try {
      const raw = localStorage.getItem(stepStorageKey(plan));
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function writeStepChecks(plan, map) {
    try {
      localStorage.setItem(stepStorageKey(plan), JSON.stringify(map));
    } catch {
      // Ignore storage errors.
    }
  }

  /* ---- Master Render ---- */
  function renderApp() {
    $("btnLoadCache").hidden = !state.hasCache;
    $("btnLandingCache").hidden = !state.hasCache;
    const hasClusters = Boolean(state.result && state.result.clusters?.length);
    $("btnExportPlanCsv").disabled = !hasClusters;
    $("btnExportAllCsv").disabled = !hasClusters;

    const isLanding = !state.hasWorkspace || !state.result;
    document.body.classList.toggle("is-landing", isLanding);

    if (isLanding) {
      $("landingView").hidden = false;
      $("workbenchView").hidden = true;
      $("profileAnchor").hidden = true;
      $("headerTermPill").hidden = true;
      if ($("headerDotWindow")) $("headerDotWindow").hidden = true;
      applyDeploymentModeUi();
      return;
    }

    $("landingView").hidden = true;
    $("workbenchView").hidden = false;
    $("profileAnchor").hidden = false;

    const meta = state.workspaceMeta;
    const res = state.result;
    const st = res.standing;

    if (meta) {
      const termLabel = (meta.dot_dk_name || meta.term || "HK262").replace("_", " ");
      $("headerTermPill").hidden = false;
      $("headerTermPill").textContent = termLabel;
      const availDots = Array.isArray(meta.available_dots) ? meta.available_dots : [];
      $("headerTermPill").title = availDots.length
        ? `Đợt ĐK đã quét: ${meta.dot_dk_name || meta.term} (các đợt phát hiện: ${availDots.join(", ")})`
        : `Đợt ĐK đã quét: ${meta.dot_dk_name || meta.term}`;
      renderRegistrationWindow(meta);
      const dotListEl = $("dotHintList");
      if (dotListEl) {
        dotListEl.innerHTML = availDots
          .map((d) => `<option value="${escapeHtml(d)}"></option>`)
          .join("");
      }
      $("popProgramMeta").textContent = `${meta.dot_dk_name || meta.term} · ${meta.program_name || "HCMUT"}`;
      const audit = meta.scan_audit;
      if (audit && audit.allowed_requests > 0) {
        const msg = `Chỉ đọc: ${audit.allowed_requests} yêu cầu đọc / ${audit.blocked_requests} bị chặn`;
        $("roBadge").title = msg;
        $("popAuditLine").textContent = msg;
      } else {
        $("roBadge").title = "Khóa 100% chế độ chỉ đọc — không bao giờ tự bấm ĐKMH";
        $("popAuditLine").textContent = "Chế độ 100% chỉ đọc cục bộ";
      }
    }

    // Compact Profile Pill & Popover
    $("profileSummary").textContent = `${formatYearVi(st.year_level)} · ${st.projected_tctl} TC`;
    $("metricEarned").textContent = `${st.earned_credits} TC`;
    $("metricActive").textContent = `+${st.active_credits} TC`;
    $("metricProjected").textContent = `${st.projected_tctl} TC`;
    $("metricD1").textContent = `${res.summary.d1_count} môn · ${res.summary.d1_credits} TC`;

    const gatePills = [];
    if (st.gpa_4 != null) gatePills.push(`<span class="pill pill-blue mono">GPA ${st.gpa_4.toFixed(2)}/4</span>`);
    gatePills.push(
      st.unlocks_3xxx
        ? `<span class="pill pill-emerald">Mở 3xxx</span>`
        : `<span class="pill pill-amber">Khóa 3xxx</span>`
    );
    gatePills.push(
      st.unlocks_4xxx
        ? `<span class="pill pill-emerald">Mở 4xxx</span>`
        : `<span class="pill pill-neutral">Chưa mở 4xxx</span>`
    );
    $("standingGates").innerHTML = gatePills.join("");

    if (res.d1_courses && res.d1_courses.length) {
      $("popD1Wrap").hidden = false;
      $("d1CourseList").innerHTML = res.d1_courses
        .map(
          (c) =>
            `<li><span>${escapeHtml(c.name)} <strong class="mono">(${escapeHtml(c.code)})</strong></span><span class="mono">${escapeHtml(c.group)} · ${c.credits}TC</span></li>`
        )
        .join("");
    } else {
      $("popD1Wrap").hidden = true;
    }

    $("countClusters").textContent = String(res.clusters.length);
    $("countCandidates").textContent = String(res.candidates.length);
    if ($("mobCountPlans")) $("mobCountPlans").textContent = String(res.clusters.length);
    if ($("mobCountCourses")) $("mobCountCourses").textContent = String(res.candidates.length);

    if (res.clusters.length && !res.clusters.some((c) => c.rank === state.selectedRank)) {
      state.selectedRank = res.clusters[0].rank;
    }

    renderRecoveryBanner(res);
    renderRubricPopover(res);
    renderCreditChips();
    renderPlansRail();
    renderCoursePickerRail();
    renderSelectedPlanStage();
    renderExcludedView();

    $("railTabPlans").classList.toggle("is-active", state.railMode === "plans");
    $("railTabCourses").classList.toggle("is-active", state.railMode === "courses");
    $("railPlansPane").hidden = state.railMode !== "plans";
    $("railCoursesPane").hidden = state.railMode !== "courses";

    document.querySelectorAll(".view-btn").forEach((b) => {
      const on = b.dataset.view === state.stageView;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $("viewCalendar").hidden = state.stageView !== "calendar";
    $("viewSteps").hidden = state.stageView !== "steps";
    $("viewExcluded").hidden = state.stageView !== "excluded";

    applyMobileState();
    syncUrlHash();
  }

  function applyDeploymentModeUi() {
    const demoMode = Boolean(state.publicDemo);
    const cloudMode = Boolean(state.cloudMode) && !demoMode;
    const allowInteractive = Boolean(state.allowInteractiveBrowser) && !demoMode && !cloudMode;

    if (!allowInteractive && state.loginMode !== "credentials") {
      state.loginMode = "credentials";
    }
    if (!allowInteractive && state.landingLoginMode !== "credentials") {
      state.landingLoginMode = "credentials";
    }

    const useSavedSession = Boolean(state.hasMybkSession) && !state.forceAccountSwitch && !demoMode;

    if ($("savedSessionBox")) $("savedSessionBox").hidden = !useSavedSession;
    const modeSwitch = document.querySelector("#loginModal .mode-switch");
    if (modeSwitch) modeSwitch.hidden = demoMode || !allowInteractive || useSavedSession;
    if ($("credFields")) {
      $("credFields").hidden = demoMode || useSavedSession || state.loginMode !== "credentials";
    }
    if ($("interactiveNote")) {
      $("interactiveNote").hidden =
        demoMode || useSavedSession || !allowInteractive || state.loginMode !== "interactive";
    }
    const headlessToggle = $("chkHeadless")?.closest(".toggle-item");
    if (headlessToggle) headlessToggle.hidden = !allowInteractive;
    if ($("inpDotHint")?.closest(".field-group")) {
      $("inpDotHint").closest(".field-group").hidden = demoMode;
    }
    if ($("btnStartScan")) $("btnStartScan").hidden = demoMode || useSavedSession;
    if ($("btnQuickSeatCheck")) $("btnQuickSeatCheck").hidden = demoMode;
    if ($("publicDemoNote")) $("publicDemoNote").hidden = !demoMode;
    if ($("cloudPrivacyNote")) $("cloudPrivacyNote").hidden = !cloudMode;
    if ($("cloudSessionFoot")) $("cloudSessionFoot").hidden = !cloudMode && !demoMode;
    if ($("loginModalLead")) {
      $("loginModalLead").textContent = cloudMode
        ? "100% chỉ đọc trong phiên RAM riêng. Không lưu mật khẩu hay dữ liệu ra đĩa."
        : "100% chỉ đọc trên máy bạn. Không lưu mật khẩu ra đĩa.";
    }
    if ($("sessionLiveDot")) {
      $("sessionLiveDot").hidden = !(Boolean(state.hasMybkSession) && !demoMode);
    }
    if ($("btnOpenLogin")) {
      const spanTxt = $("btnOpenLogin").querySelector(".btn-login-text");
      if (spanTxt) spanTxt.textContent = demoMode ? "Nguồn dữ liệu" : "Quét MyBK";
      $("btnOpenLogin").title =
        state.hasMybkSession && !demoMode
          ? "Đang giữ phiên MyBK trong RAM — bấm để quét lại 1 chạm"
          : "";
    }

    // Embedded Direct MyBK Sign-In Card on Landing Screen
    if ($("landingModeSwitch")) $("landingModeSwitch").hidden = demoMode || !allowInteractive;
    if ($("landingCredFields")) {
      $("landingCredFields").hidden = demoMode || state.landingLoginMode !== "credentials";
    }
    if ($("landingInteractiveNote")) {
      $("landingInteractiveNote").hidden =
        demoMode || !allowInteractive || state.landingLoginMode !== "interactive";
    }
    const landingHeadless = $("chkLandingHeadless")?.closest(".toggle-item");
    if (landingHeadless) landingHeadless.hidden = !allowInteractive;
    if ($("landingAdvancedDot")) $("landingAdvancedDot").hidden = demoMode;
    if ($("btnLandingSubmit")) $("btnLandingSubmit").hidden = demoMode;
    if ($("landingPublicDemoNote")) $("landingPublicDemoNote").hidden = !demoMode;
    if ($("landingCloudStrip")) $("landingCloudStrip").hidden = !cloudMode;
    if ($("landingCardLead")) {
      $("landingCardLead").textContent = demoMode
        ? "Nạp file workspace.json từ máy bạn để xem lịch."
        : cloudMode
          ? "Phiên RAM cô lập · Tự xóa sau 30 phút không hoạt động."
          : "Chạy cục bộ 100% chỉ đọc trên máy bạn · Không lưu mật khẩu.";
    }
  }

  function applyMobileState() {
    document.body.dataset.mobileTab = state.mobileTab;
    document.querySelectorAll(".mobile-nav-btn").forEach((b) => {
      const on = b.dataset.mobileTab === state.mobileTab;
      b.classList.toggle("is-active", on);
      if (on) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });

    const fb = $("filterBar");
    if (fb) fb.classList.toggle("is-expanded", state.mobileFiltersOpen);
    const ft = $("btnMobileFilterToggle");
    if (ft) ft.setAttribute("aria-expanded", String(state.mobileFiltersOpen));

    const summaryEl = $("mobileFilterSummary");
    if (summaryEl) {
      const focusOpt = $("selFocus").selectedOptions[0]?.textContent || "Tất cả";
      const shortFocus = focusOpt.replace(/^Hướng:\s*|^Ưu tiên:\s*/i, "");
      const minTc = $("inpMinTc").value || "14";
      const maxTc = $("inpMaxTc").value || "18";
      const prefVal = $("selPrefix").value || "Tất cả";
      const prefLabel = prefVal === "Tất cả" ? "Mọi lớp" : `Lớp ${prefVal}`;
      summaryEl.textContent = `${shortFocus} · ${minTc}–${maxTc} TC · ${prefLabel}`;
    }

    applyDeploymentModeUi();
  }

  function renderRubricPopover(res) {
    const criteria = res.workload_rubric || [];
    const scale = res.workload_scale || [];
    const ranking = res.plan_ranking_rubric || [];
    $("rubricCriteriaList").innerHTML = criteria
      .map(
        (item) => `
          <div class="rubric-item">
            <div class="rubric-item-head">
              <span>${escapeHtml(item.criterion)}</span>
              <span class="pill pill-neutral mono">${escapeHtml(item.range)}</span>
            </div>
            <div class="muted">${escapeHtml(item.detail)}</div>
          </div>`
      )
      .join("");
    $("rubricScaleList").innerHTML = scale
      .map(
        (sc) => `
          <div class="scale-box">
            <strong class="mono">${escapeHtml(sc.level)}</strong>
            <div>${escapeHtml(sc.label)}</div>
            <div class="muted mono">${escapeHtml(sc.score)}</div>
          </div>`
      )
      .join("");
    if ($("rubricRankingList")) {
      $("rubricRankingList").innerHTML = ranking.length
        ? ranking
            .map((item) => {
              const maxVal = Number(item.max_score ?? 0);
              const maxStr = Number.isInteger(maxVal)
                ? String(maxVal)
                : maxVal.toFixed(1).replace(/\.0$/, "");
              return `
                <div class="rubric-item">
                  <div class="rubric-item-head">
                    <span>${escapeHtml(item.label || item.key || "")}</span>
                    <span class="pill pill-blue mono">${escapeHtml(maxStr)}đ</span>
                  </div>
                  ${item.detail ? `<div class="muted">${escapeHtml(item.detail)}</div>` : ""}
                </div>`;
            })
            .join("")
        : `<div class="empty-state">Chưa có dữ liệu rubric xếp lịch cho phương án này.</div>`;
    }
  }

  function renderRecoveryBanner(res) {
    const box = $("solveErrorBanner");
    if (res.pin_errors && res.pin_errors.length) {
      box.hidden = false;
      box.innerHTML = `
        <div><strong>Môn đang ghim không xếp được:</strong> ${escapeHtml(res.pin_errors.join(" ; "))}</div>
        <div class="recovery-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-recover="clearpins">Bỏ môn ghim</button>
          <button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Đặt lại</button>
        </div>`;
      return;
    }
    if (!res.clusters.length) {
      box.hidden = false;
      box.innerHTML = `
        <div><strong>Chưa tìm được lịch phù hợp.</strong> Thử nới nhẹ một điều kiện:</div>
        <div class="recovery-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-recover="workload4">Độ nặng Khá nặng</button>
          <button type="button" class="btn btn-secondary btn-sm" data-recover="d1edits3">Cho đổi 3 lớp Đợt 1</button>
          <button type="button" class="btn btn-secondary btn-sm" data-recover="notctl">Tắt cổng TCTL</button>
          <button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Mặc định</button>
        </div>`;
      return;
    }
    box.hidden = true;
  }

  function renderCreditChips() {
    const counts = state.result?.summary?.credit_counts || {};
    const total = state.result?.clusters?.length || 0;
    const chips = [
      `<button type="button" class="credit-chip ${state.creditFilter === "ALL" ? "is-active" : ""}" data-tc="ALL">Tất cả (${total})</button>`,
    ];
    const ordered = Object.entries(counts).sort((a, b) => Number(b[0]) - Number(a[0]));
    for (const [tc, cnt] of ordered) {
      chips.push(
        `<button type="button" class="credit-chip ${state.creditFilter === tc ? "is-active" : ""}" data-tc="${tc}">${tc} TC</button>`
      );
    }
    $("creditFilterChips").innerHTML = chips.join("");
  }

  function getFilteredClusters() {
    const clusters = state.result?.clusters || [];
    const q = foldVi(state.clusterQuery);
    return clusters.filter((cl) => {
      if (state.creditFilter !== "ALL" && String(cl.total_credits) !== state.creditFilter) return false;
      if (!q) return true;
      return foldVi(
        cl.added_courses.map((c) => `${c.code} ${c.name} ${c.group}`).join(" ") + " " + cl.specialty
      ).includes(q);
    });
  }

  function renderPlansRail() {
    const listEl = $("clusterList");
    const filtered = getFilteredClusters();
    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">Không có lịch khớp từ khóa.</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map((cl) => {
        const isSel = cl.rank === state.selectedRank;
        const editBadge = cl.d1_edits_count
          ? `<span class="pill pill-amber" title="Cần đổi nhóm lớp của môn đã đăng ký Đợt 1">Đổi ${cl.d1_edits_count} Đợt 1</span>`
          : `<span class="pill pill-emerald" title="Giữ nguyên toàn bộ lớp đã đăng ký ở Đợt 1">Giữ Đợt 1</span>`;

        const itemsHtml = cl.added_courses
          .map((c) => {
            const dotCls = c.is_retake ? "is-retake" : c.focus_score >= 2 ? "is-focus" : "is-light";
            return `
              <li title="${escapeHtml(`${c.name} (${c.code} · ${c.group} · ${c.credits} TC)`)}">
                <span class="c-dot ${dotCls}" aria-hidden="true"></span>
                <span class="plan-course-name">${escapeHtml(c.name)}</span>
              </li>`;
          })
          .join("");

        let scorePillHtml = "";
        if (cl.rubric_score != null && Number.isFinite(Number(cl.rubric_score))) {
          const sc = Number(cl.rubric_score);
          const scCls = sc >= 85 ? "is-great" : sc >= 74 ? "is-good" : "is-fair";
          const scTip = cl.rubric_grade
            ? `Điểm Rubric: ${sc.toFixed(1)}/100 (${cl.rubric_grade})`
            : `Điểm Rubric: ${sc.toFixed(1)}/100`;
          scorePillHtml = `<span class="plan-score-pill ${scCls} mono" title="${escapeHtml(scTip)}">${Math.round(sc)}đ</span>`;
        }

        const termLoad = cl.term_avg_workload ?? cl.avg_workload;
        const avgLoadHtml =
          termLoad != null
            ? `<span class="plan-load-chip mono" title="Độ nặng trung bình toàn học kỳ (gồm Đợt 1 &amp; Đợt 2)">Tải kỳ ${escapeHtml(termLoad)}/5</span>`
            : "";
        const freeDays = Number(cl.free_weekdays);
        const freeChipHtml =
          Number.isFinite(freeDays) && freeDays >= 1
            ? `<span class="plan-free-chip mono" title="Ngày trống trong tuần (Thứ 2–6) để làm BTL / tự học / đi làm">Trống ${freeDays} ngày</span>`
            : "";
        const tightNote = cl.tight_warnings?.length
          ? `<span class="plan-tight-note">⚠ Sát chỗ (${cl.tight_warnings.length} lớp)</span>`
          : "";
        const footHtml =
          avgLoadHtml || freeChipHtml || tightNote
            ? `<div class="plan-card-foot">${avgLoadHtml}${freeChipHtml}${tightNote}</div>`
            : "";

        return `
          <article class="plan-card ${isSel ? "is-selected" : ""}" data-select-rank="${cl.rank}">
            <div class="plan-card-head">
              <div class="plan-card-title">
                <span class="plan-rank mono">#${cl.rank}</span>
                <span class="plan-tc mono">${cl.total_credits} TC</span>
                ${scorePillHtml}
              </div>
              ${editBadge}
            </div>
            <ul class="plan-courses-ul">${itemsHtml}</ul>
            ${footHtml}
          </article>`;
      })
      .join("");
  }

  function renderCoursePickerRail() {
    const res = state.result;
    if (!res) return;
    document.querySelectorAll("[data-cand-role]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.candRole === state.candidateRoleFilter);
    });

    const qC = foldVi(state.candidateQuery);
    const cands = (res.candidates || []).filter((c) => {
      if (state.candidateRoleFilter === "tier1" && c.tier !== 1) return false;
      if (state.candidateRoleFilter === "elective" && (c.tier !== 2 || c.is_retake)) return false;
      if (state.candidateRoleFilter === "retake" && !c.is_retake) return false;
      if (state.candidateRoleFilter === "pinned" && !state.pinnedCodes.has(c.code)) return false;
      if (!qC) return true;
      return foldVi(
        `${c.code} ${c.name} ${c.catalog || ""} ${c.catalog_full || ""} ${c.reason}`
      ).includes(qC);
    });

    const listEl = $("courseCardsList");
    if (!cands.length) {
      listEl.innerHTML = `<div class="empty-state">Không có môn phù hợp.</div>`;
      return;
    }

    listEl.innerHTML = cands
      .map((c) => {
        const isPinned = state.pinnedCodes.has(c.code);
        const tierBadge = c.is_failed_retake
          ? `<span class="pill pill-amber">Học lại</span>`
          : c.tier === 1
          ? `<span class="pill pill-amber">Bắt buộc</span>`
          : c.is_retake
          ? `<span class="pill pill-blue">Cải thiện</span>`
          : `<span class="pill pill-emerald">Tự chọn</span>`;
        const factorsTip = (c.workload_factors || []).join(" · ");
        const catMeta = c.catalog ? ` · ${escapeHtml(c.catalog)}` : "";
        const unlocksList = Array.isArray(c.unlocks_codes) ? c.unlocks_codes : [];
        const unlocksMeta = unlocksList.length ? ` · Mở ${unlocksList.length} môn sau` : "";
        const unlocksTip = unlocksList.length ? ` | Mở khóa kỳ sau: ${unlocksList.join(", ")}` : "";
        return `
          <div class="pick-card ${isPinned ? "is-pinned" : ""}" title="${escapeHtml(`${c.catalog_full ? `[${c.catalog_full}] ` : ""}${c.reason}${factorsTip ? ` | Rubric: ${factorsTip}` : ""}${unlocksTip}`)}">
            <div class="pick-top">
              <div>
                <div class="pick-name">${escapeHtml(c.name)}</div>
                <div class="pick-meta mono">${escapeHtml(c.code)} · ${c.credits} TC${catMeta} · ${c.workload}/5 ${friendlyWorkload(c.workload)}${unlocksMeta}</div>
              </div>
              ${tierBadge}
            </div>
            <div class="pick-actions">
              <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" data-toggle-pin="${escapeHtml(c.code)}">
                ${isPinned ? "★ Đã ghim" : "★ Ghim"}
              </button>
              <button type="button" class="btn btn-ghost btn-sm" data-add-exclude="${escapeHtml(c.code)}">✕ Bỏ</button>
            </div>
          </div>`;
      })
      .join("");
  }

  function renderSelectedPlanStage() {
    const clusters = state.result?.clusters || [];
    const plan = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!plan) {
      $("planRankLabel").textContent = "0 / 0";
      $("btnPrevPlan").disabled = true;
      $("btnNextPlan").disabled = true;
      $("stageTcBadge").textContent = "0 TC";
      if ($("scoreAnchor")) $("scoreAnchor").hidden = true;
      if ($("scorePopover")) $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      $("alertsAnchor").hidden = true;
      $("stageIdleChip").textContent = "";
      $("timetableGrid").innerHTML = "";
      $("stepsTableBody").innerHTML = "";
      return;
    }

    const idx = clusters.findIndex((c) => c.rank === plan.rank);
    $("planRankLabel").textContent = `#${plan.rank} / ${clusters.length}`;
    $("btnPrevPlan").disabled = idx <= 0;
    $("btnNextPlan").disabled = idx < 0 || idx >= clusters.length - 1;
    $("stageTcBadge").textContent = `${plan.total_credits} TC`;
    $("stageIdleChip").textContent = `Chờ ${plan.idle_periods} tiết${plan.campus_switches ? ` · Chuyển CS ${plan.campus_switches}` : ""}`;

    // Plan Ranking Rubric Score Pill + 8-Criteria Breakdown Popover
    const scoreAnchor = $("scoreAnchor");
    const btnPlanScore = $("btnPlanScore");
    if (scoreAnchor && btnPlanScore) {
      if (plan.rubric_score != null && Number.isFinite(Number(plan.rubric_score))) {
        const sc = Number(plan.rubric_score);
        const scDisplay = Number.isInteger(sc) ? String(sc) : sc.toFixed(1).replace(/\.0$/, "");
        const gradeSuffix = plan.rubric_grade ? ` · ${plan.rubric_grade}` : "";
        scoreAnchor.hidden = false;
        btnPlanScore.textContent = `${scDisplay}/100đ${gradeSuffix}`;
        btnPlanScore.classList.remove("pill-emerald", "pill-blue", "pill-amber");
        btnPlanScore.classList.add(sc >= 85 ? "pill-emerald" : sc >= 74 ? "pill-blue" : "pill-amber");
        if ($("scorePopSub")) {
          $("scorePopSub").textContent = `Phương án #${plan.rank} · ${plan.rubric_summary || "Thang 100 điểm theo 8 tiêu chí thực tế"}`;
        }
        const breakdown = Array.isArray(plan.rubric_breakdown) ? plan.rubric_breakdown : [];
        if ($("scoreBreakdownList")) {
          $("scoreBreakdownList").innerHTML = breakdown
            .map((item) => {
              const val = Number(item.score ?? 0);
              const maxVal = Math.max(1, Number(item.max_score ?? 1));
              const pct = Math.max(0, Math.min(100, (val / maxVal) * 100));
              const fillCls = pct >= 85 ? "is-great" : pct >= 65 ? "is-good" : "is-fair";
              const valStr = Number.isInteger(val) ? String(val) : val.toFixed(1).replace(/\.0$/, "");
              const maxStr = Number.isInteger(maxVal) ? String(maxVal) : maxVal.toFixed(1).replace(/\.0$/, "");
              return `
                <div class="score-bar-item">
                  <div class="score-bar-head">
                    <span class="score-bar-label">${escapeHtml(item.label || item.key || "")}</span>
                    <span class="score-bar-val mono">${valStr}/${maxStr}đ</span>
                  </div>
                  <div class="score-bar-track" aria-hidden="true">
                    <div class="score-bar-fill ${fillCls}" style="width: ${pct.toFixed(1)}%"></div>
                  </div>
                  ${item.detail ? `<div class="score-bar-detail">${escapeHtml(item.detail)}</div>` : ""}
                </div>`;
            })
            .join("");
        }
      } else {
        scoreAnchor.hidden = true;
        if ($("scorePopover")) $("scorePopover").hidden = true;
        btnPlanScore.setAttribute("aria-expanded", "false");
      }
    }

    // Compact Alerts Pill + Popover
    const alerts = [];
    for (const tip of plan.lunch_tips || []) {
      alerts.push(`<div class="alert alert-amber"><strong>Giờ ăn trưa:</strong> ${escapeHtml(tip)}</div>`);
    }
    if (plan.kn_warnings && plan.kn_warnings.length) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Khuyến nghị học trước:</strong> ${escapeHtml(plan.kn_warnings.join(" ; "))}</div>`
      );
    }
    if (alerts.length) {
      $("alertsAnchor").hidden = false;
      const hasLunch = Boolean(plan.lunch_tips && plan.lunch_tips.length);
      $("btnPlanAlerts").textContent = hasLunch
        ? `⚠ Liền trưa (${alerts.length})`
        : `⚠ Lưu ý (${alerts.length})`;
      $("alertsPopBody").innerHTML = alerts.join("");
    } else {
      $("alertsAnchor").hidden = true;
      $("alertsPopover").hidden = true;
    }

    renderMergedTimetable(plan);
    renderMobileAgenda(plan);
    renderD2StepsChecklist(plan);
  }

  function renderMobileAgenda(plan) {
    const tabsEl = $("mobileDayTabs");
    const listEl = $("mobileAgendaList");
    const cardEl = document.querySelector("#viewCalendar .calendar-card");
    if (!tabsEl || !listEl || !cardEl) return;

    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"]?.length) days.push(7);
    if (plan.day_schedule["8"]?.length) days.push(8);

    const activeDay =
      state.mobileDay !== "ALL" && !days.includes(Number(state.mobileDay))
        ? "ALL"
        : state.mobileDay;
    state.mobileDay = activeDay;

    cardEl.classList.toggle("is-agenda-mode", !state.mobileCalendarGrid);

    const dayChips = [
      `<button type="button" class="credit-chip ${!state.mobileCalendarGrid && activeDay === "ALL" ? "is-active" : ""}" data-mob-day="ALL">Cả tuần</button>`,
      ...days.map((d) => {
        const cnt = (plan.day_schedule[String(d)] || []).length;
        const lbl = d === 8 ? "CN" : `T${d}`;
        const on = !state.mobileCalendarGrid && String(d) === String(activeDay);
        return `<button type="button" class="credit-chip ${on ? "is-active" : ""}" data-mob-day="${d}">${lbl}${cnt ? ` (${cnt})` : ""}</button>`;
      }),
      `<button type="button" class="credit-chip ${state.mobileCalendarGrid ? "is-active" : ""}" data-mob-day="GRID">Lưới tuần</button>`,
    ];
    tabsEl.innerHTML = dayChips.join("");

    if (state.mobileCalendarGrid) {
      listEl.innerHTML = "";
      return;
    }

    const showDays = activeDay === "ALL" ? days : [Number(activeDay)];
    const sections = showDays
      .map((d) => {
        const items = plan.day_schedule[String(d)] || [];
        const dayTitle = d === 8 ? "Chủ nhật" : `Thứ ${d}`;
        if (!items.length) {
          if (activeDay === "ALL") return "";
          return `<div class="agenda-empty">Không có lịch học vào ${dayTitle}.</div>`;
        }
        const cards = items
          .map((it) => {
            const t1 = PERIOD_TIMES[it.start]?.[0] || "";
            const t2 = PERIOD_TIMES[it.end]?.[1] || "";
            const pLabel = it.start === it.end ? `T${it.start}` : `T${it.start}–${it.end}`;
            const startWeek = Number(it.start_week);
            const weekBadge =
              Number.isInteger(startWeek) && startWeek > 0
                ? `<span class="week-tag${startWeek > 1 ? " is-late" : ""}">Tuần ${startWeek}</span>`
                : "";
            const cs2Badge = it.campus === "CS2" ? `<span class="cs2-tag">CS2</span>` : "";
            const catBadge = it.catalog ? `<span class="week-tag">${escapeHtml(it.catalog)}</span>` : "";
            const payloadAttr = escapeHtml(JSON.stringify(it));
            return `
              <button type="button" class="agenda-card slot-${escapeHtml(it.role)}" data-slot="${payloadAttr}">
                <div class="agenda-card-top mono">
                  <span>${pLabel}${t1 && t2 ? ` · ${t1}–${t2}` : ""}</span>
                  <span>${escapeHtml(it.room || it.campus)}</span>
                </div>
                <div class="agenda-card-title">${escapeHtml(it.name)}</div>
                <div class="agenda-card-foot mono">
                  <span class="slot-code">${escapeHtml(it.code)} · ${escapeHtml(it.group)}</span>
                  <span class="slot-meta-right">${catBadge}${cs2Badge}${weekBadge}</span>
                </div>
              </button>`;
          })
          .join("");
        return `
          <div class="agenda-day-group">
            <div class="agenda-day-head">
              <strong>${dayTitle}</strong>
              <span class="muted mono">${items.length} ca</span>
            </div>
            <div class="agenda-day-cards">${cards}</div>
          </div>`;
      })
      .filter(Boolean)
      .join("");

    listEl.innerHTML = sections || `<div class="agenda-empty">Chưa có lịch học trong phương án này.</div>`;
  }

  function renderMergedTimetable(plan) {
    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"]) days.push(7);
    if (plan.day_schedule["8"]) days.push(8);

    const byDayStart = new Map();
    const byDayPeriod = new Map();
    let hasP1 = false;
    let maxEnd = 12;

    for (const [dStr, items] of Object.entries(plan.day_schedule || {})) {
      const d = Number(dStr);
      for (const it of items) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (s <= 1) hasP1 = true;
        if (e > maxEnd) maxEnd = Math.min(14, e);
        const sKey = `${d}_${s}`;
        if (!byDayStart.has(sKey)) byDayStart.set(sKey, []);
        byDayStart.get(sKey).push(it);
        for (let p = s; p <= e; p++) {
          const pKey = `${d}_${p}`;
          if (!byDayPeriod.has(pKey)) byDayPeriod.set(pKey, []);
          byDayPeriod.get(pKey).push(it);
        }
      }
    }

    const startP = hasP1 ? 1 : 2;
    const covered = new Set();
    const formatClock = (s, e) => {
      const t1 = PERIOD_TIMES[s]?.[0] || "";
      const t2 = PERIOD_TIMES[e]?.[1] || "";
      return t1 && t2 ? `${t1}–${t2}` : "";
    };

    const renderSlotFooter = (it) => {
      const cs2Badge = it.campus === "CS2" ? `<span class="cs2-tag">CS2</span>` : "";
      const startWeek = Number(it.start_week);
      let weekBadge = "";
      if (Number.isInteger(startWeek) && startWeek > 0) {
        const weekList = Array.isArray(it.week_list) && it.week_list.length ? ` (${it.week_list.join(", ")})` : "";
        const weekTitle = `Bắt đầu học từ Tuần ${startWeek}${weekList}`;
        weekBadge = `<span class="week-tag${startWeek > 1 ? " is-late" : ""}" title="${escapeHtml(weekTitle)}">Tuần ${startWeek}</span>`;
      }
      return `<div class="slot-sub mono"><span class="slot-code">${escapeHtml(it.code)} · ${escapeHtml(it.group)}</span><span class="slot-meta-right">${cs2Badge}${weekBadge}</span></div>`;
    };

    const headerCells = days.map((d) => `<th>${d === 8 ? "Chủ nhật" : `Thứ ${d}`}</th>`).join("");
    let rowsHtml = `<thead><tr><th class="col-period">Tiết</th>${headerCells}</tr></thead><tbody>`;

    for (let p = startP; p <= maxEnd; p++) {
      const clock = PERIOD_TIMES[p] ? `${PERIOD_TIMES[p][0]}–${PERIOD_TIMES[p][1]}` : "";
      rowsHtml += `<tr class="${p === 6 ? "is-lunch-after" : ""}"><td class="col-period mono">Tiết ${p}<span class="period-clock">${clock}</span></td>`;

      for (const d of days) {
        if (covered.has(`${d}_${p}`)) continue;
        const starters = byDayStart.get(`${d}_${p}`) || [];
        const allAtP = byDayPeriod.get(`${d}_${p}`) || [];

        if (starters.length === 1 && allAtP.length === 1) {
          const it = starters[0];
          const s = Number(it.start);
          const e = Math.min(maxEnd, Number(it.end));
          const span = Math.max(1, e - s + 1);
          let cleanSpan = true;
          for (let q = p + 1; q <= e; q++) {
            const atQ = byDayPeriod.get(`${d}_${q}`) || [];
            if (atQ.length > 1 || (byDayStart.get(`${d}_${q}`) || []).length > 0) {
              cleanSpan = false;
              break;
            }
          }

          if (cleanSpan) {
            for (let q = p; q <= e; q++) covered.add(`${d}_${q}`);
            const pLabel = s === e ? `T${s}` : `T${s}–${e}`;
            const catText = it.catalog || pLabel;
            const catFull = it.catalog_full || catText;
            const payloadAttr = escapeHtml(JSON.stringify(it));
            const clockStr = formatClock(s, e);
            const tipStr = `${it.name} · ${catFull} (${pLabel}${clockStr ? `, ${clockStr}` : ""})`;
            rowsHtml += `
              <td rowspan="${span}" class="${span > 1 ? "tt-cell-merged" : ""}">
                <button type="button" class="slot-block slot-${escapeHtml(it.role)}" data-slot="${payloadAttr}" title="${escapeHtml(tipStr)}">
                  <div class="slot-top">
                    <span class="slot-catalog" title="${escapeHtml(catFull)}">${escapeHtml(catText)}</span>
                    <span class="slot-room mono">${escapeHtml(it.room || it.campus)}</span>
                  </div>
                  <div class="slot-title">${escapeHtml(it.name)}</div>
                  ${renderSlotFooter(it)}
                </button>
              </td>`;
            continue;
          }
        }

        const cellHtml = allAtP
          .map((it) => {
            const pLabel = it.start === it.end ? `T${it.start}` : `T${it.start}–${it.end}`;
            const catText = it.catalog || pLabel;
            const catFull = it.catalog_full || catText;
            const payloadAttr = escapeHtml(JSON.stringify(it));
            const clockStr = formatClock(Number(it.start), Number(it.end));
            const tipStr = `${it.name} · ${catFull} (${pLabel}${clockStr ? `, ${clockStr}` : ""})`;
            return `
              <button type="button" class="slot-block slot-${escapeHtml(it.role)}" data-slot="${payloadAttr}" title="${escapeHtml(tipStr)}">
                <div class="slot-top">
                  <span class="slot-catalog" title="${escapeHtml(catFull)}">${escapeHtml(catText)}</span>
                  <span class="slot-room mono">${escapeHtml(it.room || it.campus)}</span>
                </div>
                <div class="slot-title">${escapeHtml(it.name)}</div>
                ${renderSlotFooter(it)}
              </button>`;
          })
          .join("");
        rowsHtml += `<td>${cellHtml}</td>`;
      }
      rowsHtml += `</tr>`;
    }
    rowsHtml += `</tbody>`;
    $("timetableGrid").innerHTML = rowsHtml;
  }

  const MYBK_DKMH_URL = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action";

  function parseViDateTime(raw) {
    if (!raw) return null;
    const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?$/.exec(String(raw).trim());
    if (!m) return null;
    const [, dd, mm, yyyy, hh = "0", mi = "0"] = m;
    const dt = new Date(Number(yyyy), Number(mm) - 1, Number(dd), Number(hh), Number(mi), 0);
    return Number.isNaN(dt.getTime()) ? null : dt;
  }

  function formatCountdownVi(diffMs) {
    const totalMin = Math.max(1, Math.floor(diffMs / 60000));
    const days = Math.floor(totalMin / 1440);
    const hours = Math.floor((totalMin % 1440) / 60);
    const mins = totalMin % 60;
    if (days > 0) return `${days} ngày ${hours} giờ`;
    if (hours > 0) return `${hours} giờ ${mins} phút`;
    return `${mins} phút`;
  }

  function renderRegistrationWindow(meta) {
    const topBtn = $("headerDotWindow");
    const banner = $("regWindowBanner");
    if (!meta) {
      if (topBtn) topBtn.hidden = true;
      if (banner) banner.hidden = true;
      return;
    }
    const dotName = meta.dot_dk_name || meta.term || "ĐKMH";
    const startStr = (meta.dot_start || "").trim();
    const endStr = (meta.dot_end || "").trim();
    const noteStr = (meta.dot_status_note || "").trim();
    const now = Date.now();
    const startDt = parseViDateTime(startStr);
    const endDt = parseViDateTime(endStr);

    let phase = "unknown";
    let statusBadge = "";
    let topLabel = "";
    if (startDt && now < startDt.getTime()) {
      phase = "upcoming";
      statusBadge = `Sắp mở sau ${formatCountdownVi(startDt.getTime() - now)}`;
      topLabel = `Mở ĐK: ${startStr}`;
    } else if (endDt && now > endDt.getTime()) {
      phase = "closed";
      statusBadge = "Đã hết thời gian đăng ký";
      topLabel = `Đã đóng (${endStr})`;
    } else if (startDt || endDt || meta.dot_is_open === true) {
      phase = "open";
      statusBadge = endDt ? `Đang mở · còn ${formatCountdownVi(endDt.getTime() - now)}` : "Đang mở đăng ký";
      topLabel = endStr ? `Đang mở · đến ${endStr}` : "Đang mở ĐKMH";
    } else if (meta.dot_is_open === false) {
      phase = "closed";
      statusBadge = noteStr || "Chưa mở / Đã đóng";
      topLabel = noteStr || `${dotName}`;
    }

    if (topBtn) {
      if (topLabel) {
        topBtn.hidden = false;
        topBtn.textContent = topLabel;
        topBtn.classList.toggle("is-open", phase === "open");
        topBtn.classList.toggle("is-closed", phase === "closed");
      } else {
        topBtn.hidden = true;
      }
    }

    if (!banner) return;
    banner.hidden = false;
    banner.classList.toggle("is-open", phase === "open");
    banner.classList.toggle("is-closed", phase === "closed");
    const pillCls = phase === "open" ? "pill-emerald" : phase === "closed" ? "pill-neutral" : "pill-blue";
    if (startStr || endStr) {
      const rangeTxt =
        startStr && endStr ? `${startStr} → ${endStr}` : startStr || endStr;
      banner.innerHTML = `
        <div class="reg-window-main">
          <span class="pill ${pillCls}">${escapeHtml(statusBadge || dotName)}</span>
          <span>Lịch mở <strong>${escapeHtml(dotName)}</strong>:</span>
          <span class="reg-window-dates mono">${escapeHtml(rangeTxt)}</span>
        </div>
        ${noteStr ? `<span class="reg-window-note">${escapeHtml(noteStr)}</span>` : ""}
      `;
    } else {
      banner.innerHTML = `
        <div class="reg-window-main">
          <span class="pill ${pillCls}">${escapeHtml(statusBadge || dotName)}</span>
          <span>Đợt <strong>${escapeHtml(dotName)}</strong> — chưa có mốc ngày giờ từ MyBK.</span>
        </div>
        <span class="reg-window-note">${escapeHtml(noteStr || "Bấm Kiểm tra nhanh sĩ số hoặc Quét MyBK để lấy ngày giờ mở đợt.")}</span>
      `;
    }
  }

  function renderD2StepsChecklist(plan) {
    const checksMap = readStepChecks(plan);
    const actionable = plan.steps.filter((s) => String(s.step).startsWith("Bước"));
    if ($("tabStepsCount")) {
      $("tabStepsCount").hidden = actionable.length === 0;
      $("tabStepsCount").textContent = String(actionable.length);
    }
    const updateBadge = (curMap) => {
      const done = actionable.filter((s, i) => Boolean(curMap[`${s.code}__${i}`])).length;
      if (actionable.length) {
        $("stepProgressBadge").hidden = false;
        $("stepProgressBadge").textContent = `${done}/${actionable.length} bước`;
        $("btnResetChecks").hidden = done === 0;
      } else {
        $("stepProgressBadge").hidden = true;
        $("btnResetChecks").hidden = true;
      }
    };
    const updateNextHighlight = (curMap) => {
      const firstKey = actionable
        .map((s, i) => `${s.code}__${i}`)
        .find((k) => !curMap[k]);
      $("stepsTableBody")
        .querySelectorAll("tr[data-row-step-key]")
        .forEach((tr) => {
          tr.classList.toggle("is-step-next", Boolean(firstKey && tr.dataset.rowStepKey === firstKey));
        });
    };
    updateBadge(checksMap);

    let actionIndex = 0;
    const firstPendingKey = actionable
      .map((s, i) => `${s.code}__${i}`)
      .find((k) => !checksMap[k]);
    $("stepsTableBody").innerHTML = plan.steps
      .map((st) => {
        const isActionable = String(st.step).startsWith("Bước");
        const stepKey = isActionable ? `${st.code}__${actionIndex++}` : null;
        const isDone = Boolean(stepKey && checksMap[stepKey]);
        const isNext = Boolean(stepKey && firstPendingKey && stepKey === firstPendingKey);
        const badgeCls =
          st.action === "ĐỔI NHÓM Đ1"
            ? "pill-amber"
            : st.action === "ĐĂNG KÝ MỚI Đ2"
            ? "pill-emerald"
            : "pill-neutral";
        const transition =
          st.action === "ĐỔI NHÓM Đ1" ? `${st.from_group} → ${st.to_group}` : st.to_group;
        const needsManualCare = st.action === "ĐỔI NHÓM Đ1" || st.tight;
        const quickCell = isActionable
          ? `<div class="step-quick-actions">
               <button type="button" class="btn btn-secondary btn-xs" data-copy-code="${escapeHtml(st.code)}" title="Copy mã môn để dán vào ô tìm kiếm trên MyBK ĐKMH">Copy mã</button>
               <a href="${MYBK_DKMH_URL}" target="_blank" rel="noopener noreferrer" class="btn btn-ghost btn-xs" title="Mở trang ĐKMH MyBK trong tab mới">${needsManualCare ? "Tự bấm ĐKMH ↗" : "Mở ĐKMH ↗"}</a>
             </div>`
          : `<span class="muted">—</span>`;
        const rowCls = [isDone ? "is-step-done" : "", isNext ? "is-step-next" : ""]
          .filter(Boolean)
          .join(" ");
        return `
          <tr class="${rowCls}"${stepKey ? ` data-row-step-key="${escapeHtml(stepKey)}"` : ""}>
            <td class="col-check" data-label="Xong">
              ${
                stepKey
                  ? `<input type="checkbox" class="step-check" data-step-key="${escapeHtml(stepKey)}" ${isDone ? "checked" : ""} aria-label="Đánh dấu ${escapeHtml(st.step)}">`
                  : `<span class="muted">—</span>`
              }
            </td>
            <td class="mono" data-label="Bước"><strong>${escapeHtml(st.step)}</strong></td>
            <td data-label="Thao tác"><span class="pill ${badgeCls}">${escapeHtml(st.action)}</span></td>
            <td data-label="Môn học"><strong>${escapeHtml(st.name)}</strong> <span class="mono muted">(${escapeHtml(st.code)})</span></td>
            <td class="mono" data-label="Tín chỉ">${st.credits}</td>
            <td class="mono" data-label="Nhóm">${escapeHtml(transition)}</td>
            <td class="mono" data-label="Sĩ số">${st.tight ? `<span class="pill pill-amber">${escapeHtml(st.seats)}</span>` : escapeHtml(st.seats)}</td>
            <td class="mono" data-label="Lịch học">${escapeHtml(st.schedule)}</td>
            <td data-label="Ghi chú">${escapeHtml(st.note)}</td>
            <td data-label="Hỗ trợ">${quickCell}</td>
          </tr>`;
      })
      .join("");

    $("stepsTableBody").onchange = (e) => {
      const cb = e.target.closest("[data-step-key]");
      if (!cb) return;
      const cur = readStepChecks(plan);
      cur[cb.dataset.stepKey] = cb.checked;
      writeStepChecks(plan, cur);
      cb.closest("tr")?.classList.toggle("is-step-done", cb.checked);
      updateBadge(cur);
      updateNextHighlight(cur);
    };

    $("stepsTableBody").onclick = (e) => {
      const btn = e.target.closest("[data-copy-code]");
      if (!btn) return;
      const code = btn.dataset.copyCode;
      if (!code) return;
      if (navigator.clipboard?.writeText) {
        navigator.clipboard
          .writeText(code)
          .then(() => showToast(`Đã copy mã ${code} — dán vào ô tìm kiếm trên MyBK ĐKMH`))
          .catch(() => showToast(`Mã môn: ${code}`));
      } else {
        showToast(`Mã môn: ${code}`);
      }
    };

    $("btnResetChecks").onclick = () => {
      writeStepChecks(plan, {});
      renderD2StepsChecklist(plan);
      showToast("Đã đặt lại dấu checklist");
    };

    if ($("btnCopyAllCodes")) {
      $("btnCopyAllCodes").onclick = () => {
        const lines = actionable.map((s) => {
          const grp = s.action === "ĐỔI NHÓM Đ1" ? `${s.from_group} -> ${s.to_group}` : s.to_group;
          return `${s.step}: ${s.code} (${grp}) - ${s.name}`;
        });
        const text = lines.length
          ? lines.join("\n")
          : plan.steps.map((s) => `${s.code} (${s.to_group})`).join("\n");
        if (navigator.clipboard?.writeText) {
          navigator.clipboard
            .writeText(text)
            .then(() => showToast(`Đã copy danh sách ${lines.length || plan.steps.length} môn để đối chiếu nhanh`))
            .catch(() => showToast("Không thể truy cập clipboard", "error"));
        } else {
          showToast("Trình duyệt không hỗ trợ copy tự động", "error");
        }
      };
    }

    if ($("btnQuickSeatCheck")) {
      $("btnQuickSeatCheck").onclick = async (e) => {
        const codes = Array.from(
          new Set(
            plan.steps
              .map((s) => String(s.code || "").trim().toUpperCase())
              .filter((c) => /^[A-Z]{2}\d{4}$/.test(c))
          )
        );
        if (!codes.length) {
          showToast("Không có mã môn nào trong phương án này để kiểm tra.", "error");
          return;
        }
        state.quickRefreshCodes = codes;
        if (state.hasMybkSession && !state.publicDemo) {
          await submitMybkScan({
            mode: "session",
            username: "",
            password: "",
            headless: true,
            targetDotHint: state.workspaceMeta?.dot_dk_name || "",
            onlyCodes: codes,
            submitBtnEl: e.currentTarget,
            closeLoginModal: false,
          });
          return;
        }
        const bannerEl = $("quickRefreshBanner");
        if (bannerEl) {
          bannerEl.hidden = false;
          bannerEl.innerHTML = `<strong>Kiểm tra nhanh sĩ số (100% Chỉ đọc · ~5 giây):</strong> chỉ quét lại sĩ số &amp; ngày mở ĐK cho <strong>${codes.length} môn</strong> trong Phương án #${plan.rank}: <span class="mono">${escapeHtml(codes.join(", "))}</span>`;
        }
        if ($("inpDotHint") && state.workspaceMeta?.dot_dk_name) {
          $("inpDotHint").value = state.workspaceMeta.dot_dk_name;
        }
        $("loginFormError").hidden = true;
        applyDeploymentModeUi();
        openModal(
          $("loginModal"),
          e.currentTarget,
          state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
        );
      };
    }
  }

  function renderExcludedView() {
    const res = state.result;
    if (!res) return;
    const conflicts = res.pairwise_conflicts || [];
    $("conflictsSection").hidden = conflicts.length === 0;
    const renderCf = (cf) => `
      <div class="conflict-card">
        <div class="conflict-pair">${escapeHtml(cf.name_a)} (${escapeHtml(cf.code_a)}) × ${escapeHtml(cf.name_b)} (${escapeHtml(cf.code_b)})</div>
        <div>${escapeHtml(cf.reason)}</div>
      </div>`;
    $("conflictList").innerHTML = conflicts.slice(0, 8).map(renderCf).join("");

    const qE = foldVi(state.excludedQuery);
    const excl = (res.excluded || []).filter((e) => {
      if (!qE) return true;
      return foldVi(`${e.code} ${e.name} ${e.reason}`).includes(qE);
    });
    $("excludedTableBody").innerHTML = excl
      .map(
        (e) => `
          <tr>
            <td class="mono"><strong>${escapeHtml(e.code)}</strong></td>
            <td>${escapeHtml(e.name)}</td>
            <td class="mono">${e.credits}</td>
            <td>${escapeHtml(e.reason)}</td>
          </tr>`
      )
      .join("");
  }

  /* ---- Course Click Popover ---- */
  function openCoursePopover(slot, anchorEl) {
    const pop = $("coursePopover");
    const clock1 = PERIOD_TIMES[slot.start]?.[0] || "";
    const clock2 = PERIOD_TIMES[slot.end]?.[1] || "";
    const dayStr = slot.day === 8 ? "Chủ nhật" : `Thứ ${slot.day}`;

    const clusters = state.result?.clusters || [];
    const curPlan = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    const courseMeta =
      curPlan?.added_courses?.find((c) => c.code === slot.code) ||
      state.result?.candidates?.find((c) => c.code === slot.code);

    $("cpRoleBadge").textContent = courseMeta?.tier_label || ROLE_NAMES[slot.role] || slot.role;
    $("cpTitle").textContent = slot.name;
    $("cpSub").textContent = `${slot.code} · Nhóm ${slot.group} · ${slot.credits} TC`;
    const factorsHtml =
      courseMeta && courseMeta.workload_factors?.length
        ? `<div><strong>Độ nặng:</strong> ${courseMeta.workload}/5 (${escapeHtml(courseMeta.workload_label)} · ${courseMeta.workload_score}đ)<div class="cp-factors">${courseMeta.workload_factors
            .map((f) => `<span class="pill pill-neutral mono">${escapeHtml(f)}</span>`)
            .join("")}</div></div>`
        : "";
    const startWeek = Number(slot.start_week);
    const weeksHtml =
      Number.isInteger(startWeek) && startWeek > 0
        ? `<div><strong>Tuần học:</strong> Bắt đầu Tuần ${startWeek}${
            Array.isArray(slot.week_list) && slot.week_list.length
              ? ` <span class="muted">(${slot.week_list.join(", ")})</span>`
              : ""
          }</div>`
        : slot.weeks
          ? `<div class="cp-weeks mono"><strong>Tuần:</strong> ${escapeHtml(slot.weeks)}</div>`
          : "";
    const catLine =
      slot.catalog_full || slot.catalog
        ? `<div><strong>Khối kiến thức:</strong> ${escapeHtml(slot.catalog_full || slot.catalog)}</div>`
        : "";
    const unlocks =
      Array.isArray(slot.unlocks_codes) && slot.unlocks_codes.length
        ? slot.unlocks_codes
        : Array.isArray(courseMeta?.unlocks_codes) && courseMeta.unlocks_codes.length
          ? courseMeta.unlocks_codes
          : [];
    const unlocksLine = unlocks.length
      ? `<div class="cp-unlocks"><strong>Mở khóa kỳ sau:</strong> <span class="mono">${escapeHtml(unlocks.join(", "))}</span></div>`
      : "";
    $("cpMeta").innerHTML = `
      ${catLine}
      ${unlocksLine}
      <div><strong>Giờ học:</strong> ${dayStr}, Tiết ${slot.start}–${slot.end} (${clock1}–${clock2})</div>
      <div><strong>Phòng:</strong> ${escapeHtml(slot.room || "Chưa rõ")} (${escapeHtml(slot.campus)})</div>
      ${factorsHtml}
      ${weeksHtml}
    `;

    const isD1 = slot.role === "d1_keep" || slot.role === "d1_swap";
    if (isD1) {
      $("cpActions").innerHTML = `<span class="muted">Môn đã đăng ký Đợt 1.</span>`;
    } else {
      const isPinned = state.pinnedCodes.has(slot.code);
      $("cpActions").innerHTML = `
        <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" id="cpBtnPin">
          ${isPinned ? "★ Bỏ ghim" : "★ Ghim môn này"}
        </button>
        <button type="button" class="btn btn-ghost btn-sm" id="cpBtnExclude">✕ Bỏ môn này</button>
      `;
      $("cpBtnPin")?.addEventListener("click", () => {
        if (state.pinnedCodes.has(slot.code)) {
          state.pinnedCodes.delete(slot.code);
          showToast(`Đã bỏ ghim ${slot.code}`);
        } else {
          state.pinnedCodes.add(slot.code);
          state.excludedCodes.delete(slot.code);
          showToast(`Đã ghim ${slot.code}`);
        }
        closeCoursePopover();
        renderPinChips();
        runSolve();
      });
      $("cpBtnExclude")?.addEventListener("click", () => {
        state.excludedCodes.add(slot.code);
        state.pinnedCodes.delete(slot.code);
        showToast(`Đã bỏ ${slot.code}`);
        closeCoursePopover();
        renderPinChips();
        runSolve();
      });
    }

    pop.hidden = false;
    if (window.innerWidth <= 768) {
      pop.style.left = "";
      pop.style.top = "";
      return;
    }
    const rect = anchorEl.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    const left = Math.min(window.innerWidth - popRect.width - 14, Math.max(14, rect.left));
    let top = rect.bottom + 8;
    if (top + popRect.height > window.innerHeight - 14) {
      top = Math.max(14, rect.top - popRect.height - 8);
    }
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  }

  function closeCoursePopover() {
    $("coursePopover").hidden = true;
  }

  /* ---- API Flows ---- */
  function handleSessionExpired(onlyCodes = []) {
    state.hasMybkSession = false;
    state.forceAccountSwitch = true;
    applyDeploymentModeUi();
    showToast("Phiên MyBK đã hết hạn — vui lòng đăng nhập lại", "error");
    if (Array.isArray(onlyCodes) && onlyCodes.length) {
      state.quickRefreshCodes = onlyCodes;
      const bannerEl = $("quickRefreshBanner");
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.innerHTML = `<strong>Kiểm tra nhanh sĩ số (100% Chỉ đọc · ~5 giây):</strong> chỉ quét lại sĩ số &amp; ngày mở ĐK cho <strong>${onlyCodes.length} môn</strong>: <span class="mono">${escapeHtml(onlyCodes.join(", "))}</span>`;
      }
      if ($("inpDotHint") && !($("inpDotHint").value || "").trim() && state.workspaceMeta?.dot_dk_name) {
        $("inpDotHint").value = state.workspaceMeta.dot_dk_name;
      }
    }
    if ($("loginFormError")) $("loginFormError").hidden = true;
    const loginModal = $("loginModal");
    if (loginModal) {
      if (loginModal.hidden) {
        openModal(loginModal, document.activeElement, $("inpMybkUser"));
      } else {
        $("inpMybkUser")?.focus();
      }
    }
  }

  async function refreshState() {
    const data = await apiGet("/api/state");
    state.hasWorkspace = data.has_workspace;
    state.hasCache = data.has_cache;
    state.hasMybkSession = Boolean(data.has_mybk_session);
    state.publicDemo = Boolean(data.public_demo);
    state.cloudMode = Boolean(data.cloud_mode);
    state.allowInteractiveBrowser = data.allow_interactive_browser !== false;
    state.workspaceMeta = data.workspace_meta;
    state.filter = data.filter;
    state.result = data.result;
    if (data.filter) applyFilterToControls(data.filter);
    applyHashToState();
    renderApp();
    if (data.scan && data.scan.status === "running") {
      showScanBanner(data.scan);
      startScanPolling();
    }
  }

  async function runSolve() {
    if (state.isSolving) return;
    state.isSolving = true;
    $("solvingPill").hidden = false;
    $("stageScroll").classList.add("is-busy");
    try {
      const flt = readFilterFromControls();
      const data = await apiPost("/api/solve", flt);
      state.filter = data.filter;
      state.result = data.result;
      state.creditFilter = "ALL";
      applyFilterToControls(data.filter);
      renderApp();
    } catch (err) {
      $("solveErrorBanner").hidden = false;
      $("solveErrorBanner").textContent = `Lỗi xếp lịch: ${err.message}`;
      showToast(`Lỗi xếp lịch: ${err.message}`, "error");
    } finally {
      state.isSolving = false;
      $("solvingPill").hidden = true;
      $("stageScroll").classList.remove("is-busy");
    }
  }

  async function loadWorkspace(source) {
    try {
      const data = await apiPost("/api/workspace/load", { source });
      state.filter = data.filter;
      state.result = data.result;
      state.creditFilter = "ALL";
      state.clusterQuery = "";
      state.selectedRank = 1;
      closeModal($("loginModal"), false);
      await refreshState();
      showToast(source === "demo" ? "Đã nạp dữ liệu" : "Đã nạp bản quét gần nhất");
    } catch (err) {
      showToast(`Không thể nạp dữ liệu: ${err.message}`, "error");
    }
  }

  function showScanBanner(scan) {
    const banner = $("scanBanner");
    banner.hidden = false;
    const isErr = scan.status === "error";
    banner.classList.toggle("is-error", isErr);
    $("scanSpinner").hidden = isErr || scan.status === "done";
    $("scanMessage").textContent = isErr ? `Lỗi quét MyBK: ${scan.error}` : scan.message || "Đang quét MyBK...";
    $("scanAuditMeta").textContent = `Chỉ đọc: ${scan.allowed_requests || 0} cho phép · ${scan.blocked_requests || 0} bị chặn`;
    const pct = Math.max(0, Math.min(100, Number(scan.percent || 0)));
    $("scanProgressBar").style.width = `${pct}%`;
    $("scanPct").textContent = `${pct}%`;
  }

  function startScanPolling() {
    if (state.scanPollTimer) clearInterval(state.scanPollTimer);
    state.scanPollTimer = setInterval(async () => {
      try {
        const scan = await apiGet("/api/scan/status");
        showScanBanner(scan);
        if (scan.status === "done") {
          clearInterval(state.scanPollTimer);
          state.scanPollTimer = null;
          state.quickRefreshCodes = [];
          await refreshState();
          showToast("Quét MyBK hoàn tất");
          setTimeout(() => {
            $("scanBanner").hidden = true;
          }, 3500);
        } else if (scan.status === "error") {
          clearInterval(state.scanPollTimer);
          state.scanPollTimer = null;
          if (String(scan.error || "").includes("SESSION_EXPIRED")) {
            handleSessionExpired(state.quickRefreshCodes);
          }
        }
      } catch {
        clearInterval(state.scanPollTimer);
        state.scanPollTimer = null;
      }
    }, 800);
  }

  /* ---- Accessible Modals & Drawer ---- */
  function getFocusable(container) {
    return Array.from(
      container.querySelectorAll(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    ).filter((el) => el.offsetParent !== null);
  }

  function openModal(modalEl, triggerEl, initialFocusEl) {
    if (state.activeModal && state.activeModal !== modalEl) {
      closeModal(state.activeModal, false);
    }
    state.modalTrigger = triggerEl || document.activeElement;
    state.activeModal = modalEl;
    modalEl.hidden = false;
    const focusTarget = initialFocusEl || getFocusable(modalEl)[0];
    if (focusTarget) focusTarget.focus();
  }

  function closeModal(modalEl, restoreFocus = true) {
    if (!modalEl || modalEl.hidden) return;
    modalEl.hidden = true;
    if (modalEl === $("loginModal")) {
      $("inpMybkPass").value = "";
      state.forceAccountSwitch = false;
      state.quickRefreshCodes = [];
      if ($("quickRefreshBanner")) $("quickRefreshBanner").hidden = true;
    }
    if (state.activeModal === modalEl) state.activeModal = null;
    if (restoreFocus && state.modalTrigger && typeof state.modalTrigger.focus === "function") {
      state.modalTrigger.focus();
      state.modalTrigger = null;
    }
  }

  function stepSelectedPlan(delta) {
    const clusters = state.result?.clusters || [];
    if (!clusters.length) return;
    const idx = clusters.findIndex((c) => c.rank === state.selectedRank);
    const nextIdx = Math.max(0, Math.min(clusters.length - 1, (idx < 0 ? 0 : idx) + delta));
    state.selectedRank = clusters[nextIdx].rank;
    renderPlansRail();
    renderSelectedPlanStage();
    syncUrlHash();
    document.querySelector(`[data-select-rank="${state.selectedRank}"]`)?.scrollIntoView({ block: "nearest" });
  }

  function resetToDefaultFilter() {
    const pref = state.workspaceMeta?.detected_prefix || "A";
    applyFilterToControls({
      focus_track: "data",
      rank_mode: "balanced",
      min_credits: 14,
      max_credits: 18,
      allowed_prefixes: [pref],
      max_workload: 3,
      max_d1_edits: 2,
      min_gap_periods: 2,
      exclude_projects: true,
      tier2_mode: "balanced",
      retake_min_grade: "C+",
      max_retakes: null,
      allow_retake: true,
      prefer_retake_over_hard_specialty: false,
      allow_d1_edits: true,
      exclude_full: true,
      assume_current_term_passed: true,
      enforce_tctl_gate: true,
      exclude_unmet_kn_specialty: true,
      exclude_political_skip: true,
      forbid_same_day_switch: false,
      pinned_codes: [],
      excluded_codes: [],
    });
    runSolve();
  }

  /* ---- Global Event Bindings ---- */
  document.addEventListener("click", (e) => {
    if (!$("profilePopover").hidden && !e.target.closest("#profileAnchor")) {
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
    }
    if (!$("alertsPopover").hidden && !e.target.closest("#alertsAnchor")) {
      $("alertsPopover").hidden = true;
      $("btnPlanAlerts").setAttribute("aria-expanded", "false");
    }
    if ($("scorePopover") && !$("scorePopover").hidden && !e.target.closest("#scoreAnchor")) {
      $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
    }
    if (!$("rubricPopover").hidden && !e.target.closest("#rubricAnchor")) {
      $("rubricPopover").hidden = true;
      $("btnRubric").setAttribute("aria-expanded", "false");
    }
    if (!$("coursePopover").hidden && !e.target.closest("#coursePopover") && !e.target.closest("[data-slot]")) {
      closeCoursePopover();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (state.activeModal) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeModal(state.activeModal, true);
        return;
      }
      if (e.key === "Tab") {
        const focusables = getFocusable(state.activeModal);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
      return;
    }

    if (e.key === "Escape") {
      if (!$("coursePopover").hidden) closeCoursePopover();
      if (!$("profilePopover").hidden) {
        $("profilePopover").hidden = true;
        $("btnProfile").setAttribute("aria-expanded", "false");
      }
      if (!$("alertsPopover").hidden) {
        $("alertsPopover").hidden = true;
        $("btnPlanAlerts").setAttribute("aria-expanded", "false");
      }
      if ($("scorePopover") && !$("scorePopover").hidden) {
        $("scorePopover").hidden = true;
        $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      }
      if (!$("rubricPopover").hidden) {
        $("rubricPopover").hidden = true;
        $("btnRubric").setAttribute("aria-expanded", "false");
      }
      return;
    }

    const active = document.activeElement;
    if (active && (["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName) || active.isContentEditable)) {
      return;
    }
    if (!state.hasWorkspace || e.ctrlKey || e.metaKey || e.altKey) return;

    if (e.key === "/") {
      e.preventDefault();
      (state.railMode === "courses" ? $("inpCandidateSearch") : $("inpClusterSearch"))?.focus();
    } else if (e.key === "[" || e.key === "ArrowUp") {
      e.preventDefault();
      stepSelectedPlan(-1);
    } else if (e.key === "]" || e.key === "ArrowDown") {
      e.preventDefault();
      stepSelectedPlan(1);
    }
  });

  window.addEventListener("hashchange", () => {
    if (!state.hasWorkspace) return;
    applyHashToState();
    renderApp();
  });

  // Popovers & Modals
  $("btnProfile").addEventListener("click", () => {
    const open = $("profilePopover").hidden;
    $("profilePopover").hidden = !open;
    $("btnProfile").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseProfile").addEventListener("click", () => {
    $("profilePopover").hidden = true;
    $("btnProfile").setAttribute("aria-expanded", "false");
  });

  $("btnClearSession")?.addEventListener("click", async () => {
    try {
      const data = await apiPost("/api/session/clear", {});
      if (data.csrf_token) {
        csrfToken = data.csrf_token;
        document.querySelector('meta[name="csrf-token"]')?.setAttribute("content", csrfToken);
      }
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      state.selectedRank = 1;
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
      await refreshState();
      showToast("Đã xóa sạch dữ liệu phiên khỏi RAM");
    } catch (err) {
      showToast(`Không thể xóa phiên: ${err.message}`, "error");
    }
  });

  $("btnPlanAlerts").addEventListener("click", () => {
    const open = $("alertsPopover").hidden;
    if (open && $("scorePopover") && !$("scorePopover").hidden) {
      $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
    }
    $("alertsPopover").hidden = !open;
    $("btnPlanAlerts").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseAlerts").addEventListener("click", () => {
    $("alertsPopover").hidden = true;
    $("btnPlanAlerts").setAttribute("aria-expanded", "false");
  });

  $("btnPlanScore")?.addEventListener("click", () => {
    const pop = $("scorePopover");
    if (!pop) return;
    const open = pop.hidden;
    if (open && !$("alertsPopover").hidden) {
      $("alertsPopover").hidden = true;
      $("btnPlanAlerts").setAttribute("aria-expanded", "false");
    }
    pop.hidden = !open;
    $("btnPlanScore").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseScore")?.addEventListener("click", () => {
    if ($("scorePopover")) $("scorePopover").hidden = true;
    $("btnPlanScore")?.setAttribute("aria-expanded", "false");
  });

  $("btnRubric").addEventListener("click", () => {
    const open = $("rubricPopover").hidden;
    $("rubricPopover").hidden = !open;
    $("btnRubric").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseRubric").addEventListener("click", () => {
    $("rubricPopover").hidden = true;
    $("btnRubric").setAttribute("aria-expanded", "false");
  });
  $("rubricPopover")?.addEventListener("click", (e) => {
    const tabBtn = e.target.closest("[data-rubric-tab]");
    if (!tabBtn) return;
    const activeTab = tabBtn.dataset.rubricTab;
    $("rubricPopover").querySelectorAll("[data-rubric-tab]").forEach((btn) => {
      const on = btn.dataset.rubricTab === activeTab;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    if ($("rubricWorkloadPane")) $("rubricWorkloadPane").hidden = activeTab !== "workload";
    if ($("rubricRankingPane")) $("rubricRankingPane").hidden = activeTab !== "ranking";
  });

  $("btnOpenSettings").addEventListener("click", (e) => {
    openModal($("settingsDrawer"), e.currentTarget, $("btnCloseSettings"));
  });
  $("btnCloseSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("btnDoneSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("settingsDrawer").addEventListener("click", (e) => {
    if (e.target === $("settingsDrawer")) closeModal($("settingsDrawer"), true);
  });

  $("btnOpenLogin").addEventListener("click", (e) => {
    state.forceAccountSwitch = false;
    state.quickRefreshCodes = [];
    if ($("quickRefreshBanner")) $("quickRefreshBanner").hidden = true;
    $("loginFormError").hidden = true;
    applyDeploymentModeUi();
    openModal(
      $("loginModal"),
      e.currentTarget,
      state.hasMybkSession && !state.publicDemo
        ? $("btnRescanWithSession")
        : state.loginMode === "credentials"
          ? $("inpMybkUser")
          : $("btnCloseModal")
    );
  });

  $("btnRescanWithSession")?.addEventListener("click", async () => {
    await submitMybkScan({
      mode: "session",
      username: "",
      password: "",
      headless: true,
      targetDotHint: $("inpDotHint").value,
      onlyCodes: state.quickRefreshCodes,
      errorEl: $("loginFormError"),
      submitBtnEl: $("btnRescanWithSession"),
      closeLoginModal: true,
    });
  });

  $("btnSwitchAccount")?.addEventListener("click", () => {
    state.forceAccountSwitch = true;
    applyDeploymentModeUi();
    $("inpMybkUser")?.focus();
  });

  $("headerDotWindow")?.addEventListener("click", () => {
    state.stageView = "steps";
    state.mobileTab = "steps";
    renderApp();
  });
  $("btnCloseModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("btnCancelModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("loginModal").addEventListener("click", (e) => {
    if (e.target === $("loginModal")) closeModal($("loginModal"), true);
  });

  function wirePassToggle(btnId, inputId) {
    $(btnId)?.addEventListener("click", () => {
      const inp = $(inputId);
      if (!inp) return;
      const isPass = inp.type === "password";
      inp.type = isPass ? "text" : "password";
      $(btnId).textContent = isPass ? "Ẩn" : "Hiện";
    });
  }
  wirePassToggle("btnTogglePass", "inpMybkPass");
  wirePassToggle("btnLandingTogglePass", "inpLandingPass");

  document.querySelectorAll("#loginModal .mode-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.loginMode = b.dataset.mode;
      document.querySelectorAll("#loginModal .mode-btn").forEach((m) => {
        const on = m.dataset.mode === state.loginMode;
        m.classList.toggle("is-active", on);
        m.setAttribute("aria-selected", String(on));
      });
      $("credFields").hidden = state.loginMode !== "credentials";
      $("interactiveNote").hidden = state.loginMode !== "interactive";
    });
  });

  document.querySelectorAll("#landingModeSwitch [data-landing-mode]").forEach((b) => {
    b.addEventListener("click", () => {
      state.landingLoginMode = b.dataset.landingMode;
      document.querySelectorAll("#landingModeSwitch [data-landing-mode]").forEach((m) => {
        const on = m.dataset.landingMode === state.landingLoginMode;
        m.classList.toggle("is-active", on);
        m.setAttribute("aria-selected", String(on));
      });
      $("landingCredFields").hidden = state.landingLoginMode !== "credentials";
      $("landingInteractiveNote").hidden = state.landingLoginMode !== "interactive";
    });
  });

  async function submitMybkScan({
    mode,
    username,
    password,
    headless,
    targetDotHint,
    onlyCodes,
    errorEl,
    passInputEl,
    submitBtnEl,
    closeLoginModal,
  }) {
    if (errorEl) errorEl.hidden = true;
    const resolvedMode =
      mode === "session" ? "session" : state.allowInteractiveBrowser ? mode : "credentials";
    const payload = {
      mode: resolvedMode,
      username: (username || "").trim(),
      password: password || "",
      headless: state.allowInteractiveBrowser ? Boolean(headless) : true,
      target_dot_hint: (targetDotHint || "").trim(),
    };
    if (Array.isArray(onlyCodes) && onlyCodes.length) {
      payload.only_codes = onlyCodes;
    }
    if (payload.mode === "credentials" && (!payload.username || !payload.password)) {
      if (errorEl) {
        errorEl.hidden = false;
        errorEl.textContent = "Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.";
      }
      return;
    }
    if (submitBtnEl) submitBtnEl.disabled = true;
    try {
      await apiPost("/api/scan/start", payload);
      if (passInputEl) passInputEl.value = "";
      if (closeLoginModal) closeModal($("loginModal"), false);
      showScanBanner({
        status: "running",
        percent: 5,
        message: "Đang khởi chạy phiên quét MyBK chỉ đọc...",
        allowed_requests: 0,
        blocked_requests: 0,
      });
      startScanPolling();
    } catch (err) {
      if (String(err.message || "").includes("SESSION_EXPIRED")) {
        handleSessionExpired(onlyCodes);
      } else if (errorEl) {
        errorEl.hidden = false;
        errorEl.textContent = err.message;
      } else {
        showToast(`Lỗi quét MyBK: ${err.message}`, "error");
      }
    } finally {
      if (submitBtnEl) submitBtnEl.disabled = false;
    }
  }

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (state.hasMybkSession && !state.forceAccountSwitch && !state.publicDemo) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: $("inpDotHint").value,
        onlyCodes: state.quickRefreshCodes,
        errorEl: $("loginFormError"),
        submitBtnEl: $("btnRescanWithSession"),
        closeLoginModal: true,
      });
      return;
    }
    await submitMybkScan({
      mode: state.loginMode,
      username: $("inpMybkUser").value,
      password: $("inpMybkPass").value,
      headless: $("chkHeadless").checked,
      targetDotHint: $("inpDotHint").value,
      onlyCodes: state.quickRefreshCodes,
      errorEl: $("loginFormError"),
      passInputEl: $("inpMybkPass"),
      submitBtnEl: $("btnStartScan"),
      closeLoginModal: true,
    });
  });

  $("landingLoginForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    await submitMybkScan({
      mode: state.landingLoginMode,
      username: $("inpLandingUser").value,
      password: $("inpLandingPass").value,
      headless: $("chkLandingHeadless")?.checked,
      targetDotHint: $("inpLandingDotHint")?.value || "",
      errorEl: $("landingFormError"),
      passInputEl: $("inpLandingPass"),
      submitBtnEl: $("btnLandingSubmit"),
      closeLoginModal: false,
    });
  });

  $("btnLoadCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingUploadJson")?.addEventListener("click", () => $("inpJsonUpload")?.click());

  // Filter Bar & Drawer Auto-Solve
  $("quickPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-preset]");
    if (!btn) return;
    const preset = QUICK_PRESETS[btn.dataset.preset];
    if (!preset) return;
    const cur = readFilterFromControls();
    const nextFlt = {
      ...cur,
      max_workload: preset.max_workload,
      tier2_mode: preset.tier2_mode,
      rank_mode: preset.rank_mode || "balanced",
      min_credits: preset.min_credits,
      max_credits: preset.max_credits,
      forbid_same_day_switch: preset.forbid_same_day_switch,
      allow_retake: preset.tier2_mode !== "new_only",
      prefer_retake_over_hard_specialty: preset.tier2_mode === "prefer_retake",
    };
    if (preset.retake_min_grade) {
      nextFlt.retake_min_grade = preset.retake_min_grade;
    }
    applyFilterToControls(nextFlt);
    scheduleAutoSolve(0);
    showToast("Đã chọn chế độ: " + preset.label);
  });

  $("selFocus").addEventListener("change", () => scheduleAutoSolve(0));
  $("selRankMode")?.addEventListener("change", () => {
    syncPresetChips(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("selMaxWorkload").addEventListener("change", () => {
    syncPresetChips(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("selPrefix").addEventListener("change", () => scheduleAutoSolve(0));
  $("inpMinTc").addEventListener("input", () => scheduleAutoSolve(300));
  $("inpMaxTc").addEventListener("input", () => scheduleAutoSolve(300));

  $("advancedForm").addEventListener("change", (e) => {
    if (e.target.id === "chkKeepD1") {
      $("inpMaxD1Edits").value = e.target.checked ? 0 : 2;
    }
    if (e.target.id === "selTier2Mode") {
      syncRetakeSubRow();
    }
    syncPresetChips(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("inpMaxD1Edits").addEventListener("input", () => {
    $("chkKeepD1").checked = Number($("inpMaxD1Edits").value) === 0;
    scheduleAutoSolve(300);
  });
  $("inpMinGap").addEventListener("input", () => scheduleAutoSolve(300));
  $("btnResetFilters").addEventListener("click", () => {
    resetToDefaultFilter();
    closeModal($("settingsDrawer"), false);
  });

  // Left Rail Controls
  document.querySelectorAll(".rail-tab").forEach((b) => {
    b.addEventListener("click", () => {
      state.railMode = b.dataset.rail;
      renderApp();
    });
  });

  $("creditFilterChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tc]");
    if (!btn) return;
    state.creditFilter = btn.dataset.tc;
    renderCreditChips();
    renderPlansRail();
    syncUrlHash();
  });

  $("inpClusterSearch").addEventListener("input", (e) => {
    state.clusterQuery = e.target.value;
    renderPlansRail();
    syncUrlHash();
  });

  $("clusterList").addEventListener("click", (e) => {
    const card = e.target.closest("[data-select-rank]");
    if (!card) return;
    state.selectedRank = Number(card.dataset.selectRank);
    if (window.innerWidth <= 768) {
      state.mobileTab = "calendar";
      state.stageView = "calendar";
      renderApp();
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    renderPlansRail();
    renderSelectedPlanStage();
    syncUrlHash();
  });

  // Mobile Bottom Nav, Filter Strip, Day Agenda & JSON File Upload
  $("mobileBottomNav")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mobile-tab]");
    if (!btn) return;
    const tab = btn.dataset.mobileTab;
    state.mobileTab = tab;
    if (tab === "plans") state.railMode = "plans";
    else if (tab === "courses") state.railMode = "courses";
    else if (tab === "calendar") state.stageView = "calendar";
    else if (tab === "steps" && state.stageView === "calendar") state.stageView = "steps";
    closeCoursePopover();
    renderApp();
    window.scrollTo({ top: 0, behavior: "auto" });
  });

  $("btnMobileFilterToggle")?.addEventListener("click", () => {
    state.mobileFiltersOpen = !state.mobileFiltersOpen;
    applyMobileState();
  });

  $("btnMobileRubric")?.addEventListener("click", (e) => {
    e.stopPropagation();
    const pop = $("rubricPopover");
    const open = pop.hidden;
    pop.hidden = !open;
    $("btnRubric")?.setAttribute("aria-expanded", String(open));
  });

  $("btnMobileSettings")?.addEventListener("click", (e) => {
    openModal($("settingsDrawer"), e.currentTarget, $("selTier2Mode"));
  });

  $("mobileDayTabs")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mob-day]");
    if (!btn) return;
    const val = btn.dataset.mobDay;
    if (val === "GRID") {
      state.mobileCalendarGrid = !state.mobileCalendarGrid;
    } else {
      state.mobileCalendarGrid = false;
      state.mobileDay = val;
    }
    renderSelectedPlanStage();
  });

  $("mobileAgendaList")?.addEventListener("click", (e) => {
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
    } catch {
      // Ignore parse errors.
    }
  });

  $("btnUploadJson")?.addEventListener("click", () => {
    $("inpJsonUpload")?.click();
  });

  $("inpJsonUpload")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      await apiPost("/api/workspace/load", { source: "json", workspace: parsed });
      state.selectedRank = 1;
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      closeModal($("loginModal"), false);
      await refreshState();
      showToast(`Đã nạp dữ liệu từ ${file.name}`);
    } catch (err) {
      showToast(err.message || "File JSON không đúng định dạng WorkspaceData", true);
    } finally {
      e.target.value = "";
    }
  });

  $("candidateRoleChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cand-role]");
    if (!btn) return;
    state.candidateRoleFilter = btn.dataset.candRole;
    renderCoursePickerRail();
  });

  $("inpCandidateSearch").addEventListener("input", (e) => {
    state.candidateQuery = e.target.value;
    renderCoursePickerRail();
  });

  $("courseCardsList").addEventListener("click", (e) => {
    const pinBtn = e.target.closest("[data-toggle-pin]");
    if (pinBtn) {
      const code = pinBtn.dataset.togglePin;
      if (state.pinnedCodes.has(code)) {
        state.pinnedCodes.delete(code);
        showToast(`Đã bỏ ghim ${code}`);
      } else {
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
        showToast(`Đã ghim ${code}`);
      }
      renderPinChips();
      runSolve();
      return;
    }
    const excBtn = e.target.closest("[data-add-exclude]");
    if (excBtn) {
      const code = excBtn.dataset.addExclude;
      state.excludedCodes.add(code);
      state.pinnedCodes.delete(code);
      showToast(`Đã bỏ ${code}`);
      renderPinChips();
      runSolve();
    }
  });

  $("pinChips").addEventListener("click", (e) => {
    const unpin = e.target.closest("[data-unpin]");
    if (unpin) {
      state.pinnedCodes.delete(unpin.dataset.unpin);
      renderPinChips();
      runSolve();
      return;
    }
    const unex = e.target.closest("[data-unexclude]");
    if (unex) {
      state.excludedCodes.delete(unex.dataset.unexclude);
      renderPinChips();
      runSolve();
    }
  });

  $("btnClearPins").addEventListener("click", () => {
    state.pinnedCodes.clear();
    state.excludedCodes.clear();
    renderPinChips();
    runSolve();
  });

  // Stage Controls & Calendar Popover
  document.querySelectorAll(".view-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.stageView = b.dataset.view;
      renderApp();
    });
  });

  $("btnPrevPlan").addEventListener("click", () => stepSelectedPlan(-1));
  $("btnNextPlan").addEventListener("click", () => stepSelectedPlan(1));

  $("timetableGrid").addEventListener("click", (e) => {
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
    } catch {
      // Ignore parse errors.
    }
  });

  $("btnCloseCoursePop").addEventListener("click", closeCoursePopover);

  $("solveErrorBanner").addEventListener("click", (e) => {
    const recBtn = e.target.closest("[data-recover]");
    if (!recBtn) return;
    const action = recBtn.dataset.recover;
    if (action === "reset") {
      resetToDefaultFilter();
      return;
    }
    const cur = readFilterFromControls();
    if (action === "workload4") cur.max_workload = 4;
    else if (action === "d1edits3") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = 3;
    } else if (action === "notctl") {
      cur.enforce_tctl_gate = false;
      cur.exclude_unmet_kn_specialty = false;
      cur.exclude_political_skip = false;
    } else if (action === "clearpins") cur.pinned_codes = [];
    applyFilterToControls(cur);
    runSolve();
  });

  $("inpExcludedSearch").addEventListener("input", (e) => {
    state.excludedQuery = e.target.value;
    renderExcludedView();
  });

  async function handleExportPlan() {
    const { blob, disposition } = await apiPost("/api/export/plan.csv", {
      rank: state.selectedRank,
    });
    downloadCsvBlob(blob, `hcmut_plan_${state.selectedRank}.csv`, disposition);
  }

  $("btnExportPlanCsv").addEventListener("click", handleExportPlan);
  $("btnExportPlanCsv2").addEventListener("click", handleExportPlan);
  $("btnExportAllCsv").addEventListener("click", async () => {
    const { blob, disposition } = await apiPost("/api/export/clusters.csv", {});
    downloadCsvBlob(blob, "hcmut_clusters.csv", disposition);
  });

  // Boot
  refreshState().catch((err) => {
    console.error(err);
  });
})();

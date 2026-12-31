  function normalizeHcmutUsernameClient(raw) {
    return String(raw || "")
      .trim()
      .replace(/@hcmut\.edu\.vn$/i, "");
  }

  function resetPassVisibility(btnId, inputId) {
    const inp = $(inputId);
    const btn = $(btnId);
    if (inp) inp.type = "password";
    if (btn) {
      btn.setAttribute("aria-pressed", "false");
      btn.setAttribute("aria-label", "Hiện mật khẩu");
      const lbl = btn.querySelector(".pass-toggle-label");
      if (lbl) lbl.textContent = "Hiện";
      else btn.textContent = "Hiện";
    }
  }

  function wirePassToggle(btnId, inputId) {
    const btn = $(btnId);
    btn?.addEventListener("click", () => {
      const inp = $(inputId);
      if (!inp) return;
      const showPlain = inp.type === "password";
      inp.type = showPlain ? "text" : "password";
      btn.setAttribute("aria-pressed", String(showPlain));
      btn.setAttribute("aria-label", showPlain ? "Ẩn mật khẩu" : "Hiện mật khẩu");
      const lbl = btn.querySelector(".pass-toggle-label");
      if (lbl) lbl.textContent = showPlain ? "Ẩn" : "Hiện";
      else btn.textContent = showPlain ? "Ẩn" : "Hiện";
      sfx()?.playToggle(showPlain);
    });
  }
  wirePassToggle("btnToggleMybkPass", "inpMybkPass");
  wirePassToggle("btnToggleLandingPass", "inpLandingPass");

  function updateUsernameInlineHint(inputEl, hintEl) {
    if (!inputEl || !hintEl) return;
    const raw = String(inputEl.value || "").trim();
    hintEl.classList.remove("is-warn", "is-info");
    if (!raw) {
      hintEl.hidden = true;
      hintEl.textContent = "";
      return;
    }
    if (/^\d{6,9}$/.test(raw)) {
      hintEl.hidden = false;
      hintEl.classList.add("is-warn");
      hintEl.textContent = "Lưu ý: MyBK SSO dùng BKNetID (vd: ten.nguyen123), không dùng MSSV.";
      return;
    }
    if (/@hcmut\.edu\.vn$/i.test(raw)) {
      hintEl.hidden = false;
      hintEl.classList.add("is-info");
      hintEl.textContent = "Sẽ tự bỏ đuôi @hcmut.edu.vn khi đăng nhập.";
      return;
    }
    if (raw.includes("@")) {
      hintEl.hidden = false;
      hintEl.classList.add("is-warn");
      hintEl.textContent = "Không dùng email ngoài — hãy nhập BKNetID của trường.";
      return;
    }
    hintEl.hidden = true;
    hintEl.textContent = "";
  }

  function wireUsernameInlineHint(inputId, hintId) {
    const inp = $(inputId);
    const hint = $(hintId);
    if (!inp || !hint) return;
    const sync = () => updateUsernameInlineHint(inp, hint);
    inp.addEventListener("input", sync);
    inp.addEventListener("blur", sync);
  }
  wireUsernameInlineHint("inpLandingUser", "landingUserHint");
  wireUsernameInlineHint("inpMybkUser", "loginUserHint");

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
      syncAuthSubmitLabels();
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
      syncAuthSubmitLabels();
    });
  });

  async function submitMybkScan({
    mode,
    username,
    password,
    headless,
    targetDotHint,
    onlyCodes,
    extraCodes = [],
    tkbOnly = false,
    errorEl,
    passInputEl,
    submitBtnEl,
    closeLoginModal,
  }) {
    if (errorEl) errorEl.hidden = true;
    const resolvedMode =
      mode === "session" ? "session" : state.allowInteractiveBrowser ? mode : "credentials";
    const normalizedOnlyCodes = Array.isArray(onlyCodes) ? [...onlyCodes] : [];
    const normalizedExtraCodes = parseExtraCourseCodesInput(extraCodes);
    const busySlots = getCustomBusySlotsPayload();
    const payload = {
      mode: resolvedMode,
      username: normalizeHcmutUsernameClient(username),
      password: password || "",
      headless: state.allowInteractiveBrowser ? Boolean(headless) : true,
      target_dot_hint: (targetDotHint || "").trim(),
      tkb_only: Boolean(tkbOnly),
    };
    if (normalizedOnlyCodes.length) {
      payload.only_codes = normalizedOnlyCodes;
    }
    if (normalizedExtraCodes.length) {
      payload.extra_codes = normalizedExtraCodes;
    }
    if (busySlots.length) {
      payload.custom_busy_slots = busySlots;
    }
    if (payload.mode === "credentials" && (!payload.username || !payload.password)) {
      if (errorEl) {
        errorEl.hidden = false;
        errorEl.textContent = "Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.";
      }
      return;
    }
    let submitLabelTarget = null;
    let submitOrigLabel = "";
    if (submitBtnEl) {
      submitBtnEl.disabled = true;
      submitLabelTarget =
        submitBtnEl.querySelector?.("#quickSeatLabel, span:not(.session-live-dot)") || submitBtnEl;
      submitOrigLabel = submitLabelTarget.textContent || "";
      submitLabelTarget.textContent = resolvedMode === "interactive" ? "Đang mở Edge..." : "Đang quét...";
    }
    const useInlineBanner =
      normalizedOnlyCodes.length > 0 && !tkbOnly && Boolean(state.hasWorkspace && state.result);
    state.scanInlineMode = useInlineBanner;
    state.scanRunToken += 1;
    const runToken = state.scanRunToken;
    state.activeScanOnlyCodes = normalizedOnlyCodes;
    state.activeScanTkbOnly = Boolean(tkbOnly);
    state.lastScanMeta = {
      mode: resolvedMode,
      targetDotHint: payload.target_dot_hint,
      onlyCodes: normalizedOnlyCodes,
      extraCodes: normalizedExtraCodes,
      tkbOnly: Boolean(tkbOnly),
    };
    if (closeLoginModal) closeModal($("loginModal"), false);
    renderScanProgressUi("running", {
      status: "running",
      stage: "login",
      percent: 5,
      message: tkbOnly
        ? "Đang khởi chạy quét nhanh TKB hiện tại từ MyBK..."
        : normalizedOnlyCodes.length
          ? `Đang kiểm tra nhanh sĩ số cho ${normalizedOnlyCodes.length} môn...`
          : "Đang khởi chạy phiên quét MyBK chỉ đọc...",
      allowed_requests: 0,
      blocked_requests: 0,
      blocked_urls: [],
      student_name: state.studentName,
    });
    try {
      const startRes = await apiPost("/api/scan/start", payload);
      if (passInputEl) {
        passInputEl.value = "";
        resetPassVisibility(
          passInputEl.id === "inpLandingPass" ? "btnToggleLandingPass" : "btnToggleMybkPass",
          passInputEl.id
        );
      }
      if (startRes && startRes.stage === "queued" && Number(startRes.queue_position) > 0) {
        renderScanProgressUi("running", {
          status: "running",
          stage: "queued",
          percent: Number(startRes.percent || 5),
          message: startRes.message || "Đang chờ tới lượt quét MyBK...",
          queue_position: Number(startRes.queue_position || 0),
          queue_total: Number(startRes.queue_total || 0),
          queue_eta_seconds: Number(startRes.queue_eta_seconds || 0),
          allowed_requests: 0,
          blocked_requests: 0,
          blocked_urls: [],
          student_name: state.studentName,
        });
      }
      startScanProgressStream(runToken);
    } catch (err) {
      if (passInputEl) {
        passInputEl.value = "";
        resetPassVisibility(
          passInputEl.id === "inpLandingPass" ? "btnToggleLandingPass" : "btnToggleMybkPass",
          passInputEl.id
        );
      }
      state.activeScanOnlyCodes = [];
      state.activeScanTkbOnly = false;
      state.scanInlineMode = false;
      const isQueueFull = err?.status === 503 || err?.code === "QUEUE_FULL";
      const errMsg = String(
        err?.message ||
          (isQueueFull
            ? "Hàng đợi quét MyBK đang đầy — vui lòng đợi ít giây rồi thử lại."
            : "Không thể khởi chạy phiên quét MyBK.")
      );
      if (errMsg.includes("SESSION_EXPIRED") || err?.code === "SESSION_EXPIRED" || err?.status === 401) {
        state.hasMybkSession = false;
        state.mybkSessionAgeSeconds = null;
        state.studentName = "";
        state.forceAccountSwitch = true;
        state.loginContext = "session_expired";
        applyDeploymentModeUi();
        if (useInlineBanner) {
          renderInlineScanBanner("hidden");
          handleSessionExpired(normalizedOnlyCodes, Boolean(tkbOnly));
          return;
        }
      }
      if (useInlineBanner) {
        renderInlineScanBanner("error", { error: errMsg });
        showToast(errMsg, "error");
        setTimeout(() => {
          if (!isScanStreamActive()) renderInlineScanBanner("hidden");
        }, 4500);
        return;
      }
      renderScanScreen("error", {
        status: "error",
        stage: isQueueFull ? "queued" : "login",
        code: isQueueFull ? "QUEUE_FULL" : String(err?.code || ""),
        error: errMsg,
        allowed_requests: 0,
        blocked_requests: 0,
        blocked_urls: [],
      });
    } finally {
      if (submitBtnEl) {
        submitBtnEl.disabled = false;
        if (submitLabelTarget && submitOrigLabel) {
          submitLabelTarget.textContent = submitOrigLabel;
        }
        syncAuthSubmitLabels();
      }
    }
  }

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const extraCodes = parseExtraCourseCodesInput($("inpScanExtraCodes")?.value || "");
    if (state.hasMybkSession && !state.forceAccountSwitch && !state.publicDemo) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: resolveLoginModalDotHint(),
        onlyCodes: state.quickRefreshCodes,
        extraCodes,
        tkbOnly: state.tkbOnlyScan,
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
      targetDotHint: resolveLoginModalDotHint(),
      onlyCodes: state.quickRefreshCodes,
      extraCodes,
      tkbOnly: state.tkbOnlyScan,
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
      extraCodes: parseExtraCourseCodesInput($("inpLandingExtraCodes")?.value || ""),
      errorEl: $("landingFormError"),
      passInputEl: $("inpLandingPass"),
      submitBtnEl: $("btnLandingSubmit"),
      closeLoginModal: false,
    });
  });

  $("btnLoadCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingUploadJson")?.addEventListener("click", () => $("inpJsonUpload")?.click());

  $("btnScanEnterNow")?.addEventListener("click", () => {
    enterWorkspaceFromScanScreen(Boolean(state.lastScanMeta?.tkbOnly), {
      alreadyRendered: state.handledDoneScanToken === state.scanRunToken,
    });
  });

  $("btnScanRetryEdge")?.addEventListener("click", async () => {
    if (!state.allowInteractiveBrowser || state.publicDemo) return;
    const meta = state.lastScanMeta || {};
    await submitMybkScan({
      mode: "interactive",
      username: "",
      password: "",
      headless: false,
      targetDotHint: meta.targetDotHint || (meta.onlyCodes?.length ? state.workspaceMeta?.dot_dk_name || "" : ""),
      onlyCodes: Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
      extraCodes: Array.isArray(meta.extraCodes) ? meta.extraCodes : [],
      tkbOnly: Boolean(meta.tkbOnly),
      submitBtnEl: $("btnScanRetryEdge"),
      closeLoginModal: false,
    });
  });

  $("btnScanRetry")?.addEventListener("click", async () => {
    const meta = state.lastScanMeta || {};
    const lastErr = String(state.lastScanError || "");
    const needsRelogin =
      lastErr.includes("SESSION_EXPIRED") || !state.hasMybkSession || state.publicDemo;
    if (!needsRelogin) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: meta.targetDotHint || (meta.onlyCodes?.length ? state.workspaceMeta?.dot_dk_name || "" : ""),
        onlyCodes: Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
        extraCodes: Array.isArray(meta.extraCodes) ? meta.extraCodes : [],
        tkbOnly: Boolean(meta.tkbOnly),
        submitBtnEl: $("btnScanRetry"),
        closeLoginModal: false,
      });
      return;
    }
    renderScanScreen("hidden");
    if (state.hasWorkspace && state.result) {
      handleSessionExpired(
        Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
        Boolean(meta.tkbOnly)
      );
    } else {
      renderApp();
      if ($("landingFormError")) $("landingFormError").hidden = true;
      const userVal = String($("inpLandingUser")?.value || "").trim();
      if (userVal) {
        $("inpLandingPass")?.focus();
      } else {
        $("inpLandingUser")?.focus();
      }
    }
  });

  $("btnScanBack")?.addEventListener("click", () => {
    renderScanScreen("hidden");
    renderApp();
  });

  // Filter Bar & Drawer Auto-Solve
  $("quickPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-preset]");
    if (!btn) return;
    const preset = QUICK_PRESETS[btn.dataset.preset];
    if (!preset) return;
    if (!showBudgetValidation()) { $("inpBudgetVnd").focus(); return; }
    const policy = plannerTermPolicy();
    const summer = policy.kind === "summer";
    const cur = readFilterFromControls();
    const nextFlt = {
      ...cur,
      max_workload: preset.max_workload,
      tier2_mode: preset.tier2_mode,
      rank_mode: preset.rank_mode || "balanced",
      min_credits: summer ? policy.default_min_credits : preset.min_credits,
      max_credits: summer ? policy.default_max_credits : preset.max_credits,
      forbid_same_day_switch: preset.forbid_same_day_switch,
      allow_retake: preset.tier2_mode !== "new_only",
      prefer_retake_over_hard_specialty: preset.tier2_mode === "prefer_retake",
    };
    if (preset.retake_min_grade) {
      nextFlt.retake_min_grade = preset.retake_min_grade;
    }
    applyFilterToControls(nextFlt);
    scheduleAutoSolve(0);
    showToast("Đã chọn chế độ: " + (summer ? `${btn.textContent} · ${nextFlt.min_credits}–${nextFlt.max_credits} TC` : preset.label));
  });

  $("selFocus").addEventListener("change", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("selRankMode")?.addEventListener("change", () => {
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("selMaxWorkload").addEventListener("change", () => {
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    updateFilterSummary();
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("selPrefix").addEventListener("change", () => {
    renderPrefixMultiChips(parsePrefixListValue($("selPrefix")?.value));
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("stageTuitionHint").addEventListener("click", showTuitionBreakdown);
  $("summerNotice").addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-edit-budget]");
    if (trigger) openModal($("settingsDrawer"), trigger, $("inpBudgetVnd"));
  });
  $("inpBudgetVnd").addEventListener("input", () => {
    showBudgetValidation();
    selectRoadmapInput(null);
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(350);
  });
  $("inpMinTc").addEventListener("input", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("inpMaxTc").addEventListener("input", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });

  $("advancedForm").addEventListener("click", (e) => {
    const segBtn = e.target.closest("[data-sync-select] .seg-btn");
    if (segBtn) {
      const group = segBtn.closest("[data-sync-select]");
      const selEl = group ? $(group.dataset.syncSelect) : null;
      if (!selEl) return;
      const nextVal = segBtn.dataset.val ?? "";
      if (selEl.value !== nextVal) {
        selEl.value = nextVal;
        selEl.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        syncDrawerUi(readFilterFromControls());
      }
      return;
    }

    const prefChip = e.target.closest("#prefixMultiChips [data-prefix-toggle]");
    if (prefChip) {
      const code = String(prefChip.dataset.prefixToggle || "").trim().toUpperCase();
      if (!code) return;
      const curList = parsePrefixListValue($("selPrefix")?.value);
      const nextList = curList.includes(code)
        ? curList.filter((c) => c !== code)
        : [...curList, code].slice(0, 8);
      renderPrefixOptions(nextList);
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      updateFilterSummary();
      syncDrawerUi(flt);
      scheduleAutoSolve(0);
      return;
    }

    const zcChip = e.target.closest("#zeroCreditBucketChips [data-zc-bucket]");
    if (zcChip) {
      const bid = String(zcChip.dataset.zcBucket || "").trim().toLowerCase();
      if (!bid) return;
      if (state.zeroCreditBuckets.has(bid)) {
        state.zeroCreditBuckets.delete(bid);
      } else {
        state.zeroCreditBuckets.add(bid);
      }
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      updateFilterSummary();
      syncDrawerUi(flt);
      scheduleAutoSolve(0);
      return;
    }

    const stepBtn = e.target.closest("[data-stepper-for] .stepper-btn");
    if (stepBtn && !stepBtn.disabled) {
      const wrap = stepBtn.closest("[data-stepper-for]");
      const inp = wrap ? $(wrap.dataset.stepperFor) : null;
      if (!inp || inp.disabled) return;
      const delta = Number(stepBtn.dataset.step) || 0;
      const minVal = inp.min !== "" ? Number(inp.min) : 0;
      const maxVal = inp.max !== "" ? Number(inp.max) : 99;
      const curVal = Number.isFinite(Number(inp.value)) ? Number(inp.value) : minVal;
      const nextVal = Math.max(minVal, Math.min(maxVal, Math.round(curVal + delta)));
      inp.value = String(nextVal);
      if (inp.id === "inpMaxD1Edits" && nextVal === 0) {
        $("chkKeepD1").checked = true;
      }
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      syncDrawerUi(flt);
      scheduleAutoSolve(120);
    }
  });

  $("advancedForm").addEventListener("change", (e) => {
    if (["selFocus", "selRankMode", "selMaxWorkload", "selPrefix", "inpBudgetVnd"].includes(e.target.id)) {
      return;
    }
    if (e.target.id === "chkKeepD1") {
      $("inpMaxD1Edits").value = e.target.checked ? "0" : "2";
    }
    if (e.target.id === "selTier2Mode") {
      syncRetakeSubRow();
    }
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    updateFilterSummary();
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("inpMaxD1Edits").addEventListener("input", () => {
    const raw = $("inpMaxD1Edits").value.trim(); if (!raw) return;
    $("chkKeepD1").checked = Number(raw) === 0;
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("inpMinGap").addEventListener("input", () => {
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("btnDrawerRelax")?.addEventListener("click", (e) => {
    const action = e.currentTarget.dataset.relax || "reset";
    if (action === "reset") {
      resetToDefaultFilter();
      showToast("Đã đặt lại bộ lọc mặc định");
      return;
    }
    const cur = readFilterFromControls();
    clearEditStabilityAnchor();
    cur.anchor_mode = state.anchorMode;
    cur.anchor_plan_courses = state.anchorMode === "none" ? [] : state.anchorPlanCourses;
    if (action === "raise_max_credits") {
      const d1Credits = Number(state.result?.summary?.d1_credits || 0);
      const policy = plannerTermPolicy();
      cur.max_credits = Math.min(policy.credit_cap, Math.max(cur.max_credits, d1Credits || policy.default_max_credits));
    } else if (action === "allow_d1") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = 2;
    } else if (action === "allow_switch") {
      cur.forbid_same_day_switch = false;
    } else if (action === "gap0") {
      cur.forbid_same_day_switch = false;
      cur.min_gap_periods = 0;
    } else if (action === "workload4") {
      cur.max_workload = Math.max(Number(cur.max_workload) || 0, 4);
    } else if (action === "workload5") {
      cur.max_workload = 5;
    }
    applyFilterToControls(cur);
    runSolve();
  });
  $("btnResetFilters").addEventListener("click", () => {
    resetToDefaultFilter();
    showToast("Đã đặt lại bộ lọc mặc định");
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
    const demandBtn = e.target.closest("[data-demand-index]");
    if (demandBtn && state.result?.planning_state === "demand") {
      state.demandIndex = Number(demandBtn.dataset.demandIndex);
      if (window.innerWidth <= 768) {
        state.mobileTab = "calendar";
        state.stageView = "calendar";
        renderApp();
        $("stageTuitionHint").focus({ preventScroll: true });
      } else {
        renderPlansRail();
        renderSelectedPlanStage();
        $("clusterList").querySelector(`[data-demand-index="${state.demandIndex}"]`)?.focus({ preventScroll: true });
      }
      return;
    }
    const cmpBtn = e.target.closest("[data-compare-rank]");
    if (cmpBtn) {
      e.stopPropagation();
      const targetRank = Number(cmpBtn.dataset.compareRank);
      if (Number.isFinite(targetRank)) {
        openComparePlansModal(state.selectedRank, targetRank, cmpBtn);
      }
      return;
    }
    const card = e.target.closest("[data-select-rank]");
    if (!card) return;
    closeVariantPopover();
    state.selectedRank = Number(card.dataset.selectRank);
    if (window.innerWidth <= 768) {
      state.mobileTab = "calendar";
      state.stageView = "calendar";
      renderApp();
      syncSelectedPlanReminders({ refreshPreview: true });
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    renderPlansRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: true });
    syncUrlHash();
  });

  // Mobile Bottom Nav, Filter Strip, Day Agenda & JSON File Upload
  const mobileMore = $("mobileMore");
  window.matchMedia?.("(max-width: 768px)")?.addEventListener?.("change", ({ matches }) => {
    if (!matches) mobileMore?.hidePopover?.();
  });
  $("mobileBottomNav")?.addEventListener("keydown", (e) => {
    // Leave Tab, Escape and activation native; don't change the plan under the popover.
    if (mobileMore?.hidePopover && mobileMore.matches(":popover-open")) e.stopPropagation();
  });
  $("mobileBottomNav")?.addEventListener("click", (e) => {
    const btn = e.target.closest(".mobile-nav-btn[data-mobile-tab]");
    if (!btn) return;
    if (mobileMore?.hidePopover && mobileMore.contains(btn)) {
      mobileMore.hidePopover();
      $("btnMobileMore")?.focus({ preventScroll: true });
    }
    const tab = btn.dataset.mobileTab;
    if (tab === "bkalendar") {
      closeCoursePopover();
      openBkalendarView();
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    state.mobileTab = tab;
    if (tab === "plans") {
      state.railMode = "plans";
      if (state.stageView !== "calendar") {
        state.stageView = "calendar";
      }
    } else if (tab === "courses") {
      state.railMode = "courses";
      if (state.stageView !== "calendar") {
        state.stageView = "calendar";
      }
    } else if (tab === "calendar") {
      state.stageView = "calendar";
      state.lastPlannerView = "calendar";
    } else if (tab === "steps") {
      state.stageView = "steps";
      state.lastPlannerView = "calendar";
    } else if (tab === "gpa") {
      state.stageView = "gpa";
    }
    closeCoursePopover();
    renderApp();
    window.scrollTo({ top: 0, behavior: "auto" });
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
    const customCard = e.target.closest("[data-custom-block-id]");
    if (customCard && customCard.dataset.customBlockId) {
      openCustomBlockModal({
        tab: "custom",
        editId: customCard.dataset.customBlockId,
        sourceGrid: "timetable",
        triggerEl: customCard,
      });
      return;
    }
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
      if (!e.detail) $("coursePopover").querySelector("[data-repair-choose]")?.focus();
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
      resetWorkspaceTransientUiState();
      closeModal($("loginModal"), false);
      await refreshState();
      applyBkalAutoDefaults(true);
      showToast(`Đã nạp dữ liệu từ ${file.name}`);
    } catch (err) {
      showToast(err.message || "File JSON không đúng định dạng WorkspaceData", "error");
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
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const pinBtn = e.target.closest("[data-toggle-pin]");
    if (pinBtn) {
      const code = pinBtn.dataset.togglePin;
      if (state.pinnedCodes.has(code)) {
        captureEditStabilityAnchor({ excludeCodes: [code] });
        state.pinnedCodes.delete(code);
        sfx()?.playPop("out");
        showToast(`Đã bỏ ghim ${code}`);
      } else {
        captureEditStabilityAnchor();
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
        sfx()?.playPop("in");
        showToast(`Đã ghim ${code}`);
      }
      resetVariantState();
      renderPinChips();
      runSolve();
      return;
    }
    const excBtn = e.target.closest("[data-add-exclude]");
    if (excBtn) {
      const code = excBtn.dataset.addExclude;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.excludedCodes.add(code);
      state.pinnedCodes.delete(code);
      state.forceIncludeCodes.delete(code);
      delete state.lockedGroups[code];
      resetVariantState();
      sfx()?.playPop("out");
      showToast(`Đã bỏ ${code}`);
      renderPinChips();
      runSolve();
    }
  });

  $("pinChips").addEventListener("click", (e) => {
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const unlockBtn = e.target.closest("[data-unlock-group]");
    if (unlockBtn) {
      const code = unlockBtn.dataset.unlockGroup;
      if (code && state.lockedGroups[code]) {
        captureEditStabilityAnchor({ excludeCodes: [code] });
        delete state.lockedGroups[code];
        resetVariantState();
        sfx()?.playPop("out");
        showToast(`Đã bỏ khóa nhóm ${code}`);
        renderPinChips();
        runSolve();
      }
      return;
    }
    const unpin = e.target.closest("[data-unpin]");
    if (unpin) {
      const code = unpin.dataset.unpin;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.pinnedCodes.delete(code);
      resetVariantState();
      sfx()?.playPop("out");
      renderPinChips();
      runSolve();
      return;
    }
    const unex = e.target.closest("[data-unexclude]");
    if (unex) {
      const code = unex.dataset.unexclude;
      const wasD1 = isKnownD1CourseCode(code);
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.excludedCodes.delete(code);
      resetVariantState();
      sfx()?.playPop("in");
      renderPinChips();
      if (wasD1) showToast(`Đã khôi phục môn Đ1 ${code} — đang giải lại lịch!`);
      runSolve();
    }
  });

  $("btnClearPins").addEventListener("click", () => {
    state.pinnedCodes.clear();
    state.excludedCodes.clear();
    state.forceIncludeCodes.clear();
    state.lockedGroups = {};
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    resetVariantState();
    renderPinChips();
    runSolve();
  });

  // Topbar Primary Mode Switcher & Stage Sub-Views
  $("btnToggleSidebar")?.addEventListener("click", (e) => {
    if (isPointerTrigger(e)) sfx()?.playToggle(state.railCollapsed);
    state.railCollapsed = !state.railCollapsed;
    applyRailCollapsedState(true);
  });

  $("btnStepsPrevPlan")?.addEventListener("click", () => {
    $("btnPrevPlan")?.click();
  });

  $("btnStepsNextPlan")?.addEventListener("click", () => {
    $("btnNextPlan")?.click();
  });

  $("btnStepsMoreMenu")?.addEventListener("click", (e) => {
    const pop = $("stepsMorePopover");
    if (!pop) return;
    const willOpen = pop.hidden;
    if (willOpen) {
      closeThemePopover(false);
      closeUpdatesPopover();
      closeInlineHelpPopover();
    }
    pop.hidden = !willOpen;
    e.currentTarget.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) sfx()?.playTap();
  });

  $("stepsMorePopover")?.addEventListener("click", (e) => {
    if (e.target.closest("button")) {
      $("stepsMorePopover").hidden = true;
      $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
    }
  });

  $("btnToggleTmSettings")?.addEventListener("click", (e) => {
    const adv = $("tmAdvancedActions");
    if (!adv) return;
    const willOpen = adv.hidden;
    adv.hidden = !willOpen;
    e.currentTarget.setAttribute("aria-expanded", String(willOpen));
    e.currentTarget.classList.toggle("is-active", willOpen);
    sfx()?.playToggle(willOpen);
  });

  $("btnExcludedOpenFilter")?.addEventListener("click", () => {
    $("btnOpenSettings")?.click();
  });

  $("btnAddCustomBlockMobile")?.addEventListener("click", () => {
    $("btnAddCustomBlock")?.click();
  });

  $("conflictsSection")?.querySelector(".conflicts-head-left")?.addEventListener("click", () => {
    state.conflictsCollapsed = !state.conflictsCollapsed;
    renderExcludedView();
  });

  let lastStageSwitchAt = 0;

  function markStageSwitchSpeed(isInstant) {
    // Keep body.is-instant-stage-switch active until the next slow switch to a different view.
    // Removing it via a timer while the view is visible causes animation-name none -> stageViewEnter
    // and replays the entrance keyframe late.
    document.body.classList.toggle("is-instant-stage-switch", Boolean(isInstant));
  }

  document.querySelectorAll(".view-btn").forEach((b) => {
    b.addEventListener("click", (e) => {
      const nextView = b.dataset.view;
      if (!nextView) return;
      const pointer = isPointerTrigger(e);
      if (pointer) sfx()?.playTap();
      const isAlreadyActive = state.stageView === nextView;
      const now = performance.now();
      const isHighFreq = lastStageSwitchAt > 0 && now - lastStageSwitchAt < 900;
      const isInstantSwitch = !pointer || isHighFreq;
      lastStageSwitchAt = now;
      if (!isAlreadyActive) {
        markStageSwitchSpeed(isInstantSwitch);
      }

      const isTopModeSwitch = b.classList.contains("workspace-mode-btn");
      const useViewTransition = isTopModeSwitch && !isInstantSwitch && !isAlreadyActive;
      if (nextView === "bkalendar") {
        if (useViewTransition) {
          runWithViewTransition(() => openBkalendarView());
        } else {
          openBkalendarView();
        }
        return;
      }
      const applyView = () => {
        state.stageView = nextView;
        if (state.stageView === "calendar") {
          state.lastPlannerView = "calendar";
        }
        if (state.stageView === "gpa") state.mobileTab = "gpa";
        else if (state.stageView === "calendar") state.mobileTab = "calendar";
        else if (state.stageView === "steps") state.mobileTab = "steps";
        else if (state.stageView === "excluded") state.mobileTab = "excluded";
        else if (state.stageView === "roadmap") state.mobileTab = "roadmap";
        renderApp();
      };
      if (useViewTransition) {
        runWithViewTransition(applyView);
      } else {
        applyView();
      }
    });
  });

  $("btnPrevPlan").addEventListener("click", () => stepSelectedPlan(-1));
  $("btnNextPlan").addEventListener("click", () => stepSelectedPlan(1));

  $("btnVariantLabel")?.addEventListener("click", async () => {
    const pop = $("variantPopover");
    if (!pop) return;
    const open = pop.hidden;
    if (!open) {
      closeVariantPopover();
      return;
    }
    closeThemePopover(false);
    if ($("alertsPopover") && !$("alertsPopover").hidden) {
      $("alertsPopover").hidden = true;
      $("btnPlanAlerts")?.setAttribute("aria-expanded", "false");
    }
    if ($("scorePopover") && !$("scorePopover").hidden) {
      $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
    }
    if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
      $("exportMenuPopover").hidden = true;
      $("btnExportMenu")?.setAttribute("aria-expanded", "false");
    }
    closeCoursePopover();

    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const reqRank = baseCluster.rank;
    const reqSeq = state.solveSeq;
    const cacheKey = `${reqSeq}:${reqRank}`;

    pop.hidden = false;
    $("btnVariantLabel").setAttribute("aria-expanded", "true");

    if (state.variantsCache.has(cacheKey)) {
      renderVariantPopoverList(reqRank, state.variantsCache.get(cacheKey));
      return;
    }

    if ($("variantList")) {
      $("variantList").innerHTML = `<div class="variant-loading-row"><span class="spinner spinner-sm"></span> Đang tải các cách xếp...</div>`;
    }
    try {
      const variants = await fetchVariantsForRank(reqRank);
      if (state.solveSeq !== reqSeq || state.selectedRank !== reqRank || pop.hidden) return;
      renderVariantPopoverList(reqRank, variants);
    } catch (err) {
      if (state.solveSeq !== reqSeq || pop.hidden) return;
      if ($("variantList")) {
        $("variantList").innerHTML = `<div class="variant-loading-row">Không thể tải cách xếp: ${escapeHtml(err.message || "Lỗi kết nối")}</div>`;
      }
    }
  });

  $("btnCloseVariant")?.addEventListener("click", () => {
    closeVariantPopover();
  });

  $("btnPrevVariant")?.addEventListener("click", () => {
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const active = getSelectedPlan();
    if (active?.repair) {
      activatePlanVariant(baseCluster.rank, baseCluster);
      return;
    }
    const curIdx = Number(active?.variant_index || 1);
    if (curIdx <= 1) return;
    selectVariantByIndex(baseCluster.rank, curIdx - 1);
  });

  $("btnNextVariant")?.addEventListener("click", () => {
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const active = getSelectedPlan();
    const curIdx = Number(active?.variant_index || 1);
    const total = Math.max(1, Number(active?.variant_total || baseCluster.variant_count || 1));
    if (curIdx >= total) return;
    selectVariantByIndex(baseCluster.rank, curIdx + 1);
  });

  $("variantList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-select-variant-idx]");
    if (!btn) return;
    const targetIdx = Number(btn.dataset.selectVariantIdx);
    if (!Number.isFinite(targetIdx) || targetIdx < 1) return;
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    sfx()?.playTap();
    closeVariantPopover();
    selectVariantByIndex(baseCluster.rank, targetIdx);
  });

  $("timetableGrid").addEventListener("click", (e) => {
    if (
      Date.now() - (state.slotCtxOpenedAt || 0) <= 280 ||
      Date.now() - (state.coursePopOpenedAt || 0) <= 280
    ) {
      return;
    }
    const customBtn = e.target.closest("[data-custom-block-id]");
    if (customBtn) {
      closeSlotContextMenu();
      closeCoursePopover();
      openCustomBlockModal({
        tab: "custom",
        editId: customBtn.dataset.customBlockId,
        sourceGrid: "timetable",
        triggerEl: customBtn,
      });
      return;
    }
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    closeSlotContextMenu();
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
      if (!e.detail) $("coursePopover").querySelector("[data-repair-choose]")?.focus();
    } catch {
      // Ignore parse errors.
    }
  });

  $("btnDockOpenSteps")?.addEventListener("click", () => {
    state.stageView = "steps";
    state.lastPlannerView = "steps";
    state.mobileTab = "steps";
    renderApp();
  });

  // Tampermonkey live detection (DOM attribute observer + same-origin postMessage ack)
  if (typeof MutationObserver !== "undefined" && document.documentElement) {
    const tmAttrObserver = new MutationObserver(() => {
      syncTampermonkeyInstallBadge();
    });
    tmAttrObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-bkplan-tm-version"],
    });
  }

  window.addEventListener("message", (ev) => {
    if (ev.source !== window || ev.origin !== window.location.origin) return;
    const msg = ev.data;
    if (!msg || typeof msg !== "object" || msg.type !== "bkplan-tm-ack") return;
    if (msg.version && document.documentElement) {
      document.documentElement.dataset.bkplanTmVersion = String(msg.version).trim();
    }
    syncTampermonkeyInstallBadge();
  });

  syncTampermonkeyInstallBadge();

  $("btnOpenMybkDkmh")?.addEventListener("click", () => {
    const payload = buildTampermonkeyPayload(getSelectedPlan());
    if (payload && payload.targets.length) {
      pushPayloadToTampermonkey(payload);
    }
  });

  $("btnLaunchMybkHighlight")?.addEventListener("click", () => {
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để gửi sang MyBK ĐKMH.", "error");
      return;
    }
    pushPayloadToTampermonkey(payload);
    const hashB64 = encodePayloadToBase64Url(payload);
    const targetUrl = hashB64 ? `${MYBK_DKMH_URL}#bkplan=${hashB64}` : MYBK_DKMH_URL;
    window.open(targetUrl, "_blank", "noopener,noreferrer");
    sfx()?.playSuccess();
    const installedVer = detectInstalledTampermonkeyVersion();
    showToast(
      installedVer
        ? `Đã đồng bộ ${payload.targets.length} môn sang trợ lý Tampermonkey & mở MyBK ĐKMH!`
        : `Đã mở MyBK ĐKMH kèm cấu hình ${payload.targets.length} môn — bấm "Cài trợ lý" để tự tô sáng!`
    );
  });

  $("btnOpenLocalCachedDkmh")?.addEventListener("click", async (e) => {
    if (!state.allowLocalDkmhBrowser || state.publicDemo || state.cloudMode) return;
    const btn = e.currentTarget;
    if (!state.hasMybkSession) {
      state.loginContext = "local_cache_quick";
      if ($("quickRefreshBanner")) {
        $("quickRefreshBanner").hidden = false;
        $("quickRefreshBanner").textContent =
          "Đăng nhập MyBK 1 lần để mở Edge mang sẵn phiên + tự tô sáng.";
      }
      if ($("loginFormError")) $("loginFormError").hidden = true;
      applyDeploymentModeUi();
      showToast("Cần đăng nhập MyBK 1 lần trong app để mở Edge đã đăng nhập sẵn.");
      openModal(
        $("loginModal"),
        btn,
        state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
      );
      return;
    }
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để nạp vào cửa sổ Edge MyBK.", "error");
      return;
    }
    const origLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Đang mở Edge...";
    try {
      const res = await apiPost("/api/local/open-dkmh-highlighter", { payload });
      sfx()?.playSuccess();
      const count = Number(res?.targets_count || payload.targets.length);
      showToast(
        res?.reused
          ? `Đã đồng bộ trực tiếp ${count} môn vào cửa sổ Edge MyBK đang mở!`
          : `Đã mở Edge mang sẵn phiên MyBK + tự tô sáng ${count} môn (chỉ đọc 100%)!`
      );
    } catch (err) {
      const msg = String(err?.message || "Không thể mở cửa sổ Edge MyBK.");
      showToast(msg, "error");
      if (/NO_MYBK_SESSION|SESSION_EXPIRED|chưa có phiên/i.test(msg)) {
        state.loginContext = "local_cache_quick";
        applyDeploymentModeUi();
        openModal($("loginModal"), btn);
      }
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
      syncTampermonkeyHelper(getSelectedPlan());
    }
  });

  const extCopyBtnTimers = new WeakMap();
  const handleCopyExtUrlClick = async (btn) => {
    const extTarget = detectBrowserExtensionsTarget(
      typeof navigator !== "undefined" ? navigator.userAgent : ""
    );
    const copied = await copyTextToClipboard(extTarget.url);
    if (copied) {
      sfx()?.playPop("in");
      if (btn) {
        const prevTimer = extCopyBtnTimers.get(btn);
        if (prevTimer) clearTimeout(prevTimer);
        btn.classList.add("is-copied");
        btn.textContent = "Đã copy";
        const tid = setTimeout(() => {
          btn.classList.remove("is-copied");
          btn.textContent = "Copy";
          extCopyBtnTimers.delete(btn);
        }, 1800);
        extCopyBtnTimers.set(btn, tid);
      }
      showToast(
        `Đã copy ${extTarget.url} — dán lên thanh địa chỉ → Chi tiết Tampermonkey → bật Allow User Scripts!`
      );
    } else {
      showToast(
        `Không tự copy được — hãy mở ${extTarget.url} trên thanh địa chỉ rồi bật Allow User Scripts.`,
        "error"
      );
    }
  };
  $("btnCopyExtUrl")?.addEventListener("click", (e) => {
    handleCopyExtUrlClick(e.currentTarget);
  });
  $("btnShareCopyExtUrl")?.addEventListener("click", (e) => {
    handleCopyExtUrlClick(e.currentTarget);
  });

  const handleInstallTmExtensionClick = () => {
    sfx()?.playPop("in");
    const extTarget = detectBrowserExtensionsTarget(
      typeof navigator !== "undefined" ? navigator.userAgent : ""
    );
    if (extTarget.needsAllowUserScripts) {
      showToast(
        `Sau khi cài Tampermonkey xong, mở ${extTarget.url} → Chi tiết Tampermonkey → bật Allow User Scripts rồi quay lại bấm 'Cài trợ lý'.`
      );
    } else {
      showToast("Sau khi cài Tampermonkey xong, quay lại đây bấm 'Cài trợ lý'.");
    }
  };

  $("btnInstallTmExtension")?.addEventListener("click", handleInstallTmExtensionClick);

  const handleInstallTmClick = () => {
    sfx()?.playPop("in");
    showToast('Đang mở trang cài trợ lý Tampermonkey — bấm "Install / Update" trong tab mới.');
  };
  $("btnInstallTampermonkey")?.addEventListener("click", handleInstallTmClick);
  $("btnTmMoreUpdate")?.addEventListener("click", handleInstallTmClick);

  $("btnCopyTampermonkey")?.addEventListener("click", async () => {
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để sao chép cấu hình tô sáng.", "error");
      return;
    }
    const jsonText = JSON.stringify(payload, null, 2);
    const copied = await copyTextToClipboard(jsonText);
    if (copied) {
      sfx()?.playPop("in");
      showToast(`Đã copy cấu hình tô sáng (${payload.targets.length} môn) — dán vào hộp BK Plan trên MyBK ĐKMH`);
    } else {
      showToast("Trình duyệt chặn tự động copy — hãy cấp quyền clipboard rồi thử lại.", "error");
    }
  });

  $("btnDownloadTampermonkey")?.addEventListener("click", () => {
    sfx()?.playSuccess();
    showToast("Đang tải bkplan-dkmh-highlighter.user.js (chỉ đọc 100%)");
  });

  $("btnToggleTmGuide")?.addEventListener("click", () => {
    const guide = $("tmHelperGuide");
    const btn = $("btnToggleTmGuide");
    if (!guide || !btn) return;
    const willOpen = guide.hidden;
    guide.hidden = !willOpen;
    btn.setAttribute("aria-expanded", String(willOpen));
    sfx()?.playToggle(willOpen);
  });

  $("btnCloseCoursePop").addEventListener("click", () => closeCoursePopover(true));

  $("solveErrorBanner").addEventListener("click", (e) => {
    const recBtn = e.target.closest("[data-recover]");
    if (!recBtn) return;
    const action = recBtn.dataset.recover;
    if (action === "reset") {
      resetToDefaultFilter();
      return;
    }
    const cur = readFilterFromControls();
    clearEditStabilityAnchor();
    cur.anchor_mode = state.anchorMode;
    cur.anchor_plan_courses = state.anchorMode === "none" ? [] : state.anchorPlanCourses;
    if (action === "raise_max_credits") {
      const policy = plannerTermPolicy();
      const targetMax = Number(recBtn.dataset.targetMax || state.result?.summary?.d1_credits || policy.default_max_credits);
      cur.max_credits = Math.min(policy.credit_cap, Math.max(cur.max_credits, targetMax));
    } else if (action === "workload4") {
      cur.max_workload = Math.max(Number(cur.max_workload) || 0, 4);
    } else if (action === "workload5") {
      cur.max_workload = 5;
    } else if (action === "allow_switch") {
      cur.forbid_same_day_switch = false;
    } else if (action === "gap0") {
      cur.forbid_same_day_switch = false;
      cur.min_gap_periods = 0;
    } else if (action === "d1edits3") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = Math.max(Number(cur.max_d1_edits) || 0, 3);
    } else if (action === "notctl") {
      cur.enforce_tctl_gate = false;
      cur.exclude_unmet_kn_specialty = false;
      cur.exclude_political_skip = false;
    } else if (action === "include_full") {
      cur.exclude_full = false;
    } else if (action === "clearpins") {
      cur.pinned_codes = [];
      cur.locked_groups = {};
    }
    applyFilterToControls(cur);
    runSolve();
  });

  $("inpExcludedSearch").addEventListener("input", (e) => {
    state.excludedQuery = e.target.value;
    renderExcludedView();
  });

  $("btnClearExcludedSearch")?.addEventListener("click", () => {
    state.excludedQuery = "";
    if ($("inpExcludedSearch")) {
      $("inpExcludedSearch").value = "";
      $("inpExcludedSearch").focus();
    }
    renderExcludedView();
  });

  $("btnToggleConflicts")?.addEventListener("click", () => {
    state.conflictsCollapsed = !state.conflictsCollapsed;
    renderExcludedView();
  });

  $("btnExpandAllConflicts")?.addEventListener("click", () => {
    state.conflictsExpandedAll = !state.conflictsExpandedAll;
    renderExcludedView();
  });

  $("excludedCategoryChips")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-excl-cat]");
    if (!btn) return;
    state.excludedCategory = btn.dataset.exclCat || "all";
    renderExcludedView();
  });

  $("excludedCrossMatchList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-jump-candidate]");
    if (!btn) return;
    const code = btn.dataset.jumpCandidate || "";
    if (!code) return;
    state.stageView = "calendar";
    state.railCollapsed = false;
    applyRailCollapsedState(true);
    state.railMode = "courses";
    state.candidateRoleFilter = "all";
    state.candidateQuery = code;
    if (window.innerWidth <= 768) {
      state.mobileTab = "courses";
    }
    if ($("inpCandidateSearch")) {
      $("inpCandidateSearch").value = code;
    }
    renderApp();
    $("inpCandidateSearch")?.focus();
    $("railCoursesPane")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });

  $("excludedTableBody")?.addEventListener("click", (e) => {
    const forceBtn = e.target.closest("[data-force-include-code]");
    if (forceBtn) {
      const code = String(forceBtn.dataset.forceIncludeCode || "").trim().toUpperCase();
      if (!code) return;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.forceIncludeCodes.add(code);
      state.excludedCodes.delete(code);
      resetVariantState();
      renderPinChips();
      sfx()?.playPop("in");
      showToast(`Đã đưa ${code} vào danh sách ứng viên & xếp lại lịch!`);
      runSolve();
      return;
    }
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const btn = e.target.closest("[data-unhide-code]");
    if (!btn) return;
    const code = btn.dataset.unhideCode || "";
    if (!code) return;
    const wasD1 = isKnownD1CourseCode(code);
    captureEditStabilityAnchor({ excludeCodes: [code] });
    state.excludedCodes.delete(code);
    resetVariantState();
    renderPinChips();
    sfx()?.playPop("in");
    showToast(wasD1 ? `Đã khôi phục môn Đ1 ${code} — đang giải lại lịch!` : `Đã bỏ ẩn môn ${code}`);
    runSolve();
  });

  $("btnResetExcludedFilters")?.addEventListener("click", () => {
    state.excludedQuery = "";
    state.excludedCategory = "all";
    if ($("inpExcludedSearch")) $("inpExcludedSearch").value = "";
    renderExcludedView();
  });

  async function handleExportPlan() {
    try {
      const plan = getSelectedPlan();
      const rank = Number(plan?.rank || state.selectedRank || 1);
      const variantIndex = getSelectedVariantIndex(rank);
      const { blob, disposition } = await apiPost("/api/export/plan.csv", {
        rank,
        selection_id: plan?.selection_id,
        variant_index: variantIndex,
      });
      if (getSelectedPlan()?.selection_id !== plan?.selection_id) {
        throw new Error("Phương án đã thay đổi. Hãy xuất lại.");
      }
      const fallbackName =
        variantIndex > 1
          ? `hcmut_plan_${rank}_v${variantIndex}.csv`
          : `hcmut_plan_${rank}.csv`;
      downloadCsvBlob(blob, fallbackName, disposition);
    } catch (err) {
      showToast(`Không thể xuất CSV phương án: ${err?.message || "Lỗi kết nối"}`, "error");
    }
  }

  $("btnExportPlanCsv2")?.addEventListener("click", handleExportPlan);
  $("btnExportAllCsv").addEventListener("click", async () => {
    try {
      const { blob, disposition } = await apiPost("/api/export/clusters.csv", {});
      downloadCsvBlob(blob, "hcmut_clusters.csv", disposition);
    } catch (err) {
      showToast(`Không thể xuất CSV tất cả phương án: ${err?.message || "Lỗi kết nối"}`, "error");
    }
  });


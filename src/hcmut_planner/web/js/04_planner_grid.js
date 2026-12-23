  /* ---- Master Render ---- */
  // Keep async plan changes instant after keyboard input, even if rendering moves focus.
  let plannerPointerInput = false;
  document.addEventListener("pointerdown", () => { plannerPointerInput = true; }, { capture: true, passive: true });
  document.addEventListener("keydown", () => { plannerPointerInput = false; }, true);

  function settlePlannerSlotMotion({ target, animationName }) {
    if (animationName !== "plannerSlotMove" && animationName !== "plannerSlotArrival") return;
    target.classList.remove("is-plan-move", "is-plan-arrival");
    target.style.removeProperty("--plan-from");
  }
  for (const surface of [$("timetableGrid"), $("mobileAgendaList")]) {
    surface.addEventListener("animationend", settlePlannerSlotMotion);
    surface.addEventListener("animationcancel", settlePlannerSlotMotion);
  }

  function renderApp() {
    $("btnLoadCache").hidden = !state.hasCache;
    $("btnLandingCache").hidden = !state.hasCache;
    const hasClusters = Boolean(state.result && state.result.clusters?.length);
    if ($("btnExportPlanCsv2")) $("btnExportPlanCsv2").disabled = !hasClusters;
    $("btnExportAllCsv").disabled = !hasClusters;

    const isLanding = !state.hasWorkspace || !state.result;
    const summer = !isLanding && state.result.term_policy?.kind === "summer";
    const noSummerSchedule = summer && !hasClusters;
    $("summerTermChip").hidden = !summer;
    if (summer) $("summerTermChip").textContent = `HK3 · tối đa ${state.result.term_policy.credit_cap} TC`;
    if (!summer) {
      $("summerNotice").hidden = $("summerPlanMeta").hidden = $("demandPlanDetail").hidden = true;
    }
    if (isLanding && $("tuitionDialog").open) $("tuitionDialog").close();
    // BKalendar can still open an actual MyBK timetable. Only its plan source needs a schedule.
    for (const id of ["btnTabSteps", "btnAddCustomBlock", "btnAddCustomBlockMobile", "btnShareSchedule",
      "btnShareScheduleMobile", "btnExportMenu", "btnOpenExportPngMobile", "tabCalPlan", "btnOpenRadar", "btnOpenRadarMobile"]) {
      $(id).disabled = noSummerSchedule;
    }
    $("btnComparePlans").disabled = summer && state.result.clusters.length < 2;
    document.querySelector('[data-mobile-tab="steps"]').disabled = noSummerSchedule;
    if (noSummerSchedule && !$("exportMenuPopover").hidden) closeExportMenuPopover();
    if (noSummerSchedule && state.stageView === "steps") {
      state.stageView = "calendar";
      state.mobileTab = "calendar";
    }
    if (noSummerSchedule && state.calExport.source === "plan") state.calExport.source = "current_tkb";
    if (isLanding || !hasClusters) syncPlanRepair(null);
    document.body.classList.toggle("is-landing", isLanding);
    if ($("btnOpenLogin")) {
      $("btnOpenLogin").classList.toggle("btn-primary", isLanding);
      $("btnOpenLogin").classList.toggle("btn-secondary", !isLanding);
    }
    updateHeaderStudentGreeting();
    applyRailCollapsedState(false);

    if (isLanding) {
      document.body.classList.remove(
        "is-gpa-mode",
        "is-bkalendar-mode",
        "is-steps-mode",
        "is-excluded-mode",
        "is-roadmap-mode",
        "is-full-canvas-mode"
      );
      document.body.dataset.appMode = "landing";
      $("landingView").hidden = false;
      $("workbenchView").hidden = true;
      if (state.coursePopoverTrigger) closeCoursePopover();
      replacePlannerSlots($("timetableGrid"), "");
      replacePlannerSlots($("mobileAgendaList"), "");
      $("mobileDayTabs").replaceChildren();
      $("profileAnchor").hidden = true;
      $("headerTermPill").hidden = true;
      if ($("headerDotWindow")) $("headerDotWindow").hidden = true;
      closeRubricPopover();
      if ($("drawerSmartSection")) $("drawerSmartSection").hidden = true;
      notifyShareSourceChanged();
      if ($("filterSuggestDot")) $("filterSuggestDot").hidden = true;
      if ($("smartProfileStrip")) $("smartProfileStrip").hidden = true;
      applyDeploymentModeUi();
      return;
    }

    const isStepsMode = state.stageView === "steps";
    const isExcludedMode = state.stageView === "excluded";
    const isRoadmapMode = state.stageView === "roadmap";
    const isGpaMode = state.stageView === "gpa";
    const isBkalMode = state.stageView === "bkalendar";
    const isCalendarMode = !isStepsMode && !isExcludedMode && !isRoadmapMode && !isGpaMode && !isBkalMode;
    const isFullCanvasMode = !isCalendarMode;

    if (isCalendarMode) {
      state.lastPlannerView = "calendar";
    }
    document.body.classList.toggle("is-steps-mode", isStepsMode);
    document.body.classList.toggle("is-excluded-mode", isExcludedMode);
    document.body.classList.toggle("is-roadmap-mode", isRoadmapMode);
    document.body.classList.toggle("is-gpa-mode", isGpaMode);
    document.body.classList.toggle("is-bkalendar-mode", isBkalMode);
    document.body.classList.toggle("is-full-canvas-mode", isFullCanvasMode);
    document.body.dataset.appMode = isGpaMode
      ? "gpa"
      : isBkalMode
        ? "bkalendar"
        : isStepsMode
          ? "steps"
          : isRoadmapMode
            ? "roadmap"
            : isExcludedMode
              ? "excluded"
              : "planner";

    const plannerTabActive = isCalendarMode || isExcludedMode;
    const modeTabMap = [
      ["btnModePlanner", plannerTabActive],
      ["btnTabSteps", isStepsMode],
      ["btnTabRoadmap", isRoadmapMode],
      ["btnTabGpa", isGpaMode],
      ["btnTabBkalendar", isBkalMode],
    ];
    for (const [id, active] of modeTabMap) {
      const el = $(id);
      if (el) {
        el.classList.toggle("is-active", active);
        el.setAttribute("aria-selected", String(active));
      }
    }

    const wsHeading = $("workspaceHeading");
    if (wsHeading) {
      const headingMap = {
        calendar: "Xếp lịch thời khóa biểu",
        steps: "Trợ lý ĐKMH",
        excluded: "Môn bị loại và xung đột lịch",
        roadmap: "Lộ trình chương trình đào tạo",
        gpa: "Tính và mô phỏng điểm GPA",
        bkalendar: "BKalendar — Xuất thời khóa biểu",
      };
      wsHeading.textContent = headingMap[state.stageView] || headingMap.calendar;
    }

    $("landingView").hidden = true;
    $("workbenchView").hidden = false;
    $("profileAnchor").hidden = false;

    const meta = state.workspaceMeta;
    const res = state.result;
    const st = res.standing;

    if (Array.isArray(res.focus_tracks) && res.focus_tracks.length) {
      renderFocusTrackOptions(res.focus_tracks, state.filter?.focus_track);
    }
    if (Array.isArray(res.plan_ranking_modes) && res.plan_ranking_modes.length) {
      renderRankModeOptions(res.plan_ranking_modes, state.filter?.rank_mode);
    }

    const pillEl = $("headerTermPill"), dotListEl = $("dotHintList");
    if (meta) {
      const rawDot = meta.dot_dk_name || meta.term || "";
      const availDots = Array.isArray(meta.available_dots) ? meta.available_dots : [];
      pillEl.hidden = !rawDot;
      pillEl.textContent = rawDot ? rawDot.replaceAll("_", " ") : "";
      pillEl.title = rawDot ? `Đợt ĐK đã quét: ${rawDot}${availDots.length ? ` (các đợt phát hiện: ${availDots.join(", ")})` : ""}` : "";
      renderRegistrationWindow(meta);
      if (dotListEl) dotListEl.innerHTML = availDots.map((d) => `<option value="${escapeHtml(d)}"></option>`).join("");
      const audit = meta.scan_audit;
      if ($("roBadge")) {
        const blockedCnt = Number(audit?.blocked_requests || 0);
        const blockedList = Array.isArray(audit?.blocked_urls) ? audit.blocked_urls.filter(Boolean) : [];
        const blockedNote =
          blockedCnt > 0 && blockedList.length
            ? ` (${blockedList.slice(0, 2).join(", ")}${blockedList.length > 2 ? ` +${blockedList.length - 2}` : ""})`
            : "";
        $("roBadge").title =
          audit && audit.allowed_requests > 0
            ? `Chỉ đọc: ${audit.allowed_requests} yêu cầu đọc / ${blockedCnt} bị chặn${blockedNote}`
            : "Khóa 100% chế độ chỉ đọc — không bao giờ tự bấm ĐKMH";
      }
    } else { pillEl.hidden = true; pillEl.textContent = ""; if (dotListEl) dotListEl.innerHTML = ""; }

    // Compact Profile Pill & Popover
    const sp = res.student_profile || null;
    const health = res.curriculum_health || null;
    const cls = sp?.class_detection || {};
    const prog = sp?.program_detection || {};
    const facName = String(meta?.faculty_name || health?.faculty || prog.faculty || "").trim();
    const rawMajorName = String(meta?.program_name || health?.major || prog.major || "HCMUT").trim();
    const cohortRaw = meta?.cohort_year ?? health?.cohort ?? prog.cohort ?? "";
    const fullMetaTip = formatProgramMetaSummary(facName, rawMajorName, cohortRaw);

    if ($("profileSummary")) {
      $("profileSummary").textContent = `${formatYearVi(st.year_level)} · ${st.projected_tctl} TC`;
    }
    if ($("profilePopTitle")) {
      const cleanMajorTitle = String(prog.major || health?.major || "Hồ sơ học vụ").trim();
      $("profilePopTitle").textContent = cleanMajorTitle;
      $("profilePopTitle").title = fullMetaTip || cleanMajorTitle;
    }
    if ($("popProgramMeta")) {
      const subParts = [];
      if (cls.prefix) {
        const shortLbl = abbreviatePrefixLabel(cls.label) || cls.label || "";
        subParts.push(`Lớp ${cls.prefix}${shortLbl ? ` · ${shortLbl}` : ""}`);
      }
      const semInfo = formatSemesterProgressSummary(sp?.progress_summary);
      if (semInfo.text) {
        subParts.push(semInfo.text);
      }
      const fallbackSub = String(meta?.dot_dk_name || meta?.term || "").trim();
      $("popProgramMeta").textContent = subParts.length ? subParts.join(" · ") : fallbackSub;
      $("popProgramMeta").title = [cls.reason, semInfo.tip].filter(Boolean).join(" · ");
    }
    if ($("metricGpa")) {
      const gpaCur = res.gpa_summary?.current;
      const computedG4 =
        gpaCur &&
        Number(gpaCur.gpa_credits || 0) > 0 &&
        gpaCur.computed_gpa_4 != null &&
        Number.isFinite(Number(gpaCur.computed_gpa_4))
          ? Number(gpaCur.computed_gpa_4)
          : null;
      const metricG4 =
        computedG4 != null
          ? computedG4
          : st.gpa_4 != null && Number.isFinite(Number(st.gpa_4))
            ? Number(st.gpa_4)
            : null;
      const hasGpa = metricG4 != null;
      $("metricGpa").textContent = hasGpa ? `${metricG4.toFixed(2)}/4` : "--";
      $("metricGpa").classList.toggle("is-accent", hasGpa);
    }
    if ($("metricProjected")) {
      $("metricProjected").textContent = `${st.projected_tctl} TC`;
      $("metricProjected").classList.add("is-accent");
    }
    if ($("metricCreditSplit")) {
      $("metricCreditSplit").textContent = `${st.earned_credits} + ${st.active_credits}`;
    }
    if ($("metricUnlockLevel")) {
      const unlockLabel = st.unlocks_4xxx ? "Mở 4xxx" : st.unlocks_3xxx ? "Mở 3xxx" : "Cơ sở";
      $("metricUnlockLevel").textContent = unlockLabel;
      $("metricUnlockLevel").classList.toggle("is-emerald", Boolean(st.unlocks_3xxx || st.unlocks_4xxx));
    }

    const wsProfileKey = `${meta?.program_id || meta?.program_name || ""}|${meta?.dot_dk_name || meta?.term || ""}|${st?.earned_credits ?? ""}|${st?.active_credits ?? ""}`;
    const workspaceChanged = state.smartProfileWorkspaceKey !== wsProfileKey;
    if (workspaceChanged) {
      state.smartProfileWorkspaceKey = wsProfileKey;
      state.smartProfileDismissed = false;
    }

    const d1Wrap = $("popD1Wrap");
    if (d1Wrap) {
      if (workspaceChanged) d1Wrap.open = false;
      if (res.d1_courses && res.d1_courses.length) {
        d1Wrap.hidden = false;
        if ($("metricD1")) {
          $("metricD1").textContent = `${res.summary.d1_count} môn · ${res.summary.d1_credits} TC ▾`;
        }
        if ($("d1CourseList")) {
          $("d1CourseList").innerHTML = res.d1_courses
            .map(
              (c) =>
                `<li><span>${escapeHtml(c.name)} <strong class="mono">(${escapeHtml(c.code)})</strong></span><span class="num"><span class="mono">${escapeHtml(c.group)}</span> · ${c.credits} TC</span></li>`
            )
            .join("");
        }
      } else {
        d1Wrap.hidden = true;
        d1Wrap.open = false;
      }
    }

    const planCount = res.planning_state === "demand" ? res.demand_plans.length : res.clusters.length;
    $("countClusters").textContent = String(planCount);
    $("countCandidates").textContent = String(res.candidates.length);
    if ($("railExcludedCount")) {
      $("railExcludedCount").textContent = String((res.excluded || []).length);
    }
    if ($("mobCountPlans")) $("mobCountPlans").textContent = String(planCount);
    if ($("mobCountCourses")) $("mobCountCourses").textContent = String(res.candidates.length);

    renderRecoveryBanner(res);
    renderSmartProfileStrip(plannerTabActive ? res.student_profile : null);
    renderRubricPopover(res);
    renderCreditChips();
    renderPlansRail();
    renderCoursePickerRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: false });
    renderExcludedView();
    renderRoadmapView();
    syncGpaStudioWithWorkspace();

    $("railTabPlans").classList.toggle("is-active", state.railMode === "plans");
    $("railTabCourses").classList.toggle("is-active", state.railMode === "courses");
    $("railPlansPane").hidden = state.railMode !== "plans";
    $("railCoursesPane").hidden = state.railMode !== "courses";

    document.querySelectorAll(".view-btn").forEach((b) => {
      const on =
        b.id === "btnModePlanner"
          ? plannerTabActive
          : b.dataset.view === state.stageView;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $("viewCalendar").hidden = state.stageView !== "calendar";
    $("viewSteps").hidden = state.stageView !== "steps";
    $("viewExcluded").hidden = state.stageView !== "excluded";
    if ($("viewRoadmap")) $("viewRoadmap").hidden = state.stageView !== "roadmap";
    if ($("viewGpa")) $("viewGpa").hidden = !isGpaMode;
    if ($("viewBkalendar")) $("viewBkalendar").hidden = !isBkalMode;

    applyMobileState();
    syncDrawerUi(state.filter || readFilterFromControls());
    updateDrawerLiveStatus();
    syncUrlHash();
    syncAllSlidingIndicators();
  }

  function syncAuthSubmitLabels() {
    const demoMode = Boolean(state.publicDemo);
    const cloudMode = Boolean(state.cloudMode) && !demoMode;
    const allowInteractive = Boolean(state.allowInteractiveBrowser) && !demoMode && !cloudMode;

    const landingBtn = $("btnLandingSubmit");
    if (landingBtn) {
      const isEdge = allowInteractive && state.landingLoginMode === "interactive";
      const label = isEdge ? "Mở Edge" : "Quét MyBK";
      const span = landingBtn.querySelector("span");
      if (span) span.textContent = label;
      else landingBtn.textContent = label;
      landingBtn.title = isEdge
        ? "Mở cửa sổ trình duyệt Edge đăng nhập MyBK SSO (hỗ trợ 2FA) và tự quét"
        : "Đăng nhập MyBK SSO và quét dữ liệu học vụ chỉ đọc";
    }

    const modalBtn = $("btnStartScan");
    if (modalBtn) {
      const isEdge = allowInteractive && state.loginMode === "interactive";
      modalBtn.textContent = isEdge ? "Mở Edge" : "Quét MyBK";
      modalBtn.title = isEdge
        ? "Mở cửa sổ trình duyệt Edge đăng nhập MyBK SSO (hỗ trợ 2FA) và tự quét"
        : "Đăng nhập MyBK SSO và quét dữ liệu học vụ chỉ đọc";
    }
  }

  function applyDeploymentModeUi() {
    if (state.calExport.source === "exam_schedule") syncExamControls();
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
    const headlessToggle = $("chkHeadless")?.closest(".ui-switch-inline, .toggle-item");
    if (headlessToggle) headlessToggle.hidden = !allowInteractive;
    if ($("inpDotHint")?.closest(".field-group")) {
      $("inpDotHint").closest(".field-group").hidden = demoMode;
    }
    if ($("inpScanExtraCodes")?.closest(".field-group")) {
      $("inpScanExtraCodes").closest(".field-group").hidden = demoMode;
    }
    if ($("btnStartScan")) $("btnStartScan").hidden = demoMode || useSavedSession;
    const quickSeatBtn = $("btnQuickSeatCheck");
    if (quickSeatBtn) {
      quickSeatBtn.hidden = demoMode;
      const isLiveSession = Boolean(state.hasMybkSession) && !demoMode;
      quickSeatBtn.classList.toggle("has-live-session", isLiveSession);
      if ($("quickSeatLiveDot")) $("quickSeatLiveDot").hidden = !isLiveSession;
      if ($("quickSeatLabel")) $("quickSeatLabel").textContent = "Sĩ số";
      else quickSeatBtn.textContent = "Sĩ số";
      quickSeatBtn.title = isLiveSession
        ? "Phiên MyBK đang hoạt động trong RAM — kiểm tra lại sĩ số ~1 giây không cần mở trình duyệt"
        : "Đang xem bản lưu cục bộ — đăng nhập MyBK 1 lần trong phiên mở app để kiểm tra sĩ số";
    }
    const localDkmhBtn = $("btnOpenLocalCachedDkmh");
    if (localDkmhBtn) {
      const showLocalDkmh = Boolean(state.allowLocalDkmhBrowser) && !demoMode && !cloudMode;
      localDkmhBtn.hidden = !showLocalDkmh;
      localDkmhBtn.title = state.hasMybkSession
        ? "Mở cửa sổ Edge đã đăng nhập sẵn MyBK từ phiên RAM hiện tại + tự động tô sáng (chỉ đọc 100%)"
        : "Cần đăng nhập MyBK 1 lần trong app để mở Edge mang sẵn phiên đăng nhập";
    }
    if ($("publicDemoNote")) $("publicDemoNote").hidden = !demoMode;
    const showLocalMybkLogout = !cloudMode && !demoMode && Boolean(state.hasMybkSession);
    if ($("btnLogoutMybk")) $("btnLogoutMybk").hidden = !showLocalMybkLogout;
    if ($("btnClearSession")) $("btnClearSession").hidden = !cloudMode && !demoMode;
    if ($("cloudSessionFoot")) $("cloudSessionFoot").hidden = !cloudMode && !demoMode && !showLocalMybkLogout;

    const ctxBanner = $("loginContextBanner");
    if (ctxBanner) {
      if (useSavedSession || demoMode) {
        ctxBanner.hidden = true;
      } else if (state.loginContext === "session_expired") {
        ctxBanner.hidden = false;
        ctxBanner.className = "info-box info-box-amber";
        ctxBanner.innerHTML =
          "<strong>Phiên MyBK đã hết hạn</strong> — đăng nhập lại để tiếp tục.";
      } else if (
        state.loginContext === "local_cache_quick" ||
        (!cloudMode && state.hasWorkspace && !state.hasMybkSession)
      ) {
        ctxBanner.hidden = false;
        ctxBanner.className = "info-box";
        ctxBanner.innerHTML =
          "<strong>Đang xem bản lưu cục bộ</strong> — chỉ cần đăng nhập MyBK 1 lần trong phiên mở app.";
      } else {
        ctxBanner.hidden = true;
      }
    }

    if ($("loginModalLead")) {
      $("loginModalLead").textContent = cloudMode
        ? "Chỉ đọc 100% · RAM cô lập 30p · Không lưu mật khẩu"
        : "Chỉ đọc 100% · Phiên tạm thời · Không lưu mật khẩu";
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
    const landingHeadless = $("chkLandingHeadless")?.closest(".ui-switch-inline, .toggle-item");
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
          : "Phiên tạm thời · Chỉ đọc dữ liệu MyBK · Không lưu mật khẩu.";
    }
    syncAuthSubmitLabels();
  }

  function updateFilterSummary() {
    const summaryEl = $("mobileFilterSummary");
    const triggerEl = $("btnOpenSettings");
    if (!summaryEl && !triggerEl) return;

    const focusMap = {
      "Tất cả môn": "Tất cả",
      "Tất cả định hướng": "Tất cả",
      "Chưa khóa chuyên ngành": "Chưa khóa CN",
      "Công nghệ Phần mềm": "CNPM",
      "Trí tuệ nhân tạo": "AI",
      "An ninh mạng": "An ninh",
      "KHMT tổng hợp": "KHMT",
      "Data & AI": "Data & AI",
      "Dữ liệu & AI": "Dữ liệu & AI",
    };
    const focusOpt = $("selFocus")?.selectedOptions[0]?.textContent?.trim() || "Tất cả môn";
    const cleanFocus = focusOpt.replace(/^Hướng:\s*|^Ưu tiên:\s*/i, "");
    const strippedFocus = cleanFocus.replace(/\s*\([^)]*\)\s*$/g, "").trim() || cleanFocus;
    const mappedFocus = focusMap[strippedFocus] || focusMap[cleanFocus] || strippedFocus;
    const shortFocus =
      mappedFocus.length > 16 ? `${mappedFocus.slice(0, 15).trimEnd()}…` : mappedFocus;
    const policy = plannerTermPolicy();
    const minTc = $("inpMinTc")?.value || String(policy.default_min_credits);
    const maxTc = $("inpMaxTc")?.value || String(policy.default_max_credits);
    const maxW = Number($("selMaxWorkload")?.value || String(DEFAULT_MAX_WORKLOAD));
    const wLabel = maxW >= 5 ? "Mọi mức" : `≤ ${maxW}`;
    const wFull = $("selMaxWorkload")?.selectedOptions[0]?.textContent?.trim() || wLabel;
    const prefList = parsePrefixListValue($("selPrefix")?.value);
    const prefLabel = prefList.length ? `Lớp ${prefList.join("+")}` : "Mọi lớp";
    const prefFull = $("selPrefix")?.selectedOptions[0]?.textContent?.trim() || prefLabel;

    if (summaryEl) {
      summaryEl.textContent = `${shortFocus} · ${minTc}–${maxTc} TC`;
    }
    if (triggerEl) {
      triggerEl.title = `Bộ lọc: ${cleanFocus} · ${minTc}–${maxTc} TC · Độ nặng ${wFull} · ${prefFull}`;
    }
  }

  function applyMobileState() {
    document.body.dataset.mobileTab = state.mobileTab;
    const secondary = /^(roadmap|excluded|gpa|bkalendar)$/.test(state.mobileTab);
    document.querySelectorAll(".mobile-nav-btn").forEach((b) => {
      const on = b.dataset.mobileTab === state.mobileTab || (secondary && b.id === "btnMobileMore") || (b.id === "btnOpenRoadmapMobile" && state.mobileTab === "roadmap") || (b.classList.contains("mobile-excluded-btn") && state.mobileTab === "excluded");
      b.classList.toggle("is-active", on); if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    updateFilterSummary();
    applyDeploymentModeUi();
  }


  const RUBRIC_PILLAR_META = [
    { id: "progress", shortLabel: "1. Tiến độ & ĐK TN" },
    { id: "capstone", shortLabel: "2. Đường băng Đồ án & CTĐT" },
    { id: "schedule", shortLabel: "3. Quỹ trống tuần & Nhịp học" },
    { id: "safety", shortLabel: "4. Học thuật & An toàn ĐKMH" },
  ];

  const RUBRIC_KEY_TO_PILLAR = {
    credits_progress: "progress",
    roadmap_timing: "progress",
    zero_credit_compliance: "progress",
    capstone_runway: "capstone",
    curriculum_unlock: "capstone",
    block_quota_fit: "capstone",
    weekly_rhythm: "schedule",
    schedule_quality: "schedule",
    workload_balance: "schedule",
    academic_fit: "safety",
    d1_stability: "safety",
    seat_safety: "safety",
  };

  function formatRubricPoints(val) {
    const num = Number(val ?? 0);
    if (!Number.isFinite(num)) return "0";
    return Number.isInteger(num) ? String(num) : num.toFixed(1).replace(/\.0$/, "");
  }

  function groupRubricItemsByPillar(items) {
    const byId = new Map();
    for (const p of RUBRIC_PILLAR_META) {
      byId.set(p.id, { id: p.id, label: p.shortLabel, items: [] });
    }
    for (const item of items || []) {
      const pid = String(item?.pillar || RUBRIC_KEY_TO_PILLAR[item?.key] || "progress");
      if (!byId.has(pid)) {
        byId.set(pid, { id: pid, label: String(item?.pillar_label || pid), items: [] });
      }
      byId.get(pid).items.push(item);
    }
    return Array.from(byId.values()).filter((g) => g.items.length > 0);
  }

  function renderRubricPopover(res) {
    const criteria = res.workload_rubric || [];
    const scale = res.workload_scale || [];
    const ranking = res.plan_ranking_rubric || [];
    if ($("rubricCriteriaList")) {
      $("rubricCriteriaList").innerHTML = criteria
        .map(
          (item) => `
            <div class="rubric-item" title="${escapeHtml(item.detail || "")}">
              <div class="rubric-item-head">
                <span>${escapeHtml(item.criterion)}</span>
                <span class="pill pill-neutral num">${escapeHtml(item.range)}</span>
              </div>
            </div>`
        )
        .join("");
    }
    if ($("rubricScaleList")) {
      $("rubricScaleList").innerHTML = scale
        .map(
          (sc) => `
            <div class="scale-box" title="${escapeHtml(sc.example ? `${sc.label} (${sc.score}): ${sc.example}` : `${sc.label} (${sc.score})`)}">
              <strong class="num">${escapeHtml(sc.level)}</strong>
              <div>${escapeHtml(sc.label)}</div>
              <div class="muted num">${escapeHtml(sc.score)}</div>
            </div>`
        )
        .join("");
    }
    if ($("rubricRankingList")) {
      const groups = groupRubricItemsByPillar(ranking);
      $("rubricRankingList").innerHTML = groups.length
        ? groups
            .map((grp) => {
              const pillarMax = grp.items.reduce(
                (acc, it) => acc + (it.active === false ? 0 : Number(it.max_score ?? 0)),
                0
              );
              const rowsHtml = grp.items
                .map((item) => {
                  const maxVal = Number(item.max_score ?? 0);
                  const isInactive = item.active === false;
                  const badgeHtml = isInactive
                    ? `<span class="pill pill-neutral" title="Chưa áp dụng — trọng số tự phân bổ vào các tiêu chí hoạt động">Tự phân bổ</span>`
                    : `<span class="pill pill-blue num">${escapeHtml(formatRubricPoints(maxVal))}đ</span>`;
                  return `
                    <div class="rubric-item${isInactive ? " is-inactive" : ""}" title="${escapeHtml(item.detail || "")}">
                      <div class="rubric-item-head">
                        <span>${escapeHtml(item.label || item.key || "")}</span>
                        ${badgeHtml}
                      </div>
                    </div>`;
                })
                .join("");
              return `
                <div class="rubric-pillar-group" data-pillar="${escapeHtml(grp.id)}">
                  <div class="rubric-pillar-head">
                    <span>${escapeHtml(grp.label)}</span>
                    <span class="rubric-pillar-sub num">${escapeHtml(formatRubricPoints(pillarMax))}đ</span>
                  </div>
                  ${rowsHtml}
                </div>`;
            })
            .join("")
        : `<div class="empty-state">Chưa có dữ liệu rubric xếp lịch.</div>`;
    }
  }

  const dongFormat = new Intl.NumberFormat("vi-VN");
  function dong(amount) {
    return `${dongFormat.format(amount)} đ`;
  }

  function feeBoundsLabel(lo, hi) {
    if (!Number.isFinite(hi)) return Number.isFinite(lo) && lo > 0 ? `Từ ${dong(lo)}` : "Chưa rõ";
    if (lo === hi) return dong(hi);
    return Number.isFinite(lo) ? `${dongFormat.format(lo)}–${dong(hi)}` : `Đến ${dong(hi)}`;
  }

  function tuitionLabel(fee) {
    if (!fee || fee.status === "unknown") return "Chưa đủ dữ liệu";
    return feeBoundsLabel(fee.lower_bound, fee.upper_bound);
  }

  function currentDemandPlan() {
    return state.result?.planning_state === "demand" ? state.result.demand_plans[state.demandIndex] : null;
  }

  function invalidateSummerPrices() {
    document.body.dataset.feesPending = "";
    if ($("tuitionDialog").open) $("tuitionDialog").close();
  }

  function showTuitionBreakdown() {
    const summer = plannerTermPolicy().kind === "summer";
    if (summer && document.body.hasAttribute("data-fees-pending")) return;
    const plan = getSelectedPlan() || currentDemandPlan();
    if (!plan) return;
    const fee = plan.tuition;
    const total = $("tuitionTotal");
    total.textContent = summer ? `Dự kiến: ${tuitionLabel(fee)}` : $("stageTuitionHint").title;
    if (summer && fee?.status === "unknown" && fee.items?.some((item) => Number.isFinite(item.upper_bound) && item.lower_bound === item.upper_bound)) {
      total.textContent += ` · Các môn đã có mức phí: ${dong(fee.known_amount)}`;
    }
    const budget = summer ? state.filter?.budget_vnd : null;
    const balance = $("tuitionBalance");
    balance.hidden = budget == null;
    balance.textContent = budget == null ? "" : `Ngân sách ${dong(budget)} · ${budgetBalanceLabel(fee, budget)}`;
    $("tuitionItems").innerHTML = (fee?.items || []).map((item) => `
      <li data-fee-code="${escapeHtml(item.code)}">
        <div><strong>${escapeHtml([item.code, item.group].filter(Boolean).join(" · "))}</strong>
          <span class="num">${escapeHtml(feeBoundsLabel(item.lower_bound, item.upper_bound))}</span></div>
        <small>${escapeHtml([item.billable_credits == null ? null : `${item.billable_credits} TC tính phí`,
          item.reason].filter(Boolean).join(" · "))}</small>
      </li>`).join("");
    const missing = $("tuitionMissing");
    missing.hidden = !fee?.missing_codes?.length;
    missing.textContent = missing.hidden ? "" : `Chưa tính đủ: ${fee.missing_codes.join(", ")}`;
    const source = $("tuitionSource");
    source.hidden = !/^https:\/\//i.test(fee?.source_url || "");
    if (source.hidden) source.removeAttribute("href");
    else {
      source.href = fee.source_url;
      source.textContent = `Biểu phí HCMUT · ${state.result.summary.term} ↗`;
    }
    $("tuitionDialog").showModal();
  }

  function budgetBalanceLabel(fee, budget) {
    if (budget == null) return "";
    const { lower_bound: lo, upper_bound: hi } = fee || {};
    if (Number.isFinite(lo) && lo > budget) return Number.isFinite(hi)
      ? `Vượt ngân sách ${feeBoundsLabel(lo - budget, hi - budget)}`
      : `Vượt ngân sách ít nhất ${dong(lo - budget)}`;
    if (!Number.isFinite(hi)) return "Chưa xác định phần ngân sách còn lại";
    if (hi > budget) return `Có thể vượt ${dong(hi - budget)}`;
    return `Ngân sách còn ${feeBoundsLabel(budget - hi, Number.isFinite(lo) ? budget - lo : null)}`;
  }

  function renderSummerStage(plan) {
    const res = state.result;
    const demand = currentDemandPlan();
    const choice = plan || demand;
    const feeBtn = $("stageTuitionHint");
    feeBtn.hidden = !choice;
    feeBtn.textContent = `Học phí dự kiến · ${tuitionLabel(choice?.tuition)}`;
    feeBtn.title = "Xem học phí dự kiến theo môn và nguồn tính";
    const progress = [];
    if (choice?.term_new_credits != null) progress.push(`${choice.term_new_credits} TC tích lũy mới nếu đạt`);
    const unlocked = choice?.unlocked_codes || [];
    if (choice?.unlocks_total != null) {
      const examples = unlocked.slice(0, 3).join(", ");
      progress.push(`Mở ${choice.unlocks_total} môn${examples ? `: ${examples}` : ""}${unlocked.length > 3 ? "…" : ""}`);
    }
    $("summerProgress").title = unlocked.join(", ");
    if (plan?.peak_weekly_periods != null) progress.push(`Tuần cao nhất: ${plan.peak_weekly_periods} tiết`);
    $("summerProgress").textContent = progress.join(" · ");
    const balance = budgetBalanceLabel(choice?.tuition, state.filter?.budget_vnd);
    $("summerBudgetBalance").hidden = !balance;
    $("summerBudgetBalance").textContent = balance;
    $("summerPlanMeta").hidden = !choice;
    const detail = $("demandPlanDetail");
    detail.hidden = !demand;
    detail.innerHTML = demand ? `<h3>Tổ hợp nhu cầu ${state.demandIndex + 1}</h3><ul>${demand.courses.map((c) =>
      `<li><strong>${escapeHtml(c.name)}</strong><span>${escapeHtml([c.code, `${c.credits} TC`, c.reason].filter(Boolean).join(" · "))}</span></li>`
    ).join("")}</ul>` : "";
    const notice = $("summerNotice");
    const headlines = {
      partial: "Lịch chỉ gồm các nhóm đã có giờ học.",
      demand: "Đang khảo sát nhu cầu · chưa có nhóm lớp để xếp lịch.",
      unavailable: "Chưa có dữ liệu lớp để xếp lịch học kỳ hè.",
    };
    const failed = state.workspaceMeta?.scan_audit?.failed_codes || [];
    const stale = failed.filter((code) => res.offering_states?.[code] && res.offering_states[code] !== "failed");
    const notes = [headlines[res.planning_state], summerBudgetIssue(res),
      stale.length ? `Quét lỗi, đang dùng dữ liệu cũ: ${stale.join(", ")}. Hãy quét lại.` : "",
      ...(!plan && ["demand", "unavailable"].includes(res.planning_state) ? res.pin_errors || [] : [])].filter(Boolean);
    notice.hidden = !notes.length;
    notice.innerHTML = notes.map((n) => `<div>${escapeHtml(n)}</div>`).join("");
    if (res.budget_issue) {
      notice.insertAdjacentHTML("beforeend", `<button type="button" class="text-btn" data-edit-budget>Chỉnh ngân sách</button>`);
    }
    if (notes.length && res.planning_state !== "scheduled") {
      const groups = { demand: [], tba: [], empty: [], failed: [] };
      const labels = { demand: "Đang khảo sát", tba: "Chưa có giờ học", empty: "Chưa mở lớp", failed: "Chưa đọc được" };
      for (const [code, status] of Object.entries(res.offering_states || {})) groups[status]?.push(code);
      const rows = Object.entries(groups).filter(([, codes]) => codes.length);
      if (rows.length) notice.insertAdjacentHTML("beforeend", `<details><summary>Môn chưa có lịch (${rows.reduce((n, [, cs]) => n + cs.length, 0)})</summary>
        ${rows.map(([k, codes]) => `<div>${labels[k]}: ${escapeHtml(codes.join(", "))}</div>`).join("")}</details>`);
    }
  }

  function renderDemandRail(list) {
    const plans = state.result.demand_plans || [];
    const q = foldVi(state.clusterQuery);
    list.innerHTML = plans.map((p, i) => {
      if (q && !p.courses.some((c) => foldVi(`${c.code} ${c.name}`).includes(q))) return "";
      return `<button type="button" class="plan-card demand-card ${i === state.demandIndex ? "is-selected" : ""}"
        data-demand-index="${i}" aria-pressed="${i === state.demandIndex}">
        <strong>Tổ hợp ${i + 1} · ${escapeHtml(p.total_credits)} TC</strong>
        <span>${escapeHtml(p.courses.map((c) => c.name).join(" · "))}</span>
        <span class="plan-tuition num">HP dự kiến · ${escapeHtml(tuitionLabel(p.tuition))}</span>
      </button>`;
    }).join("") || `<div class="empty-state">${plans.length ? "Không có tổ hợp khớp từ khóa." : "Chưa có tổ hợp nhu cầu phù hợp."}</div>`;
  }

  function renderRecoveryBanner(res) {
    const box = $("solveErrorBanner");
    if (res.term_policy?.kind === "summer" && (["demand", "unavailable"].includes(res.planning_state) || res.budget_issue)) {
      box.hidden = true;
      return;
    }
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
      const curMaxW = Number($("selMaxWorkload")?.value || DEFAULT_MAX_WORKLOAD);
      const hasD1 = Array.isArray(res.d1_courses) && res.d1_courses.length > 0;
      const fltState = typeof state !== "undefined" ? state.filter : null;
      const d1Credits = Number(res.summary?.d1_credits || 0);
      const cap = res.term_policy?.credit_cap ?? 30;
      const curMaxTc = Number($("inpMaxTc")?.value ?? fltState?.max_credits ?? res.term_policy?.default_max_credits ?? 18);
      const curD1Edits = Number($("inpMaxD1Edits")?.value ?? 0);
      const rawMinGap = $("inpMinGap")?.value ?? fltState?.min_gap_periods;
      const curMinGap = rawMinGap != null ? Number(rawMinGap) : 0;
      const d1ExceedsMax =
        hasD1 && Number.isFinite(d1Credits) && Number.isFinite(curMaxTc) && d1Credits > curMaxTc;
      const actions = [];
      if (d1ExceedsMax && curMaxTc < cap && d1Credits <= cap) {
        const targetMax = d1Credits;
        actions.push(
          `<button type="button" class="btn btn-primary btn-sm" data-recover="raise_max_credits" data-target-max="${targetMax}">Nới trần ${targetMax} TC</button>`
        );
      }
      if (curMaxW < 4) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="workload4">Nới độ nặng ≤ 4</button>`
        );
      } else if (curMaxW === 4) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="workload5">Độ nặng mọi mức</button>`
        );
      }
      if ($("chkForbidSwitch")?.checked) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="allow_switch">Bỏ cấm chuyển CS</button>`
        );
      } else if (Number.isFinite(curMinGap) && curMinGap > 0) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="gap0">Giảm trống CS (0 tiết)</button>`
        );
      }
      if (hasD1 && ($("chkKeepD1")?.checked || !Number.isFinite(curD1Edits) || curD1Edits < 3)) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="d1edits3">Cho đổi 3 lớp Đợt 1</button>`
        );
      }
      if ($("chkStrictRules")?.checked) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="notctl">Tắt cổng TCTL</button>`
        );
      }
      if ($("chkExcludeFull")?.checked && !d1ExceedsMax) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="include_full">Hiện cả lớp full</button>`
        );
      }
      actions.push(`<button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Mặc định</button>`);
      const headline = d1ExceedsMax
        ? `<strong>Đã ĐK ${d1Credits} TC vượt trần bộ lọc (${curMaxTc} TC).</strong> Nới trần tín chỉ hoặc điều chỉnh môn Đ1:`
        : `<strong>Chưa tìm được lịch phù hợp.</strong> Thử nới nhẹ một điều kiện:`;
      box.innerHTML = `
        <div>${headline}</div>
        <div class="recovery-actions">${actions.join("")}</div>`;
      return;
    }
    box.hidden = true;
  }

  function renderCreditChips() {
    const clusters = state.result?.clusters || [];
    const counts = state.result?.summary?.credit_counts || {};
    const ordered = Object.entries(counts).sort((a, b) => Number(b[0]) - Number(a[0]));
    const tctdCount = clusters.filter((cl) => Number(cl.tctd_count || 0) > 0).length;
    if (state.creditFilter === "TCTD" && tctdCount === 0) {
      state.creditFilter = "ALL";
    }
    const container = $("creditFilterChips");
    if (!container) return;
    if (ordered.length <= 1 && tctdCount === 0 && state.creditFilter === "ALL") {
      container.hidden = true;
      container.innerHTML = "";
      return;
    }
    container.hidden = false;
    const chips = [
      `<button type="button" class="credit-chip ${state.creditFilter === "ALL" ? "is-active" : ""}" data-tc="ALL">Tất cả</button>`,
    ];
    if (tctdCount > 0) {
      chips.push(
        `<button type="button" class="credit-chip ${state.creditFilter === "TCTD" ? "is-active" : ""}" data-tc="TCTD" title="Lọc các phương án có môn Tự chọn tự do (TCTD)">Có TCTD (${tctdCount})</button>`
      );
    }
    for (const [tc, cnt] of ordered) {
      chips.push(
        `<button type="button" class="credit-chip ${state.creditFilter === tc ? "is-active" : ""}" data-tc="${tc}">${tc} TC</button>`
      );
    }
    container.innerHTML = chips.join("");
  }

  function getFilteredClusters() {
    const clusters = state.result?.clusters || [];
    const q = foldVi(state.clusterQuery);
    return clusters.filter((cl) => {
      if (state.creditFilter === "TCTD") {
        if (Number(cl.tctd_count || 0) <= 0) return false;
      } else if (state.creditFilter !== "ALL" && String(cl.total_credits) !== state.creditFilter) {
        return false;
      }
      if (!q) return true;
      return foldVi(
        cl.added_courses.map((c) => `${c.code} ${c.name} ${c.group}`).join(" ") +
          " " +
          cl.specialty +
          (Number(cl.tctd_count || 0) > 0 ? " tctd tu chon tu do" : "")
      ).includes(q);
    });
  }

  function renderPlansRail() {
    const listEl = $("clusterList");
    if (state.result?.planning_state === "demand") {
      renderDemandRail(listEl);
      return;
    }
    const filtered = getFilteredClusters();
    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">${state.result?.term_policy?.kind === "summer" && !state.result.clusters.length
        ? "Chưa có phương án xếp lịch." : "Không có lịch khớp từ khóa."}</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map((cl) => {
        const isSel = cl.rank === state.selectedRank;
        const editBadge = cl.d1_edits_count
          ? `<span class="pill pill-amber" title="Cần đổi nhóm lớp của môn đã đăng ký Đợt 1">Đổi ${cl.d1_edits_count} Đ1</span>`
          : `<span class="pill pill-neutral" title="Giữ nguyên toàn bộ lớp đã đăng ký ở Đợt 1">Giữ Đ1</span>`;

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
          scorePillHtml = `<span class="plan-score-pill ${scCls} num" title="${escapeHtml(scTip)}">${Math.round(sc)}đ</span>`;
        }

        const termLoad = cl.term_avg_workload ?? cl.avg_workload;
        const footParts = [];
        if (state.result.term_policy?.kind === "summer") {
          const shown = state.activeVariantByRank[cl.rank] || cl;
          footParts.push(`<span class="plan-tuition num">HP dự kiến · ${escapeHtml(tuitionLabel(shown.tuition))}</span>`);
        }
        if (Number(cl.tctd_count || 0) > 0) {
          footParts.push(
            `<span class="pill pill-blue plan-tctd-pill num" title="Phương án gồm ${Number(cl.tctd_count)} môn Tự chọn tự do (${Number(cl.tctd_credits || 0)} TC)">TCTD · ${Number(cl.tctd_count)} môn</span>`
          );
        }
        if (termLoad != null) {
          footParts.push(
            `<span class="plan-load-chip num" title="Độ nặng trung bình toàn học kỳ">Tải ${escapeHtml(termLoad)}/5</span>`
          );
        }
        if (cl.tight_warnings?.length) {
          footParts.push(
            `<span class="plan-tight-note" title="Có ${cl.tight_warnings.length} lớp sát chỗ">· Sát chỗ</span>`
          );
        }
        if (Number(cl.variant_count || 1) > 1) {
          footParts.push(
            `<span class="plan-variants-chip num" title="Phương án này có ${Number(cl.variant_count)} cách xếp nhóm lớp khác nhau">· ${Number(cl.variant_count)} cách xếp</span>`
          );
        }
        if (cl.friend_match && Number(cl.friend_match.total_targets || 0) > 0) {
          const fm = cl.friend_match;
          footParts.push(
            `<span class="plan-friend-pill num" title="Khớp lịch bạn bè: ${Number(fm.matched_courses || 0)}/${Number(fm.total_targets || 0)} môn · ${Number(fm.matched_exact_groups || 0)} chung nhóm">👥 ${Number(fm.matched_courses || 0)}/${Number(fm.total_targets || 0)} · ${Number(fm.matched_exact_groups || 0)} chung nhóm</span>`
          );
        }
        if (
          state.result?.anchor_mode === "edit" &&
          (state.blockedSections || []).length === 0 &&
          cl.anchor_diff &&
          Number(cl.anchor_diff.anchor_total || 0) > 0
        ) {
          const ad = cl.anchor_diff;
          const anchorTotal = Number(ad.anchor_total || 0);
          const keptExact = Number(ad.kept_exact_groups ?? ad.anchor_matched ?? 0);
          const secDiff = Number(
            ad.section_diff_count ?? (Array.isArray(ad.swapped_groups) ? ad.swapped_groups.length : 0)
          );
          const dropCnt = Array.isArray(ad.dropped_courses) ? ad.dropped_courses.length : 0;
          const totalChanges = secDiff + dropCnt;
          const stabLabel =
            totalChanges === 0
              ? `Giữ ${keptExact}/${anchorTotal}`
              : `Giữ ${keptExact}/${anchorTotal} · Đổi ${totalChanges}`;
          footParts.push(
            `<span class="plan-stability-pill ${totalChanges > 0 ? "is-shifted" : ""} num" title="Độ ổn định so với lịch đang xem trước khi chỉnh môn">${escapeHtml(stabLabel)}</span>`
          );
        }
        if ((state.result?.clusters || []).length >= 2 && cl.rank !== state.selectedRank) {
          footParts.push(
            `<button type="button" class="plan-compare-btn" data-compare-rank="${cl.rank}" title="So sánh phương án #${cl.rank} với phương án đang chọn">So sánh</button>`
          );
        }
        const footHtml = footParts.length
          ? `<div class="plan-card-foot">${footParts.join("")}</div>`
          : "";

        return `
          <article class="plan-card ${isSel ? "is-selected" : ""}" data-select-rank="${cl.rank}">
            <div class="plan-card-head">
              <div class="plan-card-title">
                <span class="plan-rank num">#${cl.rank}</span>
                <span class="plan-tc num">${cl.total_credits} TC</span>
                ${scorePillHtml}
              </div>
              ${state.result.term_policy?.kind === "summer" && !state.result.summary.d1_count ? "" : editBadge}
            </div>
            <ul class="plan-courses-ul">${itemsHtml}</ul>
            ${footHtml}
          </article>`;
      })
      .join("");
  }

  function updateTctdRailTrigger() {
    const pillEl = $("tctdRemainingPill");
    if (!pillEl) return;
    const fe = state.result?.free_elective_summary || null;
    const rem = Number(fe?.remaining || 0);
    const quota = Number(fe?.quota || 0);
    const done = Number(fe?.done || 0);
    if (quota > 0 && rem > 0) {
      pillEl.hidden = false;
      pillEl.classList.remove("is-complete");
      pillEl.textContent = `thiếu ${rem}/${quota} TC`;
      pillEl.title = `Định mức TCTD: ${done}/${quota} TC (còn thiếu ${rem} TC)`;
    } else if (quota > 0 && rem <= 0) {
      pillEl.hidden = false;
      pillEl.classList.add("is-complete");
      pillEl.textContent = `đủ ${done}/${quota} TC ✓`;
      pillEl.title = `Đã đủ định mức TCTD (${done}/${quota} TC)`;
    } else {
      pillEl.hidden = true;
      pillEl.classList.remove("is-complete");
      pillEl.textContent = "";
      pillEl.title = "";
    }
  }

  function renderCoursePickerRail() {
    const res = state.result;
    if (!res) return;
    updateTctdRailTrigger();
    document.querySelectorAll("[data-cand-role]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.candRole === state.candidateRoleFilter);
    });

    const qRaw = String(state.candidateQuery || "").trim();
    const matchedCands = [];
    for (const c of res.candidates || []) {
      const isZeroCreditCand = Number(c.credits || 0) === 0 || Boolean(c.zero_credit_bucket);
      if (state.candidateRoleFilter === "tier1" && c.tier !== 1) continue;
      if (
        state.candidateRoleFilter === "elective" &&
        (c.tier !== 2 || c.is_retake || isZeroCreditCand)
      ) {
        continue;
      }
      if (state.candidateRoleFilter === "retake" && !c.is_retake) continue;
      if (state.candidateRoleFilter === "zero_credit" && !isZeroCreditCand) {
        continue;
      }
      if (state.candidateRoleFilter === "pinned" && !state.pinnedCodes.has(c.code)) continue;
      const score = qRaw ? matchesCourseSearch(qRaw, c) : 1;
      if (score > 0) matchedCands.push({ item: c, score });
    }
    if (qRaw) {
      matchedCands.sort((a, b) => b.score - a.score);
    }
    const cands = matchedCands.map((entry) => entry.item);

    const listEl = $("courseCardsList");
    if (!cands.length) {
      listEl.innerHTML = `<div class="empty-state">Không có môn phù hợp.</div>`;
      return;
    }

    listEl.innerHTML = cands
      .map((c) => {
        const isPinned = state.pinnedCodes.has(c.code);
        const isForced = state.forceIncludeCodes.has(c.code);
        const isOutsideCtdt = Boolean(c.outside_ctdt);
        const tctdWarn = c.tctd_warning && typeof c.tctd_warning === "object" ? c.tctd_warning : null;
        const tctdWarnMsg = String(tctdWarn?.message || "").trim();
        const tctdWarnSev = tctdWarn?.severity === "warning" ? "warning" : "info";
        const tierBadge = c.is_failed_retake
          ? `<span class="pill pill-amber">Học lại</span>`
          : c.tier === 1
          ? `<span class="pill pill-amber">Bắt buộc</span>`
          : c.is_retake
          ? `<span class="pill pill-blue">Cải thiện</span>`
          : `<span class="pill pill-emerald">Tự chọn</span>`;
        const isTctdRec = Boolean(c.tctd_recommended);
        const outsideRowHtml = isOutsideCtdt
          ? `<div class="pick-outside-row">
              <div class="pick-outside-badges">
                <span class="pill pill-blue pick-outside-badge" title="${escapeHtml(tctdWarnMsg || "Môn Tự chọn tự do (TCTD) ngoài chương trình đào tạo chính")}">TCTD ngoài ngành</span>
                ${
                  isTctdRec
                    ? `<span class="pill pill-emerald pick-outside-badge" title="Môn TCTD ưu tiên cao và có nhóm lớp khớp giờ — đã tự đẩy ưu tiên khi xếp lịch">★ Gợi ý xếp lịch</span>`
                    : ""
                }
              </div>
              ${
                tctdWarnSev === "warning" && tctdWarnMsg
                  ? `<div class="pick-tctd-note is-warning" title="${escapeHtml(tctdWarnMsg)}">⚠ ${escapeHtml(tctdWarnMsg)}</div>`
                  : ""
              }
            </div>`
          : "";
        const forcedChipHtml = isForced
          ? `<button type="button" class="pill pill-btn pill-amber pick-force-pill" data-unforce-include-code="${escapeHtml(c.code)}" title="Bỏ ép môn ${escapeHtml(c.code)} khỏi danh sách nghiệm">Đang ép vào nghiệm ×</button>`
          : "";
        const factorsTip = (c.workload_factors || []).join(" · ");
        const catMeta = c.catalog ? ` · ${escapeHtml(c.catalog)}` : "";
        const unlocksList = Array.isArray(c.unlocks_codes) ? c.unlocks_codes : [];
        const transUnlocks = Array.isArray(c.transitive_unlocks_tq_codes)
          ? c.transitive_unlocks_tq_codes
          : [];
        const transCount = Number(c.transitive_unlocks_tq_count ?? transUnlocks.length ?? 0);
        const unlocksTip = transUnlocks.length
          ? ` | Mở khóa chuỗi tiên quyết (${transCount} môn): ${transUnlocks.join(", ")}`
          : unlocksList.length
            ? ` | Mở khóa kỳ sau: ${unlocksList.join(", ")}`
            : "";
        const tctdTip = tctdWarnMsg ? ` | TCTD: ${tctdWarnMsg}` : "";
        const unlockBadgeHtml =
          transCount >= 2
            ? `<span class="pick-unlock-pill num" title="${escapeHtml(`Khóa ${transCount} môn sau: ${transUnlocks.join(", ")}`)}">🔗 ${transCount}</span>`
            : "";
        const unlocksMeta =
          !unlockBadgeHtml && unlocksList.length ? ` · Mở ${unlocksList.length} môn sau` : "";
        const zcBadgeText = String(c.zero_credit_badge || "").trim();
        const zcRowHtml = zcBadgeText
          ? `<div class="pick-zc-row"><span class="pill ${c.zero_credit_mandatory ? "pill-blue" : "pill-neutral"} pick-zc-badge" title="${escapeHtml(`Học phần 0 TC · ${zcBadgeText}`)}">${escapeHtml(zcBadgeText)}</span></div>`
          : "";
        return `
          <div class="pick-card ${isPinned ? "is-pinned" : ""}" title="${escapeHtml(`${c.catalog_full ? `[${c.catalog_full}] ` : ""}${c.reason}${factorsTip ? ` | Rubric: ${factorsTip}` : ""}${unlocksTip}${tctdTip}`)}">
            <div class="pick-top">
              <div>
                <div class="pick-name">${escapeHtml(c.name)}</div>
                <div class="pick-meta num"><span class="mono">${escapeHtml(c.code)}</span> · ${c.credits} TC${catMeta} · ${c.workload}/5 ${friendlyWorkload(c.workload)}${unlocksMeta}</div>
              </div>
              <div style="display:inline-flex;align-items:center;gap:4px;flex-shrink:0">${unlockBadgeHtml}${tierBadge}</div>
            </div>
            ${zcRowHtml}
            ${outsideRowHtml}
            <div class="pick-actions">
              <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" data-toggle-pin="${escapeHtml(c.code)}">
                ${isPinned ? "★ Đã ghim" : "★ Ghim"}
              </button>
              <button type="button" class="btn btn-danger-ghost btn-sm" data-add-exclude="${escapeHtml(c.code)}">✕ Bỏ</button>
              ${forcedChipHtml}
            </div>
          </div>`;
      })
      .join("");
  }

  function scheduleAutoSolve(delayMs = 0) {
    if (state.result?.term_policy?.kind === "summer") invalidateSummerPrices();
    // Filter / strategy / preference changes request a fresh global solve (unless in Seat-Loss Backup mode).
    const wasEditAnchor = state.anchorMode === "edit";
    clearEditStabilityAnchor();
    if (wasEditAnchor) state.selectedRank = 1;
    if (state.solveDebounceTimer) {
      clearTimeout(state.solveDebounceTimer);
      state.solveDebounceTimer = null;
    }
    if (delayMs <= 0) {
      runSolve();
      return;
    }
    state.solveDebounceTimer = setTimeout(() => {
      state.solveDebounceTimer = null;
      runSolve();
    }, delayMs);
  }

  function invalidateWorkspaceRequests() {
    if ($("tuitionDialog")?.open) $("tuitionDialog").close();
    state.workspaceEpoch++;
    if (state.examSchedule) resetExamSchedule();
    state.pendingVariantSelection = null;
    selectRoadmapInput(null);
    state.pendingSolve = null;
    clearTimeout(state.solveDebounceTimer);
    state.solveDebounceTimer = null;
  }

  function applyPlannerSnapshot(data, workspaceChanged = false) {
    if (data.result !== undefined) {
      const summerSnapshot = state.result?.term_policy?.kind === "summer" || data.result?.term_policy?.kind === "summer";
      if (summerSnapshot) {
        if ($("tuitionDialog").open) $("tuitionDialog").close();
        if (state.activeModal === $("comparePlansModal")) closeModal(state.activeModal);
      }
      if (workspaceChanged) {
        invalidateWorkspaceRequests();
        state.workspaceVersion = data.workspace_version ?? null;
      }
      state.result = data.result;
      const clusters = data.result?.clusters || [];
      if (clusters.length && !clusters.some((c) => c.rank === state.selectedRank)) {
        state.selectedRank = clusters[0].rank;
      }
      resetVariantState();
      state.demandIndex = 0;
      if (summerSnapshot) delete document.body.dataset.feesPending;
    }
    if (data.filter !== undefined) state.filter = data.filter;
  }

  function setPlannerBusy(busy) {
    state.isSolving = busy;
    $("solvingPill").hidden = !busy;
    $("stageScroll").classList.toggle("is-busy", busy);
    $("timetableGrid").setAttribute("aria-busy", String(busy && !state.result?.clusters?.length));
    updateDrawerLiveStatus();
  }

  async function runSolve(flt = readFilterFromControls()) {
    if (!state.hasWorkspace) return;
    const summer = state.result?.term_policy?.kind === "summer";
    if (summer) {
      invalidateSummerPrices();
      if (!budgetInputValid()) { delete document.body.dataset.feesPending; return; }
    }
    clearTimeout(state.solveDebounceTimer);
    state.solveDebounceTimer = null;
    const epoch = state.workspaceEpoch;
    if (state.isSolving) {
      state.pendingSolve = { epoch, flt };
      return;
    }
    const reqSeq = state.solveSeq;
    const isCurrent = () => state.workspaceEpoch === epoch && state.solveSeq === reqSeq &&
      state.hasWorkspace && !state.pendingSolve && !state.solveDebounceTimer && (!summer || budgetInputValid());
    setPlannerBusy(true);
    try {
      const data = await apiPost("/api/solve", flt);
      if (isCurrent()) {
        applyPlannerSnapshot(data);
        state.creditFilter = "ALL";
        applyFilterToControls(data.filter);
        renderApp();
        syncSelectedPlanReminders({ refreshPreview: true });
        if (typeof refreshRadarAfterSolveIfActive === "function") {
          refreshRadarAfterSolveIfActive();
        }
        pulsePlanRank();
      }
    } catch (err) {
      if (isCurrent()) {
        delete document.body.dataset.feesPending;
        $("solveErrorBanner").hidden = false;
        $("solveErrorBanner").textContent = `Lỗi xếp lịch: ${err.message}`;
        showToast(`Lỗi xếp lịch: ${err.message}`, "error");
      }
    } finally {
      setPlannerBusy(false);
      const pending = state.pendingSolve;
      state.pendingSolve = null;
      if (pending && pending.epoch === state.workspaceEpoch && !state.solveDebounceTimer) {
        return runSolve(pending.flt);
      }
    }
  }

  function resetVariantState() {
    if (state.result?.term_policy?.kind === "summer") invalidateSummerPrices();
    state.variantsCache.clear();
    state.pendingVariantSelection = null;
    state.activeVariantByRank = {};
    state.calExport.preview = null;
    state.calExport.previewKey = "";
    state.solveSeq += 1;
    closeVariantPopover();
  }

  function closeVariantPopover(restoreFocus = false) {
    if ($("variantPopover")) $("variantPopover").hidden = true;
    $("btnVariantLabel")?.setAttribute("aria-expanded", "false");
    if (restoreFocus === true && $("btnVariantLabel")) {
      $("btnVariantLabel").focus();
    }
  }

  function renderVariantControls(baseCluster, activePlan) {
    const anchor = $("variantAnchor");
    if (!anchor) return;
    if (!baseCluster || !activePlan) {
      anchor.hidden = true;
      closeVariantPopover();
      return;
    }
    const total = Math.max(
      1,
      Number(activePlan.variant_total || baseCluster.variant_count || 1)
    );
    const curIdx = Math.max(1, Math.min(total, Number(activePlan.variant_index || 1)));
    if (total <= 1 && !activePlan.repair) {
      anchor.hidden = true;
      closeVariantPopover();
      return;
    }
    anchor.hidden = false;
    if ($("btnVariantLabel")) {
      $("btnVariantLabel").textContent = activePlan.repair ? "Nhóm đã chỉnh ▾" : `Cách xếp ${curIdx}/${total} ▾`;
      $("btnVariantLabel").title = activePlan.repair ? "Chọn lại cách xếp nhóm lớp ban đầu" : activePlan.diff_label
        ? `${activePlan.diff_label} — bấm để xem ${total} cách xếp nhóm lớp`
        : `Xem tất cả ${total} cách xếp nhóm lớp của Phương án #${baseCluster.rank}`;
    }
    const previous = $("btnPrevVariant");
    if (previous) {
      previous.disabled = !activePlan.repair && curIdx <= 1;
      previous.title = activePlan.repair ? "Trở về cách xếp gốc" : "Cách xếp trước";
      previous.setAttribute("aria-label", previous.title);
    }
    if ($("btnNextVariant")) $("btnNextVariant").disabled = Boolean(activePlan.repair) || curIdx >= total;
  }

  async function fetchVariantsForRank(rank) {
    const seqAtStart = state.solveSeq;
    const epoch = state.workspaceEpoch;
    const key = `${seqAtStart}:${rank}`;
    if (state.variantsCache.has(key)) {
      return state.variantsCache.get(key);
    }
    const data = await apiPost("/api/plan/variants", {
      rank,
      base_selection_id: state.result?.clusters?.find((c) => c.rank === rank)?.selection_id,
      filter: state.filter || readFilterFromControls(),
      max_variants: 24,
    });
    const variants = Array.isArray(data?.variants) ? data.variants : [];
    if (state.workspaceEpoch !== epoch || state.solveSeq !== seqAtStart) return [];
    state.variantsCache.set(key, variants);
    const base = (state.result?.clusters || []).find((c) => c.rank === rank);
    if (base && Number(data?.variant_count) > 0) {
      base.variant_count = Number(data.variant_count);
    }
    return variants;
  }

  function renderVariantPopoverList(rank, variants) {
    const listEl = $("variantList");
    if (!listEl) return;
    if (!variants.length) {
      listEl.innerHTML = `<div class="variant-loading-row">Phương án này chỉ có 1 cách xếp duy nhất.</div>`;
      return;
    }
    const activePlan = getSelectedPlan();
    if ($("variantPopSub")) {
      $("variantPopSub").textContent = `Phương án #${rank} · ${variants.length} cách xếp nhóm lớp không trùng lịch`;
    }
    listEl.innerHTML = variants
      .map((v, i) => {
        const vIdx = Number(v.variant_index || i + 1);
        const isActive = !activePlan?.repair && (activePlan?.variant_index
          ? activePlan.selection_id === v.selection_id
          : v.matches_base);
        const diffLabel = String(
          v.diff_label || (vIdx === 1 ? "Mặc định tối ưu" : `Cách xếp #${vIdx}`)
        ).trim();
        const daysUsed = v.study_days ?? (Array.isArray(v.days_used)
          ? v.days_used.length
          : Number.isFinite(Number(v.days_used)) && Number(v.days_used) > 0
            ? Number(v.days_used)
            : Object.keys(v.day_schedule || {}).filter((k) => (v.day_schedule[k] || []).length > 0).length);
        const d1Edits = Number(
          v.d1_edits_count ?? (Array.isArray(v.d1_edits) ? v.d1_edits.length : v.d1_edits) ?? 0
        );
        const d1Pill = d1Edits
          ? `<span class="pill pill-amber">Đổi ${d1Edits} Đ1</span>`
          : `<span class="pill pill-emerald">Giữ Đ1</span>`;
        const sc = Number(v.rubric_score);
        const scorePill = Number.isFinite(sc)
          ? `<span class="pill pill-blue num">${sc.toFixed(1).replace(/\.0$/, "")}đ</span>`
          : "";
        const fmPill =
          v.friend_match && Number(v.friend_match.total_targets || 0) > 0
            ? `<span class="plan-friend-pill num">👥 ${Number(v.friend_match.matched_exact_groups || 0)} chung nhóm</span>`
            : "";
        return `
          <button type="button" class="variant-item ${isActive ? "is-active" : ""}" data-select-variant-idx="${vIdx}">
            <div class="variant-item-top">
              <span class="variant-item-title"><span class="variant-item-idx mono">#${vIdx}</span>${escapeHtml(diffLabel)}</span>
              ${scorePill}
            </div>
            <div class="variant-item-meta">
              <span class="pill pill-neutral num">${daysUsed} ngày/tuần</span>
              ${d1Pill}
              ${state.result?.term_policy?.kind === "summer" ? `<span class="plan-tuition num">HP dự kiến · ${escapeHtml(tuitionLabel(v.tuition))}</span>` : ""}
              ${fmPill}
              <span class="muted num">Chờ ${Number(v.idle_periods || 0)} tiết</span>
            </div>
          </button>`;
      })
      .join("");
  }

  async function selectVariantByIndex(rank, targetIdx) {
    const seqAtStart = state.solveSeq;
    const request = { source: getSelectedPlan() };
    state.pendingVariantSelection = request;
    const isCurrent = () => state.pendingVariantSelection === request &&
      state.solveSeq === seqAtStart && getSelectedPlan() === request.source;
    try {
      const variants = await fetchVariantsForRank(rank);
      if (!isCurrent() || !variants.length) return;
      const chosen = variants.find((v) => v.variant_index === targetIdx);
      if (!chosen?.selection_id) throw new Error("Hãy tải lại phương án mới nhất.");
      activatePlanVariant(rank, chosen);
    } catch (err) {
      if (isCurrent()) {
        showToast(`Không thể tải cách xếp khác: ${err.message}`, "error");
      }
    } finally {
      if (state.pendingVariantSelection === request) state.pendingVariantSelection = null;
    }
  }

  function activatePlanVariant(rank, plan) {
    state.activeVariantByRank[rank] = plan;
    if (state.result?.term_policy?.kind === "summer") renderPlansRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: true });
    pulsePlanRank();
  }

  function renderSelectedPlanStage() {
    const clusters = state.result?.clusters || [];
    notifyShareSourceChanged();
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0] || null;
    const plan = getSelectedPlan();
    const summer = state.result?.term_policy?.kind === "summer";
    const demand = summer ? currentDemandPlan() : null;
    if (summer) renderSummerStage(plan);
    if (state.pendingVariantSelection && state.pendingVariantSelection.source !== plan) {
      state.pendingVariantSelection = null;
    }
    const selection = `${state.workspaceEpoch}:${state.solveSeq}:${plan?.selection_id || baseCluster?.rank || ""}`;
    if (state.plannerStageSelection !== selection) {
      if (state.coursePopoverTrigger) closeCoursePopover();
      if (state.slotCtx?.sourceGrid === "timetable") closeSlotContextMenu();
      if (summer && $("tuitionDialog").open) $("tuitionDialog").close();
      state.plannerStageSelection = selection;
    }
    if (!plan || !baseCluster) {
      $("planRankLabel").textContent = demand ? `Tổ hợp ${state.demandIndex + 1} / ${state.result.demand_plans.length}` : summer ? "Chưa có lịch" : "0 / 0";
      $("btnPrevPlan").disabled = !demand || state.demandIndex === 0;
      $("btnNextPlan").disabled = !demand || state.demandIndex >= state.result.demand_plans.length - 1;
      renderVariantControls(null, null);
      $("stageTcBadge").textContent = demand ? `${demand.total_credits} TC` : summer ? "" : "0 TC";
      if (!summer && $("stageTuitionHint")) $("stageTuitionHint").hidden = true;
      if ($("stageFloorHint")) $("stageFloorHint").hidden = true;
      if ($("scoreAnchor")) $("scoreAnchor").hidden = true;
      if ($("scorePopover")) $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      $("alertsAnchor").hidden = true;
      $("stageIdleChip").textContent = "";
      replacePlannerSlots($("timetableGrid"), "");
      $("stepsTableBody").innerHTML = "";
      replacePlannerSlots($("mobileAgendaList"), "");
      if ($("mobileDayTabs")) $("mobileDayTabs").innerHTML = "";
      if ($("stepsKeepDetails")) {
        $("stepsKeepDetails").hidden = true;
        $("stepsKeepDetails").open = false;
      }
      if ($("stepsKeepTableBody")) $("stepsKeepTableBody").innerHTML = "";
      if ($("tabStepsCount")) {
        $("tabStepsCount").hidden = true;
        $("tabStepsCount").textContent = "0";
      }
      if ($("stepProgressBadge")) $("stepProgressBadge").hidden = true;
      if ($("btnResetChecks")) $("btnResetChecks").hidden = true;
      renderBackupModeBar(null);
      renderEditStabilityBar(null);
      renderFriendMatchBar(null);
      syncTampermonkeyHelper(null);
      renderPlanDock(null);
      return;
    }

    syncPlanRepair(plan);
    renderBackupModeBar(plan);
    renderEditStabilityBar(plan);
    renderFriendMatchBar(plan);

    const idx = clusters.findIndex((c) => c.rank === baseCluster.rank);
    $("planRankLabel").textContent = `#${baseCluster.rank} / ${clusters.length}`;
    $("btnPrevPlan").disabled = idx <= 0;
    $("btnNextPlan").disabled = idx < 0 || idx >= clusters.length - 1;
    if ($("stepsPlanLabel")) {
      const varIdx = Number(plan.variant_index || 1);
      const varTotal = Math.max(1, Number(plan.variant_total || baseCluster.variant_count || 1));
      const varSuffix = plan.repair ? " · Nhóm đã chỉnh" : varIdx > 1 && varTotal > 1 ? ` · Cách ${varIdx}/${varTotal}` : "";
      $("stepsPlanLabel").textContent = `Phương án #${baseCluster.rank}/${clusters.length}${varSuffix} · ${plan.total_credits} TC`;
    }
    if ($("btnStepsPrevPlan")) $("btnStepsPrevPlan").disabled = idx <= 0;
    if ($("btnStepsNextPlan")) $("btnStepsNextPlan").disabled = idx < 0 || idx >= clusters.length - 1;
    renderVariantControls(baseCluster, plan);
    $("stageTcBadge").textContent = `${plan.total_credits} TC`;
    const tuitionHintEl = $("stageTuitionHint");
    if (!summer && tuitionHintEl) {
      const flatLimit = Number(state.result?.free_elective_summary?.tuition_flat_limit || 18);
      const totalTc = Number(plan.total_credits || 0);
      const overFlat = totalTc > flatLimit;
      tuitionHintEl.hidden = !overFlat;
      if (overFlat) {
        tuitionHintEl.textContent = `>${flatLimit} TC: phụ trội học phí`;
        tuitionHintEl.title = `Phương án này có ${totalTc} TC, vượt mức học phí trọn gói ${flatLimit} TC/học kỳ (+${totalTc - flatLimit} TC phụ trội).`;
      }
    }
    const floorWarn = summer ? "" : String(plan.credit_floor_warning || "").trim();
    const floorHintEl = $("stageFloorHint");
    if (floorHintEl) {
      floorHintEl.hidden = !floorWarn;
      if (floorWarn) {
        floorHintEl.textContent = "< 11 TC sàn";
        floorHintEl.title = floorWarn;
      }
    }
    const idleChipEl = $("stageIdleChip");
    if (idleChipEl) {
      const chipParts = [];
      const effFreeWd = Number(plan.effective_avg_free_weekdays ?? plan.free_weekdays ?? 0);
      const freeHd = Number(plan.free_half_days ?? 0);
      if (Number.isFinite(effFreeWd) && (effFreeWd > 0 || freeHd > 0)) {
        const wdLabel =
          Math.abs(effFreeWd - Math.round(effFreeWd)) < 0.05
            ? String(Math.round(effFreeWd))
            : effFreeWd.toFixed(1);
        chipParts.push(`Trống ${wdLabel} ngày · ${freeHd} buổi`);
      }
      chipParts.push(`Chờ ${plan.idle_periods} tiết`);
      if (plan.campus_switches) chipParts.push(`Chuyển CS ${plan.campus_switches}`);
      const lateLoad = Number(plan.projected_late_load);
      const totalTerms = Number(plan.total_terms || 8);
      const targetSem = Number(plan.target_semester || 4);
      if (
        Number.isFinite(lateLoad) &&
        lateLoad > 0 &&
        targetSem <= totalTerms - 3 &&
        (state.result?.rank_mode === "capstone_prep" || state.result?.rank_mode === "on_track")
      ) {
        chipParts.push(`Kỳ cuối ~${lateLoad.toFixed(1)} TC/kỳ`);
      }
      idleChipEl.textContent = chipParts.join(" · ");
      const tipParts = [`Chờ ${plan.idle_periods} tiết`];
      if (Number.isFinite(effFreeWd)) {
        tipParts.push(
          `Trống ${effFreeWd.toFixed(1)} ngày T2–T6 (${plan.free_weekdays ?? 0} trọn, ${freeHd} buổi sáng/chiều liền mạch)`
        );
      }
      if (Number(plan.week_packed_pairs || 0) > 0) {
        tipParts.push(`Ghép lệch tuần ${plan.week_packed_pairs} cặp`);
      }
      if (Number.isFinite(lateLoad) && lateLoad > 0 && targetSem <= totalTerms - 3) {
        tipParts.push(`Dự kiến tải giai đoạn Đồ án ~${lateLoad.toFixed(1)} TC/kỳ`);
      }
      idleChipEl.title = tipParts.join(" · ");
    }

    // Plan Ranking Rubric v2 Score Pill + 4-Pillar 12-Criterion Breakdown Popover
    const scoreAnchor = $("scoreAnchor");
    const btnPlanScore = $("btnPlanScore");
    if (scoreAnchor && btnPlanScore) {
      if (plan.rubric_score != null && Number.isFinite(Number(plan.rubric_score))) {
        const sc = Number(plan.rubric_score);
        const gradeSuffix = plan.rubric_grade ? ` · ${plan.rubric_grade}` : "";
        scoreAnchor.hidden = false;
        animateNumberTick(btnPlanScore, sc, (v) => {
          const disp = Number.isInteger(v) ? String(v) : v.toFixed(1).replace(/\.0$/, "");
          return `${disp}/100đ${gradeSuffix}`;
        });
        btnPlanScore.classList.remove("pill-emerald", "pill-blue", "pill-amber");
        btnPlanScore.classList.add(sc >= 85 ? "pill-emerald" : sc >= 74 ? "pill-blue" : "pill-amber");
        if ($("scorePopover") && !$("scorePopover").hidden) renderPlanScoreDetails(plan);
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
    const busyLockWarns = Array.isArray(state.result?.busy_lock_warnings)
      ? state.result.busy_lock_warnings
      : [];
    if (busyLockWarns.length) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Nhóm khóa đè giờ bận:</strong> ${escapeHtml(
          busyLockWarns.map((w) => w?.reason || `${w?.code || ""} (${w?.group || ""})`).join(" ; ")
        )}</div>`
      );
    }
    if (floorWarn) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Sàn 11 TC/HK:</strong> ${escapeHtml(floorWarn)}</div>`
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
    renderPlanDock(plan);
  }

  // Cache only the two currently rendered surfaces, never a history of student plans.
  const plannerSlotSurfaces = new WeakMap();

  function plannerMeetingKey(slot) {
    return escapeHtml(`${slot.day}/${slot.start}/${slot.end}/${slot.week_list?.join(",") || slot.weeks || ""}`);
  }

  function changedPlannerSlots(root, fragment) {
    const oldByCode = new Map();
    for (const node of root.querySelectorAll("[data-meeting]")) {
      const code = node.dataset.courseCode;
      if (!oldByCode.has(code)) oldByCode.set(code, []);
      oldByCode.get(code).push(node);
    }
    // Reserve unchanged meetings first: a moved lecture must not steal the course's stationary lab.
    const changes = [];
    for (const to of fragment.querySelectorAll("[data-meeting]")) {
      const old = oldByCode.get(to.dataset.courseCode);
      const index = old ? old.findIndex((n) => n.dataset.meeting === to.dataset.meeting) : -1;
      if (index >= 0) old.splice(index, 1);
      else changes.push({ to });
    }
    for (const change of changes) change.from = oldByCode.get(change.to.dataset.courseCode)?.shift();
    for (const old of oldByCode.values()) {
      for (const from of old) changes.push({ from });
    }
    return changes;
  }

  function plannerClip(host) {
    const box = host.getBoundingClientRect();
    const stage = $("stageScroll").getBoundingClientRect();
    return {
      x: box.left, y: box.top,
      left: Math.max(0, box.left, stage.left), right: Math.min(innerWidth, box.right, stage.right),
      top: Math.max(0, box.top, stage.top), bottom: Math.min(innerHeight, box.bottom, stage.bottom),
    };
  }

  function visiblePlannerRect(node, clip) {
    const rect = node.getBoundingClientRect();
    return rect.width && rect.height && rect.right > clip.left && rect.left < clip.right &&
      rect.bottom > clip.top && rect.top < clip.bottom ? rect : null;
  }

  function replacePlannerSlots(root, html, scope = "week") {
    if (!root) return;
    const previous = plannerSlotSurfaces.get(root);
    const sameView = previous && previous.epoch === state.workspaceEpoch && previous.scope === scope;
    if (sameView && previous.html === html) return;
    previous?.exits?.remove();
    const current = { epoch: state.workspaceEpoch, scope, html };
    plannerSlotSurfaces.set(root, current);
    if (!sameView || !previous.html || !state.hasWorkspace || state.stageView !== "calendar" ||
        !plannerPointerInput || document.hidden || prefersReducedMotion()) {
      root.innerHTML = html;
      return;
    }

    const host = root.parentElement;
    const before = plannerClip(host);
    if (before.left >= before.right || before.top >= before.bottom) {
      root.innerHTML = html;
      return;
    }
    const range = document.createRange();
    range.selectNodeContents(root); // A table fragment needs table parsing context.
    const fragment = range.createContextualFragment(html);
    const changes = changedPlannerSlots(root, fragment);
    for (const c of changes) {
      if (c.from) c.first = visiblePlannerRect(c.from, before);
    }
    root.replaceChildren(fragment);
    if (!changes.length) return;
    const after = plannerClip(host);
    for (const c of changes) {
      if (c.to) c.last = visiblePlannerRect(c.to, after);
    }

    for (const { from, to, first, last } of changes) {
      if (last && first) {
        const dx = Math.round(first.left - last.left), dy = Math.round(first.top - last.top);
        if (!dx && !dy) continue;
        to.style.setProperty("--plan-from", `${dx}px ${dy}px`);
        to.classList.add("is-plan-move");
      } else if (last) {
        to.classList.add("is-plan-arrival");
      } else if (!to && first) {
        if (!current.exits) {
          current.exits = document.createElement("div");
          current.exits.className = "plan-slot-exits";
          current.exits.inert = true;
          current.exits.setAttribute("aria-hidden", "true");
          current.exits.style.left = `${host.scrollLeft}px`;
        }
        // A departing tile is only a silhouette: no student text, drag payload, ID or controls.
        const tile = document.createElement("span");
        tile.className = "plan-slot-exit";
        for (const cls of from.classList) {
          if (cls.startsWith("slot-") && cls !== "slot-block") tile.classList.add(cls);
        }
        tile.style.cssText = `left:${first.left - after.x}px;top:${first.top - after.y}px;width:${first.width}px;height:${first.height}px`;
        current.exits.append(tile);
      }
    }
    if (current.exits) {
      const exits = current.exits;
      host.append(exits);
      const remove = () => { exits.remove(); current.exits = null; };
      const animation = exits.firstElementChild.getAnimations()[0];
      if (animation) animation.finished.then(remove, remove);
      else remove();
    }
  }

  function renderPlanScoreDetails(plan) {
    const breakdown = Array.isArray(plan.rubric_breakdown) ? plan.rubric_breakdown : [];
    if ($("scorePopSub")) {
      const activeItems = breakdown.filter(
        (it) => it.active !== false && Number(it.max_score ?? 0) > 0
      );
      const inactiveItems = breakdown.filter(
        (it) => it.active === false && Number(it.max_score ?? 0) === 0
      );
      const totalCrit = breakdown.length || 12;
      if (inactiveItems.length > 0 && activeItems.length > 0) {
        const notes = [];
        if (inactiveItems.some((it) => it.key === "d1_stability")) notes.push("chưa có Đ1");
        if (inactiveItems.some((it) => it.key === "zero_credit_compliance")) notes.push("đủ 0 TC");
        const suffix = notes.length ? notes.join(", ") : `${inactiveItems.length} tự phân bổ`;
        $("scorePopSub").textContent = `Phương án #${plan.rank} · ${activeItems.length}/${totalCrit} tiêu chí hoạt động · 100đ (${suffix})`;
      } else {
        $("scorePopSub").textContent = `Phương án #${plan.rank} · 4 trụ cột · ${totalCrit} tiêu chí · 100đ`;
      }
    }
    if ($("scoreBreakdownList")) {
      const groups = groupRubricItemsByPillar(breakdown);
      $("scoreBreakdownList").innerHTML = groups
        .map((grp) => {
          const pillarScore = grp.items.reduce(
            (acc, it) => acc + (it.active === false ? 0 : Number(it.score ?? 0)),
            0
          );
          const pillarMax = grp.items.reduce(
            (acc, it) => acc + (it.active === false ? 0 : Number(it.max_score ?? 0)),
            0
          );
          const rowsHtml = grp.items
            .map((item) => {
              const rawMax = Number(item.max_score ?? 0);
              const isInactive = item.active === false && rawMax === 0;
              if (isInactive) {
                return `
                  <div class="score-bar-item is-inactive">
                    <div class="score-bar-head">
                      <span class="score-bar-label">${escapeHtml(item.label || item.key || "")}</span>
                      <span class="pill pill-neutral">Tự phân bổ</span>
                    </div>
                    <div class="score-bar-track" aria-hidden="true"></div>
                    ${item.detail ? `<div class="score-bar-detail">${escapeHtml(item.detail)}</div>` : ""}
                  </div>`;
              }
              const val = Number(item.score ?? 0);
              const maxVal = Math.max(0.1, rawMax || 1);
              const pct = Math.max(0, Math.min(100, (val / maxVal) * 100));
              const fillCls = pct >= 85 ? "is-great" : pct >= 65 ? "is-good" : "is-fair";
              return `
                <div class="score-bar-item">
                  <div class="score-bar-head">
                    <span class="score-bar-label">${escapeHtml(item.label || item.key || "")}</span>
                    <span class="score-bar-val num">${formatRubricPoints(val)}/${formatRubricPoints(maxVal)}đ</span>
                  </div>
                  <div class="score-bar-track" aria-hidden="true">
                    <div class="score-bar-fill ${fillCls}" style="width: ${pct.toFixed(1)}%"></div>
                  </div>
                  ${item.detail ? `<div class="score-bar-detail">${escapeHtml(item.detail)}</div>` : ""}
                </div>`;
            })
            .join("");
          return `
            <div class="rubric-pillar-group" data-pillar="${escapeHtml(grp.id)}">
              <div class="rubric-pillar-head">
                <span>${escapeHtml(grp.label)}</span>
                <span class="rubric-pillar-sub num">${formatRubricPoints(pillarScore)}/${formatRubricPoints(pillarMax)}đ</span>
              </div>
              ${rowsHtml}
            </div>`;
        })
        .join("");
    }
  }

  function getSlotSeatStats(it) {
    if (!it || it.role === "d1_keep") return null;
    if ((it.capacity == null || it.registered == null) && it.seats_left == null) return null;
    const cap = it.capacity != null ? Number(it.capacity) : null;
    const reg = it.registered != null ? Number(it.registered) : null;
    const left =
      it.seats_left != null
        ? Math.max(0, Number(it.seats_left))
        : cap != null && reg != null
          ? Math.max(0, cap - reg)
          : null;
    if (left == null || !Number.isFinite(left)) return null;
    const safeCap = cap != null && Number.isFinite(cap) ? cap : 0;
    const safeReg = reg != null && Number.isFinite(reg) ? reg : 0;
    const remPct = safeCap > 0 ? left / safeCap : 0;
    const fillPct = safeCap > 0 ? Math.min(100, Math.round((safeReg / safeCap) * 100)) : 0;
    let lvl = 4;
    if (left >= 25 || (safeCap > 0 && remPct >= 0.45 && left >= 15)) {
      lvl = 0;
    } else if (left >= 13 || (safeCap > 0 && remPct >= 0.25 && left >= 10)) {
      lvl = 1;
    } else if (left >= 7) {
      lvl = 2;
    } else if (left >= 3) {
      lvl = 3;
    }
    return {
      cap: safeCap,
      reg: safeReg,
      left,
      remPct,
      fillPct,
      lvl,
      hasCapReg: cap != null && reg != null && Number.isFinite(cap) && Number.isFinite(reg),
    };
  }

  function renderSlotSeatBadge(it) {
    const st = getSlotSeatStats(it);
    if (!st) return "";
    const label = st.left <= 0 ? "Hết" : `Còn ${st.left}`;
    const seatTitle = st.hasCapReg
      ? `Còn ${st.left} chỗ trống (${st.reg}/${st.cap} đã ĐK · ${st.fillPct}% đầy)`
      : `Còn ${st.left} chỗ trống`;
    return `<span class="seat-tag seat-lvl-${st.lvl} num" title="${escapeHtml(seatTitle)}"><span class="seat-dot" aria-hidden="true"></span>${escapeHtml(label)}</span>`;
  }

  function renderMobileAgenda(plan) {
    const tabsEl = $("mobileDayTabs");
    const listEl = $("mobileAgendaList");
    const cardEl = document.querySelector("#viewCalendar .calendar-card");
    if (!tabsEl || !listEl || !cardEl) return;

    const customBlocks = Array.isArray(state.customBlocks) ? state.customBlocks : [];
    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"]?.length || customBlocks.some((b) => Number(b.day) === 7)) days.push(7);
    if (plan.day_schedule["8"]?.length || customBlocks.some((b) => Number(b.day) === 8)) days.push(8);

    const activeDay =
      state.mobileDay !== "ALL" && !days.includes(Number(state.mobileDay))
        ? "ALL"
        : state.mobileDay;
    state.mobileDay = activeDay;

    cardEl.classList.toggle("is-agenda-mode", !state.mobileCalendarGrid);

    const dayCountFor = (d) =>
      (plan.day_schedule[String(d)] || []).length +
      customBlocks.filter((b) => Number(b.day) === d).length;

    const dayChips = [
      `<button type="button" class="credit-chip ${!state.mobileCalendarGrid && activeDay === "ALL" ? "is-active" : ""}" data-mob-day="ALL">Cả tuần</button>`,
      ...days.map((d) => {
        const cnt = dayCountFor(d);
        const lbl = d === 8 ? "CN" : `T${d}`;
        const on = !state.mobileCalendarGrid && String(d) === String(activeDay);
        return `<button type="button" class="credit-chip ${on ? "is-active" : ""}" data-mob-day="${d}">${lbl}${cnt ? ` (${cnt})` : ""}</button>`;
      }),
      `<button type="button" class="credit-chip ${state.mobileCalendarGrid ? "is-active" : ""}" data-mob-day="GRID">Lưới tuần</button>`,
    ];
    tabsEl.innerHTML = dayChips.join("");

    if (state.mobileCalendarGrid) {
      replacePlannerSlots(listEl, "", "grid");
      return;
    }

    const showDays = activeDay === "ALL" ? days : [Number(activeDay)];
    const sections = showDays
      .map((d) => {
        const schedItems = plan.day_schedule[String(d)] || [];
        const customItems = customBlocks
          .filter((b) => Number(b.day) === d)
          .map((b) => ({
            isCustomBlock: true,
            customBlock: b,
            start: Number(b.start_period),
            end: Number(b.end_period),
          }));
        const items = [...schedItems, ...customItems].sort(
          (a, b) => Number(a.start) - Number(b.start) || Number(a.end) - Number(b.end)
        );
        const dayTitle = d === 8 ? "Chủ nhật" : `Thứ ${d}`;
        if (!items.length) {
          if (activeDay === "ALL") return "";
          return `<div class="agenda-empty">Không có lịch học vào ${dayTitle}.</div>`;
        }
        const cards = items
          .map((it) => {
            if (it.isCustomBlock) {
              const b = it.customBlock;
              const t1 = PERIOD_TIMES[b.start_period]?.[0] || "";
              const t2 = PERIOD_TIMES[b.end_period]?.[1] || "";
              const pLabel =
                b.start_period === b.end_period
                  ? `T${b.start_period}`
                  : `T${b.start_period}–${b.end_period}`;
              const cbWeeks = normalizeSlotWeekList(b);
              const cbWeekBadge = cbWeeks.length
                ? `<span class="week-tag is-disjoint-week num" title="${escapeHtml(`Áp dụng Tuần ${cbWeeks.join(", ")}`)}">${escapeHtml(formatCompactWeekRange(cbWeeks))}</span>`
                : "";
              const kindBadge =
                b.kind === "busy"
                  ? `<span class="week-tag">Giờ bận</span>`
                  : `<span class="week-tag">Khối riêng</span>`;
              return `
                <button type="button" class="agenda-card slot-custom is-custom-color-${escapeHtml(b.color || "violet")}" data-custom-block-id="${escapeHtml(b.id)}">
                  <div class="agenda-card-top mono">
                    <span>${pLabel}${t1 && t2 ? ` · ${t1}–${t2}` : ""}</span>
                    <span>${escapeHtml(b.room || (b.kind === "busy" ? "Tránh xếp lịch" : "Lịch riêng"))}</span>
                  </div>
                  <div class="agenda-card-title">${escapeHtml(b.title)}</div>
                  <div class="agenda-card-foot mono">
                    <span class="slot-code">${escapeHtml(b.code || (b.kind === "busy" ? "Bận" : "Tùy chỉnh"))}</span>
                    <span class="slot-meta-right">${cbWeekBadge}${kindBadge}</span>
                  </div>
                </button>`;
            }
            const t1 = PERIOD_TIMES[it.start]?.[0] || "";
            const t2 = PERIOD_TIMES[it.end]?.[1] || "";
            const pLabel = it.start === it.end ? `T${it.start}` : `T${it.start}–${it.end}`;
            const startWeek = Number(it.start_week);
            const normWeeks = normalizeSlotWeekList(it);
            const isDisjointMob = schedItems.some(
              (other) => other !== it && slotsOverlapPeriods(it, other) && slotsAreDisjointWeeks(it, other)
            );
            const compactWeeks = formatCompactWeekRange(normWeeks, startWeek);
            const weekBadge = isDisjointMob && compactWeeks
              ? `<span class="week-tag is-disjoint-week num" title="${escapeHtml(`Tuần ${normWeeks.join(", ")} · Khác tuần — không trùng lịch`)}">${escapeHtml(compactWeeks)}</span>`
              : Number.isInteger(startWeek) && startWeek > 0
                ? `<span class="week-tag${startWeek > 1 ? " is-late" : ""}">Tuần ${startWeek}</span>`
                : "";
            const seatBadge = renderSlotSeatBadge(it);
            const cs2Badge = it.campus === "CS2" ? `<span class="cs2-tag">CS2</span>` : "";
            const catBadge = it.catalog ? `<span class="week-tag">${escapeHtml(it.catalog)}</span>` : "";
            const payloadAttr = escapeHtml(JSON.stringify(it));
            return `
              <button type="button" class="agenda-card slot-${escapeHtml(it.role)}" data-course-code="${escapeHtml(it.code)}" data-meeting="${plannerMeetingKey(it)}" data-slot="${payloadAttr}">
                <div class="agenda-card-top mono">
                  <span>${pLabel}${t1 && t2 ? ` · ${t1}–${t2}` : ""}</span>
                  <span>${escapeHtml(it.room || it.campus)}</span>
                </div>
                <div class="agenda-card-title">${escapeHtml(it.name)}</div>
                <div class="agenda-card-foot mono">
                  <span class="slot-code">${escapeHtml(it.code)} · ${escapeHtml(it.group)}</span>
                  <span class="slot-meta-right">${seatBadge}${catBadge}${cs2Badge}${weekBadge}</span>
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

    replacePlannerSlots(listEl, sections || `<div class="agenda-empty">Chưa có lịch học trong phương án này.</div>`, String(activeDay));
  }

  function assignOverlapLanes(items, clusterStart, maxEnd, getStart, getEnd) {
    const normalized = items.map((item, idx) => {
      const s = Math.max(clusterStart, Math.min(maxEnd, Number(getStart(item)) || clusterStart));
      const e = Math.max(s, Math.min(maxEnd, Number(getEnd(item)) || s));
      return { item, idx, s, e };
    });
    normalized.sort((a, b) => a.s - b.s || (b.e - b.s) - (a.e - a.s) || a.idx - b.idx);
    const laneEnds = [];
    const placed = [];
    for (const entry of normalized) {
      let lane = -1;
      for (let i = 0; i < laneEnds.length; i += 1) {
        if (laneEnds[i] < entry.s) {
          lane = i;
          break;
        }
      }
      if (lane < 0) {
        lane = laneEnds.length;
        laneEnds.push(entry.e);
      } else {
        laneEnds[lane] = entry.e;
      }
      placed.push({
        item: entry.item,
        lane,
        rowStart: entry.s - clusterStart + 1,
        rowSpan: Math.max(1, entry.e - entry.s + 1),
      });
    }
    return { laneCount: Math.max(1, laneEnds.length), placed };
  }

  function buildDayOverlapClusters(items, getStart, getEnd) {
    const sorted = [...(items || [])].sort(
      (a, b) => Number(getStart(a)) - Number(getStart(b)) || Number(getEnd(b)) - Number(getEnd(a))
    );
    const clusters = [];
    for (const item of sorted) {
      const s = Number(getStart(item));
      const e = Math.max(s, Number(getEnd(item)));
      const cur = clusters[clusters.length - 1];
      if (!cur || s > cur.end) {
        clusters.push({ start: s, end: e, items: [item] });
      } else {
        cur.items.push(item);
        if (e > cur.end) cur.end = e;
      }
    }
    return clusters.map((cl) => ({
      ...cl,
      ...assignOverlapLanes(cl.items, cl.start, cl.end, getStart, getEnd),
    }));
  }

  function renderMergedTimetable(plan) {
    const customBlocks = Array.isArray(state.customBlocks) ? state.customBlocks : [];
    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"] || customBlocks.some((b) => Number(b.day) === 7)) days.push(7);
    if (plan.day_schedule["8"] || customBlocks.some((b) => Number(b.day) === 8)) days.push(8);

    const byDayStart = new Map();
    const byDayPeriod = new Map();
    let hasP1 = false;
    let maxEnd = 12;

    const addGridItem = (d, it) => {
      const s = Math.max(1, Math.min(16, Number(it.start)));
      const e = Math.max(s, Math.min(16, Number(it.end)));
      if (s <= 1) hasP1 = true;
      if (e > maxEnd) maxEnd = Math.min(16, e);
      const sKey = `${d}_${s}`;
      if (!byDayStart.has(sKey)) byDayStart.set(sKey, []);
      byDayStart.get(sKey).push(it);
      for (let p = s; p <= e; p++) {
        const pKey = `${d}_${p}`;
        if (!byDayPeriod.has(pKey)) byDayPeriod.set(pKey, []);
        byDayPeriod.get(pKey).push(it);
      }
    };

    for (const [dStr, items] of Object.entries(plan.day_schedule || {})) {
      const d = Number(dStr);
      for (const it of items) {
        addGridItem(d, it);
      }
    }

    for (const b of customBlocks) {
      addGridItem(Number(b.day), {
        isCustomBlock: true,
        customBlock: b,
        start: Number(b.start_period),
        end: Number(b.end_period),
        week_list: normalizeSlotWeekList(b),
      });
    }

    const startP = hasP1 ? 1 : 2;
    const covered = new Set();
    const formatClock = (s, e) => {
      const t1 = PERIOD_TIMES[s]?.[0] || "";
      const t2 = PERIOD_TIMES[e]?.[1] || "";
      return t1 && t2 ? `${t1}–${t2}` : "";
    };

    const friendMatchLookup = buildFriendMatchSlotLookup(plan);

    const renderSlotLocation = (it, disjointWeek) => {
      const startWeek = Number(it.start_week);
      let weekBadge = "";
      if (!disjointWeek && Number.isInteger(startWeek) && startWeek > 0) {
        const weekList = Array.isArray(it.week_list) && it.week_list.length ? ` (${it.week_list.join(", ")})` : "";
        const weekTitle = `Bắt đầu học từ Tuần ${startWeek}${weekList}`;
        weekBadge = `<span class="week-tag${startWeek > 1 ? " is-late" : ""}" title="${escapeHtml(weekTitle)}">T${startWeek}</span>`;
      }
      const cs2 = it.campus === "CS2" ? `<span class="cs2-tag">CS2</span>` : "";
      return `<div class="slot-top"><span class="slot-room mono">${escapeHtml(it.room || it.campus)}</span>${cs2}${disjointWeek || weekBadge}</div>`;
    };

    const renderSlotFooter = (it) => {
      const seatBadge = renderSlotSeatBadge(it);
      let friendBadge = "";
      if (friendMatchLookup) {
        const cUp = String(it.code || "").trim().toUpperCase();
        const gKey = normalizeGroupKey(it.group || "");
        const targetGrp = friendMatchLookup.targets.get(cUp);
        const isExact =
          friendMatchLookup.exactCodes.has(cUp) ||
          (targetGrp && gKey && targetGrp === gKey);
        const isCourse =
          isExact ||
          friendMatchLookup.matchedCodes.has(cUp) ||
          friendMatchLookup.targets.has(cUp);
        if (isExact) {
          friendBadge = `<span class="slot-friend-badge is-exact" title="Chung nhóm lớp với lịch bạn bè">👥</span>`;
        } else if (isCourse) {
          friendBadge = `<span class="slot-friend-badge" title="Cùng môn học với lịch bạn bè (khác nhóm)">~👥</span>`;
        }
      }
      const codeGroup = it.group ? `${it.code} ${it.group}` : `${it.code}`;
      return `<div class="slot-sub"><span class="slot-code mono" title="${escapeHtml(`${it.code} · Nhóm ${it.group}`)}">${escapeHtml(codeGroup)}</span><span class="slot-meta-right num">${friendBadge}${seatBadge}</span></div>`;
    };

    const formatSlotTip = (it, catFull, pLabel, clockStr, isDisjointOverlap = false) => {
      const st = getSlotSeatStats(it);
      const seatSuffix = st && st.hasCapReg ? ` · Còn ${st.left}/${st.cap} chỗ` : "";
      const normWeeks = normalizeSlotWeekList(it);
      const disjointSuffix = isDisjointOverlap
        ? `${normWeeks.length ? ` · Tuần ${normWeeks.join(", ")}` : ""} · Khác tuần — không trùng lịch`
        : "";
      return `${it.name} · ${catFull} (${pLabel}${clockStr ? `, ${clockStr}` : ""})${seatSuffix}${disjointSuffix}`;
    };

    const renderItemButton = (it, gridStyle = "", opts = null) => {
      const styleAttr = gridStyle ? ` style="${gridStyle}"` : "";
      if (it.isCustomBlock && it.customBlock) {
        const b = it.customBlock;
        const pLabel =
          b.start_period === b.end_period
            ? `Tiết ${b.start_period}`
            : `Tiết ${b.start_period}–${b.end_period}`;
        const clockStr = formatClock(b.start_period, b.end_period);
        const isBusy = b.kind === "busy";
        const kindLabel = isBusy ? "Bận" : "Tự tạo";

        const d1ClashCodes = [];
        if (b.avoid_conflict) {
          const seenD1 = new Set();
          for (let q = Number(b.start_period); q <= Number(b.end_period); q += 1) {
            for (const other of byDayPeriod.get(`${Number(b.day)}_${q}`) || []) {
              if (
                other &&
                !other.isCustomBlock &&
                (other.role === "d1_keep" || other.role === "d1_swap") &&
                other.code &&
                weeksOverlap(other, b) &&
                !seenD1.has(other.code)
              ) {
                seenD1.add(other.code);
                d1ClashCodes.push(String(other.code));
              }
            }
          }
        }
        const cbWeeks = normalizeSlotWeekList(b);
        const cbWeekTag = cbWeeks.length
          ? `<span class="week-tag is-disjoint-week num" title="${escapeHtml(`Áp dụng Tuần ${cbWeeks.join(", ")}`)}">${escapeHtml(formatCompactWeekRange(cbWeeks))}</span>`
          : "";
        const hasD1Clash = d1ClashCodes.length > 0;
        const colorCls = `is-cb-${escapeHtml(b.color || "violet")}${isBusy ? " is-cb-busy" : ""}${hasD1Clash ? " is-d1-clash" : ""}`;
        const subLeft = hasD1Clash
          ? "⚠ Trùng Đ1"
          : b.code || (b.avoid_conflict ? "Tránh trùng" : pLabel);
        const subCls = hasD1Clash ? "slot-code mono is-cb-d1-clash" : "slot-code mono";
        const clashTip = hasD1Clash
          ? `Trùng môn Đ1 (${d1ClashCodes.join(", ")}) — bấm vào môn Đ1 để Hủy Đ1 nếu muốn trống giờ này`
          : b.avoid_conflict
            ? "Xếp lịch tự tránh"
            : "";
        const tipStr = [
          b.title,
          b.code ? `(${b.code})` : "",
          `${pLabel}${clockStr ? ` · ${clockStr}` : ""}`,
          cbWeeks.length ? `Tuần ${cbWeeks.join(", ")}` : "",
          b.room || "",
          clashTip,
          b.note || "",
          "Nhấn để sửa hoặc xóa",
        ]
          .filter(Boolean)
          .join(" · ");
        return `
          <button type="button" class="slot-block slot-custom ${colorCls}" data-custom-block-id="${escapeHtml(b.id)}"${styleAttr} title="${escapeHtml(tipStr)}">
            <div class="slot-top">
              <span class="cb-kind-pill">${escapeHtml(kindLabel)}</span>
              <span class="slot-room mono">${escapeHtml(b.room || pLabel)}</span>
            </div>
            <div class="slot-title">${escapeHtml(b.title)}</div>
            <div class="slot-sub">
              <span class="${subCls}">${escapeHtml(subLeft)}</span>
              <span class="slot-meta-right num">${cbWeekTag}${b.include_in_calendar ? `<span class="week-tag" title="Xuất trên BKalendar &amp; .ics">Cal</span>` : ""}</span>
            </div>
          </button>`;
      }
      const pLabel = it.start === it.end ? `Tiết ${it.start}` : `Tiết ${it.start}–${it.end}`;
      const catFull = it.catalog_full || it.catalog || pLabel;
      const payloadAttr = escapeHtml(JSON.stringify(it));
      const clockStr = formatClock(Number(it.start), Number(it.end));
      const isDisjointOverlap = Boolean(opts?.isDisjointOverlap);
      const normWeeks = isDisjointOverlap ? normalizeSlotWeekList(it) : [];
      const compactWeeks = isDisjointOverlap ? formatCompactWeekRange(normWeeks, it.start_week) : "";
      const topWeekHtml = isDisjointOverlap && compactWeeks
        ? `<span class="week-tag is-disjoint-week num" title="${escapeHtml(`${normWeeks.length ? `Tuần ${normWeeks.join(", ")} · ` : ""}Khác tuần — không trùng lịch`)}">${escapeHtml(compactWeeks)}</span>`
        : "";
      const tipStr = formatSlotTip(it, catFull, pLabel, clockStr, isDisjointOverlap) +
        (plan.selection_id ? " · Kéo sang ô khác để xem thử đổi nhóm" : "");
      const sharedCls = isDisjointOverlap ? " is-week-shared" : "";
      const disjointAttr = isDisjointOverlap ? ` data-week-disjoint="1"` : "";
      return `
        <button type="button" class="slot-block slot-${escapeHtml(it.role)}${sharedCls}" draggable="${Boolean(plan.selection_id)}" data-course-code="${escapeHtml(it.code)}" data-meeting="${plannerMeetingKey(it)}" data-slot="${payloadAttr}"${disjointAttr}${styleAttr} title="${escapeHtml(tipStr)}">
          ${renderSlotLocation(it, topWeekHtml)}
          <div class="slot-title">${escapeHtml(it.name)}</div>
          ${renderSlotFooter(it)}
        </button>`;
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
            rowsHtml += `
              <td rowspan="${span}" data-day="${d}" data-period="${p}" class="${span > 1 ? "tt-cell-merged" : ""}">
                ${renderItemButton(it)}
              </td>`;
            continue;
          }
        }

        if (allAtP.length === 0) {
          rowsHtml += `<td class="tt-cell-empty" data-day="${d}" data-period="${p}" title="Kéo / chuột phải để thêm khối"></td>`;
        } else {
          let clusterEnd = p;
          const uniqueItems = [];
          const seenItems = new Set();
          for (let q = p; q <= clusterEnd; q++) {
            for (const item of byDayPeriod.get(`${d}_${q}`) || []) {
              if (!seenItems.has(item)) {
                seenItems.add(item);
                uniqueItems.push(item);
                const iEnd = Math.min(maxEnd, Math.max(q, Number(item.end) || q));
                if (iEnd > clusterEnd) clusterEnd = iEnd;
              }
            }
          }
          for (let q = p; q <= clusterEnd; q++) covered.add(`${d}_${q}`);
          const clusterSpan = Math.max(1, clusterEnd - p + 1);
          const tdCls = [clusterSpan > 1 ? "tt-cell-merged" : "", uniqueItems.length > 1 ? "is-overlap-cell" : ""]
            .filter(Boolean)
            .join(" ");
          let cellHtml;
          if (uniqueItems.length > 1) {
            const { laneCount, placed } = assignOverlapLanes(
              uniqueItems,
              p,
              clusterEnd,
              (item) => item.start,
              (item) => item.end
            );
            const gridStyle = `--cluster-span: ${clusterSpan}; grid-template-columns: repeat(${laneCount}, minmax(0, 1fr)); grid-template-rows: repeat(${clusterSpan}, minmax(0, 1fr));`;
            const inner = placed
              .map(({ item, lane, rowStart, rowSpan }) => {
                const isDisjointOverlap =
                  !item.isCustomBlock &&
                  uniqueItems.some(
                    (other) =>
                      other !== item &&
                      slotsOverlapPeriods(item, other) &&
                      slotsAreDisjointWeeks(item, other)
                  );
                return renderItemButton(
                  item,
                  `grid-column: ${lane + 1}; grid-row: ${rowStart} / span ${rowSpan};`,
                  { isDisjointOverlap }
                );
              })
              .join("");
            cellHtml = `<div class="tt-cell-overlap-grid" style="${gridStyle}">${inner}</div>`;
          } else {
            cellHtml = uniqueItems.map((item) => renderItemButton(item)).join("");
          }
          rowsHtml += `<td rowspan="${clusterSpan}" data-day="${d}" data-period="${p}"${tdCls ? ` class="${tdCls}"` : ""}>${cellHtml}</td>`;
        }
      }
      rowsHtml += `</tr>`;
    }
    rowsHtml += `</tbody>`;
    const scheduledCodes = new Set();
    for (const dayArr of Object.values(plan.day_schedule || {})) {
      for (const it of dayArr || []) {
        if (it?.code) scheduledCodes.add(String(it.code).trim().toUpperCase());
      }
    }
    const tbaCourses = [];
    const seenTba = new Set();
    for (const st of plan.steps || []) {
      const cUp = String(st?.code || "").trim().toUpperCase();
      if (!cUp || scheduledCodes.has(cUp) || seenTba.has(cUp)) continue;
      if (String(st?.action || "").toUpperCase().includes("HỦY")) continue;
      seenTba.add(cUp);
      tbaCourses.push({
        code: cUp,
        name: String(st.name || cUp),
        group: String(st.to_group || st.from_group || "").trim(),
        credits: Number(st.credits || 0),
      });
    }
    for (const a of plan.added_courses || []) {
      const cUp = String(a?.code || "").trim().toUpperCase();
      if (!cUp || scheduledCodes.has(cUp) || seenTba.has(cUp)) continue;
      seenTba.add(cUp);
      tbaCourses.push({
        code: cUp,
        name: String(a.name || cUp),
        group: String(a.group || "").trim(),
        credits: Number(a.credits || 0),
      });
    }
    if (tbaCourses.length) {
      const tbaPills = tbaCourses
        .map(
          (t) =>
            `<span class="pill pill-neutral num" title="${escapeHtml(t.name)}">${escapeHtml(t.code)}${t.group ? ` · ${escapeHtml(t.group)}` : ""}${t.credits ? ` (${t.credits} TC)` : ""} — chưa xếp tiết</span>`
        )
        .join(" ");
      rowsHtml += `<tfoot><tr class="tt-tba-row"><td class="col-period mono">Chưa xếp</td><td colspan="${days.length}">${tbaPills}</td></tr></tfoot>`;
    }
    replacePlannerSlots($("timetableGrid"), rowsHtml);
  }

  function filterMatchesPatch(currentFilter, patch) {
    if (!currentFilter || !patch || typeof patch !== "object") return false;
    const cur = currentFilter;

    if (Array.isArray(patch.allowed_prefixes)) {
      const curPref = (Array.isArray(cur.allowed_prefixes) ? cur.allowed_prefixes : [])
        .map((p) => String(p || "").trim().toUpperCase())
        .filter(Boolean)
        .sort()
        .join(",");
      const patPref = patch.allowed_prefixes
        .map((p) => String(p || "").trim().toUpperCase())
        .filter(Boolean)
        .sort()
        .join(",");
      if (curPref !== patPref) return false;
    }

    if (patch.focus_track !== undefined) {
      const selOpts = $("selFocus")
        ? Array.from($("selFocus").options).map((o) => String(o.value))
        : [];
      const targetTrack =
        !selOpts.length || selOpts.includes(String(patch.focus_track))
          ? String(patch.focus_track)
          : selOpts.includes("all")
            ? "all"
            : selOpts[0];
      if (String(cur.focus_track || "") !== targetTrack) return false;
    }

    if (patch.rank_mode !== undefined && String(cur.rank_mode || "balanced") !== String(patch.rank_mode)) {
      return false;
    }
    if (patch.min_credits !== undefined && Number(cur.min_credits) !== Number(patch.min_credits)) {
      return false;
    }
    if (patch.max_credits !== undefined && Number(cur.max_credits) !== Number(patch.max_credits)) {
      return false;
    }
    if (patch.max_workload !== undefined && Number(cur.max_workload) !== Number(patch.max_workload)) {
      return false;
    }
    if (patch.tier2_mode !== undefined) {
      const curTier2 = resolveEffectiveTier2Mode(cur);
      if (String(curTier2) !== String(patch.tier2_mode)) return false;
    }
    if (patch.allow_retake !== undefined) {
      const curAllowRetake = cur.tier2_mode === "new_only" ? false : Boolean(cur.allow_retake);
      if (curAllowRetake !== Boolean(patch.allow_retake)) return false;
    }
    if (
      patch.retake_min_grade !== undefined &&
      patch.tier2_mode !== "new_only" &&
      patch.allow_retake !== false
    ) {
      if (String(cur.retake_min_grade || "C+") !== String(patch.retake_min_grade)) return false;
    }
    if (patch.max_d1_edits !== undefined) {
      const curMaxD1 = cur.allow_d1_edits === false ? 0 : Number(cur.max_d1_edits ?? 2);
      if (curMaxD1 !== Number(patch.max_d1_edits)) return false;
    }
    return true;
  }

  function applySmartPreset(preset) {
    if (!preset || !preset.filter_patch) return;
    const patch = preset.filter_patch;
    const cur = readFilterFromControls();
    const nextFlt = { ...cur };

    if (Array.isArray(patch.allowed_prefixes)) {
      nextFlt.allowed_prefixes = patch.allowed_prefixes
        .map((p) => String(p || "").trim().toUpperCase())
        .filter(Boolean);
    }
    if (patch.focus_track !== undefined) nextFlt.focus_track = String(patch.focus_track);
    if (patch.rank_mode !== undefined) nextFlt.rank_mode = String(patch.rank_mode);
    if (patch.min_credits !== undefined) nextFlt.min_credits = Number(patch.min_credits);
    if (patch.max_credits !== undefined) nextFlt.max_credits = Number(patch.max_credits);
    if (patch.max_workload !== undefined) nextFlt.max_workload = Number(patch.max_workload);
    if (patch.tier2_mode !== undefined) {
      nextFlt.tier2_mode = String(patch.tier2_mode);
      nextFlt.prefer_retake_over_hard_specialty = nextFlt.tier2_mode === "prefer_retake";
    }
    if (patch.allow_retake !== undefined) {
      nextFlt.allow_retake = Boolean(patch.allow_retake);
      if (
        !nextFlt.allow_retake &&
        (!patch.tier2_mode || patch.tier2_mode === "balanced" || patch.tier2_mode === DEFAULT_TIER2_MODE)
      ) {
        nextFlt.tier2_mode = "new_only";
      }
    } else if (patch.tier2_mode !== undefined) {
      nextFlt.allow_retake = nextFlt.tier2_mode !== "new_only";
    }
    if (patch.retake_min_grade !== undefined) {
      nextFlt.retake_min_grade = String(patch.retake_min_grade);
    }
    if (patch.max_d1_edits !== undefined) {
      const d1Edits = Math.max(0, Math.min(6, Math.round(Number(patch.max_d1_edits))));
      nextFlt.max_d1_edits = d1Edits;
      nextFlt.allow_d1_edits = d1Edits > 0;
    }

    applyFilterToControls(nextFlt);
    renderSmartProfileStrip(state.result?.student_profile || null);
    showToast(`Đã áp dụng bộ ĐKMH: ${preset.title || "Đề xuất"}`);
    scheduleAutoSolve(0);
  }

  const SMART_ALT_SHORT_LABELS = {
    gpa_boost_plan: "Kéo GPA",
    exam_safe_balance: "Chống ngợp Lab",
    d2_safe_keep: "Giữ Đợt 1",
    on_track_recovery: "Gỡ môn chốt",
    balanced_progress: "Cân bằng",
  };

  function formatSemesterProgressSummary(progSum) {
    if (
      !progSum ||
      (progSum.current_semester == null &&
        progSum.effective_semester == null &&
        !progSum.pace_status)
    ) {
      return { text: "", tip: "" };
    }
    const curSem = progSum.current_semester != null ? Number(progSum.current_semester) : null;
    const effSem = progSum.effective_semester != null ? Number(progSum.effective_semester) : null;
    const activeTermTxt = progSum.active_term ? ` (${String(progSum.active_term).trim()})` : "";
    const planTermTxt = progSum.planning_term ? ` (${String(progSum.planning_term).trim()})` : "";
    let semLabel = "";
    let semTip = "";
    if (curSem != null && effSem != null && curSem < effSem) {
      semLabel = `Đang HK ${curSem} → Xếp HK ${effSem}`;
      semTip = `Đang học HK ${curSem}${activeTermTxt} · Đang xếp lịch ĐKMH cho HK ${effSem}${planTermTxt}`;
    } else if (curSem != null && (effSem == null || curSem === effSem)) {
      semLabel = `Đang HK ${curSem}`;
      semTip = `Đang học học kỳ ${curSem}`;
    } else if (effSem != null) {
      semLabel = `Xếp HK ${effSem}`;
      semTip = `Đang xếp lịch ĐKMH cho HK ${effSem}${planTermTxt}`;
    }
    const text = [semLabel, progSum.pace_status ? String(progSum.pace_status) : ""]
      .filter(Boolean)
      .join(" · ");
    return { text, tip: semTip };
  }

  function renderSmartProfileStrip(studentProfile) {
    const sectionEl = $("drawerSmartSection");
    const dotEl = $("filterSuggestDot");
    const stripEl = $("smartProfileStrip");
    if (sectionEl) {
      sectionEl.hidden = !studentProfile;
    }
    if (!studentProfile) {
      if (dotEl) dotEl.hidden = true;
      if (stripEl) {
        stripEl.hidden = true;
        stripEl.innerHTML = "";
      }
      return false;
    }

    const prog = studentProfile.program_detection || {};
    const cls = studentProfile.class_detection || {};
    const progSum = studentProfile.progress_summary || {};
    const rec = studentProfile.recommended_preset || null;
    const alts = Array.isArray(studentProfile.alternative_presets)
      ? studentProfile.alternative_presets.slice(0, 2)
      : [];

    const curFlt = state.filter || readFilterFromControls();
    const isRecApplied = Boolean(rec?.filter_patch && filterMatchesPatch(curFlt, rec.filter_patch));
    if (dotEl) {
      dotEl.hidden = !studentProfile || isRecApplied;
    }

    if (!stripEl) return false;

    const metaParts = [];
    if (cls.prefix) {
      const shortCls = abbreviatePrefixLabel(cls.label) || cls.label || "";
      metaParts.push(`Lớp ${cls.prefix}${shortCls ? ` · ${shortCls}` : ""}`);
    }
    const semInfo = formatSemesterProgressSummary(progSum);
    if (semInfo.text) {
      metaParts.push(semInfo.text);
    }
    if (!metaParts.length && prog.major) {
      metaParts.push(prog.major);
    }
    const metaTip = [
      cls.reason,
      prog.faculty,
      prog.major,
      prog.applicable_label || prog.cohort,
      semInfo.tip,
    ]
      .filter(Boolean)
      .join(" · ");
    const metaHtml = metaParts.length
      ? `<div class="smart-strip-meta num" title="${escapeHtml(metaTip)}">${escapeHtml(metaParts.join(" · "))}</div>`
      : "";

    const shortWhy = String(rec?.rationale_short || "").trim();
    const fullWhy = String(rec?.rationale || "").trim();
    const showWhyToggle = Boolean(fullWhy && fullWhy !== shortWhy);
    const rationaleHtml = rec
      ? `<div class="smart-strip-rationale">
           <strong>${escapeHtml(rec.title || "")}</strong>${shortWhy ? ` · ${escapeHtml(shortWhy)}` : ""}
           ${showWhyToggle ? `<button type="button" class="text-btn smart-why-btn" data-smart-why aria-expanded="false">Vì sao?</button>` : ""}
           ${showWhyToggle ? `<div class="smart-strip-why muted" data-smart-why-body hidden>${escapeHtml(fullWhy)}</div>` : ""}
         </div>`
      : "";

    let recBtnHtml = "";
    if (rec && rec.filter_patch) {
      recBtnHtml = isRecApplied
        ? `<button type="button" class="btn btn-xs smart-apply-btn is-applied" id="btnApplySmartPreset" aria-pressed="true" title="Bộ lọc hiện tại đã khớp đề xuất này">✓ Đang áp dụng</button>`
        : `<button type="button" class="btn btn-primary btn-xs smart-apply-btn" id="btnApplySmartPreset" aria-pressed="false" title="${escapeHtml(rec.rationale || rec.title || "Áp dụng bộ lọc đề xuất")}">Áp dụng đề xuất</button>`;
    }

    const altBtnsHtml = alts
      .map((alt) => {
        const altId = String(alt.id || "");
        const altApplied = alt.filter_patch ? filterMatchesPatch(curFlt, alt.filter_patch) : false;
        const shortLabel = SMART_ALT_SHORT_LABELS[altId] || alt.title || altId;
        const fullTip = [alt.title, alt.rationale].filter(Boolean).join(" — ");
        return `<button type="button" class="btn btn-secondary btn-xs smart-alt-btn${altApplied ? " is-applied" : ""}" data-smart-preset="${escapeHtml(altId)}" title="${escapeHtml(fullTip)}">${escapeHtml(shortLabel)}</button>`;
      })
      .join("");

    stripEl.hidden = false;
    stripEl.innerHTML = `
      ${metaHtml}
      ${rationaleHtml}
      <div class="smart-strip-actions">
        ${recBtnHtml}
        ${altBtnsHtml}
      </div>`;
    return true;
  }

  function renderPlanDock(plan) {
    const dock = $("planDock");
    const vitalsEl = $("planVitals");
    const ctaBtn = $("btnDockOpenSteps");
    if (!dock || !vitalsEl) return;

    if (!plan) {
      vitalsEl.innerHTML = "";
      if (ctaBtn) ctaBtn.hidden = true;
      dock.hidden = true;
      return;
    }

    dock.hidden = false;
    const steps = Array.isArray(plan.steps) ? plan.steps : [];
    const items = [];

    const studyDays = Number(plan.study_days ?? 0);
    const maxDaily = Number(plan.max_daily_periods ?? 0);
    const earlyLate = Number(plan.early_late_count ?? 0);
    const rhythmTip = `Tối đa ${maxDaily} tiết/ngày${earlyLate > 0 ? ` · ${earlyLate} tiết sớm/trễ` : ""}`;
    items.push(`<span class="vital-text" title="${escapeHtml(rhythmTip)}">${studyDays} ngày</span>`);
    if (maxDaily > 0) {
      items.push(`<span class="vital-text">Tối đa ${maxDaily} tiết/ngày</span>`);
    }

    const tightCount = Array.isArray(plan.tight_warnings) ? plan.tight_warnings.length : 0;
    if (tightCount > 0) {
      items.push(`<span class="vital-text is-warn">${tightCount} lớp sát chỗ</span>`);
    }

    vitalsEl.innerHTML = items.join(`<span class="vital-sep" aria-hidden="true">·</span>`);

    const actionSteps = steps.filter((s) => String(s.step).startsWith("Bước")).length;
    if (ctaBtn) {
      ctaBtn.hidden = false;
      ctaBtn.textContent =
        actionSteps > 0 ? `Mở Trợ lý (${actionSteps} bước) →` : "Trợ lý ĐKMH →";
    }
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

  function formatGcalUtcStamp(dt) {
    const pad = (n) => String(n).padStart(2, "0");
    return (
      `${dt.getUTCFullYear()}${pad(dt.getUTCMonth() + 1)}${pad(dt.getUTCDate())}` +
      `T${pad(dt.getUTCHours())}${pad(dt.getUTCMinutes())}${pad(dt.getUTCSeconds())}Z`
    );
  }

  function getSelectedPlan() {
    const clusters = state.result?.clusters || [];
    if (!clusters.length) return null;
    const base = clusters.find((c) => c.rank === state.selectedRank) || clusters[0] || null;
    if (!base) return null;
    return state.activeVariantByRank?.[base.rank] || base;
  }

  function getSelectedVariantIndex(rankOverride = null) {
    const clusters = state.result?.clusters || [];
    const targetRank =
      rankOverride != null && Number.isFinite(Number(rankOverride))
        ? Number(rankOverride)
        : Number(state.selectedRank || clusters[0]?.rank || 1);
    const activeVar = state.activeVariantByRank?.[targetRank];
    const raw = Number(activeVar?.variant_index || 1);
    return Number.isFinite(raw) ? Math.max(1, Math.min(30, Math.round(raw))) : 1;
  }

  function parseViDateTimeHcm(raw, defaultHour = 8, defaultMinute = 0, defaultSecond = 0) {
    if (!raw) return null;
    const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(
      String(raw).trim()
    );
    if (!m) return null;
    const dd = Number(m[1]);
    const mm = Number(m[2]);
    const yyyy = Number(m[3]);
    const hh = m[4] !== undefined ? Number(m[4]) : defaultHour;
    const mi = m[5] !== undefined ? Number(m[5]) : defaultMinute;
    const ss = m[6] !== undefined ? Number(m[6]) : defaultSecond;
    if (
      mm < 1 ||
      mm > 12 ||
      dd < 1 ||
      dd > 31 ||
      hh < 0 ||
      hh > 23 ||
      mi < 0 ||
      mi > 59 ||
      ss < 0 ||
      ss > 59
    ) {
      return null;
    }
    const utcMs = Date.UTC(yyyy, mm - 1, dd, hh - 7, mi, ss);
    const dt = new Date(utcMs);
    return Number.isNaN(dt.getTime()) ? null : dt;
  }

  function formatViDateTimeHcm(dt) {
    const vn = new Date(dt.getTime() + 7 * 3600 * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(vn.getUTCDate())}/${pad(vn.getUTCMonth() + 1)}/${vn.getUTCFullYear()} ${pad(vn.getUTCHours())}:${pad(vn.getUTCMinutes())}`;
  }

  function buildDkmhGcalUrlForPlan(meta, plan, customStart = "", customEnd = "") {
    const rawStart = String(customStart || meta?.dot_start || "").trim();
    const rawEnd = String(customEnd || meta?.dot_end || "").trim();
    const startDt = parseViDateTimeHcm(rawStart, 8, 0);
    if (!startDt) return "https://calendar.google.com/calendar/render?action=TEMPLATE";
    const parsedEnd = rawEnd ? parseViDateTimeHcm(rawEnd, 17, 0) : null;
    const startVn = new Date(startDt.getTime() + 7 * 3600 * 1000);
    const endVn = parsedEnd ? new Date(parsedEnd.getTime() + 7 * 3600 * 1000) : null;
    const sameVnDay =
      Boolean(endVn) &&
      startVn.getUTCFullYear() === endVn.getUTCFullYear() &&
      startVn.getUTCMonth() === endVn.getUTCMonth() &&
      startVn.getUTCDate() === endVn.getUTCDate();
    const diffMs = parsedEnd ? parsedEnd.getTime() - startDt.getTime() : 0;
    const endDt =
      parsedEnd && sameVnDay && diffMs > 0 && diffMs <= 6 * 3600 * 1000
        ? parsedEnd
        : new Date(startDt.getTime() + 3600 * 1000);

    const roundLabel = String(meta?.dot_dk_name || meta?.term || "HCMUT").trim() || "HCMUT";
    const startLabel = formatViDateTimeHcm(startDt);
    const endLabel =
      parsedEnd && parsedEnd.getTime() > startDt.getTime() ? formatViDateTimeHcm(parsedEnd) : "";

    const descLines = [
      `Đợt đăng ký: ${roundLabel}`,
      endLabel ? `Thời gian mở: ${startLabel} → ${endLabel}` : `Thời gian mở: ${startLabel}`,
      `Cổng ĐKMH: ${MYBK_DKMH_URL}`,
      "Nhắc tự động: Trước 1 ngày · 1 tiếng · 15 phút.",
    ];

    if (plan && Array.isArray(plan.steps) && plan.steps.length) {
      descLines.push("");
      const rankNum = plan.rank != null ? plan.rank : state.selectedRank || 1;
      const varIdx = Number(plan.variant_index || 1);
      const varTotal = Math.max(1, Number(plan.variant_total || plan.variant_count || 1));
      const varPart = plan.repair ? " · Nhóm đã chỉnh" : varIdx > 1 && varTotal > 1 ? ` · Cách ${varIdx}/${varTotal}` : "";
      const tcPart = plan.total_credits != null ? ` (${plan.total_credits} TC)` : "";
      descLines.push(`Phương án đang chọn: Phương án #${rankNum}${varPart}${tcPart}`);
      descLines.push("Danh sách thao tác dự kiến:");
      const shown = plan.steps.slice(0, 12);
      let idx = 0;
      for (const st of shown) {
        if (!st || typeof st !== "object") continue;
        const code = String(st.code || "").trim();
        if (!code) continue;
        idx += 1;
        const grp = String(st.group || st.to_group || "").trim();
        const act = String(st.action_label || st.action || "Đăng ký").trim();
        descLines.push(grp ? `${idx}. ${act}: ${code} (${grp})` : `${idx}. ${act}: ${code}`);
      }
    }

    const params = new URLSearchParams({
      action: "TEMPLATE",
      text: `Mở ĐKMH ${roundLabel} — BK Plan`,
      dates: `${formatGcalUtcStamp(startDt)}/${formatGcalUtcStamp(endDt)}`,
      location: MYBK_DKMH_URL,
      details: descLines.join("\n"),
    });
    return `https://calendar.google.com/calendar/render?${params.toString()}`;
  }

  function buildFallbackDkmhGcalUrl(meta) {
    return buildDkmhGcalUrlForPlan(meta, getSelectedPlan());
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
    const startDt = parseViDateTimeHcm(startStr, 0, 0, 0);
    const endDt = parseViDateTimeHcm(endStr, 23, 59, 59);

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
      const gcalHref = buildDkmhGcalUrlForPlan(meta, getSelectedPlan());
      const quickActionsHtml =
        startStr && phase === "upcoming"
          ? `<div class="reg-window-actions">
               <a id="btnDkmhGcalQuick" class="btn btn-secondary btn-xs reg-window-btn" href="${escapeHtml(gcalHref)}" target="_blank" rel="noopener noreferrer" title="Thêm sự kiện nhắc giờ mở ĐKMH vào Google Calendar">Nhắc GCal ↗</a>
               <button type="button" class="btn btn-secondary btn-xs reg-window-btn" id="btnDkmhIcsQuick" title="Tải file .ics nhắc giờ mở ĐKMH">.ics</button>
             </div>`
          : "";
      banner.innerHTML = `
        <div class="reg-window-main">
          <span class="pill ${pillCls}">${escapeHtml(statusBadge || dotName)}</span>
          <span>Lịch mở <strong>${escapeHtml(dotName)}</strong>:</span>
          <span class="reg-window-dates num">${escapeHtml(rangeTxt)}</span>
        </div>
        ${noteStr ? `<span class="reg-window-note">${escapeHtml(noteStr)}</span>` : ""}
        ${quickActionsHtml}
      `;
    } else {
      banner.innerHTML = `
        <div class="reg-window-main">
          <span class="pill ${pillCls}">${escapeHtml(statusBadge || dotName)}</span>
          <span>Đợt <strong>${escapeHtml(dotName)}</strong> — chưa có mốc ngày giờ từ MyBK.</span>
        </div>
        <span class="reg-window-note">${escapeHtml(noteStr || "Bấm Sĩ số hoặc Quét MyBK để lấy ngày giờ mở đợt.")}</span>
      `;
    }
  }

  const TM_MIN_COMPAT_VERSION = "1.2.0";
  const TM_EXPECTED_VERSION = "1.2.7";

  function compareSemver(a, b) {
    const pa = String(a || "")
      .trim()
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const pb = String(b || "")
      .trim()
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const len = Math.max(pa.length, pb.length, 3);
    for (let i = 0; i < len; i += 1) {
      const da = pa[i] || 0;
      const db = pb[i] || 0;
      if (da !== db) return da > db ? 1 : -1;
    }
    return 0;
  }

  function detectTampermonkeyStoreTarget(ua) {
    const s = String(ua || "");
    if (/Edg\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Edge",
        url: "https://microsoftedge.microsoft.com/addons/detail/tampermonkey/iikmkjmpaadaobahmlepeloendndfphd",
      };
    }
    if (/Firefox\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Firefox",
        url: "https://addons.mozilla.org/firefox/addon/tampermonkey/",
      };
    }
    if (/Chrome\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Chrome",
        url: "https://chromewebstore.google.com/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo",
      };
    }
    return {
      label: "Tampermonkey ↗",
      title: "Cài tiện ích mở rộng Tampermonkey trên trình duyệt",
      url: "https://www.tampermonkey.net/",
    };
  }

  function detectBrowserExtensionsTarget(ua) {
    const s = String(ua || "");
    if (/Edg\//i.test(s)) {
      return {
        url: "edge://extensions",
        label: "edge://extensions",
        needsAllowUserScripts: true,
        browser: "Edge",
      };
    }
    if (/Firefox\//i.test(s)) {
      return {
        url: "about:addons",
        label: "about:addons",
        needsAllowUserScripts: false,
        browser: "Firefox",
      };
    }
    return {
      url: "chrome://extensions",
      label: "chrome://extensions",
      needsAllowUserScripts: true,
      browser: "Chrome",
    };
  }

  function detectInstalledTampermonkeyVersion() {
    return String(document.documentElement?.dataset?.bkplanTmVersion || "").trim();
  }

  function syncTampermonkeyInstallBadge() {
    const badge = $("tmInstallState");
    const extBtn = $("btnInstallTmExtension");
    const installBtn = $("btnInstallTampermonkey");
    const moreUpdateBtn = $("btnTmMoreUpdate");
    const installedVer = detectInstalledTampermonkeyVersion();
    const isBreaking =
      Boolean(installedVer) && compareSemver(installedVer, TM_MIN_COMPAT_VERSION) < 0;
    const hasMinorUpdate =
      Boolean(installedVer) &&
      !isBreaking &&
      compareSemver(installedVer, TM_EXPECTED_VERSION) < 0;
    const ua = typeof navigator !== "undefined" ? navigator.userAgent : "";
    const storeTarget = detectTampermonkeyStoreTarget(ua);
    const extTarget = detectBrowserExtensionsTarget(ua);

    const syncSetupStrip = (stripEl, allowStepEl, codeEl, copyBtnEl) => {
      if (stripEl) {
        stripEl.hidden = Boolean(installedVer);
      }
      if (codeEl) {
        codeEl.textContent = extTarget.label;
      }
      if (allowStepEl && typeof allowStepEl.querySelectorAll === "function") {
        allowStepEl.querySelectorAll("[data-tm-allow-chromium]").forEach((el) => {
          el.hidden = !extTarget.needsAllowUserScripts;
        });
        allowStepEl.querySelectorAll("[data-tm-allow-firefox]").forEach((el) => {
          el.hidden = Boolean(extTarget.needsAllowUserScripts);
        });
      }
      if (copyBtnEl) {
        copyBtnEl.hidden = !extTarget.needsAllowUserScripts;
        copyBtnEl.title = `Copy ${extTarget.url} để dán lên thanh địa chỉ trình duyệt`;
      }
    };

    const applyBadgeState = (el) => {
      if (!el) return;
      el.classList.remove("is-ready", "is-outdated", "is-missing");
      if (!installedVer) {
        el.classList.add("is-missing");
        el.textContent = "Chưa cài trợ lý";
      } else if (isBreaking) {
        el.classList.add("is-outdated");
        el.textContent = "Cần cập nhật";
      } else {
        el.classList.add("is-ready");
        el.textContent = "Đã sẵn sàng";
      }
    };

    if (extBtn) {
      extBtn.href = storeTarget.url;
      extBtn.textContent = storeTarget.label;
      extBtn.title = storeTarget.title;
      extBtn.hidden = Boolean(installedVer);
    }
    applyBadgeState(badge);
    syncSetupStrip(
      $("tmSetupStrip"),
      $("tmSetupAllowStep"),
      $("tmExtUrlCode"),
      $("btnCopyExtUrl")
    );
    const isReady = Boolean(installedVer && !isBreaking);
    if ($("tmHelperBar")) {
      $("tmHelperBar").classList.toggle("tm-is-ready", isReady);
    }
    const launchBtn = $("btnLaunchMybkHighlight");
    if (launchBtn) {
      launchBtn.classList.toggle("is-tm-ready", isReady);
      launchBtn.classList.toggle("is-tm-missing", !installedVer);
      launchBtn.title = isReady
        ? "Trợ lý Tampermonkey đã sẵn sàng — mở MyBK ĐKMH và tự động tô sáng từng môn"
        : "Mở MyBK ĐKMH kèm dữ liệu phương án (cài thêm Trợ lý ở bên dưới để tự tô sáng)";
    }
    if (installBtn) {
      if (!installedVer) {
        installBtn.hidden = false;
        installBtn.textContent = "Cài trợ lý";
        installBtn.classList.add("btn-primary");
        installBtn.classList.remove("btn-secondary");
      } else if (isBreaking) {
        installBtn.hidden = false;
        installBtn.textContent = "Cập nhật trợ lý";
        installBtn.classList.add("btn-primary");
        installBtn.classList.remove("btn-secondary");
      } else {
        installBtn.hidden = true;
      }
    }
    if (moreUpdateBtn) {
      if (installedVer && !isBreaking) {
        moreUpdateBtn.hidden = false;
        moreUpdateBtn.textContent = hasMinorUpdate ? "Cập nhật trợ lý" : "Cài lại trợ lý";
      } else {
        moreUpdateBtn.hidden = true;
      }
    }

    // Keep no-login Share -> Tampermonkey card synced live with userscript status
    const shareBadge = $("shareTmInstallState");
    const shareCard = $("shareTmCard");
    const shareLinks = $("shareTmInstallLinks");
    const shareExtBtn = $("btnShareInstallTmExt");
    const shareScriptBtn = $("btnShareInstallTmScript");
    applyBadgeState(shareBadge);
    syncSetupStrip(
      $("shareTmSetupStrip"),
      $("shareTmSetupAllowStep"),
      $("shareTmExtUrlCode"),
      $("btnShareCopyExtUrl")
    );
    if (shareCard) {
      shareCard.classList.toggle("tm-is-ready", isReady);
    }
    if (shareExtBtn) {
      shareExtBtn.href = storeTarget.url;
      shareExtBtn.textContent = storeTarget.label;
      shareExtBtn.title = storeTarget.title;
      shareExtBtn.hidden = Boolean(installedVer);
    }
    if (shareScriptBtn) {
      if (!installedVer) {
        shareScriptBtn.hidden = false;
        shareScriptBtn.textContent = "Cài trợ lý";
      } else if (isBreaking) {
        shareScriptBtn.hidden = false;
        shareScriptBtn.textContent = "Cập nhật trợ lý";
      } else {
        shareScriptBtn.hidden = true;
      }
    }
    if (shareLinks) {
      shareLinks.hidden = isReady;
    }
  }

  function encodePayloadToBase64Url(payload) {
    try {
      const jsonStr = JSON.stringify(payload);
      const bytes = new TextEncoder().encode(jsonStr);
      let binary = "";
      for (let i = 0; i < bytes.length; i += 1) {
        binary += String.fromCharCode(bytes[i]);
      }
      return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    } catch {
      return "";
    }
  }

  function pushPayloadToTampermonkey(payload) {
    if (!payload || typeof window === "undefined") return false;
    try {
      window.postMessage(
        { type: "bkplan-tm-push", payload },
        window.location.origin
      );
      return true;
    } catch {
      return false;
    }
  }

  function mapStepToTampermonkeyAction(rawAction) {
    const act = String(rawAction || "").trim().toUpperCase();
    if (act === "ĐĂNG KÝ MỚI Đ2") return "new";
    if (act === "ĐỔI NHÓM Đ1") return "swap_d1";
    if (act === "HỦY MÔN Đ1") return "drop_d1";
    return "keep_d1";
  }

  function computeStepHotness(step, result) {
    const code = String(step?.code || "").trim().toUpperCase();
    const targetGrp = normalizeGroupKey(step?.to_group || step?.group || "");
    const secs = Array.isArray(result?.course_sections?.[code]) ? result.course_sections[code] : [];

    const secRem = (sec) => {
      if (!sec) return null;
      if (sec.remaining != null && Number.isFinite(Number(sec.remaining))) return Number(sec.remaining);
      if (sec.capacity != null && sec.registered != null) {
        return Math.max(0, Number(sec.capacity) - Number(sec.registered));
      }
      return null;
    };

    const openGroupsCount = secs.filter((s) => {
      const r = secRem(s);
      return r == null ? !s.is_full : r > 0;
    }).length;

    let matchedSec = targetGrp
      ? secs.find((s) => sectionMatchesGroup(s, targetGrp)) || null
      : null;
    if (!matchedSec && secs.length === 1) matchedSec = secs[0];

    let remaining = secRem(matchedSec);
    let capacity =
      matchedSec?.capacity != null && Number.isFinite(Number(matchedSec.capacity))
        ? Number(matchedSec.capacity)
        : null;

    if (remaining == null && step?.seats) {
      const m = String(step.seats).match(/(\d+)\s*\/\s*(\d+)/);
      if (m) {
        const reg = Number(m[1]);
        const cap = Number(m[2]);
        if (Number.isFinite(reg) && Number.isFinite(cap) && cap > 0) {
          capacity = cap;
          remaining = Math.max(0, cap - reg);
        }
      }
    }

    const cand = (result?.candidates || []).find(
      (c) => String(c?.code || "").trim().toUpperCase() === code
    );
    const d1Info = (result?.d1_courses || []).find(
      (d) => String(d?.code || "").trim().toUpperCase() === code
    );
    const unlocksCnt = Number(
      cand?.transitive_unlocks_tq_count ??
        d1Info?.transitive_unlocks_tq_count ??
        cand?.unlocks_tq_codes?.length ??
        0
    );
    const isMandatory = Boolean(cand?.tier === 1 || cand?.is_failed_retake);

    const ratio = capacity && capacity > 0 && remaining != null ? remaining / capacity : 1;
    let level = "calm";
    if (
      (remaining != null && remaining <= 5) ||
      (capacity && capacity > 0 && remaining != null && ratio <= 0.15) ||
      (openGroupsCount === 1 && remaining != null && remaining <= 12)
    ) {
      level = "hot";
    } else if (
      (remaining != null && remaining <= 15) ||
      Boolean(step?.tight) ||
      openGroupsCount === 1
    ) {
      level = "tight";
    }

    const remLabel = remaining != null ? `còn ${remaining}` : String(step?.seats || "—");
    const label =
      level === "hot"
        ? `🔥 Rất nóng · ${remLabel}`
        : level === "tight"
          ? `⚡ Chặt · ${remLabel}`
          : `✓ Thoáng · ${remLabel}`;

    let score = level === "hot" ? 300 : level === "tight" ? 180 : 60;
    if (remaining != null) score += Math.max(0, 60 - Math.min(60, remaining * 2));
    if (openGroupsCount === 1) score += 35;
    if (isMandatory) score += 25;
    score += Math.min(30, unlocksCnt * 6);

    return {
      level,
      label,
      remaining,
      capacity,
      openGroupsCount,
      singleGroup: openGroupsCount === 1,
      score,
    };
  }


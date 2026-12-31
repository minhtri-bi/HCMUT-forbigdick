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



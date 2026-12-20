  function closeWorkspaceDisclosureMenus(restoreFocus = false) {
    let focusTarget = null;
    for (const id of ["topbarMoreMenu", "stageToolsMenu"]) {
      const menu = $(id);
      if (!menu?.open) continue;
      if (id === "topbarMoreMenu" && $("updatesPopover") && !$("updatesPopover").hidden) {
        closeUpdatesPopover();
      }
      if (id === "stageToolsMenu" && $("exportMenuPopover") && !$("exportMenuPopover").hidden) {
        closeExportMenuPopover();
      }
      if (restoreFocus && !focusTarget) focusTarget = menu.querySelector(":scope > summary");
      menu.removeAttribute("open");
    }
    if (focusTarget && typeof focusTarget.focus === "function") {
      focusTarget.focus();
    }
    return Boolean(focusTarget);
  }


  function closeWorkspaceDisclosureMenuFor(target) {
    const menu = target?.closest?.("details");
    if (!menu || !["topbarMoreMenu", "stageToolsMenu"].includes(menu.id)) return;
    menu.removeAttribute("open");
  }

  /* ---- Global Event Bindings ---- */
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-topbar-more-close], [data-stage-tools-close]")) {
      closeWorkspaceDisclosureMenuFor(e.target);
    }
    if (e.target.closest("#btnOpenSettings")) {
      closeThemePopover(false);
    }
    for (const id of ["topbarMoreMenu", "stageToolsMenu"]) {
      const menu = $(id);
      if (menu?.open && !e.target.closest(`#${id}`)) {
        menu.removeAttribute("open");
      }
    }
    const helpBtn = e.target.closest(".inline-help-btn");
    if (helpBtn) {
      e.preventDefault();
      e.stopPropagation();
      closeThemePopover(false);
      closeUpdatesPopover();
      if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
        $("mybkMonitorPopover").hidden = true;
        $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
      }
      toggleInlineHelpForTrigger(helpBtn);
      return;
    }
    if ($("themePopover") && !$("themePopover").hidden && !e.target.closest("#themeAnchor")) {
      closeThemePopover(false);
    }
    if (
      $("inlineHelpPopover") &&
      !$("inlineHelpPopover").hidden &&
      !e.target.closest("#inlineHelpPopover")
    ) {
      closeInlineHelpPopover();
    }
    if (
      $("updatesPopover") &&
      !$("updatesPopover").hidden &&
      !e.target.closest("#updatesAnchor") &&
      !e.target.closest("[data-open-updates-pop]")
    ) {
      closeUpdatesPopover();
    }
    if (!$("profilePopover").hidden && !e.target.closest("#profileAnchor")) {
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
    }
    if (
      $("mybkMonitorPopover") &&
      !$("mybkMonitorPopover").hidden &&
      !e.target.closest("#mybkMonitorAnchor")
    ) {
      $("mybkMonitorPopover").hidden = true;
      $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
    }
    if (!$("alertsPopover").hidden && !e.target.closest("#alertsAnchor")) {
      $("alertsPopover").hidden = true;
      $("btnPlanAlerts").setAttribute("aria-expanded", "false");
    }
    if ($("scorePopover") && !$("scorePopover").hidden && !e.target.closest("#scoreAnchor")) {
      $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
    }
    if ($("exportMenuPopover") && !$("exportMenuPopover").hidden && !e.target.closest("#exportMenuAnchor")) {
      $("exportMenuPopover").hidden = true;
      $("btnExportMenu")?.setAttribute("aria-expanded", "false");
    }
    if ($("stepsMorePopover") && !$("stepsMorePopover").hidden && !e.target.closest("#stepsMoreAnchor")) {
      $("stepsMorePopover").hidden = true;
      $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
    }
    if (
      $("rubricPopover") &&
      !$("rubricPopover").hidden &&
      !e.target.closest("#rubricPopover") &&
      !e.target.closest("#btnRubric")
    ) {
      closeRubricPopover();
    }
    if (
      $("variantPopover") &&
      !$("variantPopover").hidden &&
      !e.target.closest("#variantPopover") &&
      !e.target.closest("#btnVariantLabel")
    ) {
      closeVariantPopover();
    }
    if (
      $("slotContextMenu") &&
      !$("slotContextMenu").hidden &&
      !e.target.closest("#slotContextMenu") &&
      Date.now() - (state.slotCtxOpenedAt || 0) > 260
    ) {
      closeSlotContextMenu();
    }
    if (
      !$("coursePopover").hidden &&
      !e.target.closest("#coursePopover") &&
      !e.target.closest("[data-slot]") &&
      Date.now() - (state.coursePopOpenedAt || 0) > 260
    ) {
      closeCoursePopover();
    }
  });

  function trapFocusTab(ev, container) {
    const focusables = getFocusable(container);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (!container.contains(document.activeElement)) {
      ev.preventDefault();
      (ev.shiftKey ? last : first).focus();
      return;
    }
    if (ev.shiftKey && document.activeElement === first) {
      ev.preventDefault();
      last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) {
      ev.preventDefault();
      first.focus();
    }
  }

  document.addEventListener("keydown", (e) => {
    if (appErrorOverlayOpen) {
      const overlay = $("appErrorOverlay");
      if (e.key === "Escape") {
        e.preventDefault();
        const confirmBox = $("appErrorResetConfirm");
        if (confirmBox && !confirmBox.hidden) {
          hideStorageResetConfirm(true);
          return;
        }
        if (errRecovery.overlayDismissible) {
          hideAppErrorOverlay(true);
        }
        return;
      }
      if (e.key === "Tab" && overlay) {
        trapFocusTab(e, overlay);
      }
      return;
    }
    if ($("repairDialog")?.open || $("tuitionDialog")?.open) return; // Native dialogs own focus, Escape and navigation.

    const themePop = $("themePopover");
    if (themePop && !themePop.hidden) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeThemePopover(true);
        return;
      }
      if (e.key === "Tab") {
        trapFocusTab(e, themePop);
        return;
      }
    }
    if (state.activeModal) {
      if (e.key === "Escape") {
        e.preventDefault();
        if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
          closeInlineHelpPopover(true);
          return;
        }
        if (
          state.activeModal === $("settingsDrawer") &&
          $("rubricPopover") &&
          !$("rubricPopover").hidden
        ) {
          closeRubricPopover();
          $("btnRubric")?.focus();
          return;
        }
        if (
          state.activeModal === $("radarModal") &&
          $("radarCourseSuggest") &&
          !$("radarCourseSuggest").hidden
        ) {
          if (typeof closeRadarSuggest === "function") closeRadarSuggest();
          else $("radarCourseSuggest").hidden = true;
          $("inpRadarCode")?.focus();
          return;
        }
        closeModal(state.activeModal, true);
        return;
      }
      if (e.key === "Tab") {
        const helpPop = $("inlineHelpPopover");
        const rubricPop = $("rubricPopover");
        const trapRoot =
          helpPop && !helpPop.hidden
            ? helpPop
            : state.activeModal === $("settingsDrawer") && rubricPop && !rubricPop.hidden
              ? rubricPop
              : state.activeModal;
        trapFocusTab(e, trapRoot);
      }
      return;
    }

    if (e.key === "Escape") {
      if (closeWorkspaceDisclosureMenus(true)) return;
      if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
        closeInlineHelpPopover(true);
        return;
      }
      if ($("themePopover") && !$("themePopover").hidden) {
        closeThemePopover(true);
        return;
      }
      if ($("updatesPopover") && !$("updatesPopover").hidden) {
        closeUpdatesPopover(true);
        return;
      }
      if (!$("coursePopover").hidden) {
        closeCoursePopover(true);
        return;
      }
      let focusRestoreEl = null;
      if (!$("profilePopover").hidden) {
        $("profilePopover").hidden = true;
        $("btnProfile")?.setAttribute("aria-expanded", "false");
        focusRestoreEl = $("btnProfile");
      }
      if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
        $("mybkMonitorPopover").hidden = true;
        $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
        focusRestoreEl = focusRestoreEl || $("btnMybkHealthPill");
      }
      if (!$("alertsPopover").hidden) {
        $("alertsPopover").hidden = true;
        $("btnPlanAlerts")?.setAttribute("aria-expanded", "false");
        focusRestoreEl = focusRestoreEl || $("btnPlanAlerts");
      }
      if ($("scorePopover") && !$("scorePopover").hidden) {
        $("scorePopover").hidden = true;
        $("btnPlanScore")?.setAttribute("aria-expanded", "false");
        focusRestoreEl = focusRestoreEl || $("btnPlanScore");
      }
      if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
        $("exportMenuPopover").hidden = true;
        $("btnExportMenu")?.setAttribute("aria-expanded", "false");
        focusRestoreEl = focusRestoreEl || $("btnExportMenu");
      }
      if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
        $("stepsMorePopover").hidden = true;
        $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
        focusRestoreEl = focusRestoreEl || $("btnStepsMoreMenu");
      }
      if ($("rubricPopover") && !$("rubricPopover").hidden) {
        closeRubricPopover();
        focusRestoreEl = focusRestoreEl || $("btnRubric");
      }
      if ($("variantPopover") && !$("variantPopover").hidden) {
        closeVariantPopover(true);
        return;
      }
      if ($("slotContextMenu") && !$("slotContextMenu").hidden) {
        closeSlotContextMenu(true);
        return;
      }
      if (focusRestoreEl && typeof focusRestoreEl.focus === "function") {
        focusRestoreEl.focus();
      }
      return;
    }

    const active = document.activeElement;
    if (active && (["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName) || active.isContentEditable)) {
      return;
    }
    const anyPopoverOpen =
      ($("themePopover") && !$("themePopover").hidden) ||
      ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) ||
      ($("updatesPopover") && !$("updatesPopover").hidden) ||
      ($("profilePopover") && !$("profilePopover").hidden) ||
      ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) ||
      ($("alertsPopover") && !$("alertsPopover").hidden) ||
      ($("scorePopover") && !$("scorePopover").hidden) ||
      ($("exportMenuPopover") && !$("exportMenuPopover").hidden) ||
      ($("stepsMorePopover") && !$("stepsMorePopover").hidden) ||
      ($("rubricPopover") && !$("rubricPopover").hidden) ||
      ($("variantPopover") && !$("variantPopover").hidden) ||
      ($("slotContextMenu") && !$("slotContextMenu").hidden) ||
      ($("coursePopover") && !$("coursePopover").hidden);
    if (anyPopoverOpen) return;
    // The planner owns arrows and B unless the user focuses the campus itself.
    const onCampus = active?.matches(".brand, .campus-hit");
    const freeKeys = !state.hasWorkspace || state.stageView === "bkalendar" || state.stageView === "gpa";
    if (onCampus || (freeKeys && active === document.body)) {
      if (handleCampusKey?.(e) && onCampus) {
        e.preventDefault();
        return;
      }
    }
    if (
      !state.hasWorkspace ||
      state.scanScreenMode !== "hidden" ||
      state.stageView === "gpa" ||
      state.stageView === "bkalendar" ||
      e.ctrlKey ||
      e.metaKey ||
      e.altKey
    ) {
      return;
    }

    if (e.key === "/") {
      e.preventDefault();
      if (state.railCollapsed && state.stageView === "calendar") {
        state.railCollapsed = false;
        applyRailCollapsedState(true);
      }
      (state.railMode === "courses" ? $("inpCandidateSearch") : $("inpClusterSearch"))?.focus();
    } else if ((e.key === "b" || e.key === "B") && state.stageView === "calendar") {
      e.preventDefault();
      state.railCollapsed = !state.railCollapsed;
      applyRailCollapsedState(true);
      sfx()?.playToggle(!state.railCollapsed);
    } else if (e.key === "f" || e.key === "F") {
      e.preventDefault();
      $("btnOpenSettings")?.click();
    } else if (e.key === "ArrowLeft" || e.key === "[" || e.key === "ArrowUp") {
      e.preventDefault();
      state.skipNextCascade = true;
      stepSelectedPlan(-1);
      state.skipNextCascade = false;
    } else if (e.key === "ArrowRight" || e.key === "]" || e.key === "ArrowDown") {
      e.preventDefault();
      state.skipNextCascade = true;
      stepSelectedPlan(1);
      state.skipNextCascade = false;
    }
  });

  window.addEventListener("hashchange", () => {
    const shareCode = extractShareCodeFromUrl();
    if (shareCode) {
      openShareModal("import", { prefillCode: shareCode, autoDecode: true, fromHash: true });
      return;
    }
    if (!state.hasWorkspace) return;
    applyHashToState();
    renderApp();
    if (state.stageView === "bkalendar") {
      initBkalendarViewState();
    }
  });

  // Sonic UX Mute/Unmute Toggle & Volume Control
  $("btnSfxToggle")?.addEventListener("click", () => {
    const engine = sfx();
    if (!engine) return;
    engine.setMuted(!engine.isMuted());
    syncSfxToggleUi();
  });
  $("inpSfxVolume")?.addEventListener("input", (e) => {
    const engine = sfx();
    if (!engine?.setVolume) return;
    const pct = Math.max(0, Math.min(100, Number(e.target.value) || 0));
    engine.setVolume(pct / 100, { preview: false });
    syncSfxToggleUi();
  });
  $("inpSfxVolume")?.addEventListener("change", (e) => {
    const engine = sfx();
    if (!engine?.setVolume) return;
    const pct = Math.max(0, Math.min(100, Number(e.target.value) || 0));
    engine.setVolume(pct / 100, { preview: pct > 0 });
    syncSfxToggleUi();
  });

  const effectsLevel = $("effectsLevel");
  effectsLevel.value = document.documentElement.dataset.effects;
  effectsLevel.addEventListener("change", () => {
    document.documentElement.dataset.effects = effectsLevel.value;
    try {
      localStorage.setItem("bkplan_effects", effectsLevel.value);
    } catch {
      // Keep the setting for this page when browser storage is blocked.
    }
  });

  function choosePreset(id) {
    if (id === getActiveThemeId()) return;
    // A full-page view transition swallows the next tap when comparing palettes.
    const next = applyTheme(id, true);
    sfx()?.playToggle(THEME_MAP[next].scheme === "dark");
  }

  function initLandingGallery() {
    const rail = $("landingThemeRail");
    const preview = document.querySelector(".landing-preview-card");
    const clearPreview = () => { delete preview.dataset.previewTheme; };
    const sync = () => {
      clearPreview();
      const active = getActiveThemeId();
      for (const tile of rail.children) {
        tile.setAttribute("aria-pressed", String(tile.dataset.preset === active));
      }
    };

    for (const { id, label, desc } of THEMES) {
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = "landing-theme-tile";
      tile.dataset.preset = id;
      tile.title = desc;
      tile.innerHTML = `
        <span class="theme-timetable" data-preview-theme="${id}" aria-hidden="true">
          <i></i><i></i><i></i><i></i><i></i>
        </span>
        <span class="theme-tile-label">${label}</span>
        <svg class="theme-tile-check" width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
          <path d="M5 10l3 3 7-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></path>
        </svg>`;
      const showPreview = () => { preview.dataset.previewTheme = id; };
      tile.addEventListener("pointerenter", (event) => {
        if (event.pointerType === "mouse") showPreview();
      });
      tile.addEventListener("pointerleave", clearPreview);
      tile.addEventListener("focus", () => {
        if (tile.matches(":focus-visible")) showPreview();
      });
      tile.addEventListener("blur", clearPreview);
      tile.addEventListener("click", () => {
        clearPreview();
        choosePreset(id);
      });
      rail.append(tile);
    }
    sync();
    window.addEventListener("bkplan:themechange", sync);

    $("btnLandingCustom").addEventListener("click", (event) => {
      event.stopPropagation();
      openThemePopover(false, event.currentTarget);
      setThemePopoverTab("custom", true);
    });

    const [, tuesday, , , friday] = preview.querySelectorAll(".mini-day-col");
    const syncSampleSummary = () => {
      const plan = $("samplePlanLabel")?.textContent?.trim() || "Lịch mẫu";
      const freeDay = $("sampleFreeDay")?.textContent?.trim();
      const summary = $("sampleTimetableSummary");
      if (summary) summary.textContent = `${plan}. ${freeDay ? `${freeDay}.` : "Lịch học được phân bổ trong tuần."} Bốn môn học được phân bổ trong tuần.`;
    };
    syncSampleSummary();
    $("btnSwapSample").addEventListener("click", () => {
      const tuesdaySlots = [...tuesday.children].slice(1);
      tuesday.append(...[...friday.children].slice(1));
      friday.append(...tuesdaySlots);
      const freeTuesday = tuesday.classList.toggle("is-day-free");
      friday.classList.toggle("is-day-free", !freeTuesday);
      $("samplePlanLabel").textContent = freeTuesday ? "Lịch mẫu 2" : "Lịch mẫu 1";
      $("sampleFreeDay").textContent = freeTuesday ? "Nghỉ thứ Ba" : "Nghỉ thứ Sáu";
      syncSampleSummary();
      if (!prefersReducedMotion()) {
        for (const day of [tuesday, friday]) {
          day.animate([{ opacity: 0.55, transform: "translateY(4px)" }, { opacity: 1, transform: "none" }],
            { duration: 190, easing: "ease-out" });
        }
      }
    });
  }
  initLandingGallery();

  // Multi-Theme Switcher Popover & Accessible Radiogroup
  $("btnThemeToggle")?.addEventListener("click", (e) => {
    const pop = $("themePopover");
    if (!pop) return;
    if (pop.hidden) {
      openThemePopover(e.detail === 0);
    } else {
      closeThemePopover(false);
    }
  });
  $("btnThemeToggle")?.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      openThemePopover(true);
    }
  });
  $("btnCloseTheme")?.addEventListener("click", () => {
    closeThemePopover(true);
  });
  $("themeRadioGroup")?.addEventListener("click", (e) => {
    const opt = e.target.closest("[data-theme-choice]");
    if (!opt) return;
    choosePreset(opt.dataset.themeChoice);
  });
  $("themeRadioGroup")?.addEventListener("keydown", (e) => {
    const group = $("themeRadioGroup");
    if (!group) return;
    const opts = Array.from(group.querySelectorAll('[role="radio"][data-theme-choice]'));
    if (!opts.length) return;
    const current = e.target.closest('[role="radio"][data-theme-choice]');
    const idx = Math.max(0, opts.indexOf(current));

    let nextIdx = -1;
    if (e.key === "ArrowDown" || e.key === "ArrowRight") {
      nextIdx = (idx + 1) % opts.length;
    } else if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
      nextIdx = (idx - 1 + opts.length) % opts.length;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = opts.length - 1;
    }

    if (nextIdx >= 0) {
      e.preventDefault();
      const target = opts[nextIdx];
      target.focus();
      applyTheme(target.dataset.themeChoice, true);
      return;
    }

    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (current) {
        const next = applyTheme(current.dataset.themeChoice, true);
        sfx()?.playToggle(THEME_MAP[next]?.scheme === "dark");
      }
      closeThemePopover(true);
      return;
    }

    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeThemePopover(true);
    }
  });

  // Custom Theme Studio Tabs & Controls
  $("themeModeTabs")?.addEventListener("click", (e) => {
    const tab = e.target.closest("[data-theme-tab]");
    if (!tab) return;
    setThemePopoverTab(tab.dataset.themeTab, false);
    sfx()?.playTap();
  });
  $("themeModeTabs")?.addEventListener("keydown", (e) => {
    const tabs = Array.from(document.querySelectorAll('#themeModeTabs [role="tab"]'));
    if (!tabs.length) return;
    const current = e.target.closest('[role="tab"]');
    const idx = Math.max(0, tabs.indexOf(current));
    let nextIdx = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      nextIdx = (idx + 1) % tabs.length;
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      nextIdx = (idx - 1 + tabs.length) % tabs.length;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = tabs.length - 1;
    }
    if (nextIdx >= 0) {
      e.preventDefault();
      setThemePopoverTab(tabs[nextIdx].dataset.themeTab, true);
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeThemePopover(true);
    }
  });

  $("btnCustomApply")?.addEventListener("click", () => {
    applyTheme(CUSTOM_THEME_ID, true);
    sfx()?.playTap();
  });

  $("customCanvasPicker")?.addEventListener("input", (e) => {
    setCustomTheme({ canvas: e.target.value }, true);
  });
  $("customSurfacePicker")?.addEventListener("input", (e) => {
    setCustomTheme({ surface: e.target.value, autoSurface: false }, true);
  });
  $("customAccentPicker")?.addEventListener("input", (e) => {
    setCustomTheme({ accent: e.target.value }, true);
  });

  $("customAutoSurface")?.addEventListener("change", (e) => {
    setCustomTheme({ autoSurface: Boolean(e.target.checked) }, true);
  });

  function bindCustomHexInput(inputEl, channel) {
    if (!inputEl) return;
    inputEl.addEventListener("input", () => {
      const valid = normalizeHexInput(inputEl.value);
      if (valid) {
        inputEl.classList.remove("is-invalid");
        inputEl.setAttribute("aria-invalid", "false");
        if (channel === "surface") {
          setCustomTheme({ surface: valid, autoSurface: false }, true);
        } else {
          setCustomTheme({ [channel]: valid }, true);
        }
      } else {
        inputEl.classList.add("is-invalid");
        inputEl.setAttribute("aria-invalid", "true");
      }
    });
    inputEl.addEventListener("blur", () => {
      const valid = normalizeHexInput(inputEl.value);
      if (valid) {
        inputEl.value = valid.toUpperCase();
        inputEl.classList.remove("is-invalid");
        inputEl.setAttribute("aria-invalid", "false");
        if (valid !== customThemeConfig[channel]) {
          if (channel === "surface") {
            setCustomTheme({ surface: valid, autoSurface: false }, true);
          } else {
            setCustomTheme({ [channel]: valid }, true);
          }
        }
      } else {
        inputEl.value = customThemeConfig[channel].toUpperCase();
        inputEl.classList.remove("is-invalid");
        inputEl.setAttribute("aria-invalid", "false");
      }
    });
    inputEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        inputEl.blur();
      }
    });
  }

  bindCustomHexInput($("customCanvasHex"), "canvas");
  bindCustomHexInput($("customSurfaceHex"), "surface");
  bindCustomHexInput($("customAccentHex"), "accent");

  $("customBasePresets")?.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-custom-base]");
    if (!chip) return;
    setCustomTheme({ canvas: chip.dataset.customBase }, true);
    sfx()?.playTap();
  });

  $("customAccentDots")?.addEventListener("click", (e) => {
    const dot = e.target.closest("[data-custom-accent]");
    if (!dot) return;
    setCustomTheme({ accent: dot.dataset.customAccent }, true);
    sfx()?.playTap();
  });

  $("customSurfaceStyleGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-surface-style]");
    if (!btn) return;
    setCustomTheme({ surfaceStyle: btn.dataset.customSurfaceStyle }, true);
    sfx()?.playTap();
  });

  $("customRadiusGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-radius]");
    if (!btn) return;
    setCustomTheme({ radiusPreset: btn.dataset.customRadius }, true);
    sfx()?.playTap();
  });

  $("customSlotPaletteGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-slot-palette]");
    if (!btn) return;
    setCustomTheme({ slotPalette: btn.dataset.customSlotPalette }, true);
    sfx()?.playTap();
  });

  $("customAtmosphereGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-atmosphere]");
    if (!btn) return;
    setCustomTheme({ atmosphere: btn.dataset.customAtmosphere }, true);
    sfx()?.playTap();
  });

  $("customAutoGuard")?.addEventListener("change", (e) => {
    setCustomTheme({ autoGuard: Boolean(e.target.checked) }, true);
  });

  $("btnCustomSavePreset")?.addEventListener("click", () => {
    saveCurrentCustomPreset();
    showToast("Đã lưu bộ phối màu vào máy");
    sfx()?.playTap();
  });

  $("customSavedList")?.addEventListener("click", (e) => {
    const del = e.target.closest("[data-saved-custom-delete]");
    if (del) {
      e.stopPropagation();
      deleteSavedCustomPreset(del.dataset.savedCustomDelete);
      sfx()?.playTap();
      return;
    }
    const apply = e.target.closest("[data-saved-custom-apply]");
    if (!apply) return;
    const found = loadSavedCustomPresets().find((item) => item.id === apply.dataset.savedCustomApply);
    if (!found) return;
    setCustomTheme(found, true);
    sfx()?.playTap();
  });

  $("btnCustomCopyCode")?.addEventListener("click", async () => {
    const code = encodeCustomThemeCode(customThemeConfig);
    try {
      await navigator.clipboard.writeText(code);
      showToast("Đã sao chép mã giao diện");
    } catch {
      const inp = $("inpCustomThemeCode");
      const row = $("customImportRow");
      if (row && inp) {
        row.hidden = false;
        inp.value = code;
        inp.focus();
        inp.select();
      }
      showToast("Đã hiện mã giao diện để sao chép");
    }
    sfx()?.playTap();
  });

  $("btnCustomPasteCode")?.addEventListener("click", () => {
    const row = $("customImportRow");
    const inp = $("inpCustomThemeCode");
    if (!row || !inp) return;
    row.hidden = !row.hidden;
    if (!row.hidden) {
      inp.classList.remove("is-invalid");
      inp.value = "";
      inp.focus();
    }
    sfx()?.playTap();
  });

  function applyCustomImportCodeFromInput() {
    const inp = $("inpCustomThemeCode");
    const row = $("customImportRow");
    if (!inp) return;
    const decoded = decodeCustomThemeCode(inp.value);
    if (!decoded) {
      inp.classList.add("is-invalid");
      showToast("Mã giao diện không hợp lệ (cần bắt đầu bằng BKTHEME1:)", "error");
      return;
    }
    inp.classList.remove("is-invalid");
    setCustomTheme(decoded, true);
    if (row) row.hidden = true;
    showToast("Đã áp dụng mã giao diện");
    sfx()?.playTap();
  }

  $("btnCustomImportApply")?.addEventListener("click", applyCustomImportCodeFromInput);
  $("inpCustomThemeCode")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      applyCustomImportCodeFromInput();
    }
  });

  $("btnCustomSeedFromPreset")?.addEventListener("click", () => {
    seedCustomFromPreset(lastPresetThemeId, true);
    sfx()?.playTap();
  });

  $("btnCustomReset")?.addEventListener("click", () => {
    resetCustomTheme(true);
    sfx()?.playTap();
  });

  // Delegated Toggle Switch & Checklist Sound (only on trusted user toggles)
  document.addEventListener("change", (e) => {
    if (!e.isTrusted) return;
    const t = e.target;
    if (t?.matches?.(".ui-switch-input, .step-check")) {
      sfx()?.playToggle(Boolean(t.checked));
    }
  });

  // Delegated Pointer-Only Deliberate UI Tap Sound (never keyboard/hover/typing)
  document.addEventListener("click", (e) => {
    if (!isPointerTrigger(e)) return;
    const hit = e.target?.closest?.(
      "#btnLandingSubmit, #btnStartScan, #btnScanEnterNow, #btnScanRetry, #btnScanRetryEdge, #btnStartDemoLanding, #btnOpenCatalogLanding, .rail-tab, #quickPresets [data-preset], .plan-card, .slot-block, #btnPrevPlan, #btnNextPlan, .variant-arrow, .variant-label-btn, .credit-chip, .excluded-cat-chip, #btnOpenSettings, #btnThemeToggle, #btnProfile, #btnToggleConflicts, #btnExpandAllConflicts"
    );
    if (hit && !hit.disabled) {
      sfx()?.playTap();
    }
  });

  // Popovers & Modals
  $("btnProfile").addEventListener("click", () => {
    const open = $("profilePopover").hidden;
    if (open) closeThemePopover(false);
    $("profilePopover").hidden = !open;
    $("btnProfile").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseProfile").addEventListener("click", () => {
    $("profilePopover").hidden = true;
    $("btnProfile").setAttribute("aria-expanded", "false");
  });

  $("btnLogoutMybk")?.addEventListener("click", async () => {
    try {
      const data = await apiPost("/api/session/logout_mybk", {});
      invalidateWorkspaceRequests();
      state.hasMybkSession = Boolean(data.has_mybk_session);
      state.mybkSessionAgeSeconds = null;
      state.studentName = "";
      state.forceAccountSwitch = false;
      state.loginContext = "default";
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
      updateHeaderStudentGreeting();
      applyDeploymentModeUi();
      showToast("Đã đăng xuất phiên MyBK — lịch hiện tại vẫn được giữ");
    } catch (err) {
      showToast(`Không thể đăng xuất phiên MyBK: ${err.message}`, "error");
    }
  });

  $("btnClearSession")?.addEventListener("click", async () => {
    try {
      const data = await apiPost("/api/session/clear", {});
      invalidateWorkspaceRequests();
      if (data.csrf_token) {
        csrfToken = data.csrf_token;
        document.querySelector('meta[name="csrf-token"]')?.setAttribute("content", csrfToken);
      }
      state.studentName = "";
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      state.forceIncludeCodes.clear();
      state.lockedGroups = {};
      state.blockedSections = [];
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      state.friendTargets = [];
      state.friendMatchMode = "off";
      state.scanInlineMode = false;
      stopScanProgressStream();
      resetVariantState();
      state.selectedRank = 1;
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      if (typeof resetMonitorWebhookState === "function") resetMonitorWebhookState();
      if (typeof resetRadarClientState === "function") resetRadarClientState();
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
      renderScanScreen("hidden");
      renderInlineScanBanner("hidden");
      await refreshState();
      showToast("Đã xóa sạch dữ liệu phiên khỏi RAM");
    } catch (err) {
      showToast(`Không thể xóa phiên: ${err.message}`, "error");
    }
  });

  $("btnPlanAlerts").addEventListener("click", () => {
    const open = $("alertsPopover").hidden;
    if (open) {
      closeThemePopover(false);
      if ($("scorePopover") && !$("scorePopover").hidden) {
        $("scorePopover").hidden = true;
        $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      }
      if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
        $("exportMenuPopover").hidden = true;
        $("btnExportMenu")?.setAttribute("aria-expanded", "false");
      }
      if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
        $("stepsMorePopover").hidden = true;
        $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
      }
      closeVariantPopover();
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
    if (open) {
      renderPlanScoreDetails(getSelectedPlan());
      closeThemePopover(false);
      if (!$("alertsPopover").hidden) {
        $("alertsPopover").hidden = true;
        $("btnPlanAlerts").setAttribute("aria-expanded", "false");
      }
      if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
        $("exportMenuPopover").hidden = true;
        $("btnExportMenu")?.setAttribute("aria-expanded", "false");
      }
      if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
        $("stepsMorePopover").hidden = true;
        $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
      }
      closeVariantPopover();
    }
    pop.hidden = !open;
    $("btnPlanScore").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseScore")?.addEventListener("click", () => {
    if ($("scorePopover")) $("scorePopover").hidden = true;
    $("btnPlanScore")?.setAttribute("aria-expanded", "false");
  });

  $("btnRubric")?.addEventListener("click", (e) => {
    e.stopPropagation();
    const pop = $("rubricPopover");
    if (!pop) return;
    const open = pop.hidden;
    pop.hidden = !open;
    $("btnRubric").setAttribute("aria-expanded", String(open));
    if (open) {
      const firstFocusable = getFocusable(pop)[0];
      if (firstFocusable) firstFocusable.focus();
    }
  });
  $("btnCloseRubric")?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeRubricPopover();
    $("btnRubric")?.focus();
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

  /* ---- All-13-Faculties / 68-Majors Program Explorer Modal ---- */
  function getCatalogEntries() {
    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const entries = [];
    for (const fac of faculties) {
      const majors = Array.isArray(fac.majors) ? fac.majors : [];
      for (const maj of majors) {
        const cohorts = Array.isArray(maj.cohorts)
          ? [...maj.cohorts].sort((a, b) => Number(b.cohort_year || 0) - Number(a.cohort_year || 0))
          : [];
        entries.push({
          facultyId: String(fac.id ?? ""),
          facultyName: String(fac.name ?? ""),
          majorId: String(maj.id ?? ""),
          majorKey: `${String(fac.id ?? "")}::${String(maj.id ?? "")}`,
          majorName: String(maj.name ?? ""),
          cohorts,
        });
      }
    }
    return entries;
  }

  function getFilteredCatalogEntries() {
    const all = getCatalogEntries();
    const facFilter = state.catalogFacultyId || "ALL";
    const q = foldVi(state.catalogQuery).trim();
    return all.filter((entry) => {
      if (facFilter !== "ALL" && entry.facultyId !== facFilter) return false;
      if (!q) return true;
      const hay = foldVi(
        `${entry.facultyName} ${entry.majorName} ${entry.majorId} ${entry.cohorts
          .map(
            (c) =>
              `${c.cohort || ""} ${c.cohort_year || ""} ${c.applicable_label || ""} ${c.k_range || ""} ${c.birth_years || ""} ${c.start_term || ""} ${c.program_id || ""}`
          )
          .join(" ")}`
      );
      return hay.includes(q);
    });
  }

  function pickDefaultCatalogCohort(cohorts) {
    if (!Array.isArray(cohorts) || !cohorts.length) return null;
    const exact2024 = cohorts.find((c) => Number(c.cohort_year) === 2024);
    if (exact2024) return exact2024;
    const le2025 = cohorts.filter(
      (c) => Number.isFinite(Number(c.cohort_year)) && Number(c.cohort_year) > 0 && Number(c.cohort_year) <= 2025
    );
    if (le2025.length) {
      le2025.sort((a, b) => Number(b.cohort_year) - Number(a.cohort_year));
      return le2025[0];
    }
    return cohorts[0];
  }

  function normalizeCatalogTotalTerms(cohortObj) {
    const raw = Number(cohortObj?.total_terms);
    if (!Number.isFinite(raw) || raw < 8) return 8;
    return Math.max(8, Math.min(12, Math.trunc(raw)));
  }

  function renderCatalogSemesterOptions(totalTerms) {
    const semSel = $("selCatalogSemester");
    if (!semSel) return;
    const rawTerms = Number(totalTerms);
    const maxTerms =
      Number.isFinite(rawTerms) && rawTerms >= 8
        ? Math.max(8, Math.min(12, Math.trunc(rawTerms)))
        : 8;
    const prevRaw = Number(semSel.value);
    const opts = [];
    for (let k = 1; k <= maxTerms; k += 1) {
      const y = Math.ceil(k / 2);
      const s = ((k - 1) % 2) + 1;
      opts.push(`<option value="${k}">HK ${k} (Năm ${y} · Kỳ ${s})</option>`);
    }
    semSel.innerHTML = opts.join("");
    if (Number.isFinite(prevRaw) && prevRaw >= 1) {
      semSel.value = String(Math.max(1, Math.min(maxTerms, Math.trunc(prevRaw))));
    } else {
      semSel.value = "4";
    }
  }

  function suggestedSemesterForCohortYear(cohortYear, totalTerms = 8) {
    const rawTerms = Number(totalTerms);
    const maxTerms =
      Number.isFinite(rawTerms) && rawTerms >= 8
        ? Math.max(8, Math.min(12, Math.trunc(rawTerms)))
        : 8;
    const y = Number(cohortYear);
    if (!Number.isFinite(y) || y <= 0) return 4;
    let suggested;
    if (y >= 2026) suggested = 2;
    else if (y === 2025 || y === 2024) suggested = 4;
    else if (y === 2023) suggested = 6;
    else if (maxTerms >= 10) suggested = y === 2022 ? 8 : 9;
    else suggested = 7;
    return Math.max(1, Math.min(maxTerms, suggested));
  }

  function applySuggestedSemesterForCohort(cohortObj) {
    if (state.catalogSemesterTouched) return;
    const semSel = $("selCatalogSemester");
    if (!semSel || !cohortObj) return;
    const totalTerms = normalizeCatalogTotalTerms(cohortObj);
    const suggested = String(suggestedSemesterForCohortYear(cohortObj.cohort_year, totalTerms));
    if (Array.from(semSel.options).some((o) => o.value === suggested)) {
      semSel.value = suggested;
    }
  }

  function updateCatalogSelectionSummary() {
    const sumEl = $("catalogSelectedSummary");
    const cohortSel = $("selCatalogCohort");
    const loadBtn = $("btnLoadProgramDemo");
    const entries = getCatalogEntries();
    const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
    const programId = cohortSel?.value || "";
    const semVal = $("selCatalogSemester")?.value || "4";

    if (!chosen || !programId) {
      if (sumEl) {
        sumEl.textContent = "Chọn một ngành và khóa CTĐT";
        sumEl.title = "";
      }
      if (loadBtn) loadBtn.disabled = true;
      return;
    }
    const cohortObj = chosen.cohorts.find((c) => String(c.program_id) === programId);
    const cohortText = formatCohortLabel(cohortObj?.cohort || cohortObj?.cohort_year || "");
    const totalTerms = normalizeCatalogTotalTerms(cohortObj);
    if (sumEl) {
      let summaryText = "";
      if (cohortObj && (cohortObj.k_range || cohortObj.birth_years || cohortObj.start_term)) {
        const rangeDetail = [
          cohortObj.birth_years ? String(cohortObj.birth_years).trim() : "",
          cohortObj.start_term ? `từ ${String(cohortObj.start_term).trim()}` : "",
        ]
          .filter(Boolean)
          .join(" · ");
        const applyHead = cohortObj.k_range
          ? `Áp dụng: ${cohortObj.k_range}${rangeDetail ? ` (${rangeDetail})` : ""}`
          : `Áp dụng: ${rangeDetail}`;
        const statParts = [applyHead];
        if (cohortObj.courses_count != null) statParts.push(`${cohortObj.courses_count} môn`);
        if (cohortObj.total_credits != null) statParts.push(`${cohortObj.total_credits} TC`);
        if (totalTerms > 8) statParts.push(`${totalTerms} HK`);
        summaryText = statParts.join(" · ");
      } else {
        const fallbackParts = [
          chosen.majorName,
          cohortObj?.applicable_label || cohortText,
          cohortObj?.courses_count != null ? `${cohortObj.courses_count} môn` : "",
          cohortObj?.total_credits != null ? `${cohortObj.total_credits} TC` : "",
          totalTerms > 8 ? `${totalTerms} HK` : "",
          `HK ${semVal}`,
        ].filter(Boolean);
        summaryText = fallbackParts.join(" · ");
      }
      sumEl.textContent = summaryText;
      sumEl.title = summaryText;
    }
    if (loadBtn) loadBtn.disabled = false;
  }

  function renderCatalogCohortSelect() {
    const sel = $("selCatalogCohort");
    if (!sel) return;
    const entries = getCatalogEntries();
    const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
    if (!chosen || !chosen.cohorts.length) {
      sel.innerHTML = `<option value="">Chọn ngành trước</option>`;
      sel.disabled = true;
      updateCatalogSelectionSummary();
      return;
    }

    const activeProgId = String(state.workspaceMeta?.program_id || "");
    const prevVal = sel.value;
    sel.disabled = false;
    sel.innerHTML = chosen.cohorts
      .map((c) => {
        const baseLabel =
          String(c.applicable_label || "").trim() ||
          String(c.cohort || "").trim() ||
          formatCohortLabel(c.cohort_year || c.program_id);
        const tcPart = c.total_credits != null ? ` · ${c.total_credits} TC` : "";
        return `<option value="${escapeHtml(String(c.program_id))}">${escapeHtml(baseLabel)}${escapeHtml(tcPart)}</option>`;
      })
      .join("");

    const validIds = new Set(chosen.cohorts.map((c) => String(c.program_id)));
    if (prevVal && validIds.has(prevVal)) {
      sel.value = prevVal;
    } else if (activeProgId && validIds.has(activeProgId)) {
      sel.value = activeProgId;
    } else {
      const defCohort = pickDefaultCatalogCohort(chosen.cohorts);
      sel.value = String((defCohort || chosen.cohorts[0]).program_id);
    }
    const selectedCohort = chosen.cohorts.find((c) => String(c.program_id) === sel.value);
    renderCatalogSemesterOptions(normalizeCatalogTotalTerms(selectedCohort));
    applySuggestedSemesterForCohort(selectedCohort);
    updateCatalogSelectionSummary();
  }

  function renderCatalogMajorList() {
    const listEl = $("catalogMajorList");
    const countEl = $("catalogMajorCount");
    if (!listEl) return;

    const filtered = getFilteredCatalogEntries();
    const showFacName = (state.catalogFacultyId || "ALL") === "ALL";
    if (countEl) {
      countEl.textContent = `${filtered.length} ngành`;
    }

    if (!filtered.length) {
      state.catalogMajorKey = null;
      listEl.innerHTML = `<div class="empty-state">Không tìm thấy ngành khớp từ khóa.</div>`;
      renderCatalogCohortSelect();
      return;
    }

    if (!filtered.some((e) => e.majorKey === state.catalogMajorKey)) {
      state.catalogMajorKey = filtered[0].majorKey;
    }

    listEl.innerHTML = filtered
      .map((entry) => {
        const isSel = entry.majorKey === state.catalogMajorKey;
        const latest = entry.cohorts[0];
        const metaParts = [];
        if (entry.cohorts.length) metaParts.push(`${entry.cohorts.length} khóa`);
        if (latest?.total_credits != null) metaParts.push(`${latest.total_credits} TC`);
        return `
          <button type="button" class="catalog-major-item${isSel ? " is-selected" : ""}" data-catalog-major="${escapeHtml(entry.majorKey)}" role="option" aria-selected="${isSel ? "true" : "false"}">
            <span class="catalog-major-main">
              <span class="catalog-major-name">${escapeHtml(entry.majorName)}</span>
              ${showFacName && entry.facultyName ? `<span class="catalog-major-fac">${escapeHtml(entry.facultyName)}</span>` : ""}
            </span>
            <span class="catalog-major-meta num">${escapeHtml(metaParts.join(" · "))}</span>
          </button>`;
      })
      .join("");

    renderCatalogCohortSelect();
  }

  function updateCatalogMetaBadge(metaOverride = null) {
    const badgeEl = $("catalogMetaBadge");
    if (!badgeEl) return;
    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const meta = { ...(state.catalogPrograms?.meta || {}), ...(metaOverride || {}) };
    const totalFac = meta.total_faculties ?? meta.faculties_count ?? faculties.length;
    const totalMaj =
      meta.total_majors ??
      meta.majors_count ??
      faculties.reduce((acc, f) => acc + (f.majors?.length || 0), 0);
    const overlayCount = Number(meta.overlay_count ?? 0);
    if (totalFac > 0 && totalMaj > 0) {
      badgeEl.textContent =
        overlayCount > 0
          ? `${totalFac} Khoa · ${totalMaj} ngành (+${overlayCount} mới)`
          : `${totalFac} Khoa · ${totalMaj} ngành`;
    }
  }

  function renderCatalogFacultySelect() {
    const sel = $("selCatalogFaculty");
    if (!sel) return;
    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const meta = state.catalogPrograms?.meta || {};
    const totalFac = meta.total_faculties ?? meta.faculties_count ?? faculties.length;
    const totalMaj =
      meta.total_majors ??
      meta.majors_count ??
      faculties.reduce((acc, f) => acc + (f.majors?.length || 0), 0);

    updateCatalogMetaBadge(meta);

    const opts = [
      `<option value="ALL">Tất cả ${totalFac} Khoa (${totalMaj} ngành)</option>`,
      ...faculties.map(
        (f) =>
          `<option value="${escapeHtml(String(f.id))}">${escapeHtml(String(f.name))} (${Array.isArray(f.majors) ? f.majors.length : 0} ngành)</option>`
      ),
    ];
    sel.innerHTML = opts.join("");
    const validFacIds = new Set(["ALL", ...faculties.map((f) => String(f.id))]);
    if (!validFacIds.has(state.catalogFacultyId)) {
      state.catalogFacultyId = "ALL";
    }
    sel.value = state.catalogFacultyId;
  }

  function catalogUpdateKindBadge(kind) {
    if (kind === "new_major") return `<span class="pill pill-emerald">Ngành mới</span>`;
    if (kind === "new_cohort") return `<span class="pill pill-blue">Khóa mới</span>`;
    return `<span class="pill pill-amber">Cập nhật PDF</span>`;
  }

  function renderCatalogUpdatesPanel() {
    const panel = $("catalogUpdatesPanel");
    if (!panel) return;
    panel.classList.remove("is-uptodate", "is-error");

    if (state.catalogUpdatesChecking) {
      panel.hidden = false;
      panel.innerHTML = `
        <div class="catalog-updates-head">
          <span class="catalog-updates-status">
            <span class="spinner spinner-sm" aria-hidden="true"></span>
            <span>Đang kiểm tra CTĐT mới trên hcmut.edu.vn...</span>
          </span>
        </div>`;
      return;
    }

    if (state.catalogUpdatesError) {
      panel.hidden = false;
      panel.classList.add("is-error");
      panel.innerHTML = `
        <div class="catalog-updates-head">
          <span class="catalog-updates-status">Không thể kiểm tra hcmut.edu.vn: ${escapeHtml(state.catalogUpdatesError)}</span>
          <button type="button" class="icon-btn" data-close-updates aria-label="Đóng thông báo cập nhật">×</button>
        </div>`;
      return;
    }

    const res = state.catalogUpdatesResult;
    if (!res) {
      panel.hidden = true;
      panel.innerHTML = "";
      return;
    }

    const updates = Array.isArray(res.updates) ? res.updates : [];
    const upToDate = Number(res.up_to_date_count ?? 0);

    if (!updates.length) {
      panel.hidden = false;
      panel.classList.add("is-uptodate");
      panel.innerHTML = `
        <div class="catalog-updates-head">
          <span class="catalog-updates-status num">✓ Đã khớp mới nhất với hcmut.edu.vn (${upToDate} CTĐT)</span>
          <button type="button" class="icon-btn" data-close-updates aria-label="Đóng thông báo cập nhật">×</button>
        </div>`;
      return;
    }

    const isDemo = Boolean(state.publicDemo);
    const demoTip = "Chế độ Demo chỉ cho kiểm tra danh sách, chạy cục bộ để tải thêm CTĐT";
    const anyFetching = state.catalogUpdatesFetchingKeys.size > 0;
    const fetchAllLabel = anyFetching
      ? "Đang tải..."
      : updates.length > 8
        ? "Tải tất cả mới (8 đầu)"
        : "Tải tất cả mới";

    const itemsHtml = updates
      .map((item) => {
        const key = String(item.key || "");
        const fetchingItem = state.catalogUpdatesFetchingKeys.has(key);
        const labelParts = [item.faculty, item.major, item.cohort].filter(Boolean);
        return `
          <div class="catalog-update-item">
            <div class="catalog-update-info">
              ${catalogUpdateKindBadge(item.kind)}
              <span class="catalog-update-label">${escapeHtml(labelParts.join(" · "))}</span>
            </div>
            <button type="button" class="btn btn-secondary btn-xs" data-fetch-key="${escapeHtml(key)}"${isDemo || fetchingItem || anyFetching ? " disabled" : ""}${isDemo ? ` title="${escapeHtml(demoTip)}"` : ""}>
              ${fetchingItem ? "Đang tải..." : "Tải ngay"}
            </button>
          </div>`;
      })
      .join("");

    panel.hidden = false;
    panel.innerHTML = `
      <div class="catalog-updates-head">
        <span class="catalog-updates-status num">Phát hiện ${updates.length} CTĐT mới / cập nhật trên hcmut.edu.vn</span>
        <div class="catalog-updates-head-actions">
          <button type="button" class="btn btn-primary btn-xs" id="btnFetchAllUpdates"${isDemo || anyFetching ? " disabled" : ""}${isDemo ? ` title="${escapeHtml(demoTip)}"` : ""}>${escapeHtml(fetchAllLabel)}</button>
          <button type="button" class="icon-btn" data-close-updates aria-label="Đóng danh sách cập nhật">×</button>
        </div>
      </div>
      ${isDemo ? `<div class="catalog-updates-demo-note">${escapeHtml(demoTip)}.</div>` : ""}
      <div class="catalog-updates-list">${itemsHtml}</div>`;
  }

  async function checkCatalogUpdatesFromHcmut() {
    if (state.catalogUpdatesChecking) return;
    const btn = $("btnCheckCatalogUpdates");
    state.catalogUpdatesChecking = true;
    state.catalogUpdatesError = null;
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Đang kiểm tra...";
    }
    renderCatalogUpdatesPanel();

    try {
      const data = await apiPost("/api/catalog/check_updates", {});
      state.catalogUpdatesResult = data;
    } catch (err) {
      state.catalogUpdatesError = err.message || "Lỗi kết nối";
    } finally {
      state.catalogUpdatesChecking = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Cập nhật CTĐT";
      }
      renderCatalogUpdatesPanel();
    }
  }

  async function fetchCatalogUpdateKeys(rawKeys) {
    if (state.publicDemo) {
      showToast("Chế độ Demo chỉ cho kiểm tra danh sách, chạy cục bộ để tải thêm CTĐT");
      return;
    }
    const keys = (Array.isArray(rawKeys) ? rawKeys : [])
      .map((k) => String(k || "").trim())
      .filter(Boolean)
      .slice(0, 8);
    if (!keys.length || state.catalogUpdatesFetchingKeys.size > 0) return;

    keys.forEach((k) => state.catalogUpdatesFetchingKeys.add(k));
    renderCatalogUpdatesPanel();

    try {
      const data = await apiPost("/api/catalog/fetch_updates", { keys });
      const ingested = Array.isArray(data.ingested) ? data.ingested : [];
      const skipped = Array.isArray(data.skipped) ? data.skipped : [];

      if (state.catalogUpdatesResult && Array.isArray(state.catalogUpdatesResult.updates)) {
        const fetchedSet = new Set(keys);
        const skippedKeys = new Set(
          skipped.map((s) => (typeof s === "string" ? s : String(s?.key || "")))
        );
        const removedCount = state.catalogUpdatesResult.updates.filter(
          (u) => fetchedSet.has(String(u.key)) && !skippedKeys.has(String(u.key))
        ).length;
        state.catalogUpdatesResult.updates = state.catalogUpdatesResult.updates.filter(
          (u) => !fetchedSet.has(String(u.key)) || skippedKeys.has(String(u.key))
        );
        state.catalogUpdatesResult.up_to_date_count =
          Number(state.catalogUpdatesResult.up_to_date_count ?? 0) + removedCount;
      }

      state.catalogPrograms = null;
      if (ingested.length > 0) {
        state.catalogFacultyId = "ALL";
        state.catalogQuery = "";
        if ($("inpCatalogSearch")) $("inpCatalogSearch").value = "";
      }
      await ensureCatalogLoaded();
      if (data.meta) updateCatalogMetaBadge(data.meta);

      if (ingested.length > 0) {
        const firstNewId = String(ingested[0].program_id || "");
        if (firstNewId) {
          const match = getCatalogEntries().find((e) =>
            e.cohorts.some((c) => String(c.program_id) === firstNewId)
          );
          if (match) {
            state.catalogMajorKey = match.majorKey;
            renderCatalogMajorList();
            if ($("selCatalogCohort")) {
              $("selCatalogCohort").value = firstNewId;
              const cohortObj = match.cohorts.find((c) => String(c.program_id) === firstNewId);
              renderCatalogSemesterOptions(normalizeCatalogTotalTerms(cohortObj));
              applySuggestedSemesterForCohort(cohortObj);
              updateCatalogSelectionSummary();
            }
            $("catalogMajorList")
              ?.querySelector(".catalog-major-item.is-selected")
              ?.scrollIntoView({ block: "nearest" });
          }
        }
        showToast(`Đã tải ${ingested.length} CTĐT mới từ HCMUT`);
      } else if (skipped.length > 0) {
        showToast(`Không tải được CTĐT mới (${skipped.length} mục bỏ qua)`, "error");
      }
    } catch (err) {
      showToast(`Lỗi tải CTĐT từ HCMUT: ${err.message}`, "error");
    } finally {
      state.catalogUpdatesFetchingKeys.clear();
      renderCatalogUpdatesPanel();
    }
  }

  async function ensureCatalogLoaded() {
    const errEl = $("catalogError");
    if (errEl) errEl.hidden = true;

    if (state.catalogPrograms) {
      renderCatalogFacultySelect();
      renderCatalogMajorList();
      return;
    }
    if (state.catalogLoading) return;
    state.catalogLoading = true;
    if ($("catalogMajorList")) {
      $("catalogMajorList").innerHTML = `<div class="empty-state">Đang tải danh mục ngành Bách Khoa...</div>`;
    }
    if ($("catalogMajorCount")) $("catalogMajorCount").textContent = "Đang tải...";
    if ($("btnLoadProgramDemo")) $("btnLoadProgramDemo").disabled = true;

    try {
      const data = await apiGet("/api/catalog/programs");
      if (!data || !Array.isArray(data.faculties)) {
        throw new Error("Danh mục CTĐT không hợp lệ.");
      }
      state.catalogPrograms = data;

      // Preselect active workspace program if present
      const activeProgId = String(state.workspaceMeta?.program_id || "");
      if (activeProgId) {
        const match = getCatalogEntries().find((e) =>
          e.cohorts.some((c) => String(c.program_id) === activeProgId)
        );
        if (match) {
          state.catalogMajorKey = match.majorKey;
        }
      }

      renderCatalogFacultySelect();
      renderCatalogMajorList();
    } catch (err) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = `Không thể tải danh mục ngành: ${err.message}`;
      }
      if ($("catalogMajorList")) {
        $("catalogMajorList").innerHTML = `<div class="empty-state">Không tải được danh mục ngành. Vui lòng thử lại.</div>`;
      }
      if ($("catalogMajorCount")) $("catalogMajorCount").textContent = "0 ngành";
    } finally {
      state.catalogLoading = false;
    }
  }

  function openProgramCatalogModal(triggerEl) {
    if ($("profilePopover") && !$("profilePopover").hidden) {
      $("profilePopover").hidden = true;
      $("btnProfile")?.setAttribute("aria-expanded", "false");
    }
    if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
      $("mybkMonitorPopover").hidden = true;
      $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
    }
    state.catalogSemesterTouched = false;
    if ($("catalogError")) $("catalogError").hidden = true;
    openModal($("programCatalogModal"), triggerEl, $("inpCatalogSearch"));
    ensureCatalogLoaded();
  }

  function resetWorkspaceSelectionForDemo() {
    state.creditFilter = "ALL";
    state.clusterQuery = "";
    if ($("inpClusterSearch")) $("inpClusterSearch").value = "";
    state.selectedRank = 1;
    state.pinnedCodes.clear();
    state.excludedCodes.clear();
    state.forceIncludeCodes.clear();
    state.lockedGroups = {};
    state.blockedSections = [];
    state.anchorPlanCourses = [];
    state.anchorMode = "none";
    resetVariantState();
    state.gpa.initializedKey = null;
    state.smartProfileDismissed = false;
    state.stageView = "calendar";
    state.lastPlannerView = "calendar";
    state.mobileTab = "calendar";
  }

  async function loadLandingDemo() {
    const btn = $("btnStartDemoLanding");
    if (!btn || btn.disabled) return;
    btn.disabled = true;
    const originalLabel = btn.querySelector("span")?.textContent || "Dùng lịch mẫu";
    if (btn.querySelector("span")) btn.querySelector("span").textContent = "Đang mở...";
    try {
      await apiPost("/api/workspace/load", { source: "demo" });
      resetWorkspaceSelectionForDemo();
      await refreshState();
      applyBkalAutoDefaults(true);
      showToast("Đã mở lịch mẫu");
    } catch (err) {
      showToast(`Không thể mở lịch mẫu: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      if (btn.querySelector("span")) btn.querySelector("span").textContent = originalLabel;
    }
  }

  async function loadSelectedProgramDemo() {
    const programId = $("selCatalogCohort")?.value || "";
    const rawSem = Number($("selCatalogSemester")?.value);
    const targetSemester =
      Number.isFinite(rawSem) && rawSem >= 1 ? Math.max(1, Math.min(12, Math.trunc(rawSem))) : 4;
    const errEl = $("catalogError");
    const loadBtn = $("btnLoadProgramDemo");
    if (!programId) return;

    if (errEl) errEl.hidden = true;
    if (loadBtn) {
      loadBtn.disabled = true;
      loadBtn.textContent = "Đang tải...";
    }

    try {
      const data = await apiPost("/api/workspace/load", {
        source: "program_demo",
        program_id: programId,
        target_semester: targetSemester,
      });

      const entries = getCatalogEntries();
      const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
      const cohortObj = chosen?.cohorts.find((c) => String(c.program_id) === programId);
      const majorLabel = chosen?.majorName || data?.state?.program_name || "ngành đã chọn";
      const cohortLabel = formatCohortLabel(
        cohortObj?.cohort || cohortObj?.cohort_year || data?.state?.cohort_year || ""
      );

      resetWorkspaceSelectionForDemo();

      closeModal($("programCatalogModal"), false);

      if (data && data.state && typeof data.state === "object" && data.state.workspace_meta) {
        const mergedState = {
          ...data.state,
          result: data.result ?? data.state.result,
          filter: data.state.filter ?? data.filter,
          has_workspace: data.state.has_workspace ?? true,
        };
        applyStatePayload(mergedState, { applyHash: false });
      } else {
        await refreshState();
      }
      applyBkalAutoDefaults(true);

      const detailParts = [cohortLabel, `HK ${targetSemester}`].filter(Boolean);
      showToast(`Đã tải lịch mẫu ${majorLabel} (${detailParts.join(" · ")})`);
    } catch (err) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = `Không thể tải lịch mẫu: ${err.message}`;
      } else {
        showToast(`Không thể tải lịch mẫu: ${err.message}`, "error");
      }
    } finally {
      if (loadBtn) {
        loadBtn.textContent = "Dùng thử";
        updateCatalogSelectionSummary();
      }
    }
  }

  const landingCard = $("landingLoginCard");
  const landingConnectBtn = $("btnLandingConnect");
  const setLandingAuthExpanded = (expanded, focusInput = false) => {
    if (!landingCard || !landingConnectBtn) return;
    landingCard.classList.toggle("is-expanded", expanded);
    landingConnectBtn.setAttribute("aria-expanded", String(expanded));
    if (expanded && focusInput) $("inpLandingUser")?.focus();
  };
  landingConnectBtn?.addEventListener("click", () => {
    const expanded = !landingCard?.classList.contains("is-expanded");
    setLandingAuthExpanded(expanded, expanded);
  });

  $("landingLoginForm")?.addEventListener("focusin", () => {
    if (!landingCard?.classList.contains("is-expanded")) setLandingAuthExpanded(true);
  });

  $("btnStartDemoLanding")?.addEventListener("click", loadLandingDemo);
  $("btnOpenCatalogLanding")?.addEventListener("click", (e) => {
    openProgramCatalogModal(e.currentTarget);
  });
  $("btnOpenCatalogPop")?.addEventListener("click", (e) => {
    openProgramCatalogModal(e.currentTarget);
  });
  $("btnCloseCatalogModal")?.addEventListener("click", () => {
    closeModal($("programCatalogModal"), true);
  });
  $("btnCancelCatalogModal")?.addEventListener("click", () => {
    closeModal($("programCatalogModal"), true);
  });
  $("programCatalogModal")?.addEventListener("click", (e) => {
    if (e.target === $("programCatalogModal")) {
      closeModal($("programCatalogModal"), true);
    }
  });
  $("inpCatalogSearch")?.addEventListener("input", (e) => {
    state.catalogQuery = e.target.value || "";
    renderCatalogMajorList();
  });
  $("selCatalogFaculty")?.addEventListener("change", (e) => {
    state.catalogFacultyId = e.target.value || "ALL";
    renderCatalogMajorList();
  });
  $("catalogMajorList")?.addEventListener("click", (e) => {
    const item = e.target.closest("[data-catalog-major]");
    if (!item) return;
    const nextKey = item.dataset.catalogMajor;
    if (!nextKey) return;
    state.catalogMajorKey = nextKey;
    $("catalogMajorList")
      .querySelectorAll("[data-catalog-major]")
      .forEach((btn) => {
        const on = btn.dataset.catalogMajor === nextKey;
        btn.classList.toggle("is-selected", on);
        btn.setAttribute("aria-selected", String(on));
      });
    renderCatalogCohortSelect();
  });
  $("selCatalogCohort")?.addEventListener("change", () => {
    const entries = getCatalogEntries();
    const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
    const progId = $("selCatalogCohort")?.value || "";
    const cohortObj = chosen?.cohorts.find((c) => String(c.program_id) === progId);
    renderCatalogSemesterOptions(normalizeCatalogTotalTerms(cohortObj));
    applySuggestedSemesterForCohort(cohortObj);
    updateCatalogSelectionSummary();
  });
  $("selCatalogSemester")?.addEventListener("change", () => {
    state.catalogSemesterTouched = true;
    updateCatalogSelectionSummary();
  });
  $("btnLoadProgramDemo")?.addEventListener("click", loadSelectedProgramDemo);

  $("btnCheckCatalogUpdates")?.addEventListener("click", () => {
    checkCatalogUpdatesFromHcmut();
  });
  $("catalogUpdatesPanel")?.addEventListener("click", (e) => {
    if (e.target.closest("[data-close-updates]")) {
      state.catalogUpdatesResult = null;
      state.catalogUpdatesError = null;
      renderCatalogUpdatesPanel();
      return;
    }
    const fetchAllBtn = e.target.closest("#btnFetchAllUpdates");
    if (fetchAllBtn) {
      const updates = Array.isArray(state.catalogUpdatesResult?.updates)
        ? state.catalogUpdatesResult.updates
        : [];
      fetchCatalogUpdateKeys(updates.slice(0, 8).map((u) => u.key));
      return;
    }
    const itemBtn = e.target.closest("[data-fetch-key]");
    if (itemBtn) {
      const key = itemBtn.dataset.fetchKey;
      if (key) fetchCatalogUpdateKeys([key]);
    }
  });


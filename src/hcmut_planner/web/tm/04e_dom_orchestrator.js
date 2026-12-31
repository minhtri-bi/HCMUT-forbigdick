  /* ---- Screen-Scoped Master Highlight Orchestrator (All 3 MyBK Screens) ---- */

  function hasVisibleScreen3Dom() {
    const courseRows = document.querySelectorAll('tr[onclick*="getThongTinNhomLopMonHoc"]');
    for (let i = 0; i < courseRows.length; i++) {
      const row = courseRows[i];
      if ((!hudEl || !hudEl.contains(row)) && isElementVisible(row)) return true;
    }
    const gridTables = document.querySelectorAll("table.gridTable");
    for (let i = 0; i < gridTables.length; i++) {
      const tbl = gridTables[i];
      if ((!hudEl || !hudEl.contains(tbl)) && isElementVisible(tbl)) return true;
    }
    return findVisibleSwapGroupModals().length > 0;
  }

  function detectActiveMybkScreen(searchCtx, regMap, screen2Cta, hasScreen3Dom) {
    if (searchCtx || (hasScreen3Dom !== undefined ? hasScreen3Dom : hasVisibleScreen3Dom())) {
      return "screen3";
    }
    if (
      screen2Cta ||
      (regMap && regMap.size > 0) ||
      isScreen2D1TableVisible(regMap, screen2Cta, searchCtx)
    ) {
      return "screen2";
    }
    return "screen1";
  }

  function applyHighlights() {
    if (isApplying) return;
    isApplying = true;
    try {
      // Latch Screen 3 presence as early as possible before screen-scoped routing
      let searchCtx = null;
      try {
        searchCtx = findScreen3SearchControls();
      } catch {
        searchCtx = null;
      }

      let regMeta = { groupsByCode: new Map(), schedulesByCode: new Map() };
      try {
        regMeta = collectRegisteredCourseMeta();
      } catch {
        // Non-fatal registered course parse error.
      }
      liveRegisteredMap = regMeta.groupsByCode;
      liveRegisteredSchedules = regMeta.schedulesByCode;

      const effectiveTargets = resolveEffectiveTargets(
        state.targets,
        liveRegisteredMap,
        state.source === "share"
      );
      liveEffectiveTargets = effectiveTargets;

      const targetMap = new Map();
      for (let i = 0; i < effectiveTargets.length; i++) {
        targetMap.set(effectiveTargets[i].code, effectiveTargets[i]);
      }
      const hasTargets = targetMap.size > 0;
      const dimOn = Boolean(state.prefs.dimUnrelated);
      const autoScrollOn = Boolean(state.prefs.autoScroll);
      const nextSeen = new Set();

      try {
        liveExtraConflicts = hasTargets
          ? detectExtraRegisteredConflicts(targetMap, liveRegisteredMap, liveRegisteredSchedules)
          : [];
      } catch {
        liveExtraConflicts = [];
      }

      // Route scanning strictly to the active MyBK screen so DOM mutations do not rescan inactive screens
      let screen2Cta = null;
      let activeScreen = "screen1";
      try {
        if (searchCtx || hasVisibleScreen3Dom()) {
          activeScreen = "screen3";
        } else {
          screen2Cta = findScreen2CtaButton();
          activeScreen = detectActiveMybkScreen(searchCtx, liveRegisteredMap, screen2Cta, false);
        }
      } catch {
        activeScreen = searchCtx ? "screen3" : "screen1";
      }

      if (activeScreen === "screen1") {
        clearScreen2CtaArtifacts(false);
        leaveScreen3Cleanup();
        try {
          highlightDotRegistrationScreen(hasTargets, dimOn, autoScrollOn, liveRegisteredMap);
        } catch {
          // Non-fatal Screen 1 highlight error.
        }
        seenCodes = nextSeen;
      } else if (activeScreen === "screen2") {
        clearScreen1DotArtifacts(false);
        leaveScreen3Cleanup();
        try {
          highlightScreen2Cta(
            hasTargets,
            liveRegisteredMap,
            autoScrollOn,
            effectiveTargets,
            screen2Cta,
            searchCtx
          );
        } catch {
          // Non-fatal Screen 2 highlight error.
        }
        try {
          highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen, liveExtraConflicts);
        } catch {
          // Non-fatal Screen 2 registered panel error.
        }
        seenCodes = nextSeen;
      } else {
        clearScreen1DotArtifacts(false);
        clearScreen2CtaArtifacts(false);
        screen2MissingHintShown = false;
        try {
          highlightCourseSearchRows(targetMap, hasTargets, dimOn, nextSeen);
        } catch {
          // Non-fatal Screen 3 course row error.
        }
        try {
          highlightExpandedGridTables(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen);
        } catch {
          // Non-fatal Screen 3 gridTable error.
        }
        try {
          highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen, liveExtraConflicts);
        } catch {
          // Non-fatal Screen 3 registered panel error.
        }
        try {
          highlightSwapGroupModals(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen);
        } catch {
          // Non-fatal swap group modal error.
        }
        seenCodes = nextSeen;
        try {
          runScreen3SearchAssistant(liveRegisteredMap, effectiveTargets, liveExtraConflicts);
        } catch {
          // Non-fatal Screen 3 assistant error.
        }
      }
      lastActiveScreen = activeScreen;

      try {
        renderChecklist(effectiveTargets, liveExtraConflicts, Boolean(searchCtx));
      } catch {
        try {
          updateHudHeader(effectiveTargets);
        } catch {
          // Ignore HUD fallback header update error.
        }
      }
    } finally {
      if (mutationObserver && typeof mutationObserver.takeRecords === "function") {
        try {
          mutationObserver.takeRecords();
        } catch {
          // Ignore observer flush errors.
        }
      }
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

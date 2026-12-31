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


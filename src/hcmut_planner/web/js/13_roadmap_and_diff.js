  /* ==========================================================================
     Features #1 (Backup Seat-Loss), #2 (Hot-Seat), #4 (Compare),
     #5 (Critical Path Roadmap), #6 (PNG Wallpaper Exporter)
     ========================================================================== */

  function extractPlanCourseGroupsList(plan) {
    if (!plan) return [];
    const byCode = new Map();
    for (const items of Object.values(plan.day_schedule || {})) {
      for (const it of items || []) {
        const code = String(it?.code || "").trim().toUpperCase();
        const grp = String(it?.group || "").trim().toUpperCase();
        if (code && !byCode.has(code)) {
          byCode.set(code, { code, group: grp, name: String(it?.name || code).trim() });
        }
      }
    }
    for (const st of plan.steps || []) {
      if (st?.action === "HỦY MÔN Đ1") continue;
      const code = String(st?.code || "").trim().toUpperCase();
      const grp = String(st?.to_group || st?.from_group || "").trim().toUpperCase();
      if (code && !byCode.has(code)) {
        byCode.set(code, { code, group: grp, name: String(st?.name || code).trim() });
      }
    }
    return Array.from(byCode.values());
  }

  function captureEditStabilityAnchor({ excludeCodes = [] } = {}) {
    // Preserve active Seat-Loss Backup mode anchor when blockedSections is active.
    if ((state.blockedSections || []).length > 0) {
      state.anchorMode = "backup";
      return;
    }
    const skip = new Set(
      (excludeCodes || []).map((c) => String(c || "").trim().toUpperCase()).filter(Boolean)
    );
    const curPlan = getSelectedPlan();
    if (!curPlan) {
      if (
        state.anchorMode === "edit" &&
        Array.isArray(state.anchorPlanCourses) &&
        state.anchorPlanCourses.length
      ) {
        state.anchorPlanCourses = state.anchorPlanCourses.filter(
          (a) => a?.code && !skip.has(a.code) && !state.excludedCodes.has(a.code)
        );
        if (!state.anchorPlanCourses.length) {
          state.anchorMode = "none";
        }
        state.selectedRank = 1;
      }
      return;
    }
    const list = extractPlanCourseGroupsList(curPlan)
      .filter((x) => x.code && !skip.has(x.code) && !state.excludedCodes.has(x.code))
      .slice(0, 25)
      .map((x) => ({ code: x.code, group: x.group }));
    if (list.length > 0) {
      state.anchorPlanCourses = list;
      state.anchorMode = "edit";
      state.selectedRank = 1;
    } else {
      clearEditStabilityAnchor();
    }
  }

  function clearEditStabilityAnchor() {
    if ((state.blockedSections || []).length > 0) {
      state.anchorMode = "backup";
      return;
    }
    state.anchorPlanCourses = [];
    state.anchorMode = "none";
  }

  function renderEditStabilityBar(plan) {
    const bar = $("editStabilityBar");
    if (!bar) return;
    const isBackup = (state.blockedSections || []).length > 0;
    const resolvedMode = String(state.result?.anchor_mode || state.anchorMode || "none");
    const ad = plan?.anchor_diff;
    const anchorTotal = Number(ad?.anchor_total || 0);
    const show = !isBackup && resolvedMode === "edit" && Boolean(ad) && anchorTotal > 0;
    bar.hidden = !show;
    if (!show) return;

    const keptExact = Number(ad.kept_exact_groups ?? ad.anchor_matched ?? 0);
    const swaps = Array.isArray(ad.swapped_groups) ? ad.swapped_groups : [];
    const swapCount = Number(ad.section_diff_count ?? swaps.length ?? 0);
    const dropped = Array.isArray(ad.dropped_courses) ? ad.dropped_courses : [];
    const addedReq = Array.isArray(ad.added_requested_courses) ? ad.added_requested_courses : [];

    bar.classList.toggle("is-shifted", swapCount > 0 && dropped.length === 0);
    bar.classList.toggle("is-warn", dropped.length > 0);

    const pillEl = $("editStabilityPill");
    if (pillEl) {
      pillEl.classList.remove("pill-emerald", "pill-blue", "pill-amber");
      if (dropped.length > 0) {
        pillEl.classList.add("pill-amber");
        pillEl.textContent = `Giữ nguyên ${keptExact}/${anchorTotal} môn · Đổi ${swapCount} · Rời ${dropped.length}`;
      } else if (swapCount > 0) {
        pillEl.classList.add(swapCount <= 1 ? "pill-blue" : "pill-amber");
        pillEl.textContent = `Giữ nguyên ${keptExact}/${anchorTotal} môn · Đổi ${swapCount} môn`;
      } else {
        pillEl.classList.add("pill-emerald");
        pillEl.textContent = `Giữ nguyên ${keptExact}/${anchorTotal} môn · Đổi 0 môn`;
      }
    }

    const detailEl = $("editStabilityDetail");
    if (detailEl) {
      const detailParts = [];
      if (swaps.length > 0) {
        const swapText = swaps
          .slice(0, 2)
          .map((s) => `${s.code}: ${s.from_group}→${s.to_group}`)
          .join(", ");
        detailParts.push(swaps.length > 2 ? `${swapText} +${swaps.length - 2}` : swapText);
      } else if (addedReq.length > 0) {
        detailParts.push(`+${addedReq.slice(0, 2).join(", ")}`);
      }
      if (detailParts.length > 0) {
        detailEl.textContent = detailParts.join(" · ");
        detailEl.hidden = false;
      } else {
        detailEl.textContent = "";
        detailEl.hidden = true;
      }
    }
  }

  function runSeatLossBackup(code, group, name = "") {
    const codeUp = String(code || "").trim().toUpperCase();
    const grpUp = String(group || "").trim().toUpperCase();
    if (!codeUp || !grpUp) return;

    const curPlan = getSelectedPlan();
    if (
      ((state.blockedSections || []).length === 0 ||
        !state.anchorPlanCourses ||
        state.anchorPlanCourses.length === 0) &&
      curPlan
    ) {
      state.anchorPlanCourses = extractPlanCourseGroupsList(curPlan)
        .slice(0, 25)
        .map((x) => ({ code: x.code, group: x.group }));
    }
    state.anchorMode = "backup";
    state.selectedRank = 1;

    // Protect already checked-off steps from live DKMH checklist!
    if (curPlan) {
      const checksMap = readStepChecks(curPlan);
      const ordered = getOrderedPlanSteps(curPlan);
      let protectedCount = 0;
      for (const item of ordered) {
        if (!item.actionKey || !checksMap[item.actionKey]) continue;
        const st = item.st;
        if (!st || st.action === "HỦY MÔN Đ1") continue;
        const stCode = String(st.code || "").trim().toUpperCase();
        const stGrp = String(st.to_group || st.from_group || "").trim();
        if (!stCode || !stGrp) continue;
        if (stCode === codeUp && normalizeGroupKey(stGrp) === normalizeGroupKey(grpUp)) continue;
        state.lockedGroups[stCode] = stGrp;
        state.excludedCodes.delete(stCode);
        if (!isKnownD1CourseCode(stCode)) state.pinnedCodes.add(stCode);
        protectedCount += 1;
      }
      if (protectedCount > 0) {
        renderPinChips();
      }
    }

    // Clear stale lock on the newly blocked section so solver can pick another group/substitute
    if (
      state.lockedGroups[codeUp] &&
      normalizeGroupKey(state.lockedGroups[codeUp]) === normalizeGroupKey(grpUp)
    ) {
      delete state.lockedGroups[codeUp];
    }

    const blkKey = `${codeUp}::${normalizeGroupKey(grpUp)}`;
    const already = (state.blockedSections || []).some(
      (b) => `${b.code}::${normalizeGroupKey(b.group)}` === blkKey
    );
    if (!already) {
      state.blockedSections.push({
        code: codeUp,
        group: grpUp,
        name: String(name || codeUp).trim(),
      });
    }

    closeCoursePopover();
    resetVariantState();
    renderPinChips();
    renderBackupModeBar(curPlan);
    renderEditStabilityBar(null);
    sfx()?.playPop("in");
    showToast(
      `Đã né ${codeUp} (${grpUp}) hết chỗ — đang tìm Phương án B ít xáo trộn nhất!`
    );
    runSolve();
  }

  function renderBackupModeBar(plan) {
    const bar = $("backupModeBar");
    if (!bar) return;
    const blocked = state.blockedSections || [];
    bar.hidden = blocked.length === 0;
    if (!blocked.length) return;

    const chipsEl = $("backupModeChips");
    if (chipsEl) {
      chipsEl.innerHTML = blocked
        .map(
          (b, idx) =>
            `<button type="button" class="bmb-chip mono" data-unblock-idx="${idx}" title="Bỏ chặn ${escapeHtml(b.name || b.code)} (${escapeHtml(b.group)})">${escapeHtml(b.code)} ${escapeHtml(b.group)} ×</button>`
        )
        .join("");
    }

    const pillEl = $("backupDiffPill");
    if (pillEl) {
      const ad = plan?.anchor_diff;
      if (ad && Number(ad.anchor_total || 0) > 0) {
        const parts = [`Giữ ${Number(ad.kept_courses || 0)}/${Number(ad.anchor_total || 0)} môn`];
        const swaps = Array.isArray(ad.swapped_groups) ? ad.swapped_groups.length : 0;
        const repls = Array.isArray(ad.replaced_courses) ? ad.replaced_courses.length : 0;
        if (swaps > 0) parts.push(`đổi ${swaps} nhóm`);
        if (repls > 0) parts.push(`+${repls} môn thay`);
        if (swaps === 0 && repls === 0 && Number(ad.diff_count || 0) === 0) {
          parts.push("không xáo trộn");
        }
        pillEl.textContent = parts.join(" · ");
      } else {
        pillEl.textContent = `Đang né ${blocked.length} nhóm hết chỗ`;
      }
    }
  }

  function getCourseTransitiveUnlockInfo(code, curPlan = null) {
    const codeUp = String(code || "").trim().toUpperCase();
    if (!codeUp) return { count: 0, codes: [], depth: 0 };
    const sources = [
      ...(state.result?.curriculum_health?.bottlenecks || []),
      ...(state.result?.candidates || []),
      ...(state.result?.d1_courses || []),
      ...(curPlan?.added_courses || []),
    ];
    for (const src of sources) {
      if (String(src?.code || "").trim().toUpperCase() !== codeUp) continue;
      const transCodes = Array.isArray(src.transitive_unlocks_tq_codes)
        ? src.transitive_unlocks_tq_codes
        : Array.isArray(src.unlocks_tq_codes)
          ? src.unlocks_tq_codes
          : Array.isArray(src.unlocks_codes)
            ? src.unlocks_codes
            : [];
      const count = Number(src.transitive_unlocks_tq_count ?? transCodes.length ?? 0);
      const depth = Number(src.chain_depth ?? (count > 0 ? 1 : 0));
      if (count > 0) {
        return { count, codes: transCodes, depth };
      }
    }
    return { count: 0, codes: [], depth: 0 };
  }

  let roadmapExpandedCat = null;
  let roadmapSatLastAutoKey = "";
  const ROADMAP_SAT_BATCH_SIZE = 8;
  const roadmapSatCache = new Map();
  const roadmapSatInFlight = new Map();
  let roadmapSatSignature = null;

  function roadmapInput() {
    const filter = readFilterFromControls();
    for (const field of ["pinned_codes", "excluded_codes", "force_include_codes", "zero_credit_buckets"]) {
      filter[field]?.sort();
    }
    if (filter.locked_groups) {
      filter.locked_groups = Object.fromEntries(Object.entries(filter.locked_groups).sort(([a], [b]) => a.localeCompare(b)));
    }
    return { workspace_version: state.workspaceVersion, filter };
  }

  function getRoadmapFilterSignature(input = roadmapInput()) {
    return JSON.stringify([state.workspaceEpoch, input]);
  }

  function selectRoadmapInput(signature) {
    if (signature === roadmapSatSignature) return;
    roadmapSatSignature = signature;
    roadmapSatCache.clear();
    roadmapSatInFlight.clear();
  }

  function renderRoadmapBlockDetailHtml(blk, satSig) {
    const courses = Array.isArray(blk.courses) ? blk.courses : [];
    const gradedMap = new Map();
    for (const gc of state.result?.gpa_summary?.graded_courses || []) {
      const cu = String(gc?.code || "").trim().toUpperCase();
      if (cu) gradedMap.set(cu, gc);
    }
    const excludedMap = new Map();
    for (const ex of state.result?.excluded || []) {
      const cu = String(ex?.code || "").trim().toUpperCase();
      if (cu && !excludedMap.has(cu)) excludedMap.set(cu, ex);
    }

    const earnedList = courses.filter((c) => c.status === "earned");
    const activeList = courses.filter((c) => c.status === "active" || c.status === "planned");
    const eligibleList = courses.filter((c) => c.status === "eligible");
    const lockedList = courses.filter((c) => c.status === "locked");

    const earnedTc = Number(blk.earned || 0);
    const activeTc = Number(blk.active || 0) + Number(blk.planned || 0);
    const reqTc = Number(blk.required || 0);
    const remTc = Math.max(0, reqTc - earnedTc - activeTc);
    const cat = String(blk.category || "");

    const earnedHtml = earnedList.length
      ? earnedList
          .map((c) => {
            const g = gradedMap.get(c.code);
            const gText = g?.letter
              ? `${g.letter}${g.score != null && Number.isFinite(Number(g.score)) ? ` · ${Number(g.score).toFixed(1)}` : ""}`
              : "✓ Đạt";
            return `
              <div class="rm-detail-chip is-earned">
                <span class="rm-detail-code mono">${escapeHtml(c.code)}</span>
                <span class="rm-detail-name">${escapeHtml(c.name)}</span>
                <span class="rm-detail-meta num">${c.credits} TC</span>
                <span class="pill pill-emerald rm-detail-grade num">${escapeHtml(gText)}</span>
              </div>`;
          })
          .join("")
      : `<div class="rm-detail-empty">Chưa có môn hoàn thành trong khối này.</div>`;

    const activeHtml = activeList.length
      ? activeList
          .map((c) => {
            const tag = c.status === "planned" ? "Dự kiến trong lịch" : "Đang học kì này";
            return `
              <div class="rm-detail-chip is-active">
                <span class="rm-detail-code mono">${escapeHtml(c.code)}</span>
                <span class="rm-detail-name">${escapeHtml(c.name)}</span>
                <span class="rm-detail-meta num">${c.credits} TC</span>
                <span class="pill rm-pill-active rm-legend-pill"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>${tag}</span>
              </div>`;
          })
          .join("")
      : "";

    const satCacheKey = `${satSig}::${cat}`;
    const satMap = roadmapSatCache.get(satCacheKey) || null;
    const isCheckingSat = roadmapSatInFlight.has(satCacheKey);

    const eligibleHtml = eligibleList.length
      ? eligibleList
          .map((c) => {
            const code = c.code;
            const isPinned = state.pinnedCodes.has(code);
            const sat = satMap ? satMap[code] : null;
            let satBadgeHtml = isCheckingSat
              ? `<span class="pill pill-neutral rm-sat-pill is-loading">Đang kiểm tra SAT...</span>`
              : `<span class="pill pill-neutral rm-sat-pill">Mở lớp kỳ này</span>`;
            let actionBtnHtml = `<button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-xs" data-roadmap-block-add="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "+ Thêm vào lịch"}</button>`;
            let schedPreviewHtml = "";

            if (sat) {
              if (sat.feasible && !sat.needs_cap_raise) {
                satBadgeHtml = `<span class="pill pill-emerald rm-sat-pill">✓ SAT thỏa</span>`;
                if (sat.group || sat.schedule) {
                  schedPreviewHtml = `<span class="rm-sat-sched num">${escapeHtml([sat.group, sat.schedule].filter(Boolean).join(" · "))}</span>`;
                }
                actionBtnHtml = `<button type="button" class="btn ${isPinned ? "btn-secondary" : "btn-primary"} btn-xs" data-roadmap-block-add="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "+ Thêm vào lịch"}</button>`;
              } else if (sat.feasible && sat.needs_cap_raise && sat.needed_max_credits <= plannerTermPolicy().credit_cap) {
                const needCap = Number(sat.needed_max_credits);
                satBadgeHtml = `<span class="pill pill-amber rm-sat-pill num">⚡ SAT thỏa nếu nới trần ${needCap} TC</span>`;
                if (sat.group || sat.schedule) {
                  schedPreviewHtml = `<span class="rm-sat-sched num">${escapeHtml([sat.group, sat.schedule].filter(Boolean).join(" · "))}</span>`;
                }
                actionBtnHtml = `<button type="button" class="btn btn-secondary btn-xs" data-roadmap-block-add="${escapeHtml(code)}" data-roadmap-raise-cap="${needCap}">${isPinned ? "★ Đã ghim" : `+ Nới ${needCap} TC & thêm`}</button>`;
              } else {
                satBadgeHtml = `<span class="pill pill-crimson rm-sat-pill" title="${escapeHtml(sat.reason || "Không thỏa SAT")}">✕ Chưa thỏa SAT</span>`;
                actionBtnHtml = isPinned
                  ? `<button type="button" class="btn btn-secondary btn-xs" data-roadmap-block-add="${escapeHtml(code)}">Bỏ ghim</button>`
                  : "";
              }
            }

            const unlockTag =
              c.unlocks_count > 0
                ? `<span class="pill pill-blue num">🔗 Mở ${c.unlocks_count} môn</span>`
                : "";
            return `
              <div class="rm-detail-row${sat?.feasible ? " is-sat-ok" : ""}">
                <div class="rm-detail-row-main">
                  <div class="rm-detail-row-top">
                    <span class="rm-detail-code mono">${escapeHtml(code)}</span>
                    <strong class="rm-detail-name">${escapeHtml(c.name)}</strong>
                    <span class="rm-detail-meta num">${c.credits} TC</span>
                    ${unlockTag}
                  </div>
                  <div class="rm-detail-row-sub">
                    ${satBadgeHtml}
                    ${schedPreviewHtml}
                  </div>
                </div>
                <div class="rm-detail-row-actions">
                  ${actionBtnHtml}
                </div>
              </div>`;
          })
          .join("")
      : `<div class="rm-detail-empty">${
          remTc <= 0
            ? "Khối kiến thức này đã đủ số tín chỉ yêu cầu."
            : "Không có môn mở lớp phù hợp thêm vào lịch ở kỳ đang quét."
        }</div>`;

    const lockedHtml = lockedList.length
      ? `
        <details class="rm-detail-locked-details">
          <summary class="rm-detail-locked-summary">Chưa mở / chưa đủ điều kiện (${lockedList.length} môn)</summary>
          <div class="rm-detail-chips">
            ${lockedList
              .slice(0, 24)
              .map((c) => {
                const ex = excludedMap.get(c.code);
                const why = String(ex?.reason_tag || ex?.reason || "Chưa mở kỳ này").trim();
                return `
                  <div class="rm-detail-chip is-locked" title="${escapeHtml(why)}">
                    <span class="rm-detail-code mono">${escapeHtml(c.code)}</span>
                    <span class="rm-detail-name">${escapeHtml(c.name)}</span>
                    <span class="rm-detail-meta num">${c.credits} TC</span>
                    <span class="pill pill-neutral rm-detail-reason">${escapeHtml(why)}</span>
                  </div>`;
              })
              .join("")}
            ${lockedList.length > 24 ? `<span class="muted num">+${lockedList.length - 24} môn khác trong CTĐT</span>` : ""}
          </div>
        </details>`
      : "";

    const tctdShortcut =
      cat === "free_elective"
        ? `<button type="button" class="btn btn-primary btn-xs" id="btnRoadmapOpenTctd">+ Chọn TCTD ngoài ngành</button>`
        : "";

    const earnedComplete = reqTc > 0 && earnedTc >= reqTc;
    const pendingComplete = !earnedComplete && reqTc > 0 && remTc <= 0;
    const detailStatusPill = earnedComplete
      ? `<span class="pill pill-emerald num">✓ Đủ chuẩn khối</span>`
      : pendingComplete
        ? `<span class="pill pill-blue num">Đủ sau khi qua môn kỳ này</span>`
        : `<span class="pill pill-neutral num">Còn thiếu ${remTc} TC</span>`;

    return `
      <section class="rm-block-detail glow-surface" id="rmBlockDetailPanel" data-detail-category="${escapeHtml(cat)}" aria-label="Chi tiết khối ${escapeHtml(blk.label || cat)}">
        <div class="rm-detail-head">
          <div class="rm-detail-title-wrap">
            <h3>${escapeHtml(blk.label || cat)}</h3>
            ${detailStatusPill}
            <span class="muted num">Đã đạt ${earnedTc} TC${activeTc > 0 ? ` · Đang học +${activeTc} TC` : ""} / ${reqTc} TC</span>
          </div>
          <div class="rm-detail-head-actions">
            ${tctdShortcut}
            <button type="button" class="icon-btn rm-detail-close" data-roadmap-close-detail aria-label="Đóng chi tiết khối">✕</button>
          </div>
        </div>

        <div class="rm-detail-sections">
          <div class="rm-detail-group">
            <div class="rm-detail-group-head">
              <strong>✓ Đã hoàn thành (${earnedList.length} môn)</strong>
            </div>
            <div class="rm-detail-chips">${earnedHtml}</div>
          </div>

          ${
            activeHtml
              ? `<div class="rm-detail-group">
                   <div class="rm-detail-group-head">
                     <strong>◐ Đang học kì này (${activeList.length} môn)</strong>
                   </div>
                   <div class="rm-detail-chips">${activeHtml}</div>
                 </div>`
              : ""
          }

          <div class="rm-detail-group">
            <div class="rm-detail-group-head">
              <strong>✦ Gợi ý thêm vào lịch — Kiểm tra CP-SAT (${eligibleList.length} môn mở lớp)</strong>
              ${
                eligibleList.length > 0 && !isCheckingSat
                  ? `<button type="button" class="btn btn-ghost btn-xs" data-roadmap-recheck-sat="${escapeHtml(cat)}">Kiểm tra lại SAT</button>`
                  : ""
              }
            </div>
            <div class="rm-detail-list">${eligibleHtml}</div>
            ${lockedHtml}
          </div>
        </div>
      </section>`;
  }

  async function triggerRoadmapBlockSatCheck(blk, forceRecheck = false) {
    if (!blk) return;
    if (state.result?.term_policy?.kind === "summer" && !budgetInputValid()) return;
    const cat = String(blk.category || "");
    const courses = Array.isArray(blk.courses) ? blk.courses : [];
    const seenCodes = new Set();
    const eligibleCodes = [];
    for (const c of courses) {
      if (c?.status !== "eligible" || !c.code) continue;
      const code = String(c.code).trim().toUpperCase();
      if (!code || seenCodes.has(code)) continue;
      seenCodes.add(code);
      eligibleCodes.push(code);
    }
    if (!eligibleCodes.length) return;

    const input = roadmapInput();
    const satSig = getRoadmapFilterSignature(input);
    selectRoadmapInput(satSig);
    const cacheKey = `${satSig}::${cat}`;
    const existingMap = forceRecheck ? null : roadmapSatCache.get(cacheKey) || null;
    const pendingCodes = existingMap
      ? eligibleCodes.filter((code) => !Object.prototype.hasOwnProperty.call(existingMap, code))
      : eligibleCodes;
    if (!forceRecheck && pendingCodes.length === 0) return;
    if (!forceRecheck && roadmapSatInFlight.has(cacheKey)) return;

    const isCurrent = () => roadmapSatInFlight.get(cacheKey) === input &&
      getRoadmapFilterSignature() === satSig;
    const isOpen = () => roadmapExpandedCat === cat && state.stageView === "roadmap";
    if (forceRecheck) {
      roadmapSatCache.delete(cacheKey);
    }

    roadmapSatInFlight.set(cacheKey, input);
    if (roadmapExpandedCat === cat) renderRoadmapView();
    try {
      const merged = existingMap && !forceRecheck ? { ...existingMap } : {};
      for (let i = 0; i < pendingCodes.length; i += ROADMAP_SAT_BATCH_SIZE) {
        if (!isOpen() || !isCurrent()) return;
        const batch = pendingCodes.slice(i, i + ROADMAP_SAT_BATCH_SIZE);
        const resp = await apiPost("/api/roadmap/check-sat", { ...input, codes: batch });
        if (!isCurrent()) return;
        if (resp && resp.results && typeof resp.results === "object") {
          Object.assign(merged, resp.results);
          roadmapSatCache.set(cacheKey, merged);
          if (isOpen()) renderRoadmapView();
        }
      }
    } catch {
      // Fail gracefully without crashing roadmap view
    } finally {
      if (roadmapSatInFlight.get(cacheKey) === input) {
        roadmapSatInFlight.delete(cacheKey);
        if (isOpen()) {
          renderRoadmapView();
        }
      }
    }
  }

  const MILESTONE_CHECKS_STORAGE_KEY = "bkplan_milestone_checks_v1";

  function getMilestoneStorageScopeKey() {
    const meta = state.workspaceMeta || {};
    const prof = state.result?.requirements_audit?.profile || {};
    const raw = [
      state.isDemoWorkspace ? "demo" : "live",
      String(meta.student_id || meta.program_id || meta.program_name || "default"),
      String(prof.track || "CQ"),
      String(prof.cohort_year || prof.cohort_band || "na"),
    ].join("|");
    return `ms_${hashShortHex(raw)}`;
  }

  function loadMilestoneSelfChecks() {
    try {
      const raw = localStorage.getItem(MILESTONE_CHECKS_STORAGE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object") return {};
      const scoped = parsed[getMilestoneStorageScopeKey()];
      return scoped && typeof scoped === "object" ? scoped : {};
    } catch {
      return {};
    }
  }

  function saveMilestoneSelfCheck(milestoneId, checked) {
    const id = String(milestoneId || "").trim();
    if (!id) return;
    try {
      const raw = localStorage.getItem(MILESTONE_CHECKS_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      const root = parsed && typeof parsed === "object" ? parsed : {};
      const scopeKey = getMilestoneStorageScopeKey();
      const scoped =
        root[scopeKey] && typeof root[scopeKey] === "object" ? { ...root[scopeKey] } : {};
      if (checked) {
        scoped[id] = true;
      } else {
        delete scoped[id];
      }
      root[scopeKey] = scoped;
      localStorage.setItem(MILESTONE_CHECKS_STORAGE_KEY, JSON.stringify(root));
    } catch {
      // Ignore storage quota or private-mode restrictions
    }
  }

  function renderRoadmapRequirementsSection(audit) {
    const cardEl = $("roadmapRequirementsCard");
    const badgesEl = $("roadmapReqBadges");
    const floorEl = $("roadmapFloorBanner");
    const gridEl = $("roadmapZeroCreditGrid");
    const msWrapEl = $("roadmapMilestonesWrap");
    const msMetaEl = $("roadmapMilestoneMeta");
    const msListEl = $("roadmapMilestonesList");
    if (!cardEl || !gridEl || !msListEl) return;

    if (!audit || typeof audit !== "object") {
      cardEl.hidden = true;
      return;
    }
    cardEl.hidden = false;

    const prof = audit.profile || {};
    const buckets = (Array.isArray(audit.buckets) ? audit.buckets : []).filter(
      (b) => b && (b.applicable || Number(b.effective_done || 0) > 0)
    );
    const milestones = (Array.isArray(audit.milestones) ? audit.milestones : []).filter(
      (m) => m && m.applicable !== false
    );
    const floor = audit.credit_floor || null;
    const summary = audit.summary || {};

    if (badgesEl) {
      const trackShort = String(prof.track_short || prof.track || "CQ").trim();
      const cohortLbl = prof.cohort_year
        ? `K${String(prof.cohort_year).slice(-2)}`
        : prof.cohort_band === "k25_plus"
          ? "K25+"
          : prof.cohort_band === "k24_or_earlier"
            ? "K≤24"
            : "";
      const trackText = cohortLbl ? `${trackShort} · ${cohortLbl}` : trackShort;
      const trackTip = String(prof.confidence_note || prof.track_label || trackText).trim();
      const doneCnt = Number(summary.buckets_done ?? 0);
      const totalCnt = Number(summary.buckets_total ?? buckets.length);
      const pePref = String(prof.expected_pe_prefix || "L").trim();
      const parts = [
        `<span class="pill pill-blue" id="roadmapTrackBadge" title="${escapeHtml(trackTip)}">${escapeHtml(trackText)}</span>`,
        `<span class="pill ${totalCnt > 0 && doneCnt >= totalCnt ? "pill-emerald" : "pill-neutral"}" title="Số nhóm môn 0 TC bắt buộc đã hoàn thành">${doneCnt}/${totalCnt} nhóm 0 TC</span>`,
        `<span class="pill pill-neutral" title="Tiền tố nhóm lớp Thể chất chuẩn theo hệ">GDTC: ${escapeHtml(pePref)}*</span>`,
      ];
      badgesEl.innerHTML = parts.join("");
    }

    if (floorEl) {
      const warn = floor?.below_floor ? String(floor.warning || "").trim() : "";
      floorEl.hidden = !warn;
      if (warn) {
        floorEl.innerHTML = `<span class="pill pill-amber">Sàn 11 TC</span><span>${escapeHtml(warn)}</span>`;
      } else {
        floorEl.innerHTML = "";
      }
    }

    if (!buckets.length) {
      gridEl.innerHTML = `<div class="empty-state">Chưa phát hiện nhóm môn 0 TC áp dụng cho hồ sơ này.</div>`;
    } else {
      gridEl.innerHTML = buckets
        .map((b) => {
          const done = Number(b.done || 0);
          const effDone = Number(b.effective_done || 0);
          const pending = Math.max(0, effDone - done);
          const quota = Number(b.quota || 0);
          const status = String(b.status || "needed").toLowerCase();
          const stMeta =
            status === "satisfied"
              ? { cls: "pill-emerald", txt: "Đủ" }
              : status === "overdue"
                ? { cls: "pill-amber", txt: "Trễ mốc" }
                : status === "in_progress"
                  ? { cls: "pill-blue", txt: effDone > 0 ? "Đang học" : "Theo lộ trình" }
                  : status === "optional"
                    ? { cls: "pill-neutral", txt: "Khi cần" }
                    : { cls: "pill-amber", txt: "Còn thiếu" };
          const progressStr =
            quota > 0
              ? `${done}${pending > 0 ? `+${pending}` : ""}/${quota}`
              : `${effDone} môn`;
          const denom = Math.max(1, quota || Math.max(1, effDone));
          const earnedPct = Math.max(0, Math.min(100, (done / denom) * 100));
          const pendPct = Math.max(0, Math.min(100 - earnedPct, (pending / denom) * 100));
          const hasEarned = earnedPct > 0;
          const hasActive = pendPct > 0;
          const noteText = String(b.note || "").trim();
          const tipCodes = [
            ...(Array.isArray(b.verified_codes) ? b.verified_codes : []),
            ...(Array.isArray(b.pending_codes) ? b.pending_codes : []),
          ];
          const cardTip = tipCodes.length
            ? `${b.label} · Mã ghi nhận: ${tipCodes.join(", ")}`
            : String(b.label || "");
          return `
            <article class="rm-zc-card is-${escapeHtml(status)}" title="${escapeHtml(cardTip)}">
              <div class="rm-zc-head">
                <span class="rm-zc-name">${escapeHtml(b.label || b.short_label || b.id)}</span>
                <span class="pill ${stMeta.cls}">${stMeta.txt}</span>
              </div>
              <div class="rm-progress-track${hasEarned ? " has-earned" : ""}${hasActive ? " has-active" : ""}" aria-hidden="true">
                <div class="rm-progress-earned${hasEarned ? "" : " is-empty"}" style="width:${earnedPct.toFixed(1)}%"></div>
                <div class="rm-progress-active${hasActive ? "" : " is-empty"}" style="width:${pendPct.toFixed(1)}%"></div>
              </div>
              <div class="rm-zc-foot num">
                <strong>${escapeHtml(progressStr)}</strong>
                ${noteText ? `<span class="rm-zc-note">${escapeHtml(noteText)}</span>` : ""}
              </div>
            </article>`;
        })
        .join("");
    }

    if (msWrapEl) {
      msWrapEl.hidden = milestones.length === 0;
    }
    const selfChecks = loadMilestoneSelfChecks();
    let mybkDoneCount = 0;
    let selfCheckedCount = 0;
    const msRows = milestones
      .map((m) => {
        const id = String(m.id || "").trim();
        const isMybk = m.verification_source === "mybk";
        const isMybkDone = isMybk && m.status === "verified_mybk";
        const isMybkUpcoming = isMybk && m.status === "upcoming";
        const isSelfChecked = !isMybk && Boolean(selfChecks[id]);
        if (isMybkDone) mybkDoneCount += 1;
        if (isSelfChecked) selfCheckedCount += 1;

        const sourceBadge = isMybkDone
          ? `<span class="pill pill-emerald rm-ms-source-pill" title="Đã xác nhận trực tiếp từ dữ liệu bảng điểm / CTĐT MyBK">✓ MyBK</span>`
          : isMybkUpcoming
            ? `<span class="pill pill-blue rm-ms-source-pill" title="Đối chiếu từ MyBK: đang tiến độ, chưa đến hạn mốc này">MyBK · Theo lộ trình</span>`
            : isMybk
              ? `<span class="pill pill-amber rm-ms-source-pill" title="Đối chiếu từ MyBK: chưa hoàn thành mốc này">MyBK · Thiếu</span>`
              : isSelfChecked
                ? `<span class="pill pill-blue rm-ms-source-pill" title="Bạn đã tự đánh dấu trên trình duyệt này (MyBK không cung cấp dữ liệu xác thực tự động)">Đã tự tick</span>`
                : `<span class="pill pill-neutral rm-ms-source-pill" title="Tự kiểm tra trên BKeL / sổ tay (không phải xác nhận từ MyBK)">Tự tick</span>`;

        const controlHtml = isMybk
          ? `<span class="rm-ms-state-dot ${isMybkDone ? "is-done" : isMybkUpcoming ? "is-info" : "is-warn"}" aria-hidden="true">${isMybkDone ? "✓" : isMybkUpcoming ? "•" : "!"}</span>`
          : `<input type="checkbox" class="rm-ms-check" data-milestone-check="${escapeHtml(id)}" ${isSelfChecked ? "checked" : ""} aria-label="Tự đánh dấu ${escapeHtml(m.label || id)}">`;

        const subMeta = [m.target_stage, m.blocks, m.progress_label]
          .map((s) => String(s || "").trim())
          .filter(Boolean)
          .join(" · ");

        const rowTag = isMybk ? "div" : "label";
        const rowCls = [
          "rm-ms-row",
          isMybk ? "is-mybk" : "is-interactive",
          isMybkDone ? "is-verified" : isSelfChecked ? "is-self-checked" : "",
        ]
          .filter(Boolean)
          .join(" ");

        return `
          <${rowTag} class="${rowCls}" title="${escapeHtml(m.detail || m.label || "")}">
            <span class="rm-ms-leading">${controlHtml}</span>
            <span class="rm-ms-body">
              <span class="rm-ms-top">
                <strong class="rm-ms-label">${escapeHtml(m.label || id)}</strong>
                ${m.code ? `<span class="mono rm-ms-code">${escapeHtml(m.code)}</span>` : ""}
              </span>
              ${subMeta ? `<span class="rm-ms-meta num">${escapeHtml(subMeta)}</span>` : ""}
            </span>
            <span class="rm-ms-trail">${sourceBadge}</span>
          </${rowTag}>`;
      })
      .join("");
    msListEl.innerHTML = msRows;

    if (msMetaEl) {
      msMetaEl.textContent = `MyBK: ${mybkDoneCount} · Tự tick: ${selfCheckedCount} / ${milestones.length} mốc`;
    }
  }

  function renderRoadmapView() {
    const totalsEl = $("roadmapTotalsBar");
    const gatesEl = $("roadmapTctlGates");
    const blocksEl = $("roadmapBlocksGrid");
    const bnEl = $("roadmapBottlenecksList");
    const bnCountEl = $("roadmapBottleneckCount");
    renderRoadmapRequirementsSection(state.result?.requirements_audit || null);
    if (!blocksEl || !bnEl) return;
    blocksEl.classList.remove("is-sparse");

    const ch = state.result?.curriculum_health;
    if (!ch) {
      if (totalsEl) totalsEl.innerHTML = "";
      if (gatesEl) gatesEl.innerHTML = "";
      blocksEl.innerHTML = `<div class="empty-state">Chưa có dữ liệu lộ trình CTĐT cho workspace này.</div>`;
      bnEl.innerHTML = `<div class="empty-state">Chưa có dữ liệu chuỗi tiên quyết.</div>`;
      if (bnCountEl) bnCountEl.textContent = "0 môn";
      return;
    }

    if (totalsEl) {
      const earned = Number(ch.total_earned ?? state.result?.standing?.earned_credits ?? 0);
      const active = Number(ch.total_active ?? state.result?.standing?.active_credits ?? 0);
      const req = Number(ch.total_required ?? 0);
      const parts = [
        `<span class="pill pill-emerald rm-legend-pill num"><span class="rm-legend-swatch is-earned" aria-hidden="true"></span>Đã tích lũy: ${earned} TC</span>`,
        `<span class="pill rm-pill-active rm-legend-pill num"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>Đang học: ${active} TC</span>`,
      ];
      if (req > 0) {
        parts.push(`<span class="pill pill-neutral num">Yêu cầu CTĐT: ${req} TC</span>`);
      }
      totalsEl.innerHTML = parts.join("");
    }

    if (gatesEl) {
      const earned = Number(ch.total_earned ?? state.result?.standing?.earned_credits ?? 0);
      const active = Number(ch.total_active ?? state.result?.standing?.active_credits ?? 0);
      const req = Math.max(0, Number(ch.total_required ?? 0));
      const gates = Array.isArray(ch.tctl_gates) ? ch.tctl_gates : [];
      const parsedGates = gates.map((g, idx) => {
        const ok = Boolean(g.unlocked ?? g.passed ?? g.met);
        const rawLbl = String(g.label || g.name || g.gate || g.code || "").trim();
        const shortLbl = rawLbl.replace(/\s*\([^)]*\)/g, "").trim() || rawLbl;
        const reqTc = Math.max(0, Number(g.required_tc ?? g.required ?? 0));
        const curTc = Math.max(0, Number(g.current_tc ?? g.current ?? earned + active));
        const detail = String(
          g.detail || (reqTc > 0 ? `${curTc}/${reqTc} TC` : "")
        ).trim();
        const shortDetail = reqTc > 0 ? `≥${reqTc} TC` : detail;
        const pct = req > 0 && reqTc > 0 ? Math.max(2, Math.min(98, (reqTc / req) * 100)) : null;
        const fullTip = [rawLbl, detail, ok ? "Đã mở khóa" : reqTc > curTc ? `Còn thiếu ${reqTc - curTc} TC` : ""]
          .filter(Boolean)
          .join(" · ");
        return { idx, ok, rawLbl, shortLbl, reqTc, curTc, detail, shortDetail, pct, fullTip };
      });

      const crowdedIdxSet = new Set();
      let lastLabeledPct = -99;
      parsedGates
        .filter((g) => g.pct !== null)
        .sort((a, b) => a.pct - b.pct || a.idx - b.idx)
        .forEach((g) => {
          if (g.pct - lastLabeledPct < 6.5) {
            crowdedIdxSet.add(g.idx);
          } else {
            lastLabeledPct = g.pct;
          }
        });

      const ticksHtml =
        req > 0
          ? parsedGates
              .filter((g) => g.pct !== null)
              .map((g) => {
                const crowded = crowdedIdxSet.has(g.idx);
                return `<button type="button" class="rm-tctl-tick${g.ok ? " is-unlocked" : ""}${crowded ? " is-label-crowded" : ""}" data-tctl-gate-idx="${g.idx}" aria-pressed="false" style="left:${g.pct.toFixed(2)}%" title="${escapeHtml(g.fullTip)}" aria-label="${escapeHtml(g.fullTip)}"><span class="rm-tctl-tick-stem" aria-hidden="true"></span><span class="rm-tctl-tick-label num">${g.reqTc}</span></button>`;
              })
              .join("")
          : "";

      const overallHtml =
        req > 0
          ? (() => {
              const earnedPct = Math.max(0, Math.min(100, (earned / req) * 100));
              const activePct = Math.max(0, Math.min(100 - earnedPct, (active / req) * 100));
              const totalPct = Math.min(100, Math.round(((earned + active) / req) * 100));
              const hasEarned = earnedPct > 0;
              const hasActive = activePct > 0;
              const overallTip = `Đã tích lũy ${earned} TC${active > 0 ? ` · Đang học kì này +${active} TC` : ""} / ${req} TC`;
              return `
                <div class="roadmap-overall-bar">
                  <div class="roadmap-overall-head num" title="${escapeHtml(overallTip)}">
                    <span>Tiến độ tốt nghiệp toàn khóa</span>
                    <strong>${earned}${active > 0 ? ` <span class="rm-tc-active">+ ${active}</span>` : ""} / ${req} TC (${totalPct}%)</strong>
                  </div>
                  <div class="rm-overall-track-wrap">
                    <div class="rm-progress-track rm-overall-track${hasEarned ? " has-earned" : ""}${hasActive ? " has-active" : ""}" aria-hidden="true">
                      <div class="rm-progress-earned${hasEarned ? "" : " is-empty"}" style="width:${earnedPct.toFixed(1)}%"></div>
                      <div class="rm-progress-active${hasActive ? "" : " is-empty"}" style="width:${activePct.toFixed(1)}%"></div>
                    </div>
                    ${ticksHtml ? `<div class="rm-overall-ticks" role="group" aria-label="Các mốc TCTL trên thanh tiến độ">${ticksHtml}</div>` : ""}
                  </div>
                </div>`;
            })()
          : "";

      const pillsHtml = parsedGates
        .map(
          (g) =>
            `<span class="roadmap-gate-pill ${g.ok ? "is-unlocked" : ""} num" role="button" aria-pressed="false" data-tctl-gate-idx="${g.idx}" tabindex="0" title="${escapeHtml(g.fullTip)}">${g.ok ? "✓" : "🔒"} ${escapeHtml(g.shortLbl)}${g.shortDetail ? ` · ${escapeHtml(g.shortDetail)}` : ""}</span>`
        )
        .join("");
      gatesEl.dataset.pinnedGateIdx = "";
      gatesEl.innerHTML = `${overallHtml}<div class="roadmap-gates-pills">${pillsHtml}</div>`;
      pruneDisconnectedFastTooltip();
    }

    const blocks = Array.isArray(ch.blocks) ? ch.blocks : [];
    if (!blocks.length) {
      blocksEl.innerHTML = `<div class="empty-state">Không có thông tin khối kiến thức.</div>`;
    } else {
      const satSig = getRoadmapFilterSignature();
      selectRoadmapInput(satSig);
      const expandedIdx = blocks.findIndex((b) => String(b.category || "") === roadmapExpandedCat);
      if (roadmapExpandedCat && expandedIdx === -1) {
        roadmapExpandedCat = null;
        roadmapSatLastAutoKey = "";
      }
      let cols = 1;
      try {
        const gtc = window.getComputedStyle(blocksEl).gridTemplateColumns || "";
        const trackCount = gtc.trim().split(/\s+/).filter(Boolean).length;
        if (trackCount >= 1) cols = trackCount;
      } catch {
        cols = 1;
      }
      const insertAfterIdx =
        expandedIdx >= 0 ? Math.min(blocks.length - 1, Math.floor(expandedIdx / cols) * cols + cols - 1) : -1;

      const htmlParts = [];
      blocks.forEach((blk, idx) => {
        const cat = String(blk.category || "");
        const isExpanded = cat && cat === roadmapExpandedCat;
        const earned = Number(blk.earned || 0);
        const activePlanned = Number(blk.active || 0) + Number(blk.planned || 0);
        const req = Math.max(1, Number(blk.required || 0));
        const earnedPct = Math.max(0, Math.min(100, (earned / req) * 100));
        const activePct = Math.max(0, Math.min(100 - earnedPct, (activePlanned / req) * 100));
        const hasEarned = earnedPct > 0;
        const hasActive = activePct > 0;
        const totalDone = earned + activePlanned;
        const isComplete = blk.required > 0 && earned >= Number(blk.required);
        const pctLabel =
          blk.required > 0
            ? `${Math.min(100, Math.round((totalDone / Number(blk.required)) * 100))}%`
            : `${earned} TC`;
        const openCount = Array.isArray(blk.courses)
          ? blk.courses.filter((c) => c.status === "eligible").length
          : 0;
        const blockTip = `Bấm để xem danh sách môn · Đã đạt ${earned} TC${activePlanned > 0 ? ` · Đang học/dự kiến +${activePlanned} TC` : ""}${openCount > 0 ? ` · ${openCount} môn mở kỳ này` : ""}`;
        const activeHint =
          activePlanned > 0
            ? `<span class="rm-block-active-hint"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>Đang học +${activePlanned} TC</span>`
            : openCount > 0 && !isComplete
              ? `<span class="rm-block-open-hint">${openCount} môn mở</span>`
              : `<span class="rm-block-open-hint">${isExpanded ? "Thu gọn" : "Xem môn"}</span>`;
        htmlParts.push(`
          <article class="rm-block-card is-interactive${isExpanded ? " is-expanded" : ""}${isComplete ? " is-complete" : ""}" role="button" tabindex="0" aria-expanded="${String(Boolean(isExpanded))}" data-roadmap-block="${escapeHtml(cat)}" title="${escapeHtml(blockTip)}">
            <div class="rm-block-top rm-block-head">
              <span class="rm-block-name">${isComplete ? '<span class="rm-block-check" aria-hidden="true">✓</span>' : ""}${escapeHtml(blk.label || blk.category || "Khối kiến thức")}</span>
              <span class="rm-block-tc num">${earned}${activePlanned > 0 ? `<span class="rm-tc-active">+${activePlanned}</span>` : ""}/${Number(blk.required || 0)} TC</span>
            </div>
            <div class="rm-progress-track${hasEarned ? " has-earned" : ""}${hasActive ? " has-active" : ""}" aria-hidden="true">
              <div class="rm-progress-earned${hasEarned ? "" : " is-empty"}" style="width:${earnedPct.toFixed(1)}%"></div>
              <div class="rm-progress-active${hasActive ? "" : " is-empty"}" style="width:${activePct.toFixed(1)}%"></div>
            </div>
            <div class="rm-block-sub num">
              ${activeHint}
              <span class="rm-block-sub-right">
                <strong class="rm-block-pct">${escapeHtml(pctLabel)}</strong>
                <svg class="rm-block-chevron" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"></polyline></svg>
              </span>
            </div>
          </article>`);

        if (idx === insertAfterIdx && expandedIdx >= 0) {
          htmlParts.push(renderRoadmapBlockDetailHtml(blocks[expandedIdx], satSig));
        }
      });
      blocksEl.innerHTML = htmlParts.join("");
      blocksEl.classList.toggle("is-sparse", blocks.length === 1 && expandedIdx < 0);
      if (expandedIdx >= 0 && state.stageView === "roadmap") {
        const expBlk = blocks[expandedIdx];
        const autoKey = `${satSig}::${String(expBlk.category || "")}`;
        if (roadmapSatLastAutoKey !== autoKey) {
          roadmapSatLastAutoKey = autoKey;
          triggerRoadmapBlockSatCheck(expBlk, false);
        }
      } else {
        roadmapSatLastAutoKey = "";
      }
    }

    const courseNameByCode = new Map();
    const registerName = (item) => {
      const c = String(item?.code || "").trim().toUpperCase();
      const n = String(item?.name || "").trim();
      if (c && n && !courseNameByCode.has(c)) courseNameByCode.set(c, n);
    };
    for (const item of state.result?.candidates || []) registerName(item);
    for (const item of state.result?.d1_courses || []) registerName(item);
    for (const item of state.result?.excluded || []) registerName(item);
    for (const item of state.result?.gpa_summary?.graded_courses || []) registerName(item);
    for (const item of ch.bottlenecks || []) registerName(item);

    const bottlenecks = Array.isArray(ch.bottlenecks) ? ch.bottlenecks : [];
    if (bnCountEl) bnCountEl.textContent = `${bottlenecks.length} môn`;
    if (!bottlenecks.length) {
      bnEl.innerHTML = `<div class="empty-state">Không phát hiện môn nút cổ chai tiên quyết chưa hoàn thành.</div>`;
    } else {
      bnEl.innerHTML = bottlenecks
        .map((bn) => {
          const code = String(bn.code || "").trim().toUpperCase();
          const transCodes = Array.isArray(bn.transitive_unlocks_tq_codes)
            ? bn.transitive_unlocks_tq_codes
            : Array.isArray(bn.unlocks_codes)
              ? bn.unlocks_codes
              : [];
          const transCount = Number(bn.transitive_unlocks_tq_count ?? bn.unlocks_tq_count ?? transCodes.length ?? 0);
          const depth = Number(bn.chain_depth || 0);
          const status = String(bn.status || "locked").toLowerCase();
          const statusPill =
            status === "d1"
              ? `<span class="pill pill-blue">Đ1</span>`
              : status === "eligible"
                ? `<span class="pill pill-emerald">Học được</span>`
                : `<span class="pill pill-neutral">Chưa đủ ĐK</span>`;
          const depthPill =
            depth >= 2 ? `<span class="pill pill-amber num">${depth} tầng</span>` : "";
          const chipsHtml = transCodes
            .slice(0, 10)
            .map((c) => {
              const cu = String(c || "").trim().toUpperCase();
              const cname = courseNameByCode.get(cu) || "";
              const tip = cname ? `${cu} — ${cname}` : cu;
              return `<span class="rm-bn-code-chip mono" title="${escapeHtml(tip)}">${escapeHtml(c)}</span>`;
            })
            .join("");
          const moreChip =
            transCodes.length > 10
              ? `<span class="rm-bn-code-chip num">+${transCodes.length - 10}</span>`
              : "";
          const isPinned = state.pinnedCodes.has(code);
          const pinBtn =
            status === "eligible"
              ? `<button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-xs" data-roadmap-pin="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "★ Ghim môn"}</button>`
              : "";
          return `
            <div class="rm-bn-row">
              <div class="rm-bn-main">
                <div class="rm-bn-title-line">
                  <span class="rm-bn-name">${escapeHtml(bn.name || code)}</span>
                  <span class="mono muted" style="font-size:12px">(${escapeHtml(code)}${bn.credits ? ` · ${bn.credits} TC` : ""})</span>
                  <span class="pill pill-blue num">🔗 Khóa ${transCount} môn sau</span>
                  ${depthPill}
                </div>
                ${chipsHtml ? `<div class="rm-bn-chips">${chipsHtml}${moreChip}</div>` : ""}
              </div>
              <div class="rm-bn-actions">
                ${statusPill}
                ${pinBtn}
              </div>
            </div>`;
        })
        .join("");
    }
  }

  /* ---- Feature #4: Side-by-Side Plan Diff Modal ---- */
  function getPlanByRankOrVariant(rank) {
    const clusters = state.result?.clusters || [];
    const base = clusters.find((c) => Number(c.rank) === Number(rank)) || null;
    if (!base) return null;
    return state.activeVariantByRank[base.rank] || base;
  }

  function countPlanStudyDays(plan) {
    if (!plan) return 0;
    return Object.keys(plan.day_schedule || {}).filter(
      (k) => Array.isArray(plan.day_schedule[k]) && plan.day_schedule[k].length > 0
    ).length;
  }

  function renderComparePlansContent() {
    const selA = $("cmpSelectA");
    const selB = $("cmpSelectB");
    const bodyEl = $("cmpMetricsBody");
    const diffEl = $("cmpCourseDiff");
    const gridEl = $("cmpDiffGrid");
    if (!selA || !selB || !bodyEl || !diffEl || !gridEl) return;

    const rankA = Number(selA.value);
    const rankB = Number(selB.value);
    state.compareModal.rankA = rankA;
    state.compareModal.rankB = rankB;

    const planA = getPlanByRankOrVariant(rankA);
    const planB = getPlanByRankOrVariant(rankB);
    if (!planA || !planB) return;

    if ($("cmpHeadA")) $("cmpHeadA").textContent = `Phương án #${rankA}`;
    if ($("cmpHeadB")) $("cmpHeadB").textContent = `Phương án #${rankB}`;
    if ($("btnComparePickA")) $("btnComparePickA").textContent = `Chọn #${rankA}`;
    if ($("btnComparePickB")) $("btnComparePickB").textContent = `Chọn #${rankB}`;

    const metrics = [
      {
        label: "Điểm Rubric",
        a: Number(planA.rubric_score ?? 0),
        b: Number(planB.rubric_score ?? 0),
        fmt: (v) => `${Number.isInteger(v) ? v : v.toFixed(1)}đ`,
        higherBetter: true,
      },
      {
        label: "Tín chỉ",
        a: Number(planA.total_credits ?? 0),
        b: Number(planB.total_credits ?? 0),
        fmt: (v) => `${v} TC`,
        higherBetter: null,
      },
      {
        label: "Số ngày học",
        a: countPlanStudyDays(planA),
        b: countPlanStudyDays(planB),
        fmt: (v) => `${v} ngày`,
        higherBetter: false,
      },
      {
        label: "Tải trung bình",
        a: Number(planA.term_avg_workload ?? planA.avg_workload ?? 0),
        b: Number(planB.term_avg_workload ?? planB.avg_workload ?? 0),
        fmt: (v) => `${v.toFixed(1).replace(/\.0$/, "")}/5`,
        higherBetter: false,
      },
      {
        label: "Đổi cơ sở",
        a: Number(planA.campus_switches ?? 0),
        b: Number(planB.campus_switches ?? 0),
        fmt: (v) => `${v} lần`,
        higherBetter: false,
      },
      {
        label: "Tiết trống chờ",
        a: Number(planA.idle_periods ?? 0),
        b: Number(planB.idle_periods ?? 0),
        fmt: (v) => `${v} tiết`,
        higherBetter: false,
      },
      {
        label: "Đổi lớp Đ1",
        a: Number(planA.d1_edits_count ?? 0),
        b: Number(planB.d1_edits_count ?? 0),
        fmt: (v) => (v === 0 ? "Giữ Đ1" : `Đổi ${v} Đ1`),
        higherBetter: false,
      },
    ];
    if (state.result?.term_policy?.kind === "summer") {
      metrics.splice(2, 0, { label: "Học phí dự kiến", a: planA.tuition, b: planB.tuition, fmt: tuitionLabel, fee: true });
    }

    bodyEl.innerHTML = metrics
      .map((m) => {
        const aBetter =
          m.higherBetter === true ? m.a > m.b : m.higherBetter === false ? m.a < m.b : false;
        const bBetter =
          m.higherBetter === true ? m.b > m.a : m.higherBetter === false ? m.b < m.a : false;
        return `
          <tr${m.fee ? ' class="summer-fee"' : ""}>
            <td>${escapeHtml(m.label)}</td>
            <td class="num ${aBetter ? "is-better" : ""}">${escapeHtml(m.fmt(m.a))}</td>
            <td class="num ${bBetter ? "is-better" : ""}">${escapeHtml(m.fmt(m.b))}</td>
          </tr>`;
      })
      .join("");

    const mapA = new Map(extractPlanCourseGroupsList(planA).map((x) => [x.code, x]));
    const mapB = new Map(extractPlanCourseGroupsList(planB).map((x) => [x.code, x]));
    const onlyA = [];
    const onlyB = [];
    const swapped = [];
    let identicalCount = 0;

    for (const [code, itemA] of mapA.entries()) {
      const itemB = mapB.get(code);
      if (!itemB) {
        onlyA.push(itemA);
      } else if (normalizeGroupKey(itemA.group) !== normalizeGroupKey(itemB.group)) {
        swapped.push({ code, name: itemA.name, from: itemA.group, to: itemB.group });
      } else {
        identicalCount += 1;
      }
    }
    for (const [code, itemB] of mapB.entries()) {
      if (!mapA.has(code)) onlyB.push(itemB);
    }

    diffEl.innerHTML = `
      <div class="cmp-diff-col">
        <div class="cmp-diff-col-head">Chỉ ở #${rankA} (${onlyA.length})</div>
        <div class="cmp-chip-list">
          ${onlyA.length ? onlyA.map((c) => `<span class="cmp-chip is-a" title="${escapeHtml(c.name)}"><span class="mono">${escapeHtml(c.code)}</span> ${escapeHtml(c.group)}</span>`).join("") : `<span class="muted" style="font-size:var(--fs-xs)">Không có</span>`}
        </div>
      </div>
      <div class="cmp-diff-col">
        <div class="cmp-diff-col-head">Chung môn · khác nhóm (${swapped.length}) · Giống hệt: ${identicalCount}</div>
        <div class="cmp-chip-list">
          ${swapped.length ? swapped.map((s) => `<span class="cmp-chip is-swap" title="${escapeHtml(s.name)}"><span class="mono">${escapeHtml(s.code)}</span> ${escapeHtml(s.from)} → ${escapeHtml(s.to)}</span>`).join("") : `<span class="muted" style="font-size:var(--fs-xs)">Không đổi nhóm</span>`}
        </div>
      </div>
      <div class="cmp-diff-col">
        <div class="cmp-diff-col-head">Chỉ ở #${rankB} (${onlyB.length})</div>
        <div class="cmp-chip-list">
          ${onlyB.length ? onlyB.map((c) => `<span class="cmp-chip is-b" title="${escapeHtml(c.name)}"><span class="mono">${escapeHtml(c.code)}</span> ${escapeHtml(c.group)}</span>`).join("") : `<span class="muted" style="font-size:var(--fs-xs)">Không có</span>`}
        </div>
      </div>
    `;

    // Compact visual weekly diff grid (T2-T7 / CN x min..max periods, supporting Period 1 & Sunday)
    let hasDay8 = false;
    let minP = 16;
    let maxP = 1;
    const slotWeeksSig = (it) => {
      const wl =
        typeof normalizeSlotWeekList === "function"
          ? normalizeSlotWeekList(it)
          : Array.isArray(it?.week_list)
            ? it.week_list
            : [];
      return wl.length ? wl.join(",") : String(it?.weeks_raw || "").trim();
    };
    const slotWeekLabel = (it) => {
      const wl =
        typeof normalizeSlotWeekList === "function"
          ? normalizeSlotWeekList(it)
          : Array.isArray(it?.week_list)
            ? it.week_list
            : [];
      if (wl.length && typeof formatCompactWeekRange === "function") {
        return formatCompactWeekRange(wl, Number(it?.start_week));
      }
      return String(it?.weeks_raw || "").trim();
    };
    const slotKey = (d, it) =>
      `${d}:${Number(it.start)}:${Number(it.end)}:${String(it.code || "").toUpperCase()}:${normalizeGroupKey(it.group || "")}:${slotWeeksSig(it)}`;
    const aKeys = new Set();
    const bKeys = new Set();
    const entries = [];

    for (const [dStr, items] of Object.entries(planA.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        if (d === 8) hasDay8 = true;
        minP = Math.min(minP, s);
        maxP = Math.max(maxP, e);
        aKeys.add(slotKey(d, it));
      }
    }
    for (const [dStr, items] of Object.entries(planB.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        if (d === 8) hasDay8 = true;
        minP = Math.min(minP, s);
        maxP = Math.max(maxP, e);
        bKeys.add(slotKey(d, it));
      }
    }

    const seenShared = new Set();
    for (const [dStr, items] of Object.entries(planA.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        const k = slotKey(d, it);
        const isShared = bKeys.has(k);
        if (isShared) seenShared.add(k);
        const wkLbl = slotWeekLabel(it);
        entries.push({
          day: d,
          start: s,
          end: e,
          code: String(it.code || ""),
          sub: `${isShared ? "" : "A · "}${it.group || ""}${wkLbl ? ` · ${wkLbl}` : ""}`,
          cls: isShared ? "is-shared" : "is-a",
          tip: `${isShared ? "Chung" : `Chỉ #${rankA}`}: ${it.name} (${it.code} ${it.group}${wkLbl ? ` · ${wkLbl}` : ""})`,
        });
      }
    }
    for (const [dStr, items] of Object.entries(planB.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        const k = slotKey(d, it);
        if (seenShared.has(k)) continue;
        const wkLbl = slotWeekLabel(it);
        entries.push({
          day: d,
          start: s,
          end: e,
          code: String(it.code || ""),
          sub: `B · ${it.group || ""}${wkLbl ? ` · ${wkLbl}` : ""}`,
          cls: "is-b",
          tip: `Chỉ #${rankB}: ${it.name} (${it.code} ${it.group}${wkLbl ? ` · ${wkLbl}` : ""})`,
        });
      }
    }

    const days = hasDay8 ? [2, 3, 4, 5, 6, 7, 8] : [2, 3, 4, 5, 6, 7];

    if (minP > maxP) {
      minP = 2;
      maxP = 10;
    }
    minP = Math.max(1, Math.min(16, minP));
    maxP = Math.max(minP, Math.min(16, maxP));
    const totalRows = maxP - minP + 1;

    gridEl.style.gridTemplateColumns = `34px repeat(${days.length}, minmax(0, 1fr))`;
    gridEl.style.gridTemplateRows = `auto repeat(${totalRows}, 22px)`;

    const parts = [`<div class="spg-head" style="grid-column:1;grid-row:1">Tiết</div>`];
    days.forEach((d, idx) => {
      parts.push(`<div class="spg-head" style="grid-column:${idx + 2};grid-row:1">${d === 8 ? "CN" : `T${d}`}</div>`);
    });
    for (let p = minP; p <= maxP; p++) {
      const r = p - minP + 2;
      parts.push(`<div class="spg-period mono" style="grid-column:1;grid-row:${r}">${p}</div>`);
      days.forEach((_, idx) => {
        parts.push(`<div class="spg-cell-bg" style="grid-column:${idx + 2};grid-row:${r}"></div>`);
      });
    }
    const clusterCompareDay = (dayEntries) => {
      if (typeof buildDayOverlapClusters === "function") {
        return buildDayOverlapClusters(dayEntries, (x) => x.start, (x) => x.end);
      }
      const sorted = [...dayEntries].sort((a, b) => a.start - b.start || b.end - a.end);
      const clusters = [];
      for (const item of sorted) {
        const cur = clusters[clusters.length - 1];
        if (!cur || item.start > cur.end) {
          clusters.push({ start: item.start, end: item.end, items: [item] });
        } else {
          cur.items.push(item);
          if (item.end > cur.end) cur.end = item.end;
        }
      }
      return clusters.map((cl) => {
        const laneEnds = [];
        const placed = cl.items.map((item) => {
          let lane = laneEnds.findIndex((endP) => endP < item.start);
          if (lane < 0) {
            lane = laneEnds.length;
            laneEnds.push(item.end);
          } else {
            laneEnds[lane] = item.end;
          }
          return {
            item,
            lane,
            rowStart: item.start - cl.start + 1,
            rowSpan: Math.max(1, item.end - item.start + 1),
          };
        });
        return { ...cl, laneCount: Math.max(1, laneEnds.length), placed };
      });
    };

    for (const d of days) {
      const col = days.indexOf(d) + 2;
      const dayEntries = entries.filter((ent) => ent.day === d);
      for (const cl of clusterCompareDay(dayEntries)) {
        if (cl.items.length === 1) {
          const ent = cl.items[0];
          const rStart = ent.start - minP + 2;
          const rSpan = Math.max(1, ent.end - ent.start + 1);
          parts.push(
            `<div class="cmp-slot-card ${ent.cls}" style="grid-column:${col};grid-row:${rStart} / span ${rSpan}" title="${escapeHtml(ent.tip)}">
              <span class="spg-card-code mono">${escapeHtml(ent.code)}</span>
              <span class="spg-card-sub">${escapeHtml(ent.sub)}</span>
            </div>`
          );
        } else {
          const cStart = cl.start - minP + 2;
          const cSpan = Math.max(1, cl.end - cl.start + 1);
          const inner = cl.placed
            .map(
              ({ item: ent, lane, rowStart, rowSpan }) =>
                `<div class="cmp-slot-card ${ent.cls}" style="grid-column:${lane + 1};grid-row:${rowStart} / span ${rowSpan}" title="${escapeHtml(ent.tip)}">
                  <span class="spg-card-code mono">${escapeHtml(ent.code)}</span>
                  <span class="spg-card-sub">${escapeHtml(ent.sub)}</span>
                </div>`
            )
            .join("");
          parts.push(
            `<div class="spg-overlap-cell" style="grid-column:${col};grid-row:${cStart} / span ${cSpan};grid-template-columns:repeat(${cl.laneCount}, minmax(0, 1fr));grid-template-rows:repeat(${cSpan}, minmax(0, 1fr))">${inner}</div>`
          );
        }
      }
    }
    gridEl.innerHTML = parts.join("");
  }

  function openComparePlansModal(rankA = null, rankB = null, triggerEl = null) {
    const clusters = state.result?.clusters || [];
    if (clusters.length < 2) {
      showToast("Cần ít nhất 2 phương án để so sánh.", "warn");
      return;
    }
    const selA = $("cmpSelectA");
    const selB = $("cmpSelectB");
    if (!selA || !selB) return;

    const optionsHtml = clusters
      .map(
        (c) =>
          `<option value="${c.rank}">Phương án #${c.rank} · ${c.total_credits} TC${c.rubric_score != null ? ` (${Math.round(Number(c.rubric_score))}đ)` : ""}</option>`
      )
      .join("");
    selA.innerHTML = optionsHtml;
    selB.innerHTML = optionsHtml;

    const resolvedA =
      rankA && clusters.some((c) => c.rank === Number(rankA))
        ? Number(rankA)
        : state.selectedRank || clusters[0].rank;
    let resolvedB =
      rankB && clusters.some((c) => c.rank === Number(rankB)) && Number(rankB) !== resolvedA
        ? Number(rankB)
        : clusters.find((c) => c.rank !== resolvedA)?.rank ?? clusters[0].rank;

    selA.value = String(resolvedA);
    selB.value = String(resolvedB);
    renderComparePlansContent();
    openModal($("comparePlansModal"), triggerEl, selB);
  }

  /* ---- Backup Mode, Compare Plans & Roadmap Event Bindings ---- */
  $("backupModeChips")?.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-unblock-idx]");
    if (!chip) return;
    const idx = Number(chip.dataset.unblockIdx);
    if (!Number.isInteger(idx) || idx < 0 || idx >= state.blockedSections.length) return;
    const removed = state.blockedSections.splice(idx, 1)[0];
    if (state.blockedSections.length === 0) {
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      state.selectedRank = 1;
    }
    resetVariantState();
    renderBackupModeBar(getSelectedPlan());
    renderEditStabilityBar(null);
    sfx()?.playPop("out");
    showToast(`Đã bỏ chặn ${removed?.code || ""} (${removed?.group || ""}) — đang xếp lại lịch.`);
    runSolve();
  });

  $("btnClearBackupMode")?.addEventListener("click", () => {
    state.blockedSections = [];
    state.anchorPlanCourses = [];
    state.anchorMode = "none";
    state.selectedRank = 1;
    resetVariantState();
    renderBackupModeBar(null);
    renderEditStabilityBar(null);
    sfx()?.playPop("out");
    showToast("Đã khôi phục chế độ xếp lịch bình thường.");
    runSolve();
  });

  $("btnFreeReoptimize")?.addEventListener("click", () => {
    state.anchorPlanCourses = [];
    state.anchorMode = "none";
    state.selectedRank = 1;
    resetVariantState();
    renderEditStabilityBar(null);
    sfx()?.playTap();
    showToast("Đang tối ưu lại tự do toàn bộ phương án...");
    runSolve();
  });

  $("btnComparePlans")?.addEventListener("click", (e) => {
    openComparePlansModal(state.selectedRank, null, e.currentTarget);
  });
  $("btnCloseCompareModal")?.addEventListener("click", () => closeModal($("comparePlansModal"), true));
  $("comparePlansModal")?.addEventListener("click", (e) => {
    if (e.target === $("comparePlansModal")) closeModal($("comparePlansModal"), true);
  });
  $("cmpSelectA")?.addEventListener("change", () => renderComparePlansContent());
  $("cmpSelectB")?.addEventListener("change", () => renderComparePlansContent());
  $("btnComparePickA")?.addEventListener("click", () => {
    const r = Number($("cmpSelectA")?.value);
    if (Number.isFinite(r)) {
      state.selectedRank = r;
      closeVariantPopover();
      closeModal($("comparePlansModal"), false);
      renderPlansRail();
      renderSelectedPlanStage();
      syncSelectedPlanReminders({ refreshPreview: true });
      syncUrlHash();
      sfx()?.playSuccess();
      showToast(`Đã chọn Phương án #${r}`);
    }
  });
  $("btnComparePickB")?.addEventListener("click", () => {
    const r = Number($("cmpSelectB")?.value);
    if (Number.isFinite(r)) {
      state.selectedRank = r;
      closeVariantPopover();
      closeModal($("comparePlansModal"), false);
      renderPlansRail();
      renderSelectedPlanStage();
      syncSelectedPlanReminders({ refreshPreview: true });
      syncUrlHash();
      sfx()?.playSuccess();
      showToast(`Đã chọn Phương án #${r}`);
    }
  });

  $("btnOpenRoadmapMobile")?.addEventListener("click", () => {
    state.stageView = "roadmap";
    state.lastPlannerView = "roadmap";
    state.mobileTab = "roadmap";
    renderApp();
    syncUrlHash();
  });

  const handleRoadmapBlockToggle = (cat) => {
    if (!cat) return;
    roadmapExpandedCat = roadmapExpandedCat === cat ? null : cat;
    sfx()?.playTap();
    renderRoadmapView();
    if (roadmapExpandedCat) {
      const blocks = Array.isArray(state.result?.curriculum_health?.blocks)
        ? state.result.curriculum_health.blocks
        : [];
      const blk = blocks.find((b) => String(b.category || "") === roadmapExpandedCat);
      if (blk) {
        triggerRoadmapBlockSatCheck(blk, false);
      }
      $("rmBlockDetailPanel")?.scrollIntoView?.({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "nearest",
      });
    }
  };

  $("roadmapBlocksGrid")?.addEventListener("click", (e) => {
    const closeBtn = e.target.closest("[data-roadmap-close-detail]");
    if (closeBtn) {
      roadmapExpandedCat = null;
      sfx()?.playTap();
      renderRoadmapView();
      return;
    }
    const tctdBtn = e.target.closest("#btnRoadmapOpenTctd");
    if (tctdBtn) {
      openTctdPickerModal(tctdBtn);
      return;
    }
    const recheckBtn = e.target.closest("[data-roadmap-recheck-sat]");
    if (recheckBtn) {
      const cat = String(recheckBtn.dataset.roadmapRecheckSat || "");
      const blocks = Array.isArray(state.result?.curriculum_health?.blocks)
        ? state.result.curriculum_health.blocks
        : [];
      const blk = blocks.find((b) => String(b.category || "") === cat);
      if (blk) {
        sfx()?.playTap();
        triggerRoadmapBlockSatCheck(blk, true);
      }
      return;
    }
    const addBtn = e.target.closest("[data-roadmap-block-add]");
    if (addBtn) {
      const code = String(addBtn.dataset.roadmapBlockAdd || "").trim().toUpperCase();
      if (!code) return;
      const raiseCap = Number(addBtn.dataset.roadmapRaiseCap || 0);
      if (state.pinnedCodes.has(code)) {
        captureEditStabilityAnchor({ excludeCodes: [code] });
        state.pinnedCodes.delete(code);
        sfx()?.playPop("out");
        showToast(`Đã bỏ ghim ${code}`);
      } else {
        captureEditStabilityAnchor();
        if (Number.isFinite(raiseCap) && raiseCap > 0 && $("inpMaxTc")) {
          const policy = plannerTermPolicy();
          const curMax = Number($("inpMaxTc").value || policy.default_max_credits);
          if (raiseCap > curMax) {
            $("inpMaxTc").value = String(Math.min(policy.credit_cap, raiseCap));
          }
        }
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
        sfx()?.playPop("in");
        showToast(
          raiseCap > 0
            ? `Đã nới trần ${raiseCap} TC & ghim ${code} vào lịch!`
            : `Đã ghim ${code} vào lịch (SAT thỏa) — đang xếp lại!`
        );
      }
      resetVariantState();
      renderPinChips();
      renderRoadmapView();
      runSolve();
      return;
    }
    const card = e.target.closest("[data-roadmap-block]");
    if (card) {
      handleRoadmapBlockToggle(String(card.dataset.roadmapBlock || ""));
    }
  });

  $("roadmapBlocksGrid")?.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const card = e.target.closest("[data-roadmap-block]");
    if (!card || e.target !== card) return;
    e.preventDefault();
    handleRoadmapBlockToggle(String(card.dataset.roadmapBlock || ""));
  });

  let roadmapResizeTimer = null;
  window.addEventListener(
    "resize",
    () => {
      if (!roadmapExpandedCat || state.stageView !== "roadmap") return;
      if (roadmapResizeTimer) clearTimeout(roadmapResizeTimer);
      roadmapResizeTimer = setTimeout(() => {
        roadmapResizeTimer = null;
        if (roadmapExpandedCat && state.stageView === "roadmap") renderRoadmapView();
      }, 120);
    },
    { passive: true }
  );

  $("roadmapMilestonesList")?.addEventListener("change", (e) => {
    const chk = e.target.closest("input[data-milestone-check]");
    if (!chk) return;
    const msId = String(chk.dataset.milestoneCheck || "").trim();
    if (!msId) return;
    saveMilestoneSelfCheck(msId, Boolean(chk.checked));
    renderRoadmapRequirementsSection(state.result?.requirements_audit || null);
  });

  $("roadmapBottlenecksList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-roadmap-pin]");
    if (!btn) return;
    const code = String(btn.dataset.roadmapPin || "").trim().toUpperCase();
    if (!code) return;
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
      showToast(`Đã ghim môn tiên quyết ${code} — đang xếp lại lịch!`);
    }
    resetVariantState();
    renderPinChips();
    renderRoadmapView();
    runSolve();
  });


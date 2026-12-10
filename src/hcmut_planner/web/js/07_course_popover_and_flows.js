  /* ---- Course Click Popover (Ultra-Minimal 1-Popup Surface) ---- */
  function renderSectionSeatTag(sec) {
    if (sec?.remaining == null || sec?.capacity == null) return "";
    const rem = Number(sec.remaining);
    const cap = Number(sec.capacity);
    if (!Number.isFinite(rem) || !Number.isFinite(cap) || cap <= 0) return "";
    const lvl = rem <= 0 ? 4 : rem <= 3 || sec.tight ? 3 : rem <= 10 ? 2 : 0;
    const lbl = rem <= 0 ? "Đầy" : sec.tight && rem <= 3 ? `Sát chỗ (${rem})` : `Còn ${rem}`;
    return `<span class="seat-tag seat-lvl-${lvl} num" title="${escapeHtml(`${sec.registered ?? cap - rem}/${cap} đã ĐK`)}"><span class="seat-dot" aria-hidden="true"></span>${escapeHtml(lbl)}</span>`;
  }

  function openCoursePopover(slot, anchorEl) {
    closeSlotContextMenu();
    closeVariantPopover();
    state.coursePopOpenedAt = Date.now();
    state.coursePopoverTrigger = anchorEl || document.activeElement;

    const pop = $("coursePopover");
    const clock1 = PERIOD_TIMES[slot.start]?.[0] || "";
    const clock2 = PERIOD_TIMES[slot.end]?.[1] || "";
    const clockStr = clock1 && clock2 ? `${clock1}–${clock2}` : "";
    const shortDay = Number(slot.day) === 8 ? "CN" : `T${slot.day}`;
    const periodStr =
      Number(slot.start) === Number(slot.end)
        ? `Tiết ${slot.start}`
        : `Tiết ${slot.start}–${slot.end}`;
    const locStr = [slot.room, slot.campus === "CS2" && !String(slot.room || "").includes("CS2") ? "CS2" : ""]
      .filter(Boolean)
      .join(" ");

    const curPlan = getSelectedPlan();
    const isD1 = slot.role === "d1_keep" || slot.role === "d1_swap";
    const roleShortMap = {
      d1_keep: { text: "Đ1", cls: "pill-blue" },
      d1_swap: { text: "Đổi Đ1", cls: "pill-amber" },
      retake: { text: "Cải thiện", cls: "pill-crimson" },
      focus: { text: "Mới", cls: "pill-emerald" },
      light: { text: "Mới", cls: "pill-emerald" },
    };
    const roleInfo = roleShortMap[slot.role] || { text: "Mới", cls: "pill-emerald" };

    const badgeEl = $("cpRoleBadge");
    if (badgeEl) {
      badgeEl.className = `pill ${roleInfo.cls}`;
      badgeEl.textContent = roleInfo.text;
    }
    $("cpTitle").textContent = slot.name || slot.code;
    $("cpSub").textContent = [slot.code, slot.group, slot.credits ? `${slot.credits} TC` : ""]
      .filter(Boolean)
      .join(" · ");

    // Crisp 2-row compact meta strip (zero filler labels)
    const row1 = `${shortDay} · ${periodStr}${clockStr ? ` (${clockStr})` : ""}${locStr ? ` · ${locStr}` : ""}`;
    const row2Parts = [];
    if (slot.capacity != null && slot.registered != null) {
      const seatBadge = renderSlotSeatBadge(slot);
      if (seatBadge) {
        row2Parts.push(`${seatBadge} <span class="muted mono">(${Number(slot.registered)}/${Number(slot.capacity)})</span>`);
      }
    }
    if (Array.isArray(slot.week_list) && slot.week_list.length) {
      const wList = slot.week_list.slice(0, 6).join(", ");
      const more = slot.week_list.length > 6 ? "…" : "";
      row2Parts.push(`<span class="muted">Tuần ${escapeHtml(wList)}${more}</span>`);
    } else if (slot.weeks && String(slot.weeks).trim()) {
      row2Parts.push(`<span class="muted mono">Tuần ${escapeHtml(String(slot.weeks).trim())}</span>`);
    }
    const unlockInfo = getCourseTransitiveUnlockInfo(slot.code, curPlan);
    const unlockStripHtml =
      unlockInfo.count > 0
        ? `<div class="cp-unlock-strip num">🔗 Khóa ${unlockInfo.count} môn sau${unlockInfo.codes.length ? `: <span class="mono">${escapeHtml(unlockInfo.codes.slice(0, 6).join(", "))}${unlockInfo.codes.length > 6 ? "…" : ""}</span>` : ""}</div>`
        : "";
    $("cpMeta").innerHTML = `
      <div class="cp-meta-row num">${escapeHtml(row1)}</div>
      ${row2Parts.length ? `<div class="cp-meta-sub num">${row2Parts.join(' <span class="muted" aria-hidden="true">·</span> ')}</div>` : ""}
      ${unlockStripHtml}
    `;

    // Compact Section Picker (for BOTH D1 and non-D1 courses)
    const secWrap = $("cpSectionsWrap");
    const availSections = Array.isArray(state.result?.course_sections?.[slot.code])
      ? state.result.course_sections[slot.code]
      : [];
    const lockedGrp = String(state.lockedGroups?.[slot.code] || "");
    if (secWrap) {
      if (availSections.length > 0) {
        secWrap.hidden = false;
        const unlockBtnHtml = lockedGrp
          ? `<button type="button" class="text-btn cp-unlock-group-btn" id="cpBtnUnlockGroup">Mở khóa (${escapeHtml(lockedGrp)})</button>`
          : "";
        const schedKeyCounts = new Map();
        for (const sec of availSections) {
          const sk = `${String(sec.day_labels || "")}|${String(sec.periods_label || "")}`;
          schedKeyCounts.set(sk, (schedKeyCounts.get(sk) || 0) + 1);
        }
        const rowsHtml = availSections
          .map((sec) => {
            const grpStr = String(sec.group || "").trim();
            const isCurrent = grpStr === String(slot.group || "").trim();
            const clashes = isCurrent ? [] : findSectionClashes(sec, slot.code, curPlan);
            const hasClash = clashes.length > 0;
            const daysText =
              typeof sec.day_labels === "string" && sec.day_labels.trim()
                ? sec.day_labels.trim()
                : Array.isArray(sec.day_labels) && sec.day_labels.length
                  ? sec.day_labels.join(", ")
                  : Array.isArray(sec.days) && sec.days.length
                    ? sec.days.map((d) => (Number(d) === 8 ? "CN" : `T${d}`)).join(", ")
                    : "";
            const sk = `${String(sec.day_labels || "")}|${String(sec.periods_label || "")}`;
            const weekSummary =
              (schedKeyCounts.get(sk) || 0) > 1 && typeof formatSectionCompactWeeks === "function"
                ? formatSectionCompactWeeks(sec)
                : "";
            const schedLabel = [daysText, sec.periods_label, weekSummary].filter(Boolean).join(" · ");
            const locLabel = [sec.room, sec.campus].filter(Boolean).join(" · ");
            const seatHtml = renderSectionSeatTag(sec);
            const d1Badge = sec.is_d1_original
              ? `<span class="cp-sec-badge is-d1">Đ1 gốc</span>`
              : "";
            const statusBadge = isCurrent
              ? `<span class="cp-sec-badge is-current">Đang chọn</span>`
              : hasClash
                ? `<span class="cp-sec-badge is-clash">Trùng ${escapeHtml(clashes.slice(0, 2).join(", "))}</span>`
                : `<span class="cp-sec-badge is-fit">Khớp lịch</span>`;
            const restrNote = String(sec.restriction_note || "").trim();
            const restrHtml = restrNote
              ? `<div class="cp-sec-restriction" title="${escapeHtml(restrNote)}">⚠ ${escapeHtml(restrNote)}</div>`
              : "";
            return `
              <button type="button" class="cp-sec-row ${isCurrent ? "is-current" : ""} ${hasClash ? "is-clash" : ""}" data-lock-group="${escapeHtml(grpStr)}" ${isCurrent ? "disabled" : ""}>
                <div class="cp-sec-top">
                  <span class="cp-sec-left">
                    <span class="cp-sec-grp mono">${escapeHtml(grpStr)}</span>
                    ${schedLabel ? `<span class="cp-sec-sched num">${escapeHtml(schedLabel)}</span>` : ""}
                  </span>
                  <span class="cp-sec-badges">${d1Badge}${statusBadge}</span>
                </div>
                <div class="cp-sec-bottom">
                  <span class="mono">${escapeHtml(locLabel || "—")}</span>
                  ${seatHtml}
                </div>
                ${restrHtml}
              </button>`;
          })
          .join("");
        secWrap.innerHTML = `
          <div class="cp-sections-head">
            <span>Đổi nhóm (${availSections.length})</span>
            ${unlockBtnHtml}
          </div>
          <div class="cp-sections-list" id="cpSectionsList">${rowsHtml}</div>
        `;
        $("cpBtnUnlockGroup")?.addEventListener("click", () => {
          captureEditStabilityAnchor({ excludeCodes: [slot.code] });
          delete state.lockedGroups[slot.code];
          sfx()?.playPop("out");
          closeCoursePopover();
          resetVariantState();
          renderPinChips();
          showToast(`Đã mở khóa nhóm ${slot.code}`);
          runSolve();
        });
        $("cpSectionsList")?.addEventListener("click", (e) => {
          const row = e.target.closest("[data-lock-group]");
          if (!row || row.disabled) return;
          const nextGrp = row.dataset.lockGroup || "";
          if (!nextGrp) return;
          captureEditStabilityAnchor({ excludeCodes: [slot.code] });
          state.lockedGroups[slot.code] = nextGrp;
          state.excludedCodes.delete(slot.code);
          sfx()?.playPop("in");
          closeCoursePopover();
          resetVariantState();
          renderPinChips();
          showToast(`Đã đổi ${slot.code} → ${nextGrp}`);
          runSolve();
        });
      } else {
        secWrap.hidden = true;
        secWrap.innerHTML = "";
      }
    }

    // Compact 3-pill slot action strip (Busy / Another DKMH Course / Custom Block at this exact slot)
    const slotStrip = $("cpSlotStrip");
    if (slotStrip) {
      const slotDay = Math.max(2, Math.min(8, Number(slot.day) || 2));
      const slotStart = Math.max(1, Math.min(16, Number(slot.start) || 2));
      const slotEnd = Math.max(slotStart, Math.min(16, Number(slot.end) || slotStart));
      slotStrip.hidden = false;
      slotStrip.innerHTML = `
        <button type="button" class="cp-slot-btn is-busy" id="cpBtnSlotBusy" title="Đánh dấu bận khung giờ này &amp; giải lại lịch">⊘ Chặn bận</button>
        <button type="button" class="cp-slot-btn is-swap" id="cpBtnSlotSwapCourse" title="Chọn môn DKMH khác học giờ này">★ Môn khác</button>
        <button type="button" class="cp-slot-btn is-custom" id="cpBtnSlotCustom" title="Thêm khối tự tạo vào khung giờ này">+ Tự tạo</button>
      `;
      $("cpBtnSlotBusy")?.addEventListener("click", () => {
        const busyBlock = sanitizeCustomBlock({
          id: generateCustomBlockId(),
          title: "Giờ bận",
          code: "",
          room: "",
          note: "",
          day: slotDay,
          start_period: slotStart,
          end_period: slotEnd,
          color: "slate",
          kind: "busy",
          avoid_conflict: true,
          include_in_calendar: false,
        });
        if (!busyBlock) return;
        if (state.lockedGroups[slot.code]) {
          delete state.lockedGroups[slot.code];
        }
        state.customBlocks.push(busyBlock);
        saveCustomBlocks();
        closeCoursePopover();
        renderPinChips();
        sfx()?.playPop("in");
        showToast(
          `Đã chặn bận (${formatSlotRangeLabel(slotDay, slotStart, slotEnd)}) — đang giải lại lịch!`
        );
        syncAfterCustomBlocksChange({ warnBlock: busyBlock, excludeCodes: [slot.code] });
      });
      $("cpBtnSlotSwapCourse")?.addEventListener("click", () => {
        closeCoursePopover();
        openCustomBlockModal({
          tab: "dkmh",
          day: slotDay,
          startPeriod: slotStart,
          endPeriod: slotEnd,
          sourceGrid: "timetable",
          replacingCourse: {
            code: String(slot.code || "").trim().toUpperCase(),
            group: String(slot.group || "").trim(),
            isD1,
          },
        });
      });
      $("cpBtnSlotCustom")?.addEventListener("click", () => {
        closeCoursePopover();
        openCustomBlockModal({
          tab: "custom",
          day: slotDay,
          startPeriod: slotStart,
          endPeriod: slotEnd,
          sourceGrid: "timetable",
          replacingCourse: {
            code: String(slot.code || "").trim().toUpperCase(),
            group: String(slot.group || "").trim(),
            isD1,
          },
        });
      });
    }

    const seatLossFooterBtn = slot.group
      ? `<button type="button" class="btn btn-secondary btn-sm cp-btn-seatloss" id="cpBtnSeatLoss" title="Nhóm ${escapeHtml(slot.group)} hết chỗ? Tìm Phương án B ít xáo trộn nhất">Hết chỗ → Tìm phương án B</button>`
      : "";
    if (isD1) {
      const unlockFooterBtn = lockedGrp
        ? `<button type="button" class="btn btn-secondary btn-sm" id="cpBtnUnlockFooter">Mở khóa</button>`
        : "";
      $("cpActions").innerHTML = `
        <div class="cp-actions-d1">
          ${unlockFooterBtn}
          <button type="button" class="btn btn-danger-ghost btn-sm" id="cpBtnDropD1">✕ Hủy môn Đ1</button>
        </div>
        ${seatLossFooterBtn}
      `;
      $("cpBtnUnlockFooter")?.addEventListener("click", () => {
        captureEditStabilityAnchor({ excludeCodes: [slot.code] });
        delete state.lockedGroups[slot.code];
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        sfx()?.playPop("out");
        showToast(`Đã mở khóa nhóm ${slot.code}`);
        runSolve();
      });
      $("cpBtnDropD1")?.addEventListener("click", () => {
        captureEditStabilityAnchor({ excludeCodes: [slot.code] });
        state.excludedCodes.add(slot.code);
        state.pinnedCodes.delete(slot.code);
        delete state.lockedGroups[slot.code];
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        sfx()?.playPop("out");
        showToast(`Đã hủy môn Đ1 ${slot.code} — đang giải lại lịch!`);
        runSolve();
      });
    } else {
      const isPinned = state.pinnedCodes.has(slot.code);
      $("cpActions").innerHTML = `
        <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" id="cpBtnPin">
          ${isPinned ? "★ Bỏ ghim" : "★ Ghim"}
        </button>
        <button type="button" class="btn btn-danger-ghost btn-sm" id="cpBtnExclude">✕ Xóa môn</button>
        ${seatLossFooterBtn}
      `;
      $("cpBtnPin")?.addEventListener("click", () => {
        if (state.pinnedCodes.has(slot.code)) {
          captureEditStabilityAnchor({ excludeCodes: [slot.code] });
          state.pinnedCodes.delete(slot.code);
          sfx()?.playPop("out");
          showToast(`Đã bỏ ghim ${slot.code}`);
        } else {
          captureEditStabilityAnchor();
          state.pinnedCodes.add(slot.code);
          state.excludedCodes.delete(slot.code);
          sfx()?.playPop("in");
          showToast(`Đã ghim ${slot.code}`);
        }
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        runSolve();
      });
      $("cpBtnExclude")?.addEventListener("click", () => {
        captureEditStabilityAnchor({ excludeCodes: [slot.code] });
        state.excludedCodes.add(slot.code);
        state.pinnedCodes.delete(slot.code);
        state.forceIncludeCodes.delete(slot.code);
        delete state.lockedGroups[slot.code];
        sfx()?.playPop("out");
        showToast(`Đã xóa ${slot.code} — đang giải lại lịch!`);
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        runSolve();
      });
    }
    $("cpBtnSeatLoss")?.addEventListener("click", () => {
      triggerSeatLossBackup(slot.code, slot.group, slot.name);
    });

    const rect = anchorEl.getBoundingClientRect();
    const isMobile = window.innerWidth <= 768;
    if (isMobile) {
      pop.dataset.placement = "bottom";
      pop.style.left = "";
      pop.style.top = "";
      pop.style.setProperty("--transform-origin", "bottom center");
      pop.hidden = false;
      return;
    }
    const estAbove = rect.bottom + 240 > window.innerHeight - 14 && rect.top > 180;
    pop.dataset.placement = estAbove ? "top" : "bottom";
    pop.hidden = false;
    const popW = pop.offsetWidth || 328;
    const popH = pop.offsetHeight || 220;
    const left = Math.min(window.innerWidth - popW - 14, Math.max(14, rect.left));
    let top = rect.bottom + 8;
    let placedAbove = false;
    if (top + popH > window.innerHeight - 14 && rect.top - popH - 8 >= 14) {
      top = Math.max(14, rect.top - popH - 8);
      placedAbove = true;
    } else {
      top = Math.max(14, Math.min(window.innerHeight - popH - 14, top));
    }
    const anchorCenterX = rect.left + rect.width / 2;
    const originX = Math.max(14, Math.min(popW - 14, Math.round(anchorCenterX - left)));
    pop.dataset.placement = placedAbove ? "top" : "bottom";
    pop.style.setProperty("--transform-origin", `${originX}px ${placedAbove ? "100%" : "0%"}`);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function closeCoursePopover(restoreFocus = false) {
    $("coursePopover").hidden = true;
    if (restoreFocus === true && state.coursePopoverTrigger && typeof state.coursePopoverTrigger.focus === "function") {
      state.coursePopoverTrigger.focus();
    }
    state.coursePopoverTrigger = null;
  }

  /* ---- API Flows ---- */
  function handleSessionExpired(onlyCodes = [], tkbOnly = false) {
    const retryCodes = Array.isArray(onlyCodes) ? [...onlyCodes] : [];
    const loginModal = $("loginModal");
    const alreadyOpenForExpiry =
      Boolean(loginModal && !loginModal.hidden && state.loginContext === "session_expired");
    state.hasMybkSession = false;
    state.mybkSessionAgeSeconds = null;
    state.studentName = "";
    state.forceAccountSwitch = true;
    state.loginContext = "session_expired";
    updateHeaderStudentGreeting();
    if ($("scanBanner")) {
      $("scanBanner").hidden = true;
      $("scanBanner").classList.remove("is-error");
    }
    applyDeploymentModeUi();
    if (!alreadyOpenForExpiry) {
      showToast("Phiên MyBK đã hết hạn — vui lòng đăng nhập lại (dữ liệu cục bộ vẫn được giữ nguyên).", "error");
    }
    if (tkbOnly) {
      state.tkbOnlyScan = true;
      state.quickRefreshCodes = [];
      const bannerEl = $("quickRefreshBanner");
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.textContent = "Chỉ quét TKB kỳ này cho BKalendar sau khi đăng nhập.";
      }
    } else if (retryCodes.length) {
      state.tkbOnlyScan = false;
      state.quickRefreshCodes = retryCodes;
      const bannerEl = $("quickRefreshBanner");
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.textContent = `Tự quét lại sĩ số cho ${retryCodes.length} môn sau khi đăng nhập.`;
      }
      if ($("inpDotHint") && !($("inpDotHint").value || "").trim() && state.workspaceMeta?.dot_dk_name) {
        $("inpDotHint").value = state.workspaceMeta.dot_dk_name;
      }
    }
    if ($("loginFormError")) $("loginFormError").hidden = true;
    if (loginModal) {
      if (loginModal.hidden) {
        openModal(loginModal, document.activeElement, $("inpMybkUser"));
      } else {
        $("inpMybkUser")?.focus();
      }
    }
  }

  function isScanStreamActive() {
    return Boolean(state.scanEventSource || state.scanPollTimer || state.scanPollInFlight);
  }

  async function pingMybkSessionIfActive(forceCheck = false) {
    if (document.visibilityState !== "visible") return;
    if (!state.hasMybkSession || state.publicDemo) return;
    if (isScanStreamActive() || state.isPingingSession) return;
    const now = Date.now();
    if (!forceCheck && state.lastSessionPingAt && now - state.lastSessionPingAt < SESSION_KEEPALIVE_MS) {
      return;
    }
    state.isPingingSession = true;
    state.lastSessionPingAt = now;
    try {
      const data = await apiPost("/api/session/ping", {});
      state.hasMybkSession = Boolean(data.has_mybk_session);
      state.mybkSessionAgeSeconds =
        data.mybk_session_age_seconds != null ? Number(data.mybk_session_age_seconds) : null;
      applyDeploymentModeUi();
    } catch {
      // Ignore transient network errors during background keep-alive.
    } finally {
      state.isPingingSession = false;
    }
  }

  function applyStatePayload(data, { applyHash = true } = {}) {
    if (!data || typeof data !== "object") return;
    if (data.has_workspace !== undefined) state.hasWorkspace = Boolean(data.has_workspace);
    if (data.has_cache !== undefined) state.hasCache = Boolean(data.has_cache);
    if (data.has_mybk_session !== undefined) {
      state.hasMybkSession = Boolean(data.has_mybk_session);
    }
    if (data.mybk_session_age_seconds !== undefined) {
      state.mybkSessionAgeSeconds =
        data.mybk_session_age_seconds != null ? Number(data.mybk_session_age_seconds) : null;
    }
    if (data.student_name !== undefined) {
      state.studentName = String(data.student_name || "").trim();
    } else if (data.scan && data.scan.student_name) {
      state.studentName = String(data.scan.student_name || "").trim();
    }
    if (state.hasMybkSession && !state.lastSessionPingAt) {
      state.lastSessionPingAt = Date.now();
    }
    if (data.public_demo !== undefined) state.publicDemo = Boolean(data.public_demo);
    if (data.cloud_mode !== undefined) state.cloudMode = Boolean(data.cloud_mode);
    if (data.allow_interactive_browser !== undefined) {
      state.allowInteractiveBrowser = data.allow_interactive_browser !== false;
    }
    if (data.allow_local_dkmh_browser !== undefined) {
      state.allowLocalDkmhBrowser = Boolean(data.allow_local_dkmh_browser);
    }
    if (data.has_current_tkb !== undefined) state.hasCurrentTkb = Boolean(data.has_current_tkb);
    if (data.current_tkb_count !== undefined) {
      state.currentTkbCount = Math.max(0, Number(data.current_tkb_count) || 0);
    }
    if (data.active_term !== undefined) state.activeTerm = String(data.active_term || "").trim();
    if (data.google_client_id !== undefined) {
      state.googleClientId = String(data.google_client_id || "").trim();
    }
    if (data.dkmh_google_url !== undefined) {
      state.dkmhGoogleUrl = String(data.dkmh_google_url || "").trim();
    }
    const rawMeta = data.workspace_meta ? { ...data.workspace_meta } : null;
    if (rawMeta) {
      if (data.program_id && !rawMeta.program_id) rawMeta.program_id = data.program_id;
      if (data.program_code && !rawMeta.program_code) rawMeta.program_code = data.program_code;
      if (data.faculty_name && !rawMeta.faculty_name) rawMeta.faculty_name = data.faculty_name;
      if (data.cohort_year != null && rawMeta.cohort_year == null) rawMeta.cohort_year = data.cohort_year;
      if (data.program_name && !rawMeta.program_name) rawMeta.program_name = data.program_name;
      if (data.total_credits_required != null && rawMeta.total_credits_required == null) {
        rawMeta.total_credits_required = data.total_credits_required;
      }
      if (data.manual_program_override !== undefined && rawMeta.manual_program_override === undefined) {
        rawMeta.manual_program_override = Boolean(data.manual_program_override);
      }
      if (data.source_mode && !rawMeta.source_mode) rawMeta.source_mode = data.source_mode;
    }
    if (data.workspace_meta !== undefined) state.workspaceMeta = rawMeta;
    if (data.is_demo !== undefined) {
      state.isDemoWorkspace = Boolean(data.is_demo);
    } else if (rawMeta) {
      const srcMode = String(rawMeta?.source_mode || rawMeta?.scan_audit?.source_mode || "").toLowerCase();
      state.isDemoWorkspace = srcMode === "demo" || srcMode.startsWith("catalog_demo:");
    }
    if (data.result !== undefined) {
      state.result = data.result;
      resetVariantState();
    }
    if (data.filter !== undefined) state.filter = data.filter;
    if (state.filter) applyFilterToControls(state.filter);
    if (applyHash) applyHashToState();
    renderApp();
    if (state.hasWorkspace) {
      if (typeof refreshRadarState === "function") {
        refreshRadarState();
      }
    } else if (typeof resetRadarClientState === "function") {
      resetRadarClientState();
    }
    if (state.hasWorkspace && state.stageView === "bkalendar") {
      initBkalendarViewState();
    }
    if (data.scan && data.scan.status === "running") {
      if (!isScanStreamActive()) {
        state.scanRunToken += 1;
        state.scanInlineMode = false;
        renderScanProgressUi("running", data.scan);
        startScanProgressStream(state.scanRunToken);
      }
    }
  }

  async function refreshState() {
    const data = await apiGet("/api/state");
    applyStatePayload(data, { applyHash: true });
  }

  async function runSolve() {
    if (state.isSolving) {
      state.pendingSolve = true;
      return;
    }
    state.isSolving = true;
    state.pendingSolve = false;
    const reqSeq = state.solveSeq;
    $("solvingPill").hidden = false;
    $("stageScroll").classList.add("is-busy");
    updateDrawerLiveStatus();
    try {
      const flt = readFilterFromControls();
      const data = await apiPost("/api/solve", flt);
      if (
        state.solveSeq === reqSeq &&
        state.hasWorkspace &&
        !state.pendingSolve &&
        !state.solveDebounceTimer
      ) {
        state.filter = data.filter;
        state.result = data.result;
        resetVariantState();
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
      if (state.solveSeq === reqSeq && state.hasWorkspace) {
        $("solveErrorBanner").hidden = false;
        $("solveErrorBanner").textContent = `Lỗi xếp lịch: ${err.message}`;
        showToast(`Lỗi xếp lịch: ${err.message}`, "error");
      }
    } finally {
      state.isSolving = false;
      $("solvingPill").hidden = true;
      $("stageScroll").classList.remove("is-busy");
      updateDrawerLiveStatus();
      if (state.pendingSolve && state.hasWorkspace && state.solveSeq === reqSeq) {
        state.pendingSolve = false;
        runSolve();
      } else {
        state.pendingSolve = false;
      }
    }
  }

  async function loadWorkspace(source) {
    try {
      const data = await apiPost("/api/workspace/load", { source });
      state.creditFilter = "ALL";
      state.clusterQuery = "";
      state.selectedRank = 1;
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      state.forceIncludeCodes.clear();
      state.lockedGroups = {};
      state.blockedSections = [];
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      state.friendTargets = [];
      state.friendMatchMode = "off";
      resetVariantState();
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      closeModal($("loginModal"), false);
      if (data && data.filter && data.result) {
        const hasFullMeta =
          data.workspace_meta !== undefined || data.result?.workspace_meta !== undefined;
        applyStatePayload(
          {
            ...data,
            has_workspace: true,
            ...(data.workspace_meta === undefined && data.result?.workspace_meta !== undefined
              ? { workspace_meta: data.result.workspace_meta }
              : {}),
          },
          { applyHash: false }
        );
        if (!hasFullMeta) {
          await refreshState();
        }
      } else {
        await refreshState();
      }
      applyBkalAutoDefaults(true);
      showToast(source === "demo" ? "Đã nạp dữ liệu" : "Đã nạp bản quét gần nhất");
    } catch (err) {
      showToast(`Không thể nạp dữ liệu: ${err.message}`, "error");
    }
  }

  function computeScanStepsState(mode, scan, meta) {
    const isTkbOnly = Boolean(meta?.tkbOnly);
    const isQuickOnly = Array.isArray(meta?.onlyCodes) && meta.onlyCodes.length > 0;
    const states = { auth: "", profile: "", tkb: "", dkmh: "" };

    if (mode === "done") {
      states.auth = "is-done";
      states.profile = isQuickOnly ? "is-skipped" : "is-done";
      states.tkb = isQuickOnly ? "is-skipped" : "is-done";
      states.dkmh = isTkbOnly ? "is-skipped" : "is-done";
      return states;
    }

    const stage = String(scan?.stage || "").toLowerCase();
    const pct = Math.max(0, Math.min(100, Number(scan?.percent || 0)));
    let idx = 0;
    if (/dkmh|dot|course|search|quick|solve|save|seat/.test(stage)) {
      idx = 3;
    } else if (/tkb|schedule|calendar/.test(stage)) {
      idx = 2;
    } else if (/profile|ctdt|grade|curriculum|app|info/.test(stage)) {
      idx = 1;
    } else if (/login|auth|sso|start|init/.test(stage)) {
      idx = 0;
    } else if (pct >= 65) {
      idx = 3;
    } else if (pct >= 48) {
      idx = 2;
    } else if (pct >= 24) {
      idx = 1;
    } else {
      idx = 0;
    }

    if (isTkbOnly && idx > 2) idx = 2;
    if (isQuickOnly && idx > 0) idx = 3;

    const activeClass = mode === "error" ? "is-error" : "is-active";
    const order = ["auth", "profile", "tkb", "dkmh"];
    order.forEach((key, i) => {
      if (isTkbOnly && key === "dkmh") {
        states[key] = "is-skipped";
      } else if (isQuickOnly && (key === "profile" || key === "tkb")) {
        states[key] = "is-skipped";
      } else if (i < idx) {
        states[key] = "is-done";
      } else if (i === idx) {
        states[key] = activeClass;
      }
    });
    return states;
  }

  function formatScanAuditText(scan) {
    const allowed = Math.max(0, Number(scan?.allowed_requests || 0));
    const blockedCount = Math.max(0, Number(scan?.blocked_requests || 0));
    const blockedUrls = Array.isArray(scan?.blocked_urls) ? scan.blocked_urls.filter(Boolean) : [];
    const blockedPreview =
      blockedCount > 0 && blockedUrls.length
        ? ` (${blockedUrls.slice(0, 2).join(", ")}${blockedUrls.length > 2 ? ` +${blockedUrls.length - 2}` : ""})`
        : "";
    return `Chỉ đọc 100% · ${allowed} yêu cầu cho phép · ${blockedCount} bị chặn${blockedPreview}`;
  }

  function renderScanScreen(mode, scan = null) {
    const screen = $("scanScreen");
    if (!screen) return;

    const prevMode = state.scanScreenMode;
    if (mode !== "done" && state.scanAutoEnterTimer) {
      clearTimeout(state.scanAutoEnterTimer);
      state.scanAutoEnterTimer = null;
    }

    state.scanScreenMode = mode;
    if (mode === "done" && prevMode !== "done") {
      sfx()?.playSuccess();
    } else if (mode === "error" && prevMode !== "error") {
      sfx()?.playError();
    }
    const isVisible = mode !== "hidden";
    document.body.classList.toggle("is-scanning", isVisible);
    screen.hidden = !isVisible;
    if ($("scanBanner")) {
      $("scanBanner").hidden = true;
      $("scanBanner").classList.remove("is-error");
    }

    if (!isVisible) {
      screen.removeAttribute("data-scan-queued");
      if ($("scanScreenQueuePill")) $("scanScreenQueuePill").hidden = true;
      state.scanScreenRenderedName = "";
      updateHeaderStudentGreeting();
      return;
    }

    const incomingName = String(scan?.student_name || "").trim();
    if (incomingName) {
      state.studentName = incomingName;
    }
    const displayName = String(incomingName || state.studentName || "").trim();
    const meta = state.lastScanMeta || {
      tkbOnly: Boolean(state.activeScanTkbOnly),
      onlyCodes: state.activeScanOnlyCodes || [],
    };
    const rawErr = String(scan?.error || "").trim();
    const errCode = String(scan?.code || "").trim();
    const isSessionExpired = rawErr.includes("SESSION_EXPIRED");
    const isQueueFull = errCode === "QUEUE_FULL" || rawErr.includes("QUEUE_FULL");
    if (mode === "error") {
      state.lastScanError = rawErr;
    } else if (mode === "running") {
      state.lastScanError = "";
    }

    screen.dataset.scanState = mode;

    const queuePos = Number(scan?.queue_position) || 0;
    const queueTotal = Number(scan?.queue_total) || 0;
    const queueEta = Number(scan?.queue_eta_seconds) || 0;
    const isQueued = mode === "running" && scan?.stage === "queued" && queuePos > 0;

    if (isQueued) {
      screen.setAttribute("data-scan-queued", "true");
    } else {
      screen.removeAttribute("data-scan-queued");
    }

    // 1. Badge
    const badgeEl = $("scanScreenBadge");
    if (badgeEl) {
      badgeEl.textContent = isQueued
        ? "Đang xếp hàng quét MyBK"
        : mode === "done"
          ? "Hoàn tất đồng bộ"
          : mode === "error"
            ? "Quét MyBK gặp sự cố"
            : "Đang đồng bộ MyBK";
    }

    // Queue position & ETA pill (strict .textContent only)
    const queuePillEl = $("scanScreenQueuePill");
    const queueTextEl = $("scanScreenQueueText");
    if (queuePillEl && queueTextEl) {
      if (isQueued) {
        queueTextEl.textContent =
          "Lượt chờ #" +
          queuePos +
          (queueTotal > 0 ? " / " + queueTotal : "") +
          (queueEta > 0 ? " · Dự kiến ~" + queueEta + " giây" : "");
        queuePillEl.hidden = false;
      } else {
        queuePillEl.hidden = true;
        queueTextEl.textContent = "";
      }
    }

    // 2. Primary Headline (strict .textContent only + smooth 200ms blur crossfade when name arrives)
    const titleEl = $("scanScreenTitle");
    const prefixEl = $("scanScreenTitlePrefix");
    const nameEl = $("scanScreenTitleName");
    const suffixEl = $("scanScreenTitleSuffix");
    if (titleEl && prefixEl && nameEl && suffixEl) {
      const nameJustArrived =
        mode === "running" && displayName && displayName !== state.scanScreenRenderedName;
      if (nameJustArrived) {
        if (state.scanNameBlurTimer) clearTimeout(state.scanNameBlurTimer);
        titleEl.classList.add("is-name-updating");
        state.scanNameBlurTimer = setTimeout(() => {
          titleEl.classList.remove("is-name-updating");
          state.scanNameBlurTimer = null;
        }, 200);
      }
      state.scanScreenRenderedName = displayName;

      if (mode === "done") {
        prefixEl.textContent = displayName ? "Hoàn tất rồi, " : "Quét MyBK hoàn tất!";
        nameEl.textContent = displayName;
        suffixEl.textContent = displayName ? "!" : "";
      } else if (mode === "error") {
        prefixEl.textContent = displayName ? "Rất tiếc, " : "Không thể hoàn tất quét MyBK";
        nameEl.textContent = displayName;
        suffixEl.textContent = displayName ? " — chưa thể hoàn tất" : "";
      } else {
        prefixEl.textContent = displayName ? "Đợi một chút nhé, " : "Đợi một chút nhé…";
        nameEl.textContent = displayName;
        suffixEl.textContent = "";
      }
    }

    // 3. Subtitle (.textContent only)
    const subtitleEl = $("scanScreenSubtitle");
    if (subtitleEl) {
      if (mode === "done") {
        subtitleEl.textContent = meta.tkbOnly
          ? "Thời khóa biểu hiện tại đã sẵn sàng trong BKalendar."
          : Array.isArray(meta.onlyCodes) && meta.onlyCodes.length
            ? "Đã cập nhật sĩ số lớp mở mới nhất từ MyBK."
            : "CTĐT, điểm tích lũy và lớp mở đã sẵn sàng để xếp lịch.";
      } else if (mode === "error") {
        subtitleEl.textContent = isSessionExpired
          ? "Phiên MyBK đã hết hạn — hãy đăng nhập lại để tiếp tục quét."
          : isQueueFull
            ? "Hàng đợi quét MyBK đang đông — hãy chờ vài giây rồi thử lại."
            : "Quá trình đồng bộ tạm dừng. Bạn có thể thử quét lại hoặc quay về màn hình trước.";
      } else {
        subtitleEl.textContent = scan?.message || "Đang kết nối an toàn tới cổng MyBK...";
      }
    }

    // 4. GPU-only progress bar (scaleX, hidden in error state)
    const progWrap = $("scanScreenProgressWrap");
    const progFill = $("scanScreenProgressFill");
    const progPct = $("scanScreenPct");
    const pct = mode === "done" ? 100 : Math.max(0, Math.min(100, Number(scan?.percent || 5)));
    if (progWrap) progWrap.hidden = mode === "error";
    if (progFill) progFill.style.transform = `scaleX(${(pct / 100).toFixed(4)})`;
    if (progPct) progPct.textContent = `${Math.round(pct)}%`;

    // 5. 4-step pipeline tracker
    const stepsWrap = $("scanScreenSteps");
    if (stepsWrap) {
      const stepStates = computeScanStepsState(mode, scan, meta);
      stepsWrap.querySelectorAll(".scan-step[data-scan-step]").forEach((li) => {
        const key = li.dataset.scanStep;
        li.classList.remove("is-active", "is-done", "is-error", "is-skipped");
        if (stepStates[key]) li.classList.add(stepStates[key]);
      });
    }

    // 6. Recessed error callout (strict .textContent only)
    const http5xxMatch = /^HTTP Error (5\d\d)\b/i.exec(rawErr);
    const displayErr = isSessionExpired
      ? "Phiên đăng nhập MyBK đã hết hạn hoặc bị đóng từ cổng trường (SESSION_EXPIRED)."
      : http5xxMatch
        ? `Cổng MyBK ĐKMH vừa trả về lỗi máy chủ tạm thời (HTTP ${http5xxMatch[1]}). Hãy bấm Thử quét lại sau vài giây.`
        : rawErr || "Không thể kết nối tới cổng MyBK. Vui lòng thử lại sau ít giây.";
    const errBox = $("scanScreenErrorBox");
    if (errBox) {
      errBox.hidden = mode !== "error";
      errBox.textContent = mode === "error" ? displayErr : "";
    }

    // 7. Read-only security telemetry strip
    const auditEl = $("scanScreenAudit");
    if (auditEl) {
      auditEl.textContent = formatScanAuditText(scan);
    }

    // 8. Action footer
    if ($("scanScreenDoneActions")) $("scanScreenDoneActions").hidden = mode !== "done";
    if ($("scanScreenErrorActions")) $("scanScreenErrorActions").hidden = mode !== "error";

    if ($("btnScanEnterNow")) {
      $("btnScanEnterNow").textContent = meta.tkbOnly
        ? "Mở BKalendar →"
        : "Xem lịch →";
    }
    if ($("btnScanRetry")) {
      const needsRelogin = isSessionExpired || !state.hasMybkSession || state.publicDemo;
      $("btnScanRetry").textContent = needsRelogin ? "Đăng nhập lại" : "Quét lại";
    }
    if ($("btnScanRetryEdge")) {
      const canUseEdge = Boolean(state.allowInteractiveBrowser) && !state.publicDemo;
      $("btnScanRetryEdge").hidden = mode !== "error" || !canUseEdge;
    }

    updateHeaderStudentGreeting();
  }

  function renderInlineScanBanner(mode, scan = null) {
    const banner = $("scanBanner");
    if (!banner) return;
    if (state.scanScreenMode !== "hidden") {
      renderScanScreen("hidden");
    }
    if (mode === "hidden") {
      banner.hidden = true;
      banner.classList.remove("is-error");
      return;
    }
    banner.hidden = false;
    banner.classList.toggle("is-error", mode === "error");

    const spinner = $("scanSpinner");
    if (spinner) spinner.hidden = mode !== "running";

    const queuePos = Number(scan?.queue_position) || 0;
    const queueTotal = Number(scan?.queue_total) || 0;
    const queueEta = Number(scan?.queue_eta_seconds) || 0;
    const isQueued = mode === "running" && scan?.stage === "queued" && queuePos > 0;

    const msgEl = $("scanMessage");
    if (msgEl) {
      if (mode === "error") {
        msgEl.textContent = String(scan?.error || "Không thể kiểm tra sĩ số từ MyBK.");
      } else if (mode === "done") {
        msgEl.textContent = "Đã cập nhật sĩ số lớp mở mới nhất!";
      } else if (isQueued) {
        const qSuffix =
          (queueTotal > 0 ? `/${queueTotal}` : "") + (queueEta > 0 ? ` · ~${queueEta}s` : "");
        msgEl.textContent = `Lượt chờ #${queuePos}${qSuffix} · ${scan?.message || "Đang xếp hàng..."}`;
      } else {
        msgEl.textContent = String(scan?.message || "Đang kiểm tra nhanh sĩ số từ MyBK...");
      }
    }

    const auditEl = $("scanAuditMeta");
    if (auditEl) {
      auditEl.textContent = formatScanAuditText(scan);
    }

    const pct = mode === "done" ? 100 : Math.max(0, Math.min(100, Number(scan?.percent || 8)));
    const bar = $("scanProgressBar");
    if (bar) bar.style.width = `${Math.round(pct)}%`;
    const pctEl = $("scanPct");
    if (pctEl) pctEl.textContent = `${Math.round(pct)}%`;
  }

  function renderScanProgressUi(mode, scan = null) {
    if (state.scanInlineMode && state.hasWorkspace && state.result) {
      renderInlineScanBanner(mode, scan);
      return;
    }
    renderScanScreen(mode, scan);
  }

  function enterWorkspaceFromScanScreen(wasTkbOnly = false, { alreadyRendered = false } = {}) {
    if (state.scanAutoEnterTimer) {
      clearTimeout(state.scanAutoEnterTimer);
      state.scanAutoEnterTimer = null;
    }
    renderScanScreen("hidden");
    const partialFailed = Array.isArray(state.lastScanPartialFailed)
      ? state.lastScanPartialFailed.filter(Boolean)
      : [];
    state.lastScanPartialFailed = [];
    if (wasTkbOnly) {
      state.stageView = "bkalendar";
      state.mobileTab = "bkalendar";
      state.calExport.source = "current_tkb";
      state.calExport.pasteExpanded = false;
      renderApp();
      applyBkalAutoDefaults(true);
      syncCalendarModalUi();
      showToast("Đã quét xong TKB hiện tại từ MyBK");
      return;
    }
    if (!alreadyRendered) {
      renderApp();
    }
    if (state.hasWorkspace) {
      if (partialFailed.length > 0) {
        showToast(
          `Đã hoàn tất quét · bỏ qua ${partialFailed.length} môn MyBK phản hồi chậm`,
          "warn"
        );
      } else {
        showToast("Quét MyBK hoàn tất");
      }
    }
  }

  function showScanBanner(scan) {
    const mode =
      scan?.status === "error"
        ? "error"
        : scan?.status === "done"
          ? "done"
          : "running";
    renderScanProgressUi(mode, scan);
  }

  function stopScanProgressStream() {
    if (state.scanEventSource) {
      try {
        state.scanEventSource.close();
      } catch {
        // Ignore close errors.
      }
      state.scanEventSource = null;
    }
    if (state.scanPollTimer) {
      clearTimeout(state.scanPollTimer);
      state.scanPollTimer = null;
    }
    state.scanPollInFlight = false;
    state.scanPollErrors = 0;
  }

  async function handleScanStatusUpdate(scan, runToken) {
    if (!scan || typeof scan !== "object") return;
    if (runToken !== state.scanRunToken) return;
    if (scan.student_name) {
      state.studentName = String(scan.student_name).trim();
    }
    if (typeof scan.has_mybk_session === "boolean") {
      state.hasMybkSession = scan.has_mybk_session;
      if (scan.mybk_session_age_seconds !== undefined) {
        state.mybkSessionAgeSeconds = scan.mybk_session_age_seconds;
      }
      applyDeploymentModeUi();
    }

    if (scan.status === "done") {
      if (state.handledDoneScanToken === runToken) return;
      state.handledDoneScanToken = runToken;
      stopScanProgressStream();

      const wasTkbOnly = Boolean(state.activeScanTkbOnly);
      const wasInline = Boolean(state.scanInlineMode);
      const partialFailed = Array.isArray(scan.partial_failed_codes)
        ? scan.partial_failed_codes.filter(Boolean)
        : [];
      state.activeScanOnlyCodes = [];
      state.quickRefreshCodes = [];
      state.activeScanTkbOnly = false;
      state.tkbOnlyScan = false;
      state.scanInlineMode = false;
      state.loginContext = "default";
      state.lastSessionPingAt = Date.now();
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      state.lastScanPartialFailed = partialFailed;

      if (wasInline) {
        renderInlineScanBanner("done", { ...scan, percent: 100 });
        try {
          await refreshState();
          applyBkalAutoDefaults(true);
          renderInlineScanBanner("hidden");
          sfx()?.playSuccess();
          state.lastScanPartialFailed = [];
          if (partialFailed.length > 0) {
            showToast(
              `Đã cập nhật sĩ số · bỏ qua ${partialFailed.length} môn MyBK phản hồi chậm`,
              "warn"
            );
          } else {
            showToast("Đã cập nhật sĩ số mới nhất");
          }
        } catch (err) {
          const msg = err?.message || "Quét xong nhưng không tải được dữ liệu mới từ máy chủ.";
          renderInlineScanBanner("error", { ...scan, status: "error", stage: "error", error: msg });
          showToast(msg, "error");
          setTimeout(() => {
            if (!isScanStreamActive()) renderInlineScanBanner("hidden");
          }, 4500);
        }
        return;
      }

      renderScanScreen("done", { ...scan, percent: 100 });
      try {
        await refreshState();
        applyBkalAutoDefaults(true);
        if (wasTkbOnly) {
          state.stageView = "bkalendar";
          state.mobileTab = "bkalendar";
          state.calExport.source = "current_tkb";
          state.calExport.pasteExpanded = false;
          syncCalendarModalUi();
          await refreshCalendarPreview("current_tkb");
        }
        if (state.scanScreenMode === "done") {
          renderScanScreen("done", {
            ...scan,
            percent: 100,
            student_name: state.studentName || scan.student_name || "",
          });
          state.scanAutoEnterTimer = setTimeout(() => {
            enterWorkspaceFromScanScreen(wasTkbOnly, { alreadyRendered: true });
          }, 260);
        }
      } catch (err) {
        const msg = err?.message || "Quét xong nhưng không tải được dữ liệu mới từ máy chủ.";
        renderScanScreen("error", { ...scan, status: "error", stage: "error", error: msg });
      }
      return;
    }

    if (scan.status === "error") {
      if (state.handledDoneScanToken === runToken) return;
      state.handledDoneScanToken = runToken;
      stopScanProgressStream();

      const wasInline = Boolean(state.scanInlineMode);
      const retryCodes = [...(state.activeScanOnlyCodes || [])];
      const wasTkbOnly = Boolean(state.activeScanTkbOnly);
      state.activeScanOnlyCodes = [];
      state.activeScanTkbOnly = false;
      state.scanInlineMode = false;

      const isExpired = String(scan.error || "").includes("SESSION_EXPIRED");
      if (isExpired) {
        state.hasMybkSession = false;
        state.mybkSessionAgeSeconds = null;
        state.studentName = "";
        state.forceAccountSwitch = true;
        state.loginContext = "session_expired";
        applyDeploymentModeUi();
        if (wasInline) {
          renderInlineScanBanner("hidden");
          handleSessionExpired(retryCodes, wasTkbOnly);
          return;
        }
      }
      if (wasInline) {
        renderInlineScanBanner("error", scan);
        showToast(scan.error || "Không thể kiểm tra sĩ số từ MyBK.", "error");
        setTimeout(() => {
          if (!isScanStreamActive()) renderInlineScanBanner("hidden");
        }, 4500);
        return;
      }
      renderScanScreen("error", scan);
      return;
    }

    if (scan.status === "idle") {
      stopScanProgressStream();
      if (state.scanInlineMode) {
        state.scanInlineMode = false;
        renderInlineScanBanner("hidden");
      } else if (state.scanScreenMode === "running") {
        renderScanScreen("error", {
          ...scan,
          status: "error",
          stage: "error",
          error:
            scan.error ||
            "Phiên quét MyBK đã dừng hoặc hết hạn trước khi hoàn tất. Vui lòng thử quét lại.",
        });
        state.activeScanOnlyCodes = [];
        state.activeScanTkbOnly = false;
      }
      return;
    }

    renderScanProgressUi("running", scan);
  }

  function scheduleScanFallbackPoll(runToken, delayMs) {
    if (runToken !== state.scanRunToken || state.handledDoneScanToken === runToken) return;
    if (state.scanEventSource) return;
    if (state.scanPollTimer) clearTimeout(state.scanPollTimer);
    state.scanPollTimer = setTimeout(async () => {
      state.scanPollTimer = null;
      if (runToken !== state.scanRunToken || state.handledDoneScanToken === runToken) return;
      if (state.scanPollInFlight) return;
      state.scanPollInFlight = true;
      let nextDelay = 450;
      let shouldContinue = false;
      try {
        const scan = await apiGet("/api/scan/status");
        state.scanPollErrors = 0;
        const st = String(scan?.status || "");
        nextDelay = scan?.stage === "queued" ? 1000 : 450;
        shouldContinue = st === "running" || st === "queued";
        await handleScanStatusUpdate(scan, runToken);
      } catch (err) {
        state.scanPollErrors += 1;
        if (state.scanPollErrors <= 3) {
          shouldContinue = true;
          nextDelay = 500 * state.scanPollErrors;
        } else {
          await handleScanStatusUpdate(
            {
              status: "error",
              stage: "error",
              error: err?.message || "Mất kết nối tới máy chủ khi đang đồng bộ MyBK.",
              allowed_requests: 0,
              blocked_requests: 0,
              blocked_urls: [],
            },
            runToken
          );
        }
      } finally {
        state.scanPollInFlight = false;
        if (
          shouldContinue &&
          runToken === state.scanRunToken &&
          state.handledDoneScanToken !== runToken &&
          !state.scanEventSource
        ) {
          scheduleScanFallbackPoll(runToken, nextDelay);
        }
      }
    }, Math.max(0, Number(delayMs) || 0));
  }

  function startScanProgressStream(runToken = state.scanRunToken) {
    stopScanProgressStream();
    if (typeof EventSource === "function") {
      try {
        const es = new EventSource("/api/scan/events");
        state.scanEventSource = es;
        const onPayload = (evt) => {
          if (runToken !== state.scanRunToken || state.handledDoneScanToken === runToken) {
            stopScanProgressStream();
            return;
          }
          try {
            const parsed = JSON.parse(evt.data);
            const scan = parsed?.scan && typeof parsed.scan === "object" ? parsed.scan : parsed;
            state.scanPollErrors = 0;
            Promise.resolve(handleScanStatusUpdate(scan, runToken)).catch((err) => {
              const msg = err?.message || "Lỗi cập nhật tiến trình quét MyBK.";
              if (state.scanInlineMode) {
                renderInlineScanBanner("error", { status: "error", stage: "error", error: msg });
                showToast(msg, "error");
              } else if (state.scanScreenMode !== "hidden") {
                renderScanScreen("error", { status: "error", stage: "error", error: msg });
              }
            });
          } catch {
            // Ignore malformed keep-alive or partial SSE frames.
          }
        };
        es.addEventListener("status", onPayload);
        es.addEventListener("message", onPayload);
        es.onerror = () => {
          if (state.scanEventSource === es) {
            try {
              es.close();
            } catch {
              // Ignore close errors.
            }
            state.scanEventSource = null;
          }
          if (runToken === state.scanRunToken && state.handledDoneScanToken !== runToken) {
            scheduleScanFallbackPoll(runToken, 250);
          }
        };
        return;
      } catch {
        state.scanEventSource = null;
      }
    }
    scheduleScanFallbackPoll(runToken, 250);
  }

  function startScanPolling() {
    state.scanRunToken += 1;
    startScanProgressStream(state.scanRunToken);
  }

  /* ---- Accessible Modals & Drawer ---- */
  function getFocusable(container) {
    return Array.from(
      container.querySelectorAll(
        'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'
      )
    ).filter(
      (el) =>
        el.offsetParent !== null &&
        el.getAttribute("tabindex") !== "-1" &&
        el.getAttribute("aria-hidden") !== "true" &&
        !el.closest('[hidden], [aria-hidden="true"]')
    );
  }

  function openModal(modalEl, triggerEl, initialFocusEl) {
    closeThemePopover(false);
    closeUpdatesPopover();
    closeInlineHelpPopover();
    if (state.activeModal && state.activeModal !== modalEl) {
      closeModal(state.activeModal, false);
    }
    state.modalTrigger = triggerEl || document.activeElement;
    state.activeModal = modalEl;
    modalEl.hidden = false;
    document.body.classList.add("has-open-modal");
    const focusTarget = initialFocusEl || getFocusable(modalEl)[0];
    if (focusTarget) focusTarget.focus();
  }

  function closeRubricPopover() {
    if ($("rubricPopover")) $("rubricPopover").hidden = true;
    $("btnRubric")?.setAttribute("aria-expanded", "false");
  }

  function closeModal(modalEl, restoreFocus = true) {
    if (!modalEl || modalEl.hidden) return;
    modalEl.hidden = true;
    closeInlineHelpPopover();
    if (modalEl === $("settingsDrawer")) {
      closeRubricPopover();
    }
    if (modalEl === $("radarModal")) {
      if (typeof closeRadarSuggest === "function") closeRadarSuggest();
      if (typeof syncRadarTimersAndSse === "function") syncRadarTimersAndSse();
    }
    if (modalEl === $("loginModal")) {
      $("inpMybkPass").value = "";
      resetPassVisibility("btnToggleMybkPass", "inpMybkPass");
      if ($("loginUserHint")) {
        $("loginUserHint").hidden = true;
        $("loginUserHint").textContent = "";
      }
      state.forceAccountSwitch = false;
      state.loginContext = "default";
      state.quickRefreshCodes = [];
      state.tkbOnlyScan = false;
      if ($("quickRefreshBanner")) $("quickRefreshBanner").hidden = true;
      if ($("loginContextBanner")) $("loginContextBanner").hidden = true;
    }
    if (modalEl === $("shareScheduleModal")) {
      if (state.shareModal.openedFromHash || extractShareCodeFromUrl()) {
        clearShareHashFromUrl();
        state.shareModal.openedFromHash = false;
      }
    }
    if (modalEl === $("tctdPickerModal")) {
      if (state.tctdModal.debounceTimer) {
        clearTimeout(state.tctdModal.debounceTimer);
        state.tctdModal.debounceTimer = null;
      }
    }
    if (state.activeModal === modalEl) state.activeModal = null;
    if (!state.activeModal) {
      document.body.classList.remove("has-open-modal");
    }
    if (restoreFocus && state.modalTrigger && typeof state.modalTrigger.focus === "function") {
      state.modalTrigger.focus();
      state.modalTrigger = null;
    }
  }

  function stepSelectedPlan(delta) {
    const clusters = state.result?.clusters || [];
    if (!clusters.length) return;
    closeVariantPopover();
    const idx = clusters.findIndex((c) => c.rank === state.selectedRank);
    const nextIdx = Math.max(0, Math.min(clusters.length - 1, (idx < 0 ? 0 : idx) + delta));
    const nextRank = clusters[nextIdx].rank;
    const changed = nextRank !== state.selectedRank;
    state.selectedRank = nextRank;
    renderPlansRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: true });
    if (changed) pulsePlanRank();
    syncUrlHash();
    document.querySelector(`[data-select-rank="${state.selectedRank}"]`)?.scrollIntoView({ block: "nearest" });
  }

  function resetToDefaultFilter() {
    const defaultPrefs = getDefaultPrefixes();
    const d1Credits = Number(state.result?.summary?.d1_credits || 0);
    const defaultMaxTc = Math.min(30, Math.max(18, Number.isFinite(d1Credits) ? d1Credits : 18));
    applyFilterToControls({
      focus_track: getDefaultFocusTrack(),
      rank_mode: "balanced",
      min_credits: 14,
      max_credits: defaultMaxTc,
      allowed_prefixes: defaultPrefs,
      max_workload: DEFAULT_MAX_WORKLOAD,
      max_d1_edits: 2,
      min_gap_periods: 2,
      exclude_projects: true,
      tier2_mode: DEFAULT_TIER2_MODE,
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
      enforce_dhnb_japanese_groups: true,
      zero_credit_mode: "auto",
      zero_credit_buckets: [],
      forbid_same_day_switch: false,
      pinned_codes: [],
      excluded_codes: [],
      force_include_codes: [],
      locked_groups: {},
      blocked_sections: [],
      anchor_plan_courses: [],
      anchor_mode: "none",
      friend_targets: [],
      friend_match_mode: "off",
    });
    runSolve();
  }

  function closeThemePopover(restoreFocus = false) {
    const pop = $("themePopover");
    const btn = $("btnThemeToggle");
    if (!pop || pop.hidden) return;
    pop.hidden = true;
    btn?.setAttribute("aria-expanded", "false");
    if (restoreFocus) btn?.focus();
  }

  function openThemePopover(focusActive = false) {
    const pop = $("themePopover");
    const btn = $("btnThemeToggle");
    if (!pop || !btn) return;
    if ($("profilePopover") && !$("profilePopover").hidden) {
      $("profilePopover").hidden = true;
      $("btnProfile")?.setAttribute("aria-expanded", "false");
    }
    if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
      $("mybkMonitorPopover").hidden = true;
      $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
    }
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
    if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
      $("stepsMorePopover").hidden = true;
      $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
    }
    if ($("rubricPopover") && !$("rubricPopover").hidden) {
      closeRubricPopover();
    }
    if ($("variantPopover") && !$("variantPopover").hidden) {
      closeVariantPopover();
    }
    if ($("slotContextMenu") && !$("slotContextMenu").hidden) {
      closeSlotContextMenu();
    }
    if ($("coursePopover") && !$("coursePopover").hidden) {
      closeCoursePopover();
    }
    if ($("updatesPopover") && !$("updatesPopover").hidden) {
      closeUpdatesPopover();
    }
    if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
      closeInlineHelpPopover();
    }
    pop.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    syncSfxToggleUi();
    syncCustomStudioUi();
    const isCustom = getActiveThemeId() === CUSTOM_THEME_ID;
    setThemePopoverTab(isCustom ? "custom" : "presets", false);
    if (focusActive) {
      if (isCustom) {
        $("tabThemeCustom")?.focus();
      } else {
        const activeOpt =
          pop.querySelector('#themeRadioGroup [role="radio"][aria-checked="true"]') ||
          pop.querySelector('#themeRadioGroup [role="radio"]');
        activeOpt?.focus();
      }
    }
  }


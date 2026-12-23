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
          if (curPlan !== getSelectedPlan()) {
            closeCoursePopover(true);
            showToast("Phương án đã đổi. Hãy chọn lại môn.");
            return;
          }
          planRepair.choose(slot.code, slot.group, anchorEl, nextGrp);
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
        if (!busyBlock || !canAddCustomBlocks(1)) return;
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

    const previewBtn = curPlan?.selection_id && slot.group
      ? `<button type="button" class="btn btn-secondary btn-sm" data-repair-choose aria-haspopup="dialog">Xem thử đổi nhóm</button>`
      : "";
    const seatLossFooterBtn = slot.group
      ? `<button type="button" class="btn btn-secondary btn-sm cp-btn-seatloss" id="cpBtnSeatLoss" title="Xem các nhóm thay thế cho ${escapeHtml(slot.group)}">Hết chỗ</button>`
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
        ${previewBtn}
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
        ${previewBtn}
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
    $("cpActions").querySelector("[data-repair-choose]")?.addEventListener("click", () => {
      if (curPlan !== getSelectedPlan()) {
        closeCoursePopover(true);
        showToast("Phương án đã đổi. Hãy chọn lại môn.");
        return;
      }
      closeCoursePopover(true);
      planRepair.choose(slot.code, slot.group, anchorEl);
    });
    $("cpBtnSeatLoss")?.addEventListener("click", () => {
      previewSeatLoss(slot.code, anchorEl);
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

  /* ---- Read-only seat rescue and group previews for the selected timetable ---- */
  function syncPlanRepair(plan) {
    return planRepair.sync(plan);
  }

  function previewSeatLoss(code, origin) {
    planRepair.rescue(code, origin);
  }

  const planRepair = (() => {
    const notice = $("repairNotice");
    const dialog = $("repairDialog");
    const grid = $("timetableGrid");
    const goals = { keep: "Ít đổi nhóm nhất", days: "Ưu tiên giữ ngày học", score: "Điểm cao nhất" };
    let current = null;
    let view = null;
    let drag = null;

    notice.innerHTML = `<span></span>
      <button type="button" class="btn btn-secondary btn-sm" data-repair-open aria-haspopup="dialog">Xem phương án</button>`;
    const noticeStatus = notice.querySelector("span");
    dialog.innerHTML = `<header class="repair-head"><h2 id="repairTitle" tabindex="-1"></h2>
      <button type="button" class="btn btn-secondary btn-sm" data-repair-cancel>Đóng</button></header>
      <div class="repair-body" aria-live="polite"></div>`;
    const title = dialog.querySelector("h2");
    const body = dialog.querySelector(".repair-body");
    const status = (text) => `<div class="repair-status">${escapeHtml(text)}</div>`;
    const staleText = "Lịch hoặc sĩ số đã thay đổi. Đóng và xem lại phương án.";

    function checkedSteps(plan) {
      const checks = readStepChecks(plan);
      return Object.values(checks).some(Boolean)
        ? getOrderedPlanSteps(plan).filter(({ actionKey }) => actionKey && checks[actionKey])
        : [];
    }

    function carryChecks(source, chosen) {
      // Action indexes can move when the solver reorders steps. Carry exact transitions only.
      const identity = (st) => JSON.stringify([st.code, st.action, st.from_group, st.to_group]);
      const done = new Set(checkedSteps(source).map(({ st }) => identity(st)));
      const checks = {};
      if (done.size) {
        for (const { actionKey, st } of getOrderedPlanSteps(chosen)) {
          if (actionKey && done.has(identity(st))) checks[actionKey] = true;
        }
      }
      writeStepChecks(chosen, checks);
    }

    function contextFor(plan) {
      if (!plan?.selection_id) return null;
      const protectedCodes = [...new Set(checkedSteps(plan).map(({ st }) => st.code))].sort();
      const held = new Set(protectedCodes);
      const snapshotFull = new Set();
      for (const rows of Object.values(plan.day_schedule || {})) {
        for (const row of rows) {
          if (row.role === "d1_keep") held.add(row.code);
          if (row.capacity === 0 || (row.capacity != null && row.registered != null &&
              Number(row.registered) >= Number(row.capacity))) snapshotFull.add(row.code);
        }
      }
      for (const st of plan.steps || []) {
        if (st.action && mapStepToTampermonkeyAction(st.action) === "keep_d1") held.add(st.code);
      }
      const radar = getPlanSeatSnapshot();
      const missing = [];
      const unavailable = [];
      for (const course of extractPlanCourseGroupsList(plan)) {
        const { code, group } = course;
        const live = radar?.live_seats?.[code];
        const fullGroups = live?.full_groups ?? radar?.plan_full_groups?.[code];
        const full = new Set(fullGroups || []);
        let known = Array.isArray(fullGroups);
        if (!known) {
          for (const section of live?.sections || []) {
            if (section.is_full) full.add(section.group);
            if (section.group === group && typeof section.is_full === "boolean") known = true;
          }
        }
        if (!known && snapshotFull.has(code)) full.add(group);
        if (full.size) unavailable.push([code, [...full].sort()]);
        if (group && full.has(group) && !held.has(code)) missing.push(course);
      }
      const epoch = state.workspaceEpoch;
      const seq = state.solveSeq;
      const key = JSON.stringify([epoch, seq, plan.rank, plan.selection_id, protectedCodes, unavailable]);
      return { plan, epoch, seq, key, protectedCodes, missing, auto: null };
    }

    function isCurrent(ctx) {
      return ctx === current && state.hasWorkspace && ctx.epoch === state.workspaceEpoch &&
        ctx.seq === state.solveSeq && getSelectedPlan() === ctx.plan;
    }

    async function request(ctx, code, group) {
      try {
        const { options } = await apiPost("/api/plan/repair", {
          rank: ctx.plan.rank, selection_id: ctx.plan.selection_id, code, target_group: group,
          protected_codes: ctx.protectedCodes,
        });
        if (!Array.isArray(options)) throw new Error("Chưa nhận được danh sách phương án.");
        return { options };
      } catch (err) {
        return { error: err.status === 409 ? "Bản xem trước đã cũ. Hãy xem lại lịch." : `Chưa thể xem trước: ${err.message}` };
      }
    }

    function drawNotice(ctx, result) {
      const lost = ctx.missing.map(({ code, group }) => `${code} · ${group}`).join("; ");
      const label = !result ? "Đang tìm nhóm thay thế…" : result.error ? "Chưa thể xem trước" :
        result.options.length ? `${result.options.length} phương án thay thế` : "Chưa có nhóm thay thế";
      notice.hidden = false;
      noticeStatus.textContent = `Hết chỗ: ${lost} · ${label}`;
    }

    function startAuto(ctx) {
      drawNotice(ctx, null);
      ctx.auto = request(ctx, ctx.missing[0].code, "").then((result) => {
        if (isCurrent(ctx)) drawNotice(ctx, result);
        return result;
      });
    }

    function sync(plan) {
      const next = contextFor(plan);
      if (current?.key === next?.key && current?.plan === next?.plan) return current;
      current = next;
      endDrag();
      if (dialog.open && view?.ctx !== next) {
        if (!next) dialog.close();
        else {
          body.innerHTML = status(staleText);
          title.focus();
        }
      }
      if (next?.missing.length) startAuto(next);
      else notice.hidden = true;
      return next;
    }

    function open(ctx, code, origin, label) {
      view = { ctx, code, origin, group: "", options: [], applying: false };
      title.textContent = `${label} · ${code}`;
      body.replaceChildren();
      if (!dialog.open) dialog.showModal();
      title.focus();
      return view;
    }

    function active(v) {
      return view === v && dialog.open && isCurrent(v.ctx);
    }

    const daysText = (days) => days.map((day) => day === 8 ? "CN" : `T${day}`).join(", ") || "—";
    const deltaText = (n) => n > 0 ? `+${n}` : String(n);

    function optionHtml(option, i, plan) {
      const before = plan.tuition;
      const after = option.tuition;
      const exact = before?.status === "estimated" && after?.status === "estimated";
      const delta = exact ? after.upper_bound - before.upper_bound : null;
      const difference = exact ? ` (${delta > 0 ? "+" : ""}${dong(delta)})` : "";
      const r = option.repair;
      const labels = r.goals.map((goal) => goals[goal]).filter(Boolean).join(" · ");
      const changes = r.changes.map((change) =>
        `<li><strong>${escapeHtml(change.code)}</strong> <span class="mono">${escapeHtml(change.from_group)} → ${escapeHtml(change.to_group)}</span></li>`
      ).join("");
      return `<section class="repair-option"><h3>${escapeHtml(labels)}</h3>
        <ul class="repair-changes">${changes}</ul>
        <dl class="repair-metrics">
          <dt>Ngày học</dt><dd>${escapeHtml(daysText(r.before_days))} → ${escapeHtml(daysText(r.after_days))}</dd>
          <dt>Điểm lịch</dt><dd>${Number(plan.rubric_score)} → ${Number(option.rubric_score)} (${escapeHtml(deltaText(r.score_delta))})</dd>
          <dt>Tiết chờ</dt><dd>${Number(plan.idle_periods)} → ${Number(option.idle_periods)} (${escapeHtml(deltaText(r.idle_delta))})</dd>
          <dt>Tín chỉ</dt><dd>${Number(option.total_credits)} TC</dd>
          ${state.result?.term_policy?.kind === "summer" ? `<dt class="summer-fee">Học phí dự kiến</dt><dd class="summer-fee num">${escapeHtml(tuitionLabel(before))} → ${escapeHtml(tuitionLabel(after) + difference)}</dd>` : ""}
        </dl><button type="button" class="btn btn-primary btn-sm" data-repair-apply="${i}"
          aria-label="Áp dụng: ${escapeHtml(labels)}">Áp dụng vào lịch</button></section>`;
    }

    async function preview(v, group) {
      v.group = group;
      v.options = [];
      title.textContent = group ? `Xem thử ${v.code} → ${group}` : `Phương án thay thế · ${v.code}`;
      body.innerHTML = status("Đang so sánh với lịch hiện tại…");
      title.focus();
      const result = await (!group && v.auto ? v.ctx.auto : request(v.ctx, v.code, group));
      if (!active(v)) return;
      if (result.error) {
        body.innerHTML = status(result.error) + retryButton();
        return;
      }
      v.options = result.options;
      const backup = !group ? `<button type="button" class="btn btn-secondary btn-sm" data-repair-backup>Xếp lại cả danh sách môn với Phương án B</button>` : "";
      body.innerHTML = (v.options.length
        ? status("Chỉ xem trước · Chưa đổi lịch") +
          v.options.map((option, i) => optionHtml(option, i, v.ctx.plan)).join("")
        : status("Chưa tìm được nhóm phù hợp. Lịch vẫn giữ nguyên.")) + backup;
    }

    function retryButton() {
      return `<button type="button" class="btn btn-secondary btn-sm" data-repair-retry>Xem lại phương án</button>`;
    }

    async function apply(v, option) {
      sync(getSelectedPlan());
      if (!active(v) || v.applying || !option?.selection_id) return;
      if (state.isSolving || state.solveDebounceTimer) {
        body.innerHTML = status("Đang xếp lại lịch. Chờ lịch mới rồi xem trước lại.");
        return;
      }
      v.applying = true;
      body.innerHTML = status("Đang kiểm tra phương án…");
      title.focus();
      try {
        const { plan } = await apiPost("/api/plan/repair/apply", { rank: option.rank, selection_id: option.selection_id });
        sync(getSelectedPlan());
        if (!active(v)) return;
        if (state.isSolving || state.solveDebounceTimer) {
          body.innerHTML = status("Đang xếp lại lịch. Lịch chưa thay đổi.");
          return;
        }
        if (!plan?.selection_id || plan.rank !== v.ctx.plan.rank || !plan.repair) {
          throw new Error("Không nhận được lịch đã chỉnh.");
        }
        carryChecks(v.ctx.plan, plan);
        dialog.close();
        activatePlanVariant(plan.rank, plan);
        showToast(`Đã áp dụng cách đổi nhóm cho ${v.code}`);
      } catch (err) {
        if (!active(v)) return;
        const msg = err.status === 409 ? "Phương án đã cũ. Lịch chưa thay đổi." : `Chưa thể áp dụng: ${err.message}`;
        v.options = [];
        if (v.auto && err.status === 409) {
          const result = { error: msg };
          v.ctx.auto = Promise.resolve(result);
          drawNotice(v.ctx, result);
        }
        body.innerHTML = status(msg) + retryButton();
      } finally {
        v.applying = false;
      }
    }

    function alternatives(code, group) {
      return (state.result?.course_sections?.[code] || []).filter((section) =>
        section.group && section.group !== group
      );
    }

    function groupList(v, sections) {
      if (v.ctx.protectedCodes.includes(v.code)) {
        body.innerHTML = status("Môn này đã đánh dấu xong trong Trợ lý ĐKMH. Lịch vẫn giữ nguyên.");
        return;
      }
      if (!sections.length) {
        body.innerHTML = status("Không có nhóm khác để xem thử.");
        return;
      }
      body.innerHTML = sections.map((s) => {
        const schedule = [s.day_labels, s.periods_label, formatSectionCompactWeeks(s), s.room].filter(Boolean).join(" · ");
        return `<button type="button" class="repair-group" data-repair-group="${escapeHtml(s.group)}">
          <strong>${escapeHtml(s.group)}</strong><span>${escapeHtml(schedule || "Chưa xếp tiết")}</span></button>`;
      }).join("");
    }

    function choose(code, group, origin, targetGroup = "") {
      const ctx = sync(getSelectedPlan());
      if (!ctx) return;
      const v = open(ctx, code, origin, "Chọn nhóm để xem thử");
      if (targetGroup) {
        preview(v, targetGroup);
        return;
      }
      groupList(v, alternatives(code, group));
    }

    function rescue(code, origin) {
      const ctx = sync(getSelectedPlan());
      if (!ctx) return;
      const lost = extractPlanCourseGroupsList(ctx.plan).find((row) => row.code === code);
      if (!lost?.group) return;
      closeCoursePopover();
      const v = open(ctx, code, origin, "Phương án thay thế");
      if (ctx.protectedCodes.includes(code)) {
        body.innerHTML = status("Môn này đã đánh dấu xong. Bỏ dấu trong Trợ lý ĐKMH nếu bạn chưa đăng ký được.");
        return;
      }
      v.lost = lost;
      v.auto = ctx.missing[0]?.code === code;
      preview(v, "");
    }

    notice.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-repair-open]");
      if (trigger && current?.missing.length) rescue(current.missing[0].code, trigger);
    });
    dialog.addEventListener("close", () => {
      if (dialog.open || !view) return;
      const { origin, code } = view;
      view = null;
      if (origin?.isConnected && origin.getClientRects().length) origin.focus();
      else {
        const selector = `[data-course-code="${CSS.escape(code)}"]`;
        const button = [...document.querySelectorAll(`#timetableGrid ${selector}, #mobileAgendaList ${selector}`)]
          .find((el) => el.getClientRects().length);
        button?.focus();
      }
    });
    dialog.addEventListener("click", (event) => {
      const btn = event.target.closest("button");
      if (!btn) return;
      if (btn.hasAttribute("data-repair-cancel")) { dialog.close(); return; }
      const v = view;
      sync(getSelectedPlan());
      if (!v || !active(v) || v.applying) return;
      if (btn.hasAttribute("data-repair-group")) preview(v, btn.dataset.repairGroup);
      else if (btn.hasAttribute("data-repair-apply")) apply(v, v.options[Number(btn.dataset.repairApply)]);
      else if (btn.hasAttribute("data-repair-retry")) {
        if (v.auto) startAuto(v.ctx);
        preview(v, v.group);
      } else if (btn.hasAttribute("data-repair-backup")) {
        const lost = v.lost;
        dialog.close();
        runSeatLossBackup(lost.code, lost.group, lost.name);
      }
    });

    function endDrag() {
      if (!drag) return;
      for (const cell of drag.targets.keys()) cell.classList.remove("repair-drop-target", "repair-drop-over");
      drag = null;
    }

    grid.addEventListener("dragstart", (event) => {
      const origin = event.target.closest(".slot-block[draggable=true][data-course-code]");
      if (!origin || !event.dataTransfer) return;
      const ctx = sync(getSelectedPlan());
      if (!ctx) { event.preventDefault(); return; }
      const { code, group } = JSON.parse(origin.dataset.slot);
      if (ctx.protectedCodes.includes(code)) {
        event.preventDefault();
        showToast("Môn này đã đánh dấu xong trong Trợ lý ĐKMH.");
        return;
      }
      closeCoursePopover();
      closeSlotContextMenu();
      const sections = alternatives(code, group);
      const targets = new Map();
      for (const cell of grid.querySelectorAll("td[data-day][data-period]")) {
        const day = Number(cell.dataset.day);
        const start = Number(cell.dataset.period);
        const end = start + cell.rowSpan - 1;
        const matches = sections.filter((s) => s.slots?.some((slot) =>
          Number(slot.day) === day && Number(slot.start) <= end && Number(slot.end) >= start
        ));
        if (matches.length) {
          targets.set(cell, matches);
          cell.classList.add("repair-drop-target");
        }
      }
      if (!targets.size) {
        event.preventDefault();
        showToast(sections.length ? "Không có ô phù hợp trên lưới. Bấm vào môn để chọn nhóm." : "Môn này không có nhóm khác.");
        return;
      }
      drag = { ctx, code, origin, targets, over: null };
      event.dataTransfer.effectAllowed = "copy";
      event.dataTransfer.setData("text/plain", code);
    });
    grid.addEventListener("dragover", (event) => {
      if (!drag) return;
      const cell = event.target.closest("td[data-day][data-period]");
      const over = drag.targets.has(cell) ? cell : null;
      if (drag.over !== over) {
        drag.over?.classList.remove("repair-drop-over");
        over?.classList.add("repair-drop-over");
        drag.over = over;
      }
      if (over) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
      }
    });
    grid.addEventListener("drop", (event) => {
      if (!drag) return;
      event.preventDefault();
      const { ctx, code, origin, targets } = drag;
      const cell = event.target.closest("td[data-day][data-period]");
      const matches = targets.get(cell);
      endDrag();
      if (!matches || !isCurrent(ctx)) return;
      const v = open(ctx, code, origin, "Chọn nhóm ở khung giờ này");
      if (matches.length === 1) preview(v, matches[0].group);
      else groupList(v, matches);
    });
    grid.addEventListener("dragend", endDrag);
    window.addEventListener("storage", (event) => {
      const plan = getSelectedPlan();
      if (plan && (!event.key || event.key === stepStorageKey(plan))) sync(plan);
    });
    return { sync, choose, rescue };
  })();

  /* ---- API Flows ---- */
  function resetLoginModalTransientState({ keepAccountSwitch = false } = {}) {
    if (!keepAccountSwitch) state.forceAccountSwitch = false;
    state.loginContext = "default";
    state.quickRefreshCodes = [];
    state.quickRefreshDotHint = "";
    state.tkbOnlyScan = false;
    if ($("inpDotHint")) $("inpDotHint").value = "";
    if ($("quickRefreshBanner")) $("quickRefreshBanner").hidden = true;
    if ($("loginFormError")) $("loginFormError").hidden = true;
  }

  function resolveLoginModalDotHint() {
    return (
      String($("inpDotHint")?.value || "").trim() ||
      (state.quickRefreshCodes.length ? state.quickRefreshDotHint || "" : "")
    );
  }

  function resetWorkspaceTransientUiState() {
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
    if (state.examSchedule && typeof resetExamSchedule === "function") resetExamSchedule();
  }

  function handleSessionExpired(onlyCodes = [], tkbOnly = false) {
    const retryCodes = Array.isArray(onlyCodes) ? [...onlyCodes] : [];
    const loginModal = $("loginModal");
    const alreadyOpenForExpiry =
      Boolean(loginModal && !loginModal.hidden && state.loginContext === "session_expired");
    state.hasMybkSession = false;
    if (state.examSchedule) resetExamSchedule();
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
      state.quickRefreshDotHint = "";
      const bannerEl = $("quickRefreshBanner");
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.textContent = "Chỉ quét TKB kỳ này cho BKalendar sau khi đăng nhập.";
      }
    } else if (retryCodes.length) {
      state.tkbOnlyScan = false;
      state.quickRefreshCodes = retryCodes;
      state.quickRefreshDotHint = state.workspaceMeta?.dot_dk_name || "";
      const bannerEl = $("quickRefreshBanner");
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.textContent = `Tự quét lại sĩ số cho ${retryCodes.length} môn sau khi đăng nhập.`;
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
      if (!state.hasMybkSession && state.examSchedule) resetExamSchedule();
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
      if (!state.hasMybkSession && state.examSchedule) resetExamSchedule();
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
    if (data.workspace_meta !== undefined || data.has_workspace === false) {
      state.workspaceMeta = rawMeta;
      if (typeof syncCampusScene === "function") syncCampusScene(rawMeta?.campus_scene);
    }
    if (data.is_demo !== undefined) {
      state.isDemoWorkspace = Boolean(data.is_demo);
    } else if (rawMeta) {
      const srcMode = String(rawMeta?.source_mode || rawMeta?.scan_audit?.source_mode || "").toLowerCase();
      state.isDemoWorkspace = srcMode === "demo" || srcMode.startsWith("catalog_demo:");
    }
    applyPlannerSnapshot(data, true);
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
        if (state.examSchedule) resetExamSchedule();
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
      notifyShareDialogClosed();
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
    if (state.result?.planning_state === "demand" && state.result.demand_plans.length) {
      state.demandIndex = Math.min(state.result.demand_plans.length - 1, Math.max(0, state.demandIndex + delta));
      renderPlansRail();
      renderSelectedPlanStage();
      return;
    }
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
    const policy = plannerTermPolicy();
    applyFilterToControls({
      focus_track: getDefaultFocusTrack(),
      rank_mode: "balanced",
      min_credits: policy.default_min_credits,
      max_credits: resetCreditMaximum(policy),
      budget_vnd: null,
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

  let themeOpener = null;

  function closeThemePopover(restoreFocus = false) {
    const pop = $("themePopover");
    const btn = $("btnThemeToggle");
    if (!pop || pop.hidden) return;
    const restoreTarget = themeOpener || btn;
    pop.hidden = true;
    pop.removeAttribute("aria-modal");
    btn?.setAttribute("aria-expanded", "false");
    themeOpener?.setAttribute("aria-expanded", "false");
    if (restoreFocus) restoreTarget?.focus();
    themeOpener = null;
  }

  function openThemePopover(focusActive = false, opener = null) {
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
    themeOpener = opener || document.activeElement || btn;
    themeOpener?.setAttribute("aria-expanded", "true");
    pop.hidden = false;
    pop.setAttribute("aria-modal", "true");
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

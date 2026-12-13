  /* ========================================================================
     Interactive Custom Timetable Blocks, Slot Context Menu & DKMH Slot Picker
     ======================================================================== */
  const CUSTOM_BLOCK_COLORS = new Set(["violet", "emerald", "amber", "rose", "cobalt", "slate"]);
  const MAX_CUSTOM_BLOCKS = 60;

  function canAddCustomBlocks(count, errorEl = null) {
    if (state.customBlocks.length + count <= MAX_CUSTOM_BLOCKS) return true;
    const message = `Tối đa ${MAX_CUSTOM_BLOCKS} khối lịch riêng. Hãy xóa bớt trước khi tiếp tục.`;
    if (errorEl) {
      errorEl.hidden = false;
      errorEl.textContent = message;
    } else {
      showToast(message, "error");
    }
    return false;
  }

  function generateCustomBlockId() {
    return `cb_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
  }

  function sanitizeCustomBlock(raw) {
    if (!raw || typeof raw !== "object") return null;
    const title = String(raw.title || "").trim().slice(0, 120);
    if (!title) return null;
    const day = Math.max(2, Math.min(8, Math.round(Number(raw.day) || 2)));
    const startPeriod = Math.max(1, Math.min(16, Math.round(Number(raw.start_period) || 2)));
    const endPeriod = Math.max(startPeriod, Math.min(16, Math.round(Number(raw.end_period) || startPeriod)));
    const rawColor = String(raw.color || "violet").trim().toLowerCase();
    const color = CUSTOM_BLOCK_COLORS.has(rawColor) ? rawColor : "violet";
    const kind = raw.kind === "busy" ? "busy" : "custom";
    const weeks = normalizeSlotWeekList(raw);
    return {
      id: String(raw.id || generateCustomBlockId()).trim().slice(0, 64),
      title,
      code: String(raw.code || "").trim().slice(0, 24),
      room: String(raw.room || "").trim().slice(0, 80),
      note: String(raw.note || "").trim().slice(0, 300),
      day,
      start_period: startPeriod,
      end_period: endPeriod,
      weeks,
      color,
      kind,
      avoid_conflict: Boolean(raw.avoid_conflict),
      include_in_calendar: Boolean(raw.include_in_calendar),
    };
  }

  function loadCustomBlocks() {
    try {
      const raw = localStorage.getItem(CUSTOM_BLOCKS_STORAGE_KEY);
      if (!raw) return [];
      const arr = JSON.parse(raw);
      if (!Array.isArray(arr)) return [];
      return arr.map(sanitizeCustomBlock).filter(Boolean);
    } catch {
      return [];
    }
  }

  function saveCustomBlocks() {
    try {
      localStorage.setItem(
        CUSTOM_BLOCKS_STORAGE_KEY,
        JSON.stringify(state.customBlocks)
      );
    } catch {
      // Ignore storage quota/private mode errors.
    }
    notifyShareSourceChanged();
  }

  function getCustomBusySlotsPayload() {
    return (state.customBlocks || [])
      .filter((b) => Boolean(b.avoid_conflict))
      .map((b) => {
        const weeks = normalizeSlotWeekList(b);
        return weeks.length
          ? {
              day: Number(b.day),
              start_period: Number(b.start_period),
              end_period: Number(b.end_period),
              weeks,
            }
          : {
              day: Number(b.day),
              start_period: Number(b.start_period),
              end_period: Number(b.end_period),
            };
      });
  }

  function getCustomCalendarBlocksPayload() {
    return (state.customBlocks || [])
      .filter((b) => Boolean(b.include_in_calendar))
      .map((b) => ({
        id: b.id,
        title: b.title,
        code: b.code || "",
        day: Number(b.day),
        start_period: Number(b.start_period),
        end_period: Number(b.end_period),
        weeks: normalizeSlotWeekList(b),
        room: b.room || "",
        note: b.note || "",
        color: b.color || "violet",
        kind: b.kind === "busy" ? "busy" : "custom",
      }));
  }

  function formatSlotRangeLabel(day, startP, endP) {
    const dLabel = Number(day) === 8 ? "CN" : `T${day}`;
    const pLabel = Number(startP) === Number(endP) ? `Tiết ${startP}` : `Tiết ${startP}–${endP}`;
    const t1 = PERIOD_TIMES[startP]?.[0] || "";
    const t2 = PERIOD_TIMES[endP]?.[1] || "";
    const clock = t1 && t2 ? ` · ${t1}–${t2}` : "";
    return `${dLabel} · ${pLabel}${clock}`;
  }

  function getCourseMetaLookup() {
    const byCode = new Map();
    const curPlan = getSelectedPlan();
    const normCode = (raw) => String(raw || "").trim().toUpperCase();
    for (const d of state.result?.d1_courses || []) {
      const k = normCode(d?.code);
      if (k) {
        byCode.set(k, {
          ...d,
          code: k,
          name: d.name || k,
          credits: Number(d.credits || 0),
          isD1: true,
        });
      }
    }
    for (const c of state.result?.candidates || []) {
      const k = normCode(c?.code);
      if (!k) continue;
      const prev = byCode.get(k);
      byCode.set(k, {
        ...c,
        code: k,
        name: c.name || prev?.name || k,
        credits: Number(c.credits ?? prev?.credits ?? 0),
        isD1: Boolean(prev?.isD1),
      });
    }
    for (const c of curPlan?.added_courses || []) {
      const k = normCode(c?.code);
      if (k && !byCode.has(k)) {
        byCode.set(k, {
          ...c,
          code: k,
          name: c.name || k,
          credits: Number(c.credits || 0),
          isD1: false,
        });
      }
    }
    for (const st of curPlan?.steps || []) {
      const k = normCode(st?.code);
      if (k && !byCode.has(k)) {
        const act = String(st.action || "").trim().toUpperCase();
        byCode.set(k, {
          code: k,
          name: st.name || k,
          credits: Number(st.credits || 0),
          isD1: act === "GIỮ NGUYÊN Đ1" || act === "GIỮ Đ1" || act === "ĐỔI NHÓM Đ1",
        });
      }
    }
    for (const ex of state.result?.excluded || []) {
      const k = normCode(ex?.code);
      if (k && !byCode.has(k)) {
        byCode.set(k, {
          code: k,
          name: ex.name || k,
          credits: Number(ex.credits || 0),
          isD1: false,
          excludedCategory: ex.category || "",
          excludedReason: ex.reason_tag || ex.reason || "",
        });
      }
    }
    for (const d of state.result?.d1_dropped || []) {
      const k = normCode(d?.code);
      if (k && !byCode.has(k)) {
        byCode.set(k, {
          code: k,
          name: d.name || k,
          credits: Number(d.credits || 0),
          isD1: true,
        });
      }
    }
    return byCode;
  }

  function findMatchingDkmhSectionsForSlot(
    day,
    startP,
    endP,
    { query = "", noClashOnly = false, ignoreCodes = [] } = {}
  ) {
    const allSecs = state.result?.course_sections || {};
    const metaMap = getCourseMetaLookup();
    const curPlan = getSelectedPlan();
    const qNorm = String(query || "").trim();
    const out = [];

    for (const [rawCode, secList] of Object.entries(allSecs)) {
      if (!Array.isArray(secList) || !secList.length) continue;
      const code = String(rawCode || "").trim().toUpperCase();
      if (!code) continue;
      const meta = metaMap.get(code) || {};
      const courseName = String(meta.name || code);
      const credits = Number(meta.credits || 0);
      const isD1Course = Boolean(meta.isD1 || secList.some((s) => s.is_d1_original));

      for (const sec of secList) {
        const slots = Array.isArray(sec?.slots) ? sec.slots : [];
        const matchesSlot = slots.some(
          (s) =>
            Number(s.day) === Number(day) &&
            Number(s.start) <= Number(endP) &&
            Number(s.end) >= Number(startP)
        );
        if (!matchesSlot) continue;

        let searchScore = 1;
        if (qNorm) {
          const extra = [sec.group, sec.room, sec.campus].filter(Boolean).join(" ");
          searchScore = matchesCourseSearch(qNorm, {
            code,
            name: courseName,
            extra,
          });
          if (!searchScore) continue;
        }

        const clashes = findSectionClashes(sec, code, curPlan, { ignoreCodes });
        if (noClashOnly && clashes.length > 0) continue;

        out.push({
          code,
          name: courseName,
          credits,
          isD1Course,
          sec,
          clashes,
          searchScore,
        });
      }
    }

    out.sort((a, b) => {
      const ca = a.clashes.length > 0 ? 1 : 0;
      const cb = b.clashes.length > 0 ? 1 : 0;
      if (ca !== cb) return ca - cb;
      if (qNorm && a.searchScore !== b.searchScore) return b.searchScore - a.searchScore;
      const remA = Number(a.sec.remaining ?? 0);
      const remB = Number(b.sec.remaining ?? 0);
      if (remA !== remB) return remB - remA;
      return a.code.localeCompare(b.code) || String(a.sec.group || "").localeCompare(String(b.sec.group || ""));
    });

    return out;
  }

  function clearSlotSelectionVisuals() {
    document
      .querySelectorAll(".tt-cell-empty.is-slot-selecting, .bkal-cell-empty.is-slot-selecting")
      .forEach((el) => el.classList.remove("is-slot-selecting"));
  }

  function closeSlotContextMenu(restoreFocus = false) {
    const menu = $("slotContextMenu");
    if (menu) menu.hidden = true;
    const prevTrigger = state.slotCtxTrigger;
    state.slotCtx = null;
    state.slotCtxTrigger = null;
    clearSlotSelectionVisuals();
    if (restoreFocus === true && prevTrigger && typeof prevTrigger.focus === "function") {
      prevTrigger.focus();
    }
  }

  function openSlotContextMenu({ x, y, day, startPeriod, endPeriod, sourceGrid = "timetable" }) {
    const menu = $("slotContextMenu");
    if (!menu) return;
    closeCoursePopover();
    closeVariantPopover();
    state.slotCtxTrigger = document.activeElement;

    const sP = Math.max(1, Math.min(16, Number(startPeriod) || 2));
    const eP = Math.max(sP, Math.min(16, Number(endPeriod) || sP));
    const safeDay = Math.max(2, Math.min(8, Number(day) || 2));
    state.slotCtx = { day: safeDay, startPeriod: sP, endPeriod: eP, sourceGrid };
    state.slotCtxOpenedAt = Date.now();

    if ($("scmSlotLabel")) {
      $("scmSlotLabel").textContent = formatSlotRangeLabel(safeDay, sP, eP);
    }

    const matches = findMatchingDkmhSectionsForSlot(safeDay, sP, eP);
    const countEl = $("scmDkmhCount");
    if (countEl) {
      countEl.hidden = false;
      countEl.textContent = String(matches.length);
    }

    menu.hidden = false;
    const rect = menu.getBoundingClientRect();
    const pad = 10;
    const left = Math.max(pad, Math.min(window.innerWidth - rect.width - pad, Number(x) || pad));
    const top = Math.max(pad, Math.min(window.innerHeight - rect.height - pad, Number(y) || pad));
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
  }

  function applyCbSlotRange(day, startP, endP, { rerenderDkmh = false } = {}) {
    const safeDay = Math.max(2, Math.min(8, Math.round(Number(day) || 2)));
    const safeStart = Math.max(1, Math.min(16, Math.round(Number(startP) || 2)));
    const safeEnd = Math.max(safeStart, Math.min(16, Math.round(Number(endP) || safeStart)));

    if ($("cbDay")) $("cbDay").value = String(safeDay);
    if ($("cbStartPeriod")) $("cbStartPeriod").value = String(safeStart);
    if ($("cbEndPeriod")) $("cbEndPeriod").value = String(safeEnd);
    if ($("cbDkmhDay")) $("cbDkmhDay").value = String(safeDay);
    if ($("cbDkmhStartPeriod")) $("cbDkmhStartPeriod").value = String(safeStart);
    if ($("cbDkmhEndPeriod")) $("cbDkmhEndPeriod").value = String(safeEnd);

    state.cbModal.day = safeDay;
    state.cbModal.startPeriod = safeStart;
    state.cbModal.endPeriod = safeEnd;

    const label = formatSlotRangeLabel(safeDay, safeStart, safeEnd);
    if ($("cbTimePreview")) $("cbTimePreview").textContent = label;
    if ($("cbDkmhSlotInfo")) $("cbDkmhSlotInfo").textContent = label;

    const rangeKey = `${safeStart}-${safeEnd}`;
    document.querySelectorAll("#cbDkmhRangePresets [data-cb-range]").forEach((btn) => {
      const on = btn.dataset.cbRange === rangeKey;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });

    const replacing = state.cbModal.replacingCourse || null;
    const ignoreCodes = replacing?.code ? [replacing.code] : [];
    const totalCount = findMatchingDkmhSectionsForSlot(safeDay, safeStart, safeEnd, { ignoreCodes }).length;
    if ($("cbTabDkmhCount")) $("cbTabDkmhCount").textContent = String(totalCount);

    if (rerenderDkmh && state.cbModal.tab === "dkmh") {
      renderCbDkmhList();
    }
  }

  function syncCbTimePreview(source = "custom") {
    const dayEl = source === "dkmh" ? $("cbDkmhDay") : $("cbDay");
    const startEl = source === "dkmh" ? $("cbDkmhStartPeriod") : $("cbStartPeriod");
    const endEl = source === "dkmh" ? $("cbDkmhEndPeriod") : $("cbEndPeriod");
    const day = Number(dayEl?.value || state.cbModal.day || 2);
    const sP = Number(startEl?.value || state.cbModal.startPeriod || 2);
    const eP = Number(endEl?.value || sP);
    applyCbSlotRange(day, sP, eP, { rerenderDkmh: state.cbModal.tab === "dkmh" });
  }

  function syncCbColorSwatches(color) {
    const chosen = CUSTOM_BLOCK_COLORS.has(color) ? color : "violet";
    state.cbModal.color = chosen;
    document.querySelectorAll("#cbColorSwatches [data-cb-color]").forEach((btn) => {
      const on = btn.dataset.cbColor === chosen;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-checked", String(on));
    });
  }

  function inferActiveTermWeeks() {
    const uniq = new Set();
    const extractW = (obj) =>
      typeof normalizeSlotWeekList === "function"
        ? normalizeSlotWeekList(obj)
        : Array.isArray(obj?.week_list)
          ? obj.week_list
          : Array.isArray(obj?.weeks)
            ? obj.weeks
            : [];
    const collectFromPlan = (plan) => {
      if (!plan?.day_schedule) return;
      for (const arr of Object.values(plan.day_schedule)) {
        for (const it of arr || []) {
          for (const w of extractW(it)) uniq.add(w);
        }
      }
    };
    collectFromPlan(getSelectedPlan());
    if (uniq.size === 0) {
      for (const secs of Object.values(state.result?.course_sections || {})) {
        for (const sec of secs || []) {
          for (const sl of sec?.slots || []) {
            for (const w of extractW(sl)) uniq.add(w);
          }
        }
      }
    }
    if (uniq.size === 0) {
      return Array.from({ length: 15 }, (_, idx) => idx + 1);
    }
    const sorted = Array.from(uniq).sort((a, b) => a - b);
    const hasHigh = sorted.some((w) => w >= 30);
    const hasLow = sorted.some((w) => w <= 15);
    if (hasHigh && hasLow) {
      return [...sorted.filter((w) => w >= 26), ...sorted.filter((w) => w < 26)];
    }
    return sorted;
  }

  function computeCustomBlockWeekPreset(presetKey, termWeeks = null) {
    const key = String(presetKey || "all").trim().toLowerCase();
    if (key === "all") return [];
    const base = Array.isArray(termWeeks) && termWeeks.length ? termWeeks : inferActiveTermWeeks();
    if (key === "odd") return base.filter((w) => w % 2 === 1).sort((a, b) => a - b);
    if (key === "even") return base.filter((w) => w % 2 === 0).sort((a, b) => a - b);
    const mid = Math.ceil(base.length / 2);
    if (key === "first_half") return base.slice(0, mid).sort((a, b) => a - b);
    if (key === "second_half") return base.slice(mid).sort((a, b) => a - b);
    return [];
  }

  function syncCbWeeksPreview() {
    const inp = $("cbWeeksInput");
    const hint = $("cbWeeksHint");
    const raw = String(inp?.value || "").trim();
    const parsed =
      typeof parseWeekInputStrict === "function"
        ? parseWeekInputStrict(raw)
        : { ok: true, weeks: [], error: "" };
    const termWeeks = inferActiveTermWeeks();
    const sameWeeks = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);

    document.querySelectorAll("#cbWeekPresets [data-cb-week-preset]").forEach((btn) => {
      const pKey = String(btn.dataset.cbWeekPreset || "");
      let on = false;
      if (parsed.ok) {
        if (pKey === "all") {
          on = parsed.weeks.length === 0;
        } else {
          const target = computeCustomBlockWeekPreset(pKey, termWeeks);
          on = target.length > 0 && sameWeeks(parsed.weeks, target);
        }
      }
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });

    if (hint) {
      if (!raw) {
        hint.textContent = "Áp dụng: mọi tuần trong học kỳ";
        hint.classList.remove("is-err");
      } else if (!parsed.ok) {
        hint.textContent = parsed.error;
        hint.classList.add("is-err");
      } else if (!parsed.weeks.length) {
        hint.textContent = "Áp dụng: mọi tuần trong học kỳ";
        hint.classList.remove("is-err");
      } else {
        const compact =
          typeof formatCompactWeekRange === "function"
            ? formatCompactWeekRange(parsed.weeks)
            : `T${parsed.weeks.join(",")}`;
        hint.textContent = `Áp dụng: ${compact} (${parsed.weeks.length} tuần)`;
        hint.classList.remove("is-err");
      }
    }
    return parsed;
  }

  function setCustomBlockModalTab(tab) {
    const nextTab = tab === "dkmh" ? "dkmh" : "custom";
    state.cbModal.tab = nextTab;
    const isCustom = nextTab === "custom";
    $("cbTabBtnCustom")?.classList.toggle("is-active", isCustom);
    $("cbTabBtnCustom")?.setAttribute("aria-selected", String(isCustom));
    $("cbTabBtnDkmh")?.classList.toggle("is-active", !isCustom);
    $("cbTabBtnDkmh")?.setAttribute("aria-selected", String(!isCustom));
    if ($("cbTabCustom")) $("cbTabCustom").hidden = !isCustom;
    if ($("cbTabDkmh")) $("cbTabDkmh").hidden = isCustom;
    if (!isCustom) {
      renderCbDkmhList();
    }
  }

  function renderCbDkmhList() {
    const listEl = $("cbDkmhList");
    if (!listEl) return;
    const { day, startPeriod, endPeriod } = state.cbModal;
    const query = $("cbDkmhSearch")?.value || "";
    const noClashOnly = Boolean($("cbDkmhNoClashOnly")?.checked);
    const replacing = state.cbModal.replacingCourse || null;
    const ignoreCodes = replacing?.code ? [replacing.code] : [];
    const items = findMatchingDkmhSectionsForSlot(day, startPeriod, endPeriod, {
      query,
      noClashOnly,
      ignoreCodes,
    });

    if (!items.length) {
      const emptyMsg = !state.result?.course_sections || !Object.keys(state.result.course_sections).length
        ? "Chưa có dữ liệu nhóm lớp DKMH trong phiên hiện tại."
        : "Không có nhóm lớp DKMH nào khớp khung giờ và bộ lọc này.";
      listEl.innerHTML = `
        <div class="cb-dkmh-empty">
          <span>${escapeHtml(emptyMsg)}</span>
          <button type="button" class="btn btn-secondary btn-sm" id="btnCbSwitchToCustom">Chuyển sang Tự tạo khối</button>
        </div>`;
      $("btnCbSwitchToCustom")?.addEventListener("click", () => {
        setCustomBlockModalTab("custom");
        $("cbTitle")?.focus();
      });
      return;
    }

    const sortedItems = replacing
      ? [...items].sort((a, b) => {
          const aSame =
            a.code === replacing.code &&
            String(a.sec.group || "").trim().toUpperCase() === String(replacing.group || "").toUpperCase()
              ? 1
              : 0;
          const bSame =
            b.code === replacing.code &&
            String(b.sec.group || "").trim().toUpperCase() === String(replacing.group || "").toUpperCase()
              ? 1
              : 0;
          return aSame - bSame;
        })
      : items;

    listEl.innerHTML = sortedItems
      .map(({ code, name, credits, sec, clashes }) => {
        const grp = String(sec.group || "").trim();
        const isCurrentReplacing = Boolean(
          replacing &&
            code === replacing.code &&
            grp.toUpperCase() === String(replacing.group || "").toUpperCase()
        );
        const hasClash = clashes.length > 0 && !isCurrentReplacing;
        const daysText =
          typeof sec.day_labels === "string" && sec.day_labels.trim()
            ? sec.day_labels.trim()
            : Array.isArray(sec.day_labels) && sec.day_labels.length
              ? sec.day_labels.join(", ")
              : "";
        const sched = [daysText, sec.periods_label].filter(Boolean).join(" · ");
        const loc = [sec.room, sec.campus].filter(Boolean).join(" · ");
        const seatHtml = renderSectionSeatTag(sec);
        const clashHtml = isCurrentReplacing
          ? `<span class="cp-sec-badge is-current">Đang học</span>`
          : hasClash
            ? `<span class="cp-sec-badge is-clash">Trùng ${escapeHtml(clashes.slice(0, 2).join(", "))}</span>`
            : `<span class="cp-sec-badge is-fit">Khớp lịch</span>`;
        const isLockedHere =
          String(state.lockedGroups?.[code] || "").toUpperCase() === grp.toUpperCase();
        return `
          <div class="cb-dkmh-card${hasClash ? " is-clash" : ""}${isCurrentReplacing ? " is-current" : ""}">
            <div class="cb-dkmh-card-top">
              <div class="cb-dkmh-title">
                <span class="mono">${escapeHtml(code)}</span> · ${escapeHtml(name)}${credits ? ` <span class="muted num">(${credits} TC)</span>` : ""}
              </div>
              <span class="pill pill-blue mono">${escapeHtml(grp)}</span>
            </div>
            <div class="cb-dkmh-sub">
              ${sched ? `<span class="num">${escapeHtml(sched)}</span>` : ""}
              ${loc ? `<span class="mono muted">· ${escapeHtml(loc)}</span>` : ""}
            </div>
            <div class="cb-dkmh-foot">
              <div class="cp-sec-badges">${clashHtml}${seatHtml}</div>
              <button type="button" class="btn ${isCurrentReplacing || isLockedHere ? "btn-secondary" : "btn-primary"} btn-xs" data-cb-pin-code="${escapeHtml(code)}" data-cb-pin-group="${escapeHtml(grp)}"${isCurrentReplacing ? " disabled" : ""}>
                ${isCurrentReplacing ? "Đang học" : isLockedHere ? "Đã ghim nhóm này" : "Ghim vào lịch"}
              </button>
            </div>
          </div>`;
      })
      .join("");
  }

  function openCustomBlockModal({
    tab = "custom",
    editId = null,
    day = 2,
    startPeriod = 2,
    endPeriod = 3,
    sourceGrid = "timetable",
    replacingCourse = null,
    triggerEl = null,
  } = {}) {
    const modal = $("customBlockModal");
    if (!modal) return;
    closeSlotContextMenu();
    closeCoursePopover();
    closeVariantPopover();

    const existing = editId ? state.customBlocks.find((b) => b.id === editId) : null;
    state.cbModal.editId = existing ? existing.id : null;
    state.cbModal.sourceGrid = sourceGrid;
    state.cbModal.replacingCourse = existing ? null : replacingCourse || null;

    if ($("cbFormError")) $("cbFormError").hidden = true;
    if ($("cbModalTitle")) {
      $("cbModalTitle").textContent = existing ? "Chỉnh sửa khối" : "Thêm khối mới";
    }

    if ($("cbTitle")) $("cbTitle").value = existing ? existing.title : "";
    if ($("cbCode")) $("cbCode").value = existing ? existing.code : "";
    if ($("cbRoom")) $("cbRoom").value = existing ? existing.room : "";
    if ($("cbNote")) $("cbNote").value = existing ? existing.note : "";
    if ($("cbWeeksInput")) {
      $("cbWeeksInput").value = existing && Array.isArray(existing.weeks) && existing.weeks.length
        ? formatWeekListForInput(existing.weeks)
        : "";
    }
    const initDay = existing ? existing.day : Math.max(2, Math.min(8, Number(day) || 2));
    const initStart = existing ? existing.start_period : Math.max(1, Math.min(16, Number(startPeriod) || 2));
    const initEnd = existing ? existing.end_period : Math.max(initStart, Math.min(16, Number(endPeriod) || initStart));
    if ($("cbAvoidConflict")) $("cbAvoidConflict").checked = existing ? Boolean(existing.avoid_conflict) : true;
    if ($("cbIncludeCalendar")) $("cbIncludeCalendar").checked = existing ? Boolean(existing.include_in_calendar) : true;
    if ($("btnCbDelete")) $("btnCbDelete").hidden = !Boolean(existing);
    if ($("btnCbSave")) $("btnCbSave").textContent = existing ? "Lưu thay đổi" : "Lưu khối";
    if ($("cbDkmhSearch")) $("cbDkmhSearch").value = "";
    if ($("cbDkmhNoClashOnly")) $("cbDkmhNoClashOnly").checked = false;

    syncCbColorSwatches(existing ? existing.color : "violet");
    applyCbSlotRange(initDay, initStart, initEnd);
    syncCbWeeksPreview();
    setCustomBlockModalTab(existing ? "custom" : tab);

    openModal(modal, triggerEl, existing || tab === "custom" ? $("cbTitle") : $("cbDkmhSearch"));
  }

  function findOverlappingD1CodesForBlock(block, plan) {
    if (!block || !plan?.day_schedule) return [];
    const items = plan.day_schedule[String(block.day)] || [];
    const seen = new Set();
    const out = [];
    for (const it of items) {
      if (!it || (it.role !== "d1_keep" && it.role !== "d1_swap")) continue;
      if (
        Number(it.start) <= Number(block.end_period) &&
        Number(block.start_period) <= Number(it.end) &&
        weeksOverlap(it, block)
      ) {
        const code = String(it.code || "").trim();
        if (code && !seen.has(code)) {
          seen.add(code);
          out.push(code);
        }
      }
    }
    return out;
  }

  async function syncAfterCustomBlocksChange({ warnBlock = null, excludeCodes = [] } = {}) {
    if (state.hasWorkspace) {
      captureEditStabilityAnchor({ excludeCodes });
    }
    resetVariantState();
    const plan = getSelectedPlan();
    if (plan) {
      renderMergedTimetable(plan);
      if (typeof renderMobileAgenda === "function") {
        renderMobileAgenda(plan);
      }
    }
    state.calExport.previewKey = "";
    if (state.hasWorkspace) {
      await runSolve();
    }
    if (state.stageView === "bkalendar") {
      await refreshCalendarPreview();
    }
    if (warnBlock && warnBlock.avoid_conflict) {
      const clashCodes = findOverlappingD1CodesForBlock(warnBlock, getSelectedPlan());
      if (clashCodes.length > 0) {
        showToast(
          `Khối "${warnBlock.title}" trùng môn Đ1 ${clashCodes.join(", ")} (mọi nhóm mở đều học giờ này — bấm vào môn Đ1 để Hủy Đ1 nếu muốn bỏ).`,
          "warn"
        );
      }
    }
  }

  function wireInteractiveSlotGrid(containerEl, cellSelector) {
    if (!containerEl) return;
    let dragState = null;
    let lpTimer = null;
    let lpOrigin = null;

    const cancelLongPress = () => {
      if (lpTimer) {
        clearTimeout(lpTimer);
        lpTimer = null;
      }
      lpOrigin = null;
    };
    containerEl.addEventListener("dragstart", cancelLongPress);

    const parseCourseSlotFromEl = (el) => {
      if (!el?.dataset?.slot) return null;
      try {
        return JSON.parse(el.dataset.slot);
      } catch {
        return null;
      }
    };

    const highlightDragRange = (day, p1, p2) => {
      clearSlotSelectionVisuals();
      const lo = Math.min(p1, p2);
      const hi = Math.max(p1, p2);
      containerEl.querySelectorAll(`${cellSelector}[data-day="${day}"]`).forEach((td) => {
        const p = Number(td.dataset.period);
        if (p >= lo && p <= hi) td.classList.add("is-slot-selecting");
      });
    };

    containerEl.addEventListener("contextmenu", (e) => {
      const sourceGrid = containerEl.id === "timetableGrid" ? "timetable" : "bkalendar";
      const customEl = e.target.closest("[data-custom-block-id]");
      if (customEl && customEl.dataset.customBlockId) {
        e.preventDefault();
        openCustomBlockModal({
          tab: "custom",
          editId: customEl.dataset.customBlockId,
          sourceGrid,
          triggerEl: customEl,
        });
        return;
      }
      const courseEl = e.target.closest(".slot-block[data-course-code]");
      if (courseEl) {
        const slotObj = parseCourseSlotFromEl(courseEl);
        if (slotObj) {
          e.preventDefault();
          openCoursePopover(slotObj, courseEl);
          return;
        }
      }
      const bkalCard = e.target.closest(".bkal-grid-card[data-day]:not([data-custom-block-id])");
      if (bkalCard) {
        const bDay = Number(bkalCard.dataset.day);
        const bStart = Number(bkalCard.dataset.startPeriod);
        const bEnd = Number(bkalCard.dataset.endPeriod) || bStart;
        if (bDay && bStart) {
          e.preventDefault();
          openSlotContextMenu({
            x: e.clientX,
            y: e.clientY,
            day: bDay,
            startPeriod: bStart,
            endPeriod: bEnd,
            sourceGrid: "bkalendar",
          });
          return;
        }
      }
      const cell = e.target.closest(cellSelector);
      if (!cell) return;
      e.preventDefault();
      const day = Number(cell.dataset.day);
      const period = Number(cell.dataset.period);
      if (!day || !period) return;
      clearSlotSelectionVisuals();
      cell.classList.add("is-slot-selecting");
      openSlotContextMenu({
        x: e.clientX,
        y: e.clientY,
        day,
        startPeriod: period,
        endPeriod: period,
        sourceGrid,
      });
    });

    containerEl.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      const sourceGrid = containerEl.id === "timetableGrid" ? "timetable" : "bkalendar";

      const customEl = e.target.closest("[data-custom-block-id]");
      if (customEl && customEl.dataset.customBlockId) {
        cancelLongPress();
        lpOrigin = {
          x: e.clientX,
          y: e.clientY,
          blockId: customEl.dataset.customBlockId,
          customEl,
          sourceGrid,
        };
        lpTimer = setTimeout(() => {
          if (!lpOrigin) return;
          const orig = lpOrigin;
          lpTimer = null;
          lpOrigin = null;
          sfx()?.playTap();
          openCustomBlockModal({
            tab: "custom",
            editId: orig.blockId,
            sourceGrid: orig.sourceGrid,
            triggerEl: orig.customEl,
          });
        }, 420);
        return;
      }

      const courseEl = e.target.closest(".slot-block[data-course-code]");
      if (courseEl) {
        const slotObj = parseCourseSlotFromEl(courseEl);
        if (slotObj) {
          cancelLongPress();
          lpOrigin = {
            x: e.clientX,
            y: e.clientY,
            courseSlot: slotObj,
            courseEl,
            sourceGrid,
          };
          lpTimer = setTimeout(() => {
            if (!lpOrigin) return;
            const orig = lpOrigin;
            lpTimer = null;
            lpOrigin = null;
            if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
              try {
                navigator.vibrate(12);
              } catch {
                // Ignore vibrate failure.
              }
            }
            sfx()?.playTap();
            openCoursePopover(orig.courseSlot, orig.courseEl);
          }, 420);
        }
        return;
      }

      const bkalCard = e.target.closest(".bkal-grid-card[data-day]:not([data-custom-block-id])");
      if (bkalCard) {
        const bDay = Number(bkalCard.dataset.day);
        const bStart = Number(bkalCard.dataset.startPeriod);
        const bEnd = Number(bkalCard.dataset.endPeriod) || bStart;
        if (bDay && bStart) {
          cancelLongPress();
          lpOrigin = { x: e.clientX, y: e.clientY, day: bDay, startPeriod: bStart, endPeriod: bEnd };
          lpTimer = setTimeout(() => {
            if (!lpOrigin) return;
            const orig = lpOrigin;
            lpTimer = null;
            lpOrigin = null;
            if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
              try {
                navigator.vibrate(12);
              } catch {
                // Ignore vibrate failure.
              }
            }
            sfx()?.playTap();
            openSlotContextMenu({
              x: orig.x,
              y: orig.y,
              day: orig.day,
              startPeriod: orig.startPeriod,
              endPeriod: orig.endPeriod,
              sourceGrid: "bkalendar",
            });
          }, 420);
        }
        return;
      }

      const cell = e.target.closest(cellSelector);
      if (!cell) return;
      const day = Number(cell.dataset.day);
      const period = Number(cell.dataset.period);
      if (!day || !period) return;

      if (e.pointerType === "mouse") {
        dragState = { day, startPeriod: period, curPeriod: period, moved: false, sourceGrid };
      }

      cancelLongPress();
      lpOrigin = { x: e.clientX, y: e.clientY, day, period, cell, sourceGrid };
      lpTimer = setTimeout(() => {
        if (!lpOrigin) return;
        const orig = lpOrigin;
        dragState = null;
        lpTimer = null;
        lpOrigin = null;
        clearSlotSelectionVisuals();
        orig.cell.classList.add("is-slot-selecting");
        if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
          try {
            navigator.vibrate(12);
          } catch {
            // Ignore vibrate failure.
          }
        }
        sfx()?.playTap();
        openSlotContextMenu({
          x: orig.x,
          y: orig.y,
          day: orig.day,
          startPeriod: orig.period,
          endPeriod: orig.period,
          sourceGrid: orig.sourceGrid,
        });
      }, 420);
    });

    containerEl.addEventListener("pointermove", (e) => {
      if (lpOrigin) {
        const dx = Math.abs(e.clientX - lpOrigin.x);
        const dy = Math.abs(e.clientY - lpOrigin.y);
        if (dx > 10 || dy > 10) cancelLongPress();
      }
      if (!dragState || e.pointerType !== "mouse") return;
      const hitEl = document.elementFromPoint(e.clientX, e.clientY);
      const cell = hitEl?.closest?.(cellSelector);
      if (!cell) return;
      const hitDay = Number(cell.dataset.day);
      const hitPeriod = Number(cell.dataset.period);
      if (hitDay !== dragState.day || !hitPeriod) return;
      if (hitPeriod !== dragState.curPeriod) {
        dragState.curPeriod = hitPeriod;
        dragState.moved = true;
        cancelLongPress();
        highlightDragRange(dragState.day, dragState.startPeriod, dragState.curPeriod);
      }
    });

    const finishPointer = (e) => {
      cancelLongPress();
      if (!dragState) return;
      const d = dragState;
      dragState = null;
      const lo = Math.min(d.startPeriod, d.curPeriod);
      const hi = Math.max(d.startPeriod, d.curPeriod);
      if (d.moved && hi > lo) {
        highlightDragRange(d.day, lo, hi);
        sfx()?.playTap();
        openSlotContextMenu({
          x: e.clientX,
          y: e.clientY,
          day: d.day,
          startPeriod: lo,
          endPeriod: hi,
          sourceGrid: d.sourceGrid,
        });
      }
    };

    window.addEventListener("pointerup", finishPointer);
    window.addEventListener("pointercancel", () => {
      cancelLongPress();
      if (dragState) {
        dragState = null;
        clearSlotSelectionVisuals();
      }
    });
  }

  // Wire interactive triggers on BOTH Timetable & BKalendar grids
  wireInteractiveSlotGrid($("timetableGrid"), ".tt-cell-empty");
  wireInteractiveSlotGrid($("bkalWeekGridWrap"), ".bkal-cell-empty");

  // Context Menu button listeners
  $("scmBtnAddCustom")?.addEventListener("click", () => {
    const ctx = state.slotCtx;
    if (!ctx) return;
    openCustomBlockModal({
      tab: "custom",
      day: ctx.day,
      startPeriod: ctx.startPeriod,
      endPeriod: ctx.endPeriod,
      sourceGrid: ctx.sourceGrid,
    });
  });

  $("scmBtnInsertDkmh")?.addEventListener("click", () => {
    const ctx = state.slotCtx;
    if (!ctx) return;
    openCustomBlockModal({
      tab: "dkmh",
      day: ctx.day,
      startPeriod: ctx.startPeriod,
      endPeriod: ctx.endPeriod,
      sourceGrid: ctx.sourceGrid,
    });
  });

  $("scmBtnMarkBusy")?.addEventListener("click", () => {
    const ctx = state.slotCtx;
    if (!ctx) return;
    const busyBlock = sanitizeCustomBlock({
      id: generateCustomBlockId(),
      title: "Giờ bận",
      code: "",
      room: "",
      note: "",
      day: ctx.day,
      start_period: ctx.startPeriod,
      end_period: ctx.endPeriod,
      color: "slate",
      kind: "busy",
      avoid_conflict: true,
      include_in_calendar: false,
    });
    closeSlotContextMenu();
    if (!busyBlock || !canAddCustomBlocks(1)) return;
    state.customBlocks.push(busyBlock);
    saveCustomBlocks();
    sfx()?.playPop("in");
    showToast(`Đã đánh dấu giờ bận (${formatSlotRangeLabel(busyBlock.day, busyBlock.start_period, busyBlock.end_period)}) — đang giải lại lịch.`);
    syncAfterCustomBlocksChange({ warnBlock: busyBlock });
  });

  // Discoverable toolbar "+ Thêm khối" buttons
  $("btnAddCustomBlock")?.addEventListener("click", (e) => {
    openCustomBlockModal({ tab: "custom", day: 2, startPeriod: 2, endPeriod: 3, sourceGrid: "timetable", triggerEl: e.currentTarget });
  });

  $("btnBkalAddCustomBlock")?.addEventListener("click", (e) => {
    openCustomBlockModal({ tab: "custom", day: 2, startPeriod: 2, endPeriod: 3, sourceGrid: "bkalendar", triggerEl: e.currentTarget });
  });

  // Modal controls
  $("btnCloseCbModal")?.addEventListener("click", () => closeModal($("customBlockModal"), true));
  $("btnCbCancel")?.addEventListener("click", () => closeModal($("customBlockModal"), true));
  $("customBlockModal")?.addEventListener("click", (e) => {
    if (e.target === $("customBlockModal")) closeModal($("customBlockModal"), true);
  });

  $("cbTabBtnCustom")?.addEventListener("click", () => setCustomBlockModalTab("custom"));
  $("cbTabBtnDkmh")?.addEventListener("click", () => setCustomBlockModalTab("dkmh"));

  ["cbDay", "cbStartPeriod", "cbEndPeriod"].forEach((id) => {
    $(id)?.addEventListener("change", () => {
      syncCbTimePreview("custom");
    });
  });

  ["cbDkmhDay", "cbDkmhStartPeriod", "cbDkmhEndPeriod"].forEach((id) => {
    $(id)?.addEventListener("change", () => {
      syncCbTimePreview("dkmh");
    });
  });

  $("cbDkmhRangePresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cb-range]");
    if (!btn) return;
    const parts = String(btn.dataset.cbRange || "").split("-").map(Number);
    if (parts.length !== 2 || !Number.isFinite(parts[0]) || !Number.isFinite(parts[1])) return;
    applyCbSlotRange(state.cbModal.day || 2, parts[0], parts[1], { rerenderDkmh: true });
    sfx()?.playTap();
  });

  $("cbColorSwatches")?.addEventListener("click", (e) => {
    const sw = e.target.closest("[data-cb-color]");
    if (!sw) return;
    syncCbColorSwatches(sw.dataset.cbColor);
    sfx()?.playTap();
  });

  $("cbWeekPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cb-week-preset]");
    if (!btn) return;
    const presetKey = String(btn.dataset.cbWeekPreset || "all");
    const weeks = computeCustomBlockWeekPreset(presetKey);
    if ($("cbWeeksInput")) {
      $("cbWeeksInput").value = weeks.length ? formatWeekListForInput(weeks) : "";
    }
    syncCbWeeksPreview();
    sfx()?.playTap();
  });

  $("cbWeeksInput")?.addEventListener("input", () => {
    syncCbWeeksPreview();
  });

  $("cbDkmhSearch")?.addEventListener("input", () => renderCbDkmhList());
  $("cbDkmhNoClashOnly")?.addEventListener("change", () => renderCbDkmhList());

  $("cbDkmhList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cb-pin-code]");
    if (!btn || btn.disabled) return;
    const code = String(btn.dataset.cbPinCode || "").trim().toUpperCase();
    const grp = String(btn.dataset.cbPinGroup || "").trim();
    if (!code || !grp) return;
    const replacing = state.cbModal.replacingCourse || null;
    captureEditStabilityAnchor({
      excludeCodes: [code, replacing && !replacing.isD1 ? replacing.code : ""].filter(Boolean),
    });
    if (replacing && !replacing.isD1 && code !== replacing.code) {
      delete state.lockedGroups[replacing.code];
      state.pinnedCodes.delete(replacing.code);
    }
    const meta = getCourseMetaLookup().get(code);
    const isD1 = Boolean(meta?.isD1 || (state.result?.course_sections?.[code] || []).some((s) => s.is_d1_original));
    state.lockedGroups[code] = grp;
    state.excludedCodes.delete(code);
    if (!isD1) state.pinnedCodes.add(code);
    state.cbModal.replacingCourse = null;
    closeModal($("customBlockModal"), false);
    resetVariantState();
    renderPinChips();
    sfx()?.playSuccess();
    const d1Hint =
      replacing?.isD1 && code !== replacing.code
        ? ` (nếu trùng môn Đ1 ${replacing.code}, bấm vào ${replacing.code} → Hủy môn Đ1)`
        : "";
    showToast(`Đã ghim ${code} (nhóm ${grp}) vào lịch${d1Hint} — đang giải lại phương án!`);
    runSolve();
  });

  $("btnCbDelete")?.addEventListener("click", () => {
    const editId = state.cbModal.editId;
    if (!editId) return;
    const target = state.customBlocks.find((b) => b.id === editId);
    state.customBlocks = state.customBlocks.filter((b) => b.id !== editId);
    saveCustomBlocks();
    closeModal($("customBlockModal"), true);
    sfx()?.playPop("out");
    syncAfterCustomBlocksChange();
    showToast(`Đã xóa khối "${target?.title || "tự tạo"}" — đang cập nhật phương án mới!`);
  });

  $("cbTabCustom")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const errEl = $("cbFormError");
    if (errEl) errEl.hidden = true;
    const title = String($("cbTitle")?.value || "").trim();
    if (!title) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = "Vui lòng nhập tên môn hoặc hoạt động.";
      }
      $("cbTitle")?.focus();
      return;
    }
    const weeksParsed = parseWeekInputStrict($("cbWeeksInput")?.value || "");
    if (!weeksParsed.ok) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = weeksParsed.error;
      }
      $("cbWeeksInput")?.focus();
      return;
    }
    const editId = state.cbModal.editId;
    const prevBlock = editId ? state.customBlocks.find((b) => b.id === editId) : null;
    if (!canAddCustomBlocks(prevBlock ? 0 : 1, errEl)) return;
    const isBusyKind = prevBlock?.kind === "busy" && state.cbModal.color === "slate" && title.toLowerCase() === "giờ bận";
    const block = sanitizeCustomBlock({
      id: editId || generateCustomBlockId(),
      title,
      code: $("cbCode")?.value || "",
      room: $("cbRoom")?.value || "",
      note: $("cbNote")?.value || "",
      day: Number($("cbDay")?.value || 2),
      start_period: Number($("cbStartPeriod")?.value || 2),
      end_period: Number($("cbEndPeriod")?.value || 2),
      weeks: weeksParsed.weeks,
      color: state.cbModal.color,
      kind: isBusyKind ? "busy" : "custom",
      avoid_conflict: Boolean($("cbAvoidConflict")?.checked),
      include_in_calendar: Boolean($("cbIncludeCalendar")?.checked),
    });
    if (!block) return;

    if (prevBlock) {
      const idx = state.customBlocks.findIndex((b) => b.id === prevBlock.id);
      if (idx >= 0) state.customBlocks[idx] = block;
    } else {
      state.customBlocks.push(block);
    }
    const replacing = state.cbModal.replacingCourse || null;
    if (block.avoid_conflict && replacing && !replacing.isD1 && state.lockedGroups[replacing.code]) {
      delete state.lockedGroups[replacing.code];
      renderPinChips();
    }
    state.cbModal.replacingCourse = null;
    saveCustomBlocks();
    closeModal($("customBlockModal"), true);
    sfx()?.playSuccess();

    showToast(
      prevBlock
        ? `Đã cập nhật khối "${block.title}" — đang cập nhật phương án mới!`
        : `Đã thêm khối "${block.title}" (${formatSlotRangeLabel(block.day, block.start_period, block.end_period)}) — đang giải lại lịch!`
    );
    syncAfterCustomBlocksChange({ warnBlock: block });
  });


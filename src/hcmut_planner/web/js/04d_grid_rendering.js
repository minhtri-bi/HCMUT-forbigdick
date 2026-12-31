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


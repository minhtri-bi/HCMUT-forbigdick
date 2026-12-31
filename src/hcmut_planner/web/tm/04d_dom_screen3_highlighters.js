  /* ---- Existing Screen 3 Highlighters (Course Rows, Paired gridTable, Registered Panels) ---- */

  function resolveGridTableCourseCode(table) {
    if (!table) return "";

    const hostTr = table.parentElement ? table.parentElement.closest("tr") : null;
    if (hostTr) {
      let sib = hostTr.previousElementSibling;
      let steps = 0;
      while (sib && steps < 4) {
        if (sib.tagName === "TR") {
          const onclick = sib.getAttribute("onclick") || "";
          const extracted = extractCourseCodeFromRow(sib);
          if (extracted && (onclick.includes("getThongTinNhomLopMonHoc") || steps === 0)) {
            return extracted.code;
          }
        }
        sib = sib.previousElementSibling;
        steps += 1;
      }
    }

    let wrapper = table.parentElement;
    let climb = 0;
    while (wrapper && climb < 3) {
      let prev = wrapper.previousElementSibling;
      let pSteps = 0;
      while (prev && pSteps < 3) {
        const m = COURSE_CODE_FIND_RE.exec((prev.textContent || "").toUpperCase());
        if (m) return m[1];
        prev = prev.previousElementSibling;
        pSteps += 1;
      }
      wrapper = wrapper.parentElement;
      climb += 1;
    }

    const panel = table.closest(".panel");
    if (panel) {
      const titleEl = panel.querySelector(".panel-title, .panel-heading, h1, h2, h3, h4");
      if (titleEl) {
        const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
        if (m) return m[1];
      }
    }

    let cur = table;
    for (let d = 0; cur && d < 4; d++, cur = cur.parentElement) {
      const idTxt = String(cur.id || "").toUpperCase();
      const m = COURSE_CODE_FIND_RE.exec(idTxt);
      if (m) return m[1];
    }
    return "";
  }

  function isPairedScheduleRow(tr) {
    if (!tr || tr.tagName !== "TR") return false;
    const directTds = getDirectCells(tr);
    if (directTds.length >= 8) return false;
    const nestedTable = tr.querySelector("table");
    if (!nestedTable) return false;
    return nestedTable.querySelectorAll("td").length >= 4;
  }

  function highlightCourseSearchRows(targetMap, hasTargets, dimOn, nextSeen) {
    const rows = document.querySelectorAll('tr[onclick*="getThongTinNhomLopMonHoc"]');
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (hudEl && hudEl.contains(row)) continue;
      clearRowHighlight(row);

      const info = extractCourseCodeFromRow(row);
      if (!info) continue;
      const target = targetMap.get(info.code);
      if (target) {
        nextSeen.add(info.code);
        const badgeHost = info.tds.length >= 3 ? info.tds[2] : info.codeCell;
        if (target.action === "drop_d1") {
          row.classList.add("bkplan-tm-row-drop");
          appendBadge(
            badgeHost,
            target.from_group ? `✕ Cần hủy Đ1: ${target.from_group}` : "✕ Cần hủy Đ1",
            "bkplan-tm-badge-rose"
          );
        } else if (target.action === "swap_d1") {
          row.classList.add("bkplan-tm-row-swap");
          const label =
            target.from_group && target.to_group
              ? `⇄ Đổi Đ1: ${target.from_group} → ${target.to_group}`
              : `⇄ Đổi Đ1 → ${target.to_group || "?"}`;
          appendBadge(badgeHost, label, "bkplan-tm-badge-amber");
          if (target.tight) {
            appendBadge(badgeHost, "⚡ Sát chỗ", "bkplan-tm-badge-rose");
          }
        } else if (target.action === "keep_d1") {
          row.classList.add("bkplan-tm-row-keep");
          const keepBadge = target._reconciled
            ? target.to_group
              ? `✓ Đã đúng nhóm: ${target.to_group}`
              : "✓ Đã đúng nhóm"
            : target.to_group
              ? `✓ Giữ Đ1: ${target.to_group}`
              : "✓ Giữ Đ1";
          appendBadge(badgeHost, keepBadge, "bkplan-tm-badge-teal");
        } else {
          row.classList.add("bkplan-tm-row-new");
          appendBadge(
            badgeHost,
            target.to_group ? `★ BK Plan · Nhóm ${target.to_group}` : "★ BK Plan",
            "bkplan-tm-badge-emerald"
          );
          if (target.tight) {
            appendBadge(badgeHost, "⚡ Sát chỗ", "bkplan-tm-badge-amber");
          }
        }
      } else if (hasTargets && dimOn) {
        row.classList.add("bkplan-tm-row-dim");
      }
    }
  }

  function highlightExpandedGridTables(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen) {
    const tables = document.querySelectorAll("table.gridTable");
    for (let t = 0; t < tables.length; t++) {
      const table = tables[t];
      if (hudEl && hudEl.contains(table)) continue;

      const allTrs = table.querySelectorAll("tr");
      const outerRows = [];
      for (let r = 0; r < allTrs.length; r++) {
        if (allTrs[r].closest("table") === table) {
          outerRows.push(allTrs[r]);
          clearRowHighlight(allTrs[r]);
        }
      }

      if (!hasTargets) continue;
      const ownerCode = resolveGridTableCourseCode(table);
      const target = ownerCode ? targetMap.get(ownerCode) : null;
      if (!target) continue;

      nextSeen.add(ownerCode);
      const normTo = normalizeGroup(target.to_group);
      const normFrom = normalizeGroup(target.from_group);
      let hasExactTo = false;
      let hasExactFrom = false;
      for (let i = 0; i < outerRows.length; i++) {
        const tdsCheck = getDirectCells(outerRows[i]);
        if (tdsCheck.length < 8) continue;
        const rawG = getCellOwnText(tdsCheck[0]);
        if (!isValidGroupCode(rawG)) continue;
        const normG = normalizeGroup(rawG);
        if (normTo && normG === normTo) hasExactTo = true;
        if (normFrom && normG === normFrom) hasExactFrom = true;
      }
      let scrollTargetRow = null;

      for (let i = 0; i < outerRows.length; i++) {
        const row = outerRows[i];
        const tds = getDirectCells(row);
        if (tds.length < 8) continue;

        const rawGroup = getCellOwnText(tds[0]);
        if (!isValidGroupCode(rawGroup)) continue;
        const normGroup = normalizeGroup(rawGroup);

        const seatText = getCellOwnText(tds[1]);
        const seatMatch = SEATS_RE.exec(seatText);
        const isFull = seatMatch
          ? Number(seatMatch[2]) === 0 || Number(seatMatch[1]) >= Number(seatMatch[2])
          : false;

        const nextRow = i + 1 < outerRows.length ? outerRows[i + 1] : null;
        const pairedRow = isPairedScheduleRow(nextRow) ? nextRow : null;

        const isToMatch = Boolean(
          normTo && (hasExactTo ? normGroup === normTo : groupsMatch(target.to_group, rawGroup))
        );
        const isFromMatch = Boolean(
          target.action === "swap_d1" &&
            normFrom &&
            (hasExactFrom ? normGroup === normFrom : groupsMatch(target.from_group, rawGroup))
        );

        if (isToMatch) {
          row.classList.add("bkplan-tm-sec-target", "bkplan-tm-sec-pair-top");
          if (pairedRow) {
            pairedRow.classList.add("bkplan-tm-sec-target", "bkplan-tm-sec-pair-bot");
          }
          appendBadge(tds[0], "★ ĐÚNG NHÓM BK PLAN", "bkplan-tm-badge-emerald-solid");
          if (isFull) {
            appendBadge(tds[1], "⚠ ĐÃ ĐẦY", "bkplan-tm-badge-rose");
          }
          if (!scrollTargetRow) scrollTargetRow = row;
        } else if (isFromMatch) {
          row.classList.add("bkplan-tm-sec-swap-old", "bkplan-tm-sec-pair-top");
          if (pairedRow) {
            pairedRow.classList.add("bkplan-tm-sec-swap-old", "bkplan-tm-sec-pair-bot");
          }
          appendBadge(
            tds[0],
            `⇄ Nhóm Đ1 cũ (đổi sang ${target.to_group || "?"})`,
            "bkplan-tm-badge-amber"
          );
        } else if (dimOn) {
          row.classList.add("bkplan-tm-row-dim");
          if (pairedRow) pairedRow.classList.add("bkplan-tm-row-dim");
        }

        if (pairedRow) i += 1;
      }

      const gridScrollKey = getPlanSessionKey() + "|" + ownerCode + "|" + normTo;
      if (
        scrollTargetRow &&
        autoScrollOn &&
        canAutoScrollNow() &&
        !autoScrolledGridKeys.has(gridScrollKey)
      ) {
        autoScrolledGridKeys.add(gridScrollKey);
        try {
          scrollTargetRow.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "center",
          });
        } catch {
          // Ignore scroll errors on detached elements.
        }
      }
    }
  }

  function highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen, extraConflicts) {
    const clashByCode = new Map();
    if (Array.isArray(extraConflicts)) {
      for (let i = 0; i < extraConflicts.length; i++) {
        const entry = extraConflicts[i];
        if (entry && entry.code && Array.isArray(entry.clashesWith) && entry.clashesWith.length > 0) {
          clashByCode.set(entry.code, entry.clashesWith[0]);
        }
      }
    }

    const panels = document.querySelectorAll(".panel");
    for (let p = 0; p < panels.length; p++) {
      const panel = panels[p];
      if (hudEl && hudEl.contains(panel)) continue;
      if (
        typeof panel.closest === "function" &&
        (panel.closest(".modal") || panel.closest('[role="dialog"]'))
      ) {
        continue;
      }
      panel.classList.remove("bkplan-tm-d1-drop", "bkplan-tm-d1-swap-active");
      const oldSwapBtns = panel.querySelectorAll(".bkplan-tm-swap-btn-target");
      for (let s = 0; s < oldSwapBtns.length; s++) {
        oldSwapBtns[s].classList.remove("bkplan-tm-swap-btn-target");
      }
      if (!isLeafCoursePanel(panel)) continue;

      const titleEl = panel.querySelector(".panel-title");
      if (!titleEl) continue;
      if (typeof titleEl.closest === "function" && titleEl.closest(".panel") !== panel) continue;

      const oldTitleBadges = titleEl.querySelectorAll(".bkplan-tm-badge");
      for (let b = 0; b < oldTitleBadges.length; b++) oldTitleBadges[b].remove();

      const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
      const code = m ? m[1] : "";
      if (!code) continue;

      const rows = panel.querySelectorAll("table tr");
      for (let r = 0; r < rows.length; r++) {
        if (typeof rows[r].closest === "function") {
          if (rows[r].closest("table.gridTable")) continue;
          if (rows[r].closest(".panel") !== panel) continue;
        }
        clearRowHighlight(rows[r]);
      }

      if (!hasTargets) continue;
      const target = targetMap.get(code);
      if (!target) {
        const clash = clashByCode.get(code);
        if (clash) {
          appendBadge(
            titleEl,
            `⚠ Trùng giờ ${clash.overlap} với ${clash.code}`,
            "bkplan-tm-badge-amber"
          );
        }
        continue;
      }

      nextSeen.add(code);
      if (target.action === "drop_d1") {
        panel.classList.add("bkplan-tm-d1-drop");
        appendBadge(titleEl, "✕ CẦN HỦY MÔN Đ1 NÀY", "bkplan-tm-badge-rose");
      }
      const normFrom = normalizeGroup(target.from_group);
      const normTo = normalizeGroup(target.to_group);
      const keepLabel =
        target.action === "keep_d1" && !target._reconciled ? "✓ Giữ nguyên Đ1" : "✓ Đã đúng nhóm";
      let matchedTargetGroup = false;
      let matchedOldSwapGroup = false;

      for (let r = 0; r < rows.length; r++) {
        const row = rows[r];
        if (typeof row.closest === "function") {
          if (row.closest("table.gridTable")) continue;
          if (row.closest(".panel") !== panel) continue;
        }
        const tds = getDirectCells(row);
        if (tds.length === 0) continue;

        const firstTxt = getCellOwnText(tds[0]);
        if (!isValidGroupCode(firstTxt)) continue;

        if (target.action === "drop_d1") {
          if (!normFrom || groupsMatch(target.from_group, firstTxt)) {
            row.classList.add("bkplan-tm-d1-drop");
            appendBadge(tds[0], "✕ CẦN HỦY MÔN Đ1 NÀY", "bkplan-tm-badge-rose");
          }
        } else if (normTo && groupsMatch(target.to_group, firstTxt)) {
          row.classList.add("bkplan-tm-d1-keep");
          appendBadge(tds[0], keepLabel, "bkplan-tm-badge-emerald");
          matchedTargetGroup = true;
        } else if (target.action === "swap_d1" && (!normFrom || groupsMatch(target.from_group, firstTxt))) {
          row.classList.add("bkplan-tm-d1-swap");
          appendBadge(tds[0], `⇄ Cần đổi → ${target.to_group || "?"}`, "bkplan-tm-badge-amber");
          matchedOldSwapGroup = true;
        }
      }

      if (target.action === "drop_d1") {
        // Title badge already applied above
      } else if (matchedTargetGroup) {
        appendBadge(titleEl, keepLabel, "bkplan-tm-badge-emerald");
      } else if (matchedOldSwapGroup || target.action === "swap_d1") {
        appendBadge(titleEl, `⇄ Cần đổi → ${target.to_group || "?"}`, "bkplan-tm-badge-amber");
        if (target.action === "swap_d1") {
          const swapBtn = findSwapButtonInPanel(panel);
          if (swapBtn) {
            swapBtn.classList.add("bkplan-tm-swap-btn-target");
          }
          if (stepMachine.code === code) {
            panel.classList.add("bkplan-tm-d1-swap-active");
          }
        }
      } else if (target.action === "keep_d1") {
        appendBadge(titleEl, keepLabel, "bkplan-tm-badge-emerald");
      }
    }
  }

  function highlightSwapGroupModals(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen) {
    const modals = findVisibleSwapGroupModals();
    for (let m = 0; m < modals.length; m++) {
      const entry = modals[m];
      const modal = entry.modal;
      const table = entry.table;
      const courseCode = entry.courseCode;

      const allTrs = table.querySelectorAll("tr");
      for (let r = 0; r < allTrs.length; r++) {
        if (!allTrs[r].closest || allTrs[r].closest("table") === table) {
          clearRowHighlight(allTrs[r]);
        }
      }
      const prevCtas = modal.querySelectorAll(".bkplan-tm-swap-cta-target");
      for (let c = 0; c < prevCtas.length; c++) {
        prevCtas[c].classList.remove("bkplan-tm-swap-cta-target");
      }

      if (!hasTargets || !courseCode) continue;
      const target = targetMap.get(courseCode);
      if (!target) continue;

      nextSeen.add(courseCode);
      const groups = parseSwapModalGroups(table);
      const normTo = normalizeGroup(target.to_group);
      const normFrom = normalizeGroup(target.from_group);
      let hasExactTo = false;
      let hasExactFrom = false;
      for (let i = 0; i < groups.length; i++) {
        if (normTo && groups[i].normGroup === normTo) hasExactTo = true;
        if (normFrom && groups[i].normGroup === normFrom) hasExactFrom = true;
      }

      let scrollTargetRow = null;
      for (let i = 0; i < groups.length; i++) {
        const g = groups[i];
        const isToMatch = Boolean(
          normTo && (hasExactTo ? g.normGroup === normTo : groupsMatch(target.to_group, g.rawGroup))
        );
        const isOldMatch = Boolean(
          g.isCurrentGroup ||
            (normFrom &&
              (hasExactFrom ? g.normGroup === normFrom : groupsMatch(target.from_group, g.rawGroup)))
        );

        const rowCount = g.rows.length;
        if (isToMatch) {
          for (let r = 0; r < rowCount; r++) {
            g.rows[r].classList.add("bkplan-tm-sec-target");
            if (r === 0) g.rows[r].classList.add("bkplan-tm-sec-pair-top");
            if (r === rowCount - 1) g.rows[r].classList.add("bkplan-tm-sec-pair-bot");
          }
          appendBadge(g.primaryTds[0], "★ ĐÚNG NHÓM BK PLAN", "bkplan-tm-badge-emerald-solid");
          if (g.swapCtaBtn && !g.isFull) {
            g.swapCtaBtn.classList.add("bkplan-tm-swap-cta-target");
          } else if (g.isFull) {
            const seatHost = g.primaryTds[2] || g.primaryTds[1] || g.primaryTds[0];
            appendBadge(seatHost, "⚠ ĐÃ ĐẦY", "bkplan-tm-badge-rose");
          }
          if (!scrollTargetRow) scrollTargetRow = g.primaryRow;
        } else if (isOldMatch) {
          for (let r = 0; r < rowCount; r++) {
            g.rows[r].classList.add("bkplan-tm-sec-swap-old");
            if (r === 0) g.rows[r].classList.add("bkplan-tm-sec-pair-top");
            if (r === rowCount - 1) g.rows[r].classList.add("bkplan-tm-sec-pair-bot");
          }
          appendBadge(
            g.primaryTds[0],
            `⇄ Nhóm hiện tại (đổi sang ${target.to_group || "?"})`,
            "bkplan-tm-badge-amber"
          );
        } else if (dimOn) {
          for (let r = 0; r < rowCount; r++) {
            g.rows[r].classList.add("bkplan-tm-row-dim");
          }
        }
      }

      const modalScrollKey = getPlanSessionKey() + "|" + courseCode + "|" + normTo;
      if (
        scrollTargetRow &&
        autoScrollOn &&
        canAutoScrollNow() &&
        !autoScrolledSwapModalKeys.has(modalScrollKey)
      ) {
        autoScrolledSwapModalKeys.add(modalScrollKey);
        try {
          scrollTargetRow.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "center",
          });
        } catch {
          // Ignore scroll errors on detached elements.
        }
      }
    }
  }


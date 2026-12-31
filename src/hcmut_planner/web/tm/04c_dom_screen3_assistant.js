  /* ---- Screen 3: Search Controls Detection & Guided Sequential Assistant ---- */

  function findScreen3SearchControls() {
    const inputs = document.querySelectorAll(SEARCH_INPUT_SELECTOR);
    let searchInput = null;
    for (let i = 0; i < inputs.length; i++) {
      const inp = inputs[i];
      if (hudEl && hudEl.contains(inp)) continue;
      if (inp.closest("#" + SEARCH_GUIDE_ID)) continue;
      if (!isElementVisible(inp)) continue;
      searchInput = inp;
      break;
    }
    if (!searchInput) return null;

    const group = searchInput.closest(".input-group") || searchInput.parentElement;
    if (!group) return null;

    let searchBtn = null;
    const scopes = [group];
    if (group.parentElement && group.parentElement !== document.body) {
      scopes.push(group.parentElement);
    }

    for (let s = 0; s < scopes.length && !searchBtn; s++) {
      const btns = scopes[s].querySelectorAll(
        'button, a, span.input-group-addon, input[type="button"]'
      );
      for (let b = 0; b < btns.length; b++) {
        const cand = btns[b];
        if (cand === searchInput) continue;
        if (hudEl && hudEl.contains(cand)) continue;
        if (cand.closest("#" + SEARCH_GUIDE_ID)) continue;
        if (!isElementVisible(cand)) continue;

        const txt = String(cand.tagName === "INPUT" ? cand.value || "" : cand.textContent || "").trim();
        const oc = String(cand.getAttribute("onclick") || "");
        if (isUnsafeSearchSubmitElement(cand)) continue;

        const hasSearchIcon = Boolean(
          cand.querySelector(".fa-search, .glyphicon-search, svg")
        );
        const hasSearchOnclick = /searchMonHoc/i.test(oc);
        const hasSearchText = /tìm/i.test(txt);

        if (hasSearchOnclick || hasSearchIcon || hasSearchText) {
          searchBtn = cand;
          break;
        }
      }
    }

    const effectiveGroup = searchBtn && group.contains(searchBtn) ? group : group.parentElement || group;
    hasEnteredScreen3 = true;
    return {
      input: searchInput,
      button: searchBtn,
      group: effectiveGroup,
      hostContainer: searchInput.closest(".input-group") || searchInput.parentElement,
    };
  }

  function findCourseRowByCode(code) {
    const rows = document.querySelectorAll('tr[onclick*="getThongTinNhomLopMonHoc"]');
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (hudEl && hudEl.contains(row)) continue;
      const info = extractCourseCodeFromRow(row);
      if (info && info.code === code) return row;
    }
    return null;
  }

  function inspectGridTableForTarget(target) {
    const tables = document.querySelectorAll("table.gridTable");
    const normTo = normalizeGroup(target.to_group);
    for (let t = 0; t < tables.length; t++) {
      const table = tables[t];
      if (hudEl && hudEl.contains(table)) continue;
      const ownerCode = resolveGridTableCourseCode(table);
      if (ownerCode !== target.code) continue;

      let fallbackMatch = null;
      const allTrs = table.querySelectorAll("tr");
      for (let r = 0; r < allTrs.length; r++) {
        const tr = allTrs[r];
        if (tr.closest("table") !== table) continue;
        const tds = getDirectCells(tr);
        if (tds.length < 8) continue;
        const rawGroup = getCellOwnText(tds[0]);
        if (!GROUP_CODE_RE.test(rawGroup)) continue;
        if (!normTo) continue;
        const normDom = normalizeGroup(rawGroup);
        if (normDom === normTo || (!fallbackMatch && groupsMatch(target.to_group, rawGroup))) {
          const seatText = getCellOwnText(tds[1]);
          const seatMatch = SEATS_RE.exec(seatText);
          const isFull = seatMatch
            ? Number(seatMatch[2]) === 0 || Number(seatMatch[1]) >= Number(seatMatch[2])
            : false;
          const info = { tableFound: true, groupFound: true, isFull, seatText };
          if (normDom === normTo) {
            return info;
          }
          fallbackMatch = info;
        }
      }
      if (fallbackMatch) return fallbackMatch;
      return { tableFound: true, groupFound: false, isFull: false, seatText: "" };
    }
    return { tableFound: false, groupFound: false, isFull: false, seatText: "" };
  }

  function detectSearchNotOpenMessage(searchCtx) {
    const scope =
      (searchCtx.hostContainer && searchCtx.hostContainer.parentElement) || document.body;
    const alerts = scope.querySelectorAll(".alert, .text-danger, .text-warning, td[colspan]");
    for (let i = 0; i < alerts.length; i++) {
      const node = alerts[i];
      if (hudEl && hudEl.contains(node)) continue;
      if (node.closest("#" + SEARCH_GUIDE_ID)) continue;
      if (!isElementVisible(node)) continue;
      const txt = String(node.textContent || "").trim();
      if (/không\s*tìm\s*thấy|không\s*mở\s*lớp|chưa\s*mở\s*lớp|không\s*có\s*dữ\s*liệu/i.test(txt)) {
        return true;
      }
    }
    return false;
  }

  function scrollToDropPanel(target, forceScroll) {
    if (!target) return null;
    const panel = findRegisteredPanelByCode(target.code);
    if (!panel) return null;
    const dropScrollKey = getPlanSessionKey() + "|" + target.code;
    if (forceScroll || (canAutoScrollNow() && !autoScrolledDropKeys.has(dropScrollKey))) {
      autoScrolledDropKeys.add(dropScrollKey);
      try {
        panel.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "center",
        });
      } catch {
        // Ignore scroll errors on detached elements.
      }
    }
    return panel;
  }

  function scrollToSwapPanel(target, forceScroll) {
    if (!target) return null;
    const panel = findRegisteredPanelByCode(target.code);
    if (!panel) return null;
    const swapBtn = findSwapButtonInPanel(panel);
    const scrollEl = swapBtn || panel;
    const swapScrollKey = getPlanSessionKey() + "|" + target.code;
    if (forceScroll || (canAutoScrollNow() && !autoScrolledSwapKeys.has(swapScrollKey))) {
      autoScrolledSwapKeys.add(swapScrollKey);
      try {
        scrollEl.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "center",
        });
      } catch {
        // Ignore scroll errors on detached elements.
      }
    }
    return { panel, swapBtn };
  }

  function findVisibleSwapGroupModals() {
    const out = [];
    const nodes = document.querySelectorAll('.modal, [role="dialog"]');
    const accepted = [];
    for (let i = 0; i < nodes.length; i++) {
      const node = nodes[i];
      if (!node || node.nodeType !== 1) continue;
      if (hudEl && hudEl.contains(node)) continue;
      if (!isElementVisible(node)) continue;
      let insideAccepted = false;
      for (let a = 0; a < accepted.length; a++) {
        if (accepted[a].contains(node)) {
          insideAccepted = true;
          break;
        }
      }
      if (insideAccepted) continue;

      const headings = node.querySelectorAll(".modal-title, .panel-title, .panel-heading, h1, h2, h3, h4");
      let headingBlob = "";
      let courseCode = "";
      for (let h = 0; h < headings.length; h++) {
        const txt = String(headings[h].textContent || "").trim();
        if (txt) {
          headingBlob += " " + txt;
          if (!courseCode) {
            const cm = COURSE_CODE_FIND_RE.exec(txt.toUpperCase());
            if (cm) courseCode = cm[1];
          }
        }
      }

      const fullText = String(node.textContent || "");
      if (!courseCode) {
        const cmAll = COURSE_CODE_FIND_RE.exec(fullText.toUpperCase());
        if (cmAll) courseCode = cmAll[1];
      }

      const tables = node.querySelectorAll("table");
      let targetTable = null;
      let tableMatchesSwap = false;
      for (let t = 0; t < tables.length; t++) {
        const tbl = tables[t];
        if (tbl.classList && tbl.classList.contains("gridTable")) continue;
        if (typeof tbl.closest === "function" && tbl.closest("table.gridTable")) continue;
        const tblText = String(tbl.textContent || "");
        const hasNhomLopHeader = /nhóm\s*lớp/i.test(tblText);
        const hasMaxCol = /số\s*sv\s*tối\s*đa/i.test(tblText);
        const hasChuyenBtn = Boolean(
          /chuyển\s*nhóm/i.test(tblText) ||
            tbl.querySelector('[onclick*="chuyenNhom"], [onclick*="doiNhom"]')
        );
        if (hasNhomLopHeader && (hasMaxCol || hasChuyenBtn)) {
          targetTable = tbl;
          tableMatchesSwap = true;
          break;
        }
        if (!targetTable && hasNhomLopHeader) {
          targetTable = tbl;
        }
      }

      const isSwapModal =
        tableMatchesSwap ||
        /đổi\s*nhóm|chuyển\s*nhóm/i.test(headingBlob) ||
        (/đổi\s*nhóm|chuyển\s*nhóm/i.test(fullText) && Boolean(targetTable));
      if (!isSwapModal || !targetTable) continue;

      accepted.push(node);
      out.push({ modal: node, table: targetTable, courseCode });
    }
    return out;
  }

  function rowHasCurrentGroupCheckmark(tr, tds) {
    if (!tr) return false;
    if (
      typeof tr.querySelector === "function" &&
      tr.querySelector(".fa-check, .fa-check-circle, .glyphicon-ok")
    ) {
      return true;
    }
    const lastTd = tds && tds.length > 0 ? tds[tds.length - 1] : null;
    if (lastTd) {
      const lastTxt = getCellOwnText(lastTd);
      if (/[✓✔]/.test(lastTxt) || /đang\s*học|hiện\s*tại|đã\s*đăng\s*ký/i.test(lastTxt)) {
        return true;
      }
    }
    return false;
  }

  function findSwapCtaButtonInRow(tr) {
    if (!tr || typeof tr.querySelectorAll !== "function") return null;
    const btns = tr.querySelectorAll('button, a, input[type="button"], input[type="submit"]');
    for (let i = 0; i < btns.length; i++) {
      const btn = btns[i];
      if (!btn || btn.disabled || btn.getAttribute("aria-disabled") === "true") continue;
      if (!isElementVisible(btn)) continue;
      const bTxt = String(btn.tagName === "INPUT" ? btn.value || "" : btn.textContent || "").trim();
      const bOc = String(btn.getAttribute("onclick") || "");
      if (/chuyển\s*nhóm|chuyen\s*nhom|chuyenNhom|đổi\s*nhóm|doiNhom|chọn/i.test(bTxt + " " + bOc)) {
        return btn;
      }
    }
    return null;
  }

  function parseSwapModalGroups(table) {
    const groups = [];
    if (!table || typeof table.querySelectorAll !== "function") return groups;

    let maxColIdx = 1;
    let regColIdx = 2;
    const allTrs = table.querySelectorAll("tr");
    let currentGroup = null;

    for (let r = 0; r < allTrs.length; r++) {
      const tr = allTrs[r];
      if (typeof tr.closest === "function" && tr.closest("table") !== table) continue;

      const ths = [];
      const kids = tr.children || [];
      for (let k = 0; k < kids.length; k++) {
        if (kids[k].tagName === "TH") ths.push(kids[k]);
      }
      if (ths.length > 0) {
        for (let c = 0; c < ths.length; c++) {
          const hTxt = String(ths[c].textContent || "").trim().toLowerCase();
          if (/tối\s*đa|\bmax\b/.test(hTxt)) maxColIdx = c;
          else if (/số\s*sv\s*đăng\s*ký|đã\s*đk|đã\s*đăng\s*ký/.test(hTxt)) regColIdx = c;
        }
        continue;
      }

      const tds = getDirectCells(tr);
      if (tds.length === 0) continue;

      const firstTxt = getCellOwnText(tds[0]);
      const isDayContinuation = tds.length <= 4 && parseExplicitDayCell(firstTxt) > 0;
      const isPrimaryRow = Boolean(firstTxt && GROUP_CODE_RE.test(firstTxt) && !isDayContinuation);

      if (isPrimaryRow) {
        let seatText = "";
        let isFull = false;
        const combinedSeat = tds.length > 1 ? SEATS_RE.exec(getCellOwnText(tds[1])) : null;
        if (combinedSeat) {
          const regN = Number(combinedSeat[1]);
          const maxN = Number(combinedSeat[2]);
          seatText = `${regN}/${maxN}`;
          isFull = maxN === 0 || regN >= maxN;
        } else if (tds.length > Math.max(maxColIdx, regColIdx)) {
          const maxRaw = getCellOwnText(tds[maxColIdx]);
          const regRaw = getCellOwnText(tds[regColIdx]);
          if (/^\d+$/.test(maxRaw) && /^\d+$/.test(regRaw)) {
            const maxN = Number(maxRaw);
            const regN = Number(regRaw);
            seatText = `${regN}/${maxN}`;
            isFull = maxN === 0 || regN >= maxN;
          }
        }

        const swapCtaBtn = findSwapCtaButtonInRow(tr);
        const isCurrentGroup = rowHasCurrentGroupCheckmark(tr, tds);
        currentGroup = {
          rawGroup: firstTxt,
          normGroup: normalizeGroup(firstTxt),
          primaryRow: tr,
          primaryTds: tds,
          rows: [tr],
          swapCtaBtn,
          isCurrentGroup,
          isFull,
          seatText,
        };
        groups.push(currentGroup);
      } else if (currentGroup) {
        currentGroup.rows.push(tr);
        if (!currentGroup.swapCtaBtn) {
          currentGroup.swapCtaBtn = findSwapCtaButtonInRow(tr);
        }
        if (!currentGroup.isCurrentGroup && rowHasCurrentGroupCheckmark(tr, tds)) {
          currentGroup.isCurrentGroup = true;
        }
      }
    }

    return groups;
  }

  function inspectSwapGroupModalForTarget(target) {
    if (!target || !target.code) {
      return { modalFound: false, groupFound: false, isFull: false, seatText: "", modal: null, group: null };
    }
    const modals = findVisibleSwapGroupModals();
    const normTo = normalizeGroup(target.to_group);
    for (let m = 0; m < modals.length; m++) {
      const entry = modals[m];
      if (entry.courseCode !== target.code) continue;
      const groups = parseSwapModalGroups(entry.table);
      let fallbackMatch = null;
      for (let g = 0; g < groups.length; g++) {
        const grp = groups[g];
        if (!normTo) continue;
        if (grp.normGroup === normTo) {
          return {
            modalFound: true,
            groupFound: true,
            isFull: grp.isFull,
            seatText: grp.seatText,
            modal: entry.modal,
            group: grp,
          };
        }
        if (!fallbackMatch && groupsMatch(target.to_group, grp.rawGroup)) {
          fallbackMatch = grp;
        }
      }
      if (fallbackMatch) {
        return {
          modalFound: true,
          groupFound: true,
          isFull: fallbackMatch.isFull,
          seatText: fallbackMatch.seatText,
          modal: entry.modal,
          group: fallbackMatch,
        };
      }
      return {
        modalFound: true,
        groupFound: false,
        isFull: false,
        seatText: "",
        modal: entry.modal,
        group: null,
      };
    }
    return { modalFound: false, groupFound: false, isFull: false, seatText: "", modal: null, group: null };
  }

  function scrollToSwapModalTarget(target, forceScroll) {
    const info = inspectSwapGroupModalForTarget(target);
    if (!info.modalFound || !info.group || !info.group.primaryRow) return info;
    const modalScrollKey =
      getPlanSessionKey() + "|" + target.code + "|" + normalizeGroup(target.to_group);
    if (forceScroll || (canAutoScrollNow() && !autoScrolledSwapModalKeys.has(modalScrollKey))) {
      autoScrolledSwapModalKeys.add(modalScrollKey);
      try {
        info.group.primaryRow.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "center",
        });
      } catch {
        // Ignore scroll errors on detached elements.
      }
    }
    return info;
  }

  function scrollToSearchArea(searchCtx, forceScroll, stepCode) {
    if (!searchCtx) return false;
    if (!forceScroll && !canAutoScrollNow()) return false;
    const searchScrollKey = stepCode ? getPlanSessionKey() + "|" + stepCode : "";
    if (!forceScroll && searchScrollKey && autoScrolledSearchKeys.has(searchScrollKey)) {
      return false;
    }
    const guideEl = document.getElementById(SEARCH_GUIDE_ID) || ensureSearchGuideDom(searchCtx);
    const targetEl =
      (guideEl && guideEl.isConnected && isElementVisible(guideEl) ? guideEl : null) ||
      (searchCtx.hostContainer && searchCtx.hostContainer.isConnected
        ? searchCtx.hostContainer
        : null) ||
      searchCtx.input;
    if (!targetEl || !targetEl.isConnected) return false;
    if (!forceScroll && isElementInViewport(targetEl)) return false;
    if (searchScrollKey) {
      autoScrolledSearchKeys.add(searchScrollKey);
    }
    try {
      targetEl.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "start",
      });
      return true;
    } catch {
      return false;
    }
  }

  function triggerSearchForTarget(target) {
    const searchCtx = findScreen3SearchControls();
    if (!searchCtx || !target) return false;
    if (target.action === "drop_d1") {
      resetStepMachine(target.code);
      stepMachine.lastStepUsedBottomPanel = true;
      const panel = scrollToDropPanel(target, true);
      const grpPart = target.from_group ? ` (${target.from_group})` : "";
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = panel
        ? `⏸ Chờ bạn tự bấm "Hủy" ${target.code}${grpPart}`
        : `✓ Đã hủy ${target.code} trên MyBK`;
      stepMachine.statusTone = panel ? "warn" : "ok";
      renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
      return true;
    }

    const swapModalInfo = scrollToSwapModalTarget(target, true);
    if (swapModalInfo.modalFound) {
      resetStepMachine(target.code);
      stepMachine.lastStepUsedBottomPanel = true;
      if (swapModalInfo.groupFound && !swapModalInfo.isFull) {
        stepMachine.phase = "awaiting_user";
        stepMachine.statusText = `⏸ Đang mở bảng Đổi nhóm ${target.code} — bấm "Chuyển nhóm" dòng ${target.to_group}`;
        stepMachine.statusTone = "ok";
      } else if (swapModalInfo.groupFound && swapModalInfo.isFull) {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Nhóm ${target.to_group} đã đầy (${swapModalInfo.seatText}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      } else {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Không thấy nhóm ${target.to_group} (${target.code}) trong bảng Đổi nhóm — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      }
      renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
      return true;
    }

    if (
      target.action === "swap_d1" &&
      !inspectGridTableForTarget(target).tableFound &&
      hasPanelSwapButtonForTarget(target)
    ) {
      resetStepMachine(target.code);
      stepMachine.lastStepUsedBottomPanel = true;
      const swapCtx = scrollToSwapPanel(target, true);
      if (swapCtx && swapCtx.panel) {
        syncActiveSwapPanelClass(swapCtx.panel);
      }
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = `⏸ Cuộn tới ${target.code} — bấm nút ⇄ để đổi sang ${target.to_group || "nhóm mới"}`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
      return true;
    }

    resetStepMachine(target.code);
    searchCtx.input.value = target.code;
    stepMachine.phase = "searched";
    stepMachine.statusText = `🔎 Đang tìm ${target.code}...`;
    stepMachine.statusTone = "info";
    renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
    scrollToSearchArea(searchCtx, true, target.code);
    if (searchCtx.button) {
      const btnRef = searchCtx.button;
      const expectedCode = target.code;
      setTimeout(() => {
        if (stepMachine.code !== expectedCode) return;
        if (safeReadOnlyInteract(btnRef, "search_submit")) {
          scheduleHighlights();
        } else if (stepMachine.phase === "searched") {
          stepMachine.phase = "idle";
          stepMachine.searchFailedCode = expectedCode;
          stepMachine.statusText = `Đã điền ${expectedCode} — bấm nút Tìm hoặc Enter để mở danh sách`;
          stepMachine.statusTone = "warn";
          const ctxNow = findScreen3SearchControls();
          if (ctxNow) {
            renderScreen3SearchGuide(
              ctxNow,
              liveRegisteredMap,
              liveEffectiveTargets,
              liveExtraConflicts
            );
          }
        }
      }, 0);
    }
    return true;
  }

  function advanceToNextStep(actionable, regMap) {
    if (actionable.length === 0) {
      resetStepMachine("");
      return;
    }
    const curIdx = actionable.findIndex((t) => t.code === stepMachine.code);
    const prevTarget = curIdx >= 0 ? actionable[curIdx] : null;
    const prevUsedBottomPanel = Boolean(
      stepMachine.lastStepUsedBottomPanel ||
        (prevTarget &&
          (prevTarget.action === "drop_d1" ||
            (prevTarget.action === "swap_d1" && hasPanelSwapButtonForTarget(prevTarget))))
    );
    const startIdx = curIdx >= 0 ? curIdx + 1 : 0;
    for (let offset = 0; offset < actionable.length; offset++) {
      const cand = actionable[(startIdx + offset) % actionable.length];
      if (!isTargetDoneOrCompleted(cand, regMap)) {
        const nextNeedsSearch = Boolean(
          cand.action === "new" || (cand.action === "swap_d1" && !hasPanelSwapButtonForTarget(cand))
        );
        const cameFromBottomPanel = prevUsedBottomPanel && nextNeedsSearch;
        resetStepMachine(cand.code, { scrollToSearch: cameFromBottomPanel });
        return;
      }
    }
    resetStepMachine("");
    stepMachine.phase = "done_all";
  }

  function ensureSearchGuideDom(searchCtx) {
    let guide = document.getElementById(SEARCH_GUIDE_ID);
    if (guide) return guide;
    if (!searchCtx || !searchCtx.hostContainer || !searchCtx.hostContainer.parentElement) {
      return null;
    }

    guide = createNode("div", "bkplan-tm-search-guide");
    guide.id = SEARCH_GUIDE_ID;
    guide.setAttribute("role", "region");
    guide.setAttribute("aria-label", "BK Plan Trợ lý tìm môn tuần tự");

    const topRow = createNode("div", "bkplan-tm-sg-top");
    const stepBadge = createNode("span", "bkplan-tm-sg-badge");
    stepBadge.setAttribute("data-sg-role", "badge");
    topRow.appendChild(stepBadge);

    const statusLine = createNode("span", "bkplan-tm-sg-status");
    statusLine.setAttribute("data-sg-role", "status");
    topRow.appendChild(statusLine);
    guide.appendChild(topRow);

    const warnLine = createNode("div", "bkplan-tm-sg-warn");
    warnLine.setAttribute("data-sg-role", "extra-warn");
    warnLine.setAttribute("role", "status");
    warnLine.hidden = true;
    guide.appendChild(warnLine);

    const ctrlRow = createNode("div", "bkplan-tm-sg-controls");

    const btnSearch = createNode(
      "button",
      "bkplan-tm-btn bkplan-tm-btn-primary bkplan-tm-sg-btn",
      "🔍 Tìm bước này"
    );
    btnSearch.setAttribute("type", "button");
    btnSearch.setAttribute("data-sg-role", "btn-search");
    btnSearch.addEventListener("click", () => {
      const actionable = getActionableTargets(liveEffectiveTargets);
      const active =
        actionable.find((t) => t.code === stepMachine.code) ||
        actionable.find((t) => !isTargetDoneOrCompleted(t, liveRegisteredMap));
      if (active) {
        triggerSearchForTarget(active);
      }
    });
    ctrlRow.appendChild(btnSearch);

    const btnNext = createNode(
      "button",
      "bkplan-tm-btn bkplan-tm-btn-ghost bkplan-tm-sg-btn",
      "Bước tiếp theo →"
    );
    btnNext.setAttribute("type", "button");
    btnNext.setAttribute("data-sg-role", "btn-next");
    btnNext.addEventListener("click", () => {
      const actionable = getActionableTargets(liveEffectiveTargets);
      advanceToNextStep(actionable, liveRegisteredMap);
      applyHighlights();
    });
    ctrlRow.appendChild(btnNext);

    const chkLabel = createNode("label", "bkplan-tm-toggle bkplan-tm-sg-toggle");
    const chk = createNode("input");
    chk.setAttribute("type", "checkbox");
    chk.setAttribute("data-sg-role", "chk-auto");
    chk.checked = Boolean(state.prefs.autoStepSearch);
    chk.addEventListener("change", () => {
      state.prefs.autoStepSearch = Boolean(chk.checked);
      if (autoStepCheckboxEl) autoStepCheckboxEl.checked = state.prefs.autoStepSearch;
      saveState();
      if (state.prefs.autoStepSearch && stepMachine.phase === "idle") {
        applyHighlights();
      }
    });
    chkLabel.appendChild(chk);
    chkLabel.appendChild(createNode("span", "", "Tự điền & tìm theo thứ tự"));
    ctrlRow.appendChild(chkLabel);

    guide.appendChild(ctrlRow);
    searchCtx.hostContainer.parentElement.insertBefore(guide, searchCtx.hostContainer);
    return guide;
  }

  function renderScreen3SearchGuide(searchCtx, regMap, effectiveTargets, extraConflicts) {
    const existing = document.getElementById(SEARCH_GUIDE_ID);
    const effTargets = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(regMap);
    const actionable = getActionableTargets(effTargets);
    const conflicts = Array.isArray(extraConflicts) ? extraConflicts : liveExtraConflicts;
    const warnText = formatExtraConflictsWarning(conflicts, state.source === "share");
    const shouldShowDoneBanner =
      effTargets.length > 0 &&
      (state.source === "share" ||
        Boolean(warnText) ||
        stepMachine.phase === "done_all" ||
        Boolean(stepMachine.waitingAdvanceFrom));

    if (!searchCtx || (actionable.length === 0 && !shouldShowDoneBanner)) {
      if (existing) existing.remove();
      return;
    }

    const guide = ensureSearchGuideDom(searchCtx);
    if (!guide) return;

    const badgeEl = guide.querySelector('[data-sg-role="badge"]');
    const statusLineEl = guide.querySelector('[data-sg-role="status"]');
    const warnEl = guide.querySelector('[data-sg-role="extra-warn"]');
    const btnSearchEl = guide.querySelector('[data-sg-role="btn-search"]');
    const btnNextEl = guide.querySelector('[data-sg-role="btn-next"]');
    const chkAutoEl = guide.querySelector('[data-sg-role="chk-auto"]');

    if (chkAutoEl) chkAutoEl.checked = Boolean(state.prefs.autoStepSearch);
    if (warnEl) {
      warnEl.textContent = warnText;
      warnEl.hidden = !warnText;
    }

    const total = actionable.length;
    if (total === 0) {
      if (badgeEl) {
        badgeEl.className = "bkplan-tm-sg-badge is-ok";
        badgeEl.textContent = `✓ Đã đúng ${effTargets.length}/${effTargets.length} môn`;
      }
      if (statusLineEl) {
        statusLineEl.className = "bkplan-tm-sg-status is-ok";
        statusLineEl.textContent = `🎉 Đã đủ tất cả ${effTargets.length}/${effTargets.length} môn đúng nhóm trên MyBK!`;
      }
      if (btnSearchEl) {
        btnSearchEl.textContent = "🔍 Tìm bước này";
        btnSearchEl.disabled = true;
      }
      if (btnNextEl) btnNextEl.disabled = true;
      return;
    }

    let doneCount = 0;
    for (let i = 0; i < total; i++) {
      if (isTargetDoneOrCompleted(actionable[i], regMap)) doneCount += 1;
    }

    if (stepMachine.phase === "done_all" || doneCount >= total) {
      if (badgeEl) {
        badgeEl.className = "bkplan-tm-sg-badge is-ok";
        badgeEl.textContent = `✓ ${total}/${total} bước`;
      }
      if (statusLineEl) {
        statusLineEl.className = "bkplan-tm-sg-status is-ok";
        statusLineEl.textContent = `🎉 Đã hoàn tất đủ ${total}/${total} bước!`;
      }
      if (btnSearchEl) {
        btnSearchEl.textContent = "🔍 Tìm bước này";
        btnSearchEl.disabled = true;
      }
      if (btnNextEl) btnNextEl.disabled = true;
      return;
    }

    const activeIdx = actionable.findIndex((t) => t.code === stepMachine.code);
    const active = activeIdx >= 0 ? actionable[activeIdx] : actionable[0];
    const stepNo = (activeIdx >= 0 ? activeIdx : 0) + 1;

    if (badgeEl) {
      badgeEl.className =
        active.action === "drop_d1"
          ? "bkplan-tm-sg-badge is-rose"
          : active.action === "swap_d1"
            ? "bkplan-tm-sg-badge is-amber"
            : "bkplan-tm-sg-badge is-emerald";
      const actionLabel =
        active.action === "drop_d1"
          ? active.from_group
            ? `HỦY Đ1 (${active.from_group})`
            : "HỦY MÔN Đ1"
          : active.action === "swap_d1"
            ? `ĐỔI Đ1: ${active.from_group || "Đ1"} → ${active.to_group || "?"}`
            : `Nhóm ${active.to_group || "?"} · ĐĂNG KÝ MỚI`;
      badgeEl.textContent = `Bước ${stepNo}/${total} · ${active.code} · ${actionLabel}`;
    }

    const activeHasPanelSwap = hasPanelSwapButtonForTarget(active);

    if (statusLineEl) {
      const grpPart = active.from_group ? ` (${active.from_group})` : "";
      statusLineEl.className = "bkplan-tm-sg-status is-" + (stepMachine.statusTone || "info");
      statusLineEl.textContent =
        stepMachine.statusText ||
        (active.action === "drop_d1"
          ? `⏸ Chờ bạn tự bấm "Hủy" ${active.code}${grpPart}`
          : activeHasPanelSwap
            ? `⏸ Cuộn tới ${active.code} — bấm nút ⇄ để đổi sang ${active.to_group || "nhóm mới"}`
            : `Sẵn sàng tìm ${active.code} (${active.to_group || "nhóm BK Plan"})`);
    }

    if (btnSearchEl) {
      btnSearchEl.textContent =
        active.action === "drop_d1"
          ? "↓ Cuộn tới môn cần hủy"
          : activeHasPanelSwap
            ? "↓ Cuộn tới nút ⇄ đổi nhóm"
            : "🔍 Tìm bước này";
      btnSearchEl.disabled = false;
    }
    if (btnNextEl) btnNextEl.disabled = total <= 1;
  }

  function runScreen3SearchAssistant(regMap, effectiveTargets, extraConflicts) {
    const searchCtx = findScreen3SearchControls();
    const effTargets = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(regMap);
    const actionable = getActionableTargets(effTargets);
    const conflicts = Array.isArray(extraConflicts) ? extraConflicts : liveExtraConflicts;
    if (!searchCtx || effTargets.length === 0) {
      const oldGuide = document.getElementById(SEARCH_GUIDE_ID);
      if (oldGuide) oldGuide.remove();
      return;
    }

    // Check if current active step JUST completed in Danh sách đã đăng ký -> calm 400ms settle advance
    if (stepMachine.code) {
      const curTarget =
        actionable.find((t) => t.code === stepMachine.code) ||
        effTargets.find((t) => t.code === stepMachine.code);
      if (curTarget && (curTarget.action === "keep_d1" || isTargetDoneOrCompleted(curTarget, regMap))) {
        if (stepMachine.waitingAdvanceFrom !== curTarget.code) {
          stepMachine.waitingAdvanceFrom = curTarget.code;
          stepMachine.statusText =
            curTarget.action === "drop_d1"
              ? `✓ Đã hủy ${curTarget.code} — qua bước tiếp...`
              : `✓ Xong ${curTarget.code} (${curTarget.to_group}) — qua bước tiếp...`;
          stepMachine.statusTone = "ok";
          if (stepMachine.advanceTimer) clearTimeout(stepMachine.advanceTimer);
          stepMachine.advanceTimer = setTimeout(() => {
            stepMachine.advanceTimer = null;
            const freshEff = getEffectiveTargets(liveRegisteredMap);
            advanceToNextStep(getActionableTargets(freshEff), liveRegisteredMap);
            applyHighlights();
          }, ADVANCE_SETTLE_MS);
        }
        renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
        return;
      }
    }

    if (actionable.length === 0) {
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Pick initial incomplete active step if none selected or invalid
    let activeStep = actionable.find((t) => t.code === stepMachine.code);
    if (!activeStep || isTargetDoneOrCompleted(activeStep, regMap)) {
      activeStep = actionable.find((t) => !isTargetDoneOrCompleted(t, regMap)) || null;
      if (!activeStep) {
        resetStepMachine("");
        stepMachine.phase = "done_all";
        renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
        return;
      }
      resetStepMachine(activeStep.code);
    }

    // Drop D1 step: never search in Chọn môn học đăng ký; scroll to Danh sách đã đăng ký panel & HARD-STOP
    if (activeStep.action === "drop_d1") {
      stepMachine.lastStepUsedBottomPanel = true;
      scrollToDropPanel(activeStep, false);
      const grpPart = activeStep.from_group ? ` (${activeStep.from_group})` : "";
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = `⏸ Chờ bạn tự bấm "Hủy" ${activeStep.code}${grpPart}`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Check if MyBK "Đổi nhóm lớp" modal is ALREADY open for activeStep -> hard-stop at manual "Chuyển nhóm"
    const swapModalInfo = inspectSwapGroupModalForTarget(activeStep);
    if (swapModalInfo.modalFound) {
      stepMachine.lastStepUsedBottomPanel = true;
      if (swapModalInfo.groupFound && !swapModalInfo.isFull) {
        stepMachine.phase = "awaiting_user";
        stepMachine.statusText = `⏸ Đang mở bảng Đổi nhóm ${activeStep.code} — bấm "Chuyển nhóm" dòng ${activeStep.to_group}`;
        stepMachine.statusTone = "ok";
      } else if (swapModalInfo.groupFound && swapModalInfo.isFull) {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Nhóm ${activeStep.to_group} đã đầy (${swapModalInfo.seatText}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      } else {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Không thấy nhóm ${activeStep.to_group} (${activeStep.code}) trong bảng Đổi nhóm — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      }
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Panel-based Swap D1 step: if registered panel exposes a ⇄ swap button, jump straight to ⇄ & HARD-STOP
    const gridInfoPre = inspectGridTableForTarget(activeStep);
    if (
      activeStep.action === "swap_d1" &&
      !gridInfoPre.tableFound &&
      hasPanelSwapButtonForTarget(activeStep)
    ) {
      stepMachine.lastStepUsedBottomPanel = true;
      const swapCtx = scrollToSwapPanel(activeStep, false);
      if (swapCtx && swapCtx.panel) {
        syncActiveSwapPanelClass(swapCtx.panel);
      }
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = `⏸ Cuộn tới ${activeStep.code} — bấm nút ⇄ để đổi sang ${activeStep.to_group || "nhóm mới"}`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Immediate jump back up to search bar / guide when transitioning from drop_d1 or panel swap_d1 -> search step
    let scrolledUpThisPass = false;
    if (stepMachine.pendingScrollToSearch) {
      stepMachine.pendingScrollToSearch = false;
      const searchStepKey = getPlanSessionKey() + "|" + activeStep.code;
      if (canAutoScrollNow() && !autoScrolledSearchKeys.has(searchStepKey)) {
        ensureSearchGuideDom(searchCtx);
        scrolledUpThisPass = scrollToSearchArea(searchCtx, true, activeStep.code);
      }
    }

    // Check if expanded table.gridTable for activeStep is already visible
    const gridInfo = gridInfoPre;
    if (gridInfo.tableFound) {
      if (gridInfo.groupFound && !gridInfo.isFull) {
        stepMachine.phase = "awaiting_user";
        stepMachine.statusText = `⏸ Chờ bạn tự bấm "Chọn" ${activeStep.code} (${activeStep.to_group})`;
        stepMachine.statusTone = "ok";
      } else if (gridInfo.groupFound && gridInfo.isFull) {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Nhóm ${activeStep.to_group} đã đầy (${gridInfo.seatText}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      } else {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Không thấy nhóm ${activeStep.to_group} (${activeStep.code}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      }
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Check if course row for activeStep is in search results -> expand ONCE
    const courseRow = findCourseRowByCode(activeStep.code);
    if (courseRow) {
      if (
        state.prefs.autoStepSearch &&
        stepMachine.phase !== "expanded" &&
        stepMachine.phase !== "awaiting_user" &&
        stepMachine.phase !== "blocked_full_or_missing" &&
        stepMachine.expandFailedCode !== activeStep.code
      ) {
        stepMachine.phase = "expanded";
        stepMachine.statusText = `🔎 Đang mở nhóm lớp ${activeStep.code}...`;
        stepMachine.statusTone = "info";
        const expectedCode = activeStep.code;
        const targetGrpHint = activeStep.to_group ? ` ${activeStep.to_group}` : "";
        setTimeout(() => {
          if (stepMachine.code !== expectedCode) return;
          if (safeReadOnlyInteract(courseRow, "expand_course_row")) {
            scheduleHighlights();
          } else if (stepMachine.phase === "expanded") {
            stepMachine.phase = "idle";
            stepMachine.expandFailedCode = expectedCode;
            stepMachine.statusText = `Đã thấy ${expectedCode} — bấm trực tiếp vào dòng môn để mở nhóm${targetGrpHint}`;
            stepMachine.statusTone = "warn";
            const ctxNow = findScreen3SearchControls();
            if (ctxNow) {
              renderScreen3SearchGuide(
                ctxNow,
                liveRegisteredMap,
                liveEffectiveTargets,
                liveExtraConflicts
              );
            }
          }
        }, 0);
      } else if (stepMachine.phase === "idle" && stepMachine.expandFailedCode !== activeStep.code) {
        stepMachine.statusText = `Đã thấy ${activeStep.code} — bấm mở để chọn ${activeStep.to_group}`;
        stepMachine.statusTone = "info";
      }
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Check if search returned empty/not-open notice after we searched
    if (stepMachine.phase === "searched" && detectSearchNotOpenMessage(searchCtx)) {
      stepMachine.phase = "blocked_full_or_missing";
      stepMachine.statusText = `⚠ ${activeStep.code} chưa mở hoặc không tìm thấy — chờ kiểm tra`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Auto-fill and trigger read-only search ONCE when idle and autoStepSearch is ON
    if (
      state.prefs.autoStepSearch &&
      stepMachine.phase === "idle" &&
      stepMachine.searchFailedCode !== activeStep.code
    ) {
      searchCtx.input.value = activeStep.code;
      stepMachine.phase = "searched";
      stepMachine.statusText = `🔎 Đang tìm ${activeStep.code}...`;
      stepMachine.statusTone = "info";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      if (!scrolledUpThisPass) {
        scrollToSearchArea(searchCtx, false, activeStep.code);
      }
      if (searchCtx.button) {
        const btnRef = searchCtx.button;
        const expectedCode = activeStep.code;
        setTimeout(() => {
          if (stepMachine.code !== expectedCode) return;
          if (safeReadOnlyInteract(btnRef, "search_submit")) {
            scheduleHighlights();
          } else if (stepMachine.phase === "searched") {
            stepMachine.phase = "idle";
            stepMachine.searchFailedCode = expectedCode;
            stepMachine.statusText = `Đã điền ${expectedCode} — bấm nút Tìm hoặc Enter để mở danh sách`;
            stepMachine.statusTone = "warn";
            const ctxNow = findScreen3SearchControls();
            if (ctxNow) {
              renderScreen3SearchGuide(
                ctxNow,
                liveRegisteredMap,
                liveEffectiveTargets,
                liveExtraConflicts
              );
            }
          }
        }, 0);
      }
      return;
    }

    renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
  }


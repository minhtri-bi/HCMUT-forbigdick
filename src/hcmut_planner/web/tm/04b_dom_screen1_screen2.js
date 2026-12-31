  /* ---- Screen 1: Đợt Đăng ký Highlight, Auto-Scroll & Fast Read-Only Nav Open ---- */

  function getScreen1DotLockInfo(clickEl, rowEl) {
    const targets = [clickEl, rowEl];
    for (let i = 0; i < targets.length; i++) {
      const node = targets[i];
      if (!node || node.nodeType !== 1) continue;
      if (
        node.disabled ||
        node.getAttribute("aria-disabled") === "true" ||
        (node.classList && node.classList.contains("disabled"))
      ) {
        return { closed: true, reason: "" };
      }
      const oc = String(node.getAttribute("onclick") || "");
      const m = SCREEN1_DOT_LOCK_RE.exec(oc);
      if (m) {
        const khongDkRaw = String(m[1] || "").trim().toLowerCase();
        const reason = String(m[2] !== undefined ? m[2] : m[3] || "").trim();
        if (khongDkRaw === "true" || khongDkRaw === "1") {
          return { closed: true, reason };
        }
        return { closed: false, reason };
      }
    }
    return { closed: false, reason: "" };
  }

  function findScreen1DotClickTarget(row) {
    if (!row || row.tagName !== "TR") return null;
    if (hudEl && hudEl.contains(row)) return null;
    if (row.closest("table.gridTable") || row.closest(".gridTable")) return null;
    if (row.closest('tr[onclick*="getThongTinNhomLopMonHoc"]')) return null;

    const enclosingPanel = row.closest("div.panel, .panel");
    if (enclosingPanel) {
      const panelTitleEl = enclosingPanel.querySelector(".panel-title, .panel-heading");
      const panelTitleTxt = String(panelTitleEl ? panelTitleEl.textContent : "").trim();
      if (
        COURSE_CODE_FIND_RE.test(panelTitleTxt.toUpperCase()) ||
        /đã\s*đăng\s*ký/i.test(panelTitleTxt)
      ) {
        return null;
      }
    }

    const rowText = getRowJoinedText(row);
    if (!DOT_CODE_TEST_RE.test(rowText) || TM_NAV_MUTATION_KEYWORDS_RE.test(rowText)) {
      return null;
    }

    const rowOc = String(row.getAttribute("onclick") || "");
    if (SCREEN1_DOT_ONCLICK_RE.test(rowOc) && !TM_WRITE_FN_RE.test(rowOc)) {
      return isElementVisible(row) ? row : null;
    }

    const clickables = row.querySelectorAll(
      '[onclick*="getLichDangKyByDotDKId"], [onclick*="getDanhSachDotDK"], [onclick*="ketQuaDangKyView"]'
    );
    for (let i = 0; i < clickables.length; i++) {
      const cand = clickables[i];
      if (!cand || cand.disabled || cand.getAttribute("aria-disabled") === "true") continue;
      if (cand.closest("td:last-child")) continue;
      if (!isElementVisible(cand)) continue;
      const oc = String(cand.getAttribute("onclick") || "");
      const txt = String(cand.textContent || "").trim();
      if (TM_WRITE_FN_RE.test(oc) || TM_NAV_MUTATION_KEYWORDS_RE.test(txt)) continue;
      if (SCREEN1_DOT_ONCLICK_RE.test(oc)) {
        return cand;
      }
    }
    return null;
  }

  function scoreFallbackDotCode(dotCode, rowOnclick) {
    const norm = normalizeDotCode(dotCode), m = MAIN_DOT_RE.exec(norm);
    if (!m) return -1;
    const token = m[2].toUpperCase(), plain = /^(?:BS|HC|DC|NC)(\d*)$/.exec(token), compound = /^D(\d+)(?:_(BS|HC|DC)(\d*))?$/.exec(token);
    let roundRank = -1;
    if (plain) {
      const num = Number(plain[1]) || 1;
      roundRank = (token.startsWith("BS") ? 400 : token.startsWith("NC") ? 100 : 300) + Math.min(num, 99);
    } else if (compound) {
      const dNum = Math.min(Number(compound[1]) || 0, 9);
      roundRank = compound[2] === "BS" ? 400 + Math.min(Number(compound[3]) || 1, 99) : 200 + dNum * 10 + (compound[2] ? 1 : 0);
    }
    if (roundRank < 0) return -1;
    const openBonus = /getLichDangKyByDotDKId\s*\([^,]+,[^,]+,[^,]+,\s*(?:false|0|''|"")/i.test(String(rowOnclick || "")) ? 1000000 : 0;
    return openBonus + (Number(m[1]) || 0) * 1000 + roundRank;
  }

  function getRowJoinedText(tr) {
    if (!tr) return "";
    const cells = [];
    const children = tr.children || [];
    for (let i = 0; i < children.length; i++) {
      if (children[i].tagName === "TD" || children[i].tagName === "TH") {
        cells.push(getCellOwnText(children[i]));
      }
    }
    return cells.length > 0 ? cells.join(" ") : String(tr.textContent || "").trim();
  }

  function highlightDotRegistrationScreen(hasTargets, dimOn, autoScrollOn, regMap) {
    const candidateRows = [];
    const seenRowSet = new Set();

    function addCandidateRow(tr) {
      if (!tr || tr.tagName !== "TR" || seenRowSet.has(tr)) return;
      if (hudEl && hudEl.contains(tr)) return;
      if (tr.closest("table.gridTable")) return;
      const oc = String(tr.getAttribute("onclick") || "");
      if (oc.includes("getThongTinNhomLopMonHoc")) return;
      seenRowSet.add(tr);
      candidateRows.push(tr);
    }

    // 1. Direct onclick matches
    const clickableNodes = document.querySelectorAll(
      '[onclick*="getLichDangKyByDotDKId"], [onclick*="ketQuaDangKyView"], [onclick*="getDanhSachDotDK"]'
    );
    for (let i = 0; i < clickableNodes.length; i++) {
      const tr = clickableNodes[i].tagName === "TR" ? clickableNodes[i] : clickableNodes[i].closest("tr");
      addCandidateRow(tr);
    }

    // 2. Tables whose header mentions "Đợt Đăng ký" with HKxxx_ / DTxxx_ rows
    const allTables = document.querySelectorAll("table");
    for (let t = 0; t < allTables.length; t++) {
      const tbl = allTables[t];
      if ((hudEl && hudEl.contains(tbl)) || tbl.classList.contains("gridTable")) continue;
      const headTr = tbl.querySelector("thead tr") || tbl.querySelector("tr");
      const headerTxt = getRowJoinedText(headTr);
      if (!/đợt\s*đăng\s*ký/i.test(headerTxt)) continue;
      const trs = tbl.querySelectorAll("tbody tr, tr");
      for (let r = 0; r < trs.length; r++) {
        if (trs[r].querySelector("th")) continue;
        DOT_CODE_FIND_RE.lastIndex = 0;
        if (DOT_CODE_FIND_RE.test(getRowJoinedText(trs[r]))) {
          addCandidateRow(trs[r]);
        }
      }
    }

    if (candidateRows.length === 0) return;

    const onScreen2Or3 = Boolean(
      hasEnteredScreen3 || findScreen3SearchControls() || isScreen2D1TableVisible(regMap)
    );
    const allowDotAutoScroll = Boolean(autoScrollOn && !onScreen2Or3 && canAutoScrollNow());
    const allowDotAutoNav = Boolean(
      hasTargets && !onScreen2Or3 && !hasEnteredScreen3 && state.prefs.autoStepSearch !== false
    );

    // Group rows by enclosing table
    hasScreen1DotHighlights = false;
    const byTable = new Map();
    for (let i = 0; i < candidateRows.length; i++) {
      const tr = candidateRows[i];
      clearRowHighlight(tr);
      const tbl = tr.closest("table") || document.body;
      if (!byTable.has(tbl)) byTable.set(tbl, []);
      byTable.get(tbl).push(tr);
    }

    const wantedDot = normalizeDotCode(state.dotCode || "");
    let wantedTermPrefix = "";
    if (/^(?:HK|DT)\d{3}$/i.test(wantedDot)) {
      wantedTermPrefix = wantedDot + "_";
    } else if (/^\d{3}$/.test(wantedDot)) {
      wantedTermPrefix = "HK" + wantedDot + "_";
    }

    byTable.forEach((rows, tbl) => {
      let bestRow = null;
      let bestDotCode = "";
      let bestTier = -1; // 3 = exact, 2 = open term prefix, 1 = closed term prefix, 0 = general fallback
      let bestScore = -2;

      for (let i = 0; i < rows.length; i++) {
        const tr = rows[i];
        const rowTxt = getRowJoinedText(tr).toUpperCase();
        const clickCand = findScreen1DotClickTarget(tr);
        const oc = String((clickCand || tr).getAttribute("onclick") || "");
        const rowLockInfo = getScreen1DotLockInfo(clickCand, tr);
        const codes = [];
        DOT_CODE_FIND_RE.lastIndex = 0;
        let match;
        while ((match = DOT_CODE_FIND_RE.exec(rowTxt)) !== null) {
          const code = normalizeDotCode(match[1]);
          if (code) codes.push(code);
        }
        if (codes.length === 0) continue;

        if (wantedDot && codes.indexOf(wantedDot) !== -1) {
          bestRow = tr;
          bestDotCode = wantedDot;
          bestTier = 3;
          break;
        }

        if (wantedTermPrefix) {
          for (let c = 0; c < codes.length; c++) {
            if (!codes[c].startsWith(wantedTermPrefix)) continue;
            const tier = rowLockInfo.closed ? 1 : 2;
            const sc = Math.max(0, scoreFallbackDotCode(codes[c], oc));
            if (tier > bestTier || (tier === bestTier && sc > bestScore)) {
              bestTier = tier;
              bestScore = sc;
              bestRow = tr;
              bestDotCode = normalizeDotCode(codes[c]);
            }
          }
        }

        if (bestTier <= 0) {
          for (let c = 0; c < codes.length; c++) {
            const sc = scoreFallbackDotCode(codes[c], oc);
            if (bestTier < 0 || sc > bestScore) {
              bestTier = 0;
              bestScore = sc;
              bestRow = tr;
              bestDotCode = normalizeDotCode(codes[c]);
            }
          }
        }
      }

      // If no HK main round matched and no wantedDot, pick first row with any dot code
      if (!bestRow && rows.length > 0) {
        for (let i = 0; i < rows.length; i++) {
          DOT_CODE_FIND_RE.lastIndex = 0;
          const mAny = DOT_CODE_FIND_RE.exec(getRowJoinedText(rows[i]));
          if (mAny && (bestDotCode = normalizeDotCode(mAny[1]))) {
            bestRow = rows[i];
            break;
          }
        }
      }

      if (!bestRow) return;

      const clickTarget = findScreen1DotClickTarget(bestRow);
      const lockInfo = getScreen1DotLockInfo(clickTarget, bestRow);
      const dotSessionKey = getPlanSessionKey() + "|" + (bestDotCode || "screen1_dot");
      const canAutoNav = Boolean(
        allowDotAutoNav &&
          !hasEnteredScreen3 &&
          clickTarget &&
          !lockInfo.closed &&
          isElementVisible(clickTarget) &&
          !autoClickedScreen1Keys.has(dotSessionKey) &&
          Date.now() - lastScreen1NavClickAt >= SCREEN1_NAV_COOLDOWN_MS
      );

      for (let i = 0; i < rows.length; i++) {
        const tr = rows[i];
        if (tr === bestRow) {
          tr.classList.add("bkplan-tm-dot-target");
          hasScreen1DotHighlights = true;
          const tds = getDirectCells(tr);
          let hostTd = tds.length >= 2 ? tds[1] : tds[0];
          for (let k = 0; k < tds.length; k++) {
            DOT_CODE_FIND_RE.lastIndex = 0;
            if (DOT_CODE_FIND_RE.test(getCellOwnText(tds[k]))) {
              hostTd = tds[k];
              break;
            }
          }
          const badgeText = canAutoNav
            ? `👉 Đang mở đợt ${bestDotCode || "BK Plan"} (Chỉ đọc)`
            : lockInfo.closed
              ? lockInfo.reason
                ? `★ ĐỢT BK PLAN · ${lockInfo.reason} (chưa tự mở)`
                : "★ ĐỢT BK PLAN · Đang đóng (chưa tự mở)"
              : "★ ĐỢT BK PLAN · BẤM VÀO ĐÂY";
          appendBadge(hostTd, badgeText, "bkplan-tm-badge-emerald-solid");
        } else if (dimOn) {
          tr.classList.add("bkplan-tm-row-dim");
          hasScreen1DotHighlights = true;
        }
      }

      if (allowDotAutoScroll && canAutoScrollNow() && !autoScrolledDotKeys.has(dotSessionKey)) {
        autoScrolledDotKeys.add(dotSessionKey);
        try {
          bestRow.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "center",
          });
        } catch {
          // Ignore scroll errors.
        }
      }

      if (canAutoNav && clickTarget) {
        autoClickedScreen1Keys.add(dotSessionKey);
        lastScreen1NavClickAt = Date.now();
        setTimeout(() => {
          if (
            hasEnteredScreen3 ||
            findScreen3SearchControls() ||
            isScreen2D1TableVisible(collectRegisteredGroups()) ||
            !clickTarget.isConnected
          ) {
            return;
          }
          if (safeReadOnlyInteract(clickTarget, "open_screen1_dot_nav")) {
            scheduleHighlights();
          }
        }, 250);
      }
    });
  }

  /* ---- Screen 2: Highlight, Auto-Scroll & Read-Only Nav Click to ĐĂNG KÝ/ HIỆU CHỈNH ---- */

  function findScreen2CtaButton() {
    const candidates = document.querySelectorAll(
      'button, a, input[type="button"], input[type="submit"], span.btn, div.btn, [onclick*="getDanhSachMonHocDangKy"]'
    );

    let labelFallback = null;
    for (let i = 0; i < candidates.length; i++) {
      const node = candidates[i];
      if (!node || node.disabled) continue;
      if (hudEl && hudEl.contains(node)) continue;
      if (node.closest("#" + SEARCH_GUIDE_ID)) continue;
      if (node.closest(".modal") || node.closest('[role="dialog"]')) continue;
      if (node.closest("table.gridTable") || node.closest(".gridTable")) continue;
      if (node.closest("td:last-child")) continue;
      if (!isElementVisible(node)) continue;

      const enclosingPanel = node.closest("div.panel, .panel");
      if (enclosingPanel) {
        const panelTitleEl = enclosingPanel.querySelector(".panel-title, .panel-heading");
        const panelTitleTxt = String(panelTitleEl ? panelTitleEl.textContent : "").trim();
        if (
          COURSE_CODE_FIND_RE.test(panelTitleTxt.toUpperCase()) ||
          /danh\s*sách\s*đã\s*đăng\s*ký/i.test(panelTitleTxt)
        ) {
          continue;
        }
      }

      const labelTxt = String(
        node.tagName === "INPUT" ? node.value || "" : node.textContent || ""
      )
        .replace(/\s+/g, " ")
        .trim();
      const onclickTxt = String(node.getAttribute("onclick") || "");
      const hrefTxt = String(node.getAttribute("href") || "");
      const checkBlob = [labelTxt, onclickTxt, hrefTxt].join(" ");
      if (
        TM_WRITE_FN_RE.test(checkBlob) ||
        TM_KET_QUA_DANG_KY_RE.test(checkBlob) ||
        TM_NAV_MUTATION_KEYWORDS_RE.test(checkBlob)
      ) {
        continue;
      }

      if (SCREEN2_CTA_ONCLICK_RE.test(onclickTxt)) {
        return node;
      }
      if (!labelFallback && SCREEN2_CTA_EXACT_RE.test(labelTxt)) {
        labelFallback = node;
      }
    }
    return labelFallback;
  }

  function clearScreen1DotArtifacts(forceQuery) {
    if (!forceQuery && !hasScreen1DotHighlights) return;
    const prevDotRows = document.querySelectorAll("tr.bkplan-tm-dot-target, tr.bkplan-tm-row-dim");
    for (let i = 0; i < prevDotRows.length; i++) {
      const tr = prevDotRows[i];
      if (hudEl && hudEl.contains(tr)) continue;
      if (tr.closest("table.gridTable")) continue;
      const oc = String(tr.getAttribute("onclick") || "");
      if (oc.includes("getThongTinNhomLopMonHoc")) continue;
      if (
        tr.classList.contains("bkplan-tm-dot-target") ||
        (tr.classList.contains("bkplan-tm-row-dim") &&
          (SCREEN1_DOT_ONCLICK_RE.test(oc) || DOT_CODE_TEST_RE.test(getRowJoinedText(tr))))
      ) {
        clearRowHighlight(tr);
      }
    }
    hasScreen1DotHighlights = false;
  }

  function clearScreen2CtaArtifacts(forceQuery) {
    const oldCallout = document.getElementById(SCREEN2_CALLOUT_ID);
    if (oldCallout) oldCallout.remove();
    if (forceQuery || hasScreen2CtaHighlight) {
      const prevCtas = document.querySelectorAll(".bkplan-tm-cta-target");
      for (let i = 0; i < prevCtas.length; i++) {
        prevCtas[i].classList.remove("bkplan-tm-cta-target");
      }
      hasScreen2CtaHighlight = false;
    }
  }

  function clearSearchGuideIfPresent() {
    const oldGuide = document.getElementById(SEARCH_GUIDE_ID);
    if (oldGuide) oldGuide.remove();
  }

  function leaveScreen3Cleanup() {
    clearSearchGuideIfPresent();
    if (stepMachine.advanceTimer || stepMachine.code || stepMachine.phase !== "idle") {
      resetStepMachine("");
    }
    if (lastActiveScreen === "screen3") {
      syncActiveSwapPanelClass(null);
    }
  }

  function scrollScreen2CtaIntoView(ctaBtn) {
    if (!ctaBtn || !ctaBtn.isConnected || !isElementVisible(ctaBtn)) return;
    try {
      ctaBtn.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "center",
      });
    } catch {
      // Ignore scroll errors.
    }
  }

  function isScreen2D1TableVisible(regMap, cachedCtaBtn, cachedSearchCtx) {
    const searchCtx =
      cachedSearchCtx !== undefined ? cachedSearchCtx : findScreen3SearchControls();
    if (searchCtx) return false;
    const ctaBtn = cachedCtaBtn !== undefined ? cachedCtaBtn : findScreen2CtaButton();
    if (ctaBtn) return true;
    if (regMap && regMap.size > 0) return true;
    const panels = document.querySelectorAll(".panel-title, .panel-heading, h3, h4");
    for (let i = 0; i < panels.length; i++) {
      const p = panels[i];
      if (hudEl && hudEl.contains(p)) continue;
      if (!isElementVisible(p)) continue;
      const t = String(p.textContent || "");
      if (/bảng\s*đăng\s*ký\s*môn\s*học|kết\s*quả\s*đợt\s*1/i.test(t)) return true;
    }
    return false;
  }

  function highlightScreen2Cta(
    hasTargets,
    regMap,
    autoScrollOn,
    effectiveTargets,
    cachedCtaBtn,
    cachedSearchCtx
  ) {
    clearScreen2CtaArtifacts(true);

    // Only highlight Screen 2 when NOT already on Screen 3 (no search box present)
    const searchCtx =
      cachedSearchCtx !== undefined ? cachedSearchCtx : findScreen3SearchControls();
    if (searchCtx) {
      screen2MissingHintShown = false;
      return;
    }

    const ctaBtn = cachedCtaBtn !== undefined ? cachedCtaBtn : findScreen2CtaButton();
    if (!ctaBtn) {
      if (hasTargets && isScreen2D1TableVisible(regMap, ctaBtn, searchCtx) && !screen2MissingHintShown) {
        screen2MissingHintShown = true;
        setStatus(
          "Đang ở trang kết quả Đ1 · Chưa thấy nút ĐĂNG KÝ/ HIỆU CHỈNH (có thể chưa tới giờ mở đợt)",
          "info"
        );
      }
      return;
    }
    screen2MissingHintShown = false;
    if (!hasTargets) return;

    const actionable = getActionableTargets(effectiveTargets);
    let newRem = 0;
    let swapRem = 0;
    let dropRem = 0;
    for (let i = 0; i < actionable.length; i++) {
      if (isTargetDoneOrCompleted(actionable[i], regMap)) continue;
      if (actionable[i].action === "swap_d1") swapRem += 1;
      else if (actionable[i].action === "drop_d1") dropRem += 1;
      else newRem += 1;
    }
    const totalRem = newRem + swapRem + dropRem;

    const callout = createNode("span", "bkplan-tm-badge bkplan-tm-screen2-callout");
    callout.id = SCREEN2_CALLOUT_ID;

    if (totalRem > 0) {
      ctaBtn.classList.add("bkplan-tm-cta-target");
      hasScreen2CtaHighlight = true;
      const ctaSessionKey = getPlanSessionKey() + "|screen2_cta";
      const canAutoNav = Boolean(
        autoScrollOn &&
          !hasEnteredScreen3 &&
          state.prefs.autoStepSearch !== false &&
          !autoClickedScreen2Keys.has(ctaSessionKey) &&
          Date.now() - lastScreen2NavClickAt >= SCREEN2_NAV_COOLDOWN_MS
      );

      const parts = [];
      if (newRem > 0) parts.push(`${newRem} mới`);
      if (swapRem > 0) parts.push(`${swapRem} đổi Đ1`);
      if (dropRem > 0) parts.push(`${dropRem} hủy Đ1`);
      callout.classList.add("bkplan-tm-badge-emerald-solid");
      callout.textContent = canAutoNav
        ? "👉 Đang mở ĐKMH (Chỉ đọc)"
        : `★ BẤM VÀO ĐÂY (còn ${totalRem} bước: ${parts.join(" · ")})`;

      if (ctaBtn.parentElement) {
        ctaBtn.parentElement.insertBefore(callout, ctaBtn.nextSibling);
      }

      if (autoScrollOn && canAutoScrollNow() && !hasEnteredScreen3) {
        if (!autoScrolledScreen2Keys.has(ctaSessionKey)) {
          autoScrolledScreen2Keys.add(ctaSessionKey);
          scrollScreen2CtaIntoView(ctaBtn);
          // Reliable follow-up checks in case MyBK AJAX layout shifts push CTA below fold
          setTimeout(() => {
            if (
              !hasEnteredScreen3 &&
              !findScreen3SearchControls() &&
              canAutoScrollNow() &&
              ctaBtn.isConnected &&
              !isElementInViewport(ctaBtn)
            ) {
              scrollScreen2CtaIntoView(ctaBtn);
            }
          }, 250);
          setTimeout(() => {
            if (
              !hasEnteredScreen3 &&
              !findScreen3SearchControls() &&
              canAutoScrollNow() &&
              ctaBtn.isConnected &&
              !isElementInViewport(ctaBtn)
            ) {
              scrollScreen2CtaIntoView(ctaBtn);
            }
          }, 650);
        }
      }

      if (canAutoNav) {
        autoClickedScreen2Keys.add(ctaSessionKey);
        lastScreen2NavClickAt = Date.now();
        setTimeout(() => {
          if (hasEnteredScreen3 || findScreen3SearchControls() || !ctaBtn.isConnected) return;
          if (safeReadOnlyInteract(ctaBtn, "open_screen3_nav")) {
            scheduleHighlights();
          }
        }, 350);
      }
    } else {
      callout.classList.add("bkplan-tm-badge-teal");
      callout.textContent = "✓ Đã đủ tất cả môn — không cần hiệu chỉnh";
      if (ctaBtn.parentElement) {
        ctaBtn.parentElement.insertBefore(callout, ctaBtn.nextSibling);
      }
    }
  }


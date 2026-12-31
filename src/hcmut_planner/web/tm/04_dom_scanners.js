  const SCREEN1_DOT_LOCK_RE =
    /getLichDangKyByDotDKId\s*\(\s*[^,]+,\s*[^,]+,\s*[^,]+,\s*([^,)]+)(?:,\s*(?:'([^']*)'|"([^"]*)"))?/i;
  const SCREEN1_NAV_COOLDOWN_MS = 4000;
  const SCREEN2_NAV_COOLDOWN_MS = 4000;
  const SEARCH_INPUT_SELECTOR =
    'input[name="msmh"], input#msmh, input[id*="msmh" i], input[placeholder*="Mã môn học" i], input[placeholder*="môn học" i], input[placeholder*="MSMH" i]';

  function isLeafCoursePanel(panel) {
    if (!panel || panel.nodeType !== 1) return false;
    if (hudEl && hudEl.contains(panel)) return false;
    if (
      typeof panel.closest === "function" &&
      (panel.closest(".modal") || panel.closest('[role="dialog"]'))
    ) {
      return false;
    }
    if (typeof panel.querySelector === "function" && panel.querySelector(".panel")) {
      return false;
    }
    return true;
  }


  /* ---- Shared MyBK Surface Detection & Registered Panel Parsing ---- */

  function isMybkDkmhSurface() {
    const host = String((window.location && window.location.hostname) || "").toLowerCase();
    const path = String((window.location && window.location.pathname) || "");
    return host === "mybk.hcmut.edu.vn" && path.toLowerCase().startsWith("/dkmh/");
  }

  function clearRowHighlight(tr) {
    if (!tr || !tr.classList) return;
    for (let i = 0; i < ROW_CLASSES.length; i++) {
      tr.classList.remove(ROW_CLASSES[i]);
    }
    const badges = tr.querySelectorAll(".bkplan-tm-badge");
    for (let i = 0; i < badges.length; i++) {
      if (badges[i].closest("tr") === tr) {
        badges[i].remove();
      }
    }
  }

  function appendBadge(container, text, variantClass) {
    if (!container) return;
    const badge = createNode("span", "bkplan-tm-badge " + (variantClass || ""), text);
    container.appendChild(badge);
  }

  function extractCourseCodeFromRow(tr) {
    const tds = getDirectCells(tr);
    for (let i = 0; i < tds.length; i++) {
      const txt = getCellOwnText(tds[i]).toUpperCase();
      if (COURSE_CODE_EXACT_RE.test(txt)) {
        return { code: txt, codeCell: tds[i], tds };
      }
    }
    return null;
  }

  function collectRegisteredCourseMeta() {
    const groupsByCode = new Map();
    const schedulesByCode = new Map();
    const panels = document.querySelectorAll("div.panel, .panel");
    for (let p = 0; p < panels.length; p++) {
      const panel = panels[p];
      if (!isLeafCoursePanel(panel) || !isElementVisible(panel)) continue;
      const titleEl = panel.querySelector(".panel-title");
      if (!titleEl) continue;
      if (typeof titleEl.closest === "function" && titleEl.closest(".panel") !== panel) continue;
      const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
      if (!m) continue;
      const code = m[1];
      const rows = panel.querySelectorAll("table tr");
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
        const normGrp = normalizeGroup(firstTxt);
        if (!normGrp) continue;
        if (!groupsByCode.has(code)) groupsByCode.set(code, new Set());
        groupsByCode.get(code).add(normGrp);
        seenRegisteredCodes.add(code);
      }
      const slots = extractScheduleSlotsFromPanel(panel);
      if (slots.length > 0) {
        if (!schedulesByCode.has(code)) schedulesByCode.set(code, []);
        const dst = schedulesByCode.get(code);
        for (let s = 0; s < slots.length; s++) {
          dst.push(slots[s]);
        }
      }
    }
    return { groupsByCode, schedulesByCode };
  }

  function collectRegisteredGroups() {
    return collectRegisteredCourseMeta().groupsByCode;
  }

  function findRegisteredPanelByCode(code) {
    if (!code) return null;
    const panels = document.querySelectorAll("div.panel, .panel");
    for (let p = 0; p < panels.length; p++) {
      const panel = panels[p];
      if (!isLeafCoursePanel(panel) || !isElementVisible(panel)) continue;
      if (panel.querySelector("table.gridTable")) continue;
      const titleEl = panel.querySelector(".panel-title");
      if (!titleEl) continue;
      if (typeof titleEl.closest === "function" && titleEl.closest(".panel") !== panel) continue;
      const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
      if (m && m[1] === code) {
        return panel;
      }
    }
    return null;
  }

  const SWAP_ICON_CLASS_RE =
    /\b(?:fa-exchange(?:-alt)?|fa-right-left|fa-arrows-h|fa-retweet|glyphicon-transfer|glyphicon-sort)\b/i;
  const SWAP_META_RE =
    /(?:chuyen\s*nhom|chuyển\s*nhóm|chuyennhom|chuyen[_-]nhom|doi\s*nhom|đổi\s*nhóm|doinhom|doi[_-]nhom|(?:^|[^\p{L}\p{N}_])swap(?=$|[^\p{L}\p{N}_]))/iu;
  const TRASH_ICON_CLASS_RE =
    /\b(?:fa-trash(?:-[a-z0-9-]+)?|glyphicon-trash|btn-danger|text-danger)\b/i;
  const TRASH_META_RE =
    /(?:^|[^\p{L}\p{N}_])(huy|hủy|xoa|xóa|delete|remove|trash)(?=$|[^\p{L}\p{N}_])/iu;
  const TRASH_FN_RE =
    /(?:huyMon|huyDangKy|huyKetQua|huyNhom|huy_mon|xoaMon|xoaKetQua|deleteMon|removeMon)/i;

  function isCollapseToggleControl(node) {
    if (!node || node.nodeType !== 1) return false;
    const dt = String(node.getAttribute("data-toggle") || "").trim().toLowerCase();
    const bsDt = String(node.getAttribute("data-bs-toggle") || "").trim().toLowerCase();
    return dt === "collapse" || bsDt === "collapse";
  }

  function isTrashOrDropControl(node) {
    if (!node || node.nodeType !== 1) return false;
    const cls = String(node.className || "");
    if (TRASH_ICON_CLASS_RE.test(cls)) return true;
    const blob = [
      node.id || "",
      node.getAttribute("name") || "",
      node.getAttribute("onclick") || "",
      node.getAttribute("title") || "",
      node.getAttribute("aria-label") || "",
      node.getAttribute("data-original-title") || "",
      node.getAttribute("href") || "",
      node.textContent || "",
    ].join(" ");
    if (TRASH_META_RE.test(blob) || TRASH_FN_RE.test(blob)) return true;
    if (typeof node.querySelectorAll === "function") {
      const icons = node.querySelectorAll("i, span, svg");
      for (let i = 0; i < icons.length; i++) {
        if (TRASH_ICON_CLASS_RE.test(String(icons[i].className || ""))) return true;
      }
    }
    return false;
  }

  function resolveHeadingActionWrapper(node, scope, forbiddenDescendant) {
    if (!node || node.nodeType !== 1) return null;
    let cur = node;
    while (cur && cur.nodeType === 1 && cur !== scope) {
      if (forbiddenDescendant && cur.contains(forbiddenDescendant)) break;
      const tag = cur.tagName;
      if (
        (tag === "A" ||
          tag === "BUTTON" ||
          cur.getAttribute("onclick") !== null ||
          cur.getAttribute("role") === "button") &&
        !isCollapseToggleControl(cur) &&
        !(cur.classList && cur.classList.contains("panel-title")) &&
        !(cur.classList && cur.classList.contains("panel-heading"))
      ) {
        return cur;
      }
      cur = cur.parentElement;
    }
    return node;
  }

  function findSwapButtonInPanel(panel) {
    if (!panel || !isLeafCoursePanel(panel)) return null;
    let heading = panel.querySelector(".panel-heading");
    if (heading && typeof heading.closest === "function" && heading.closest(".panel") !== panel) {
      heading = null;
    }

    // Priority 1: explicit swap icon class or swap onclick/title/aria-label/text inside heading or panel (outside table)
    const scopes = heading ? [heading, panel] : [panel];
    for (let s = 0; s < scopes.length; s++) {
      const scope = scopes[s];
      const candidates = scope.querySelectorAll('a, button, [onclick], [role="button"], i, span');
      for (let i = 0; i < candidates.length; i++) {
        const cand = candidates[i];
        if (!cand || cand.disabled || cand.getAttribute("aria-disabled") === "true") continue;
        if (hudEl && hudEl.contains(cand)) continue;
        if (isCollapseToggleControl(cand)) continue;
        if (cand.classList && cand.classList.contains("bkplan-tm-badge")) continue;
        if (typeof cand.closest === "function") {
          if (cand.closest(".bkplan-tm-badge") || cand.closest("table")) continue;
          if (cand.closest(".panel") !== panel) continue;
        }
        if (!isElementVisible(cand)) continue;
        if (isTrashOrDropControl(cand)) continue;

        const isPlainSpan =
          cand.tagName === "SPAN" &&
          cand.getAttribute("onclick") === null &&
          cand.getAttribute("role") !== "button";
        if (
          isPlainSpan &&
          typeof cand.querySelector === "function" &&
          cand.querySelector('a, button, [onclick], [role="button"]')
        ) {
          continue;
        }

        const cls = String(cand.className || "");
        let hasSwapIcon = SWAP_ICON_CLASS_RE.test(cls);
        if (!hasSwapIcon && typeof cand.querySelectorAll === "function") {
          const subIcons = cand.querySelectorAll("i, span, svg");
          for (let k = 0; k < subIcons.length; k++) {
            if (SWAP_ICON_CLASS_RE.test(String(subIcons[k].className || ""))) {
              hasSwapIcon = true;
              break;
            }
          }
        }
        const metaBlob = [
          cand.getAttribute("onclick") || "",
          cand.getAttribute("title") || "",
          cand.getAttribute("aria-label") || "",
          cand.getAttribute("data-original-title") || "",
          cand.textContent || "",
        ].join(" ");
        const hasSwapMeta = SWAP_META_RE.test(metaBlob);
        if (!hasSwapIcon && !hasSwapMeta) continue;

        if (!hasSwapIcon) {
          if (isPlainSpan) continue;
          if (COURSE_CODE_FIND_RE.test((cand.textContent || "").toUpperCase())) continue;
        }

        const resolved = resolveHeadingActionWrapper(cand, scope, null);
        if (
          resolved &&
          !isCollapseToggleControl(resolved) &&
          isElementVisible(resolved) &&
          !isTrashOrDropControl(resolved) &&
          !(resolved.closest && resolved.closest("table"))
        ) {
          return resolved;
        }
      }
    }

    // Priority 2: Bootstrap 3 structural fallback inside .panel-heading (control immediately preceding trash icon)
    if (heading) {
      const headingEls = heading.querySelectorAll('a, button, [onclick], [role="button"], i, span');
      let trashRoot = null;
      for (let i = 0; i < headingEls.length; i++) {
        const el = headingEls[i];
        if (!el || !isElementVisible(el)) continue;
        if (isCollapseToggleControl(el)) continue;
        if (el.classList && el.classList.contains("bkplan-tm-badge")) continue;
        if (
          typeof el.closest === "function" &&
          (el.closest(".bkplan-tm-badge") || el.closest(".panel-title"))
        ) {
          continue;
        }
        if (isTrashOrDropControl(el)) {
          const root = resolveHeadingActionWrapper(el, heading, null);
          if (root && !(typeof root.querySelectorAll === "function" && root.querySelectorAll("a, button").length > 1)) {
            trashRoot = root;
            break;
          }
        }
      }
      if (trashRoot) {
        let bestPrev = null;
        for (let i = 0; i < headingEls.length; i++) {
          const el = headingEls[i];
          if (el === trashRoot || trashRoot.contains(el)) break;
          if (!el || el.disabled || el.getAttribute("aria-disabled") === "true") continue;
          if (isCollapseToggleControl(el)) continue;
          if (el.contains(trashRoot)) continue;
          if (!isElementVisible(el)) continue;
          if (el.classList && el.classList.contains("bkplan-tm-badge")) continue;
          if (
            typeof el.closest === "function" &&
            (el.closest(".bkplan-tm-badge") || el.closest(".panel-title") || el.closest("table"))
          ) {
            continue;
          }
          if (isTrashOrDropControl(el)) continue;
          const resolved = resolveHeadingActionWrapper(el, heading, trashRoot);
          if (
            resolved &&
            !isCollapseToggleControl(resolved) &&
            resolved !== trashRoot &&
            !resolved.contains(trashRoot) &&
            !isTrashOrDropControl(resolved) &&
            !(resolved.closest && resolved.closest(".panel-title"))
          ) {
            bestPrev = resolved;
          }
        }
        if (bestPrev) return bestPrev;
      }
    }

    return null;
  }

  function hasPanelSwapButtonForTarget(target) {
    if (!target || target.action !== "swap_d1") return false;
    const panel = findRegisteredPanelByCode(target.code);
    return Boolean(panel && findSwapButtonInPanel(panel));
  }

  function syncActiveSwapPanelClass(activePanel) {
    const prev = document.querySelectorAll(".panel.bkplan-tm-d1-swap-active");
    for (let i = 0; i < prev.length; i++) {
      if (prev[i] !== activePanel) {
        prev[i].classList.remove("bkplan-tm-d1-swap-active");
      }
    }
    if (activePanel && isLeafCoursePanel(activePanel)) {
      activePanel.classList.add("bkplan-tm-d1-swap-active");
    }
  }

  function hasSettledEmptyRegisteredListInDom() {
    const containers = document.querySelectorAll(
      '#ketQuaDangKy, [id*="ketQuaDangKy" i], [id*="kqdk" i]'
    );
    for (let i = 0; i < containers.length; i++) {
      const el = containers[i];
      if (!el) continue;
      const txt = String(el.textContent || "").trim();
      if (!txt) continue;
      if (
        /chưa\s*đăng\s*ký|không\s*có\s*môn|tổng\s*số\s*tín\s*chỉ\s*[:\-]?\s*0\b/i.test(txt) ||
        Boolean(el.querySelector && el.querySelector("table tr"))
      ) {
        return true;
      }
    }
    return false;
  }

  function isTargetLiveCompleted(target, regMap) {
    if (!target) return false;
    if (target.action === "drop_d1") {
      if (findRegisteredPanelByCode(target.code)) {
        return false;
      }
      // Only mark drop_d1 completed once the registered D1 list has genuinely settled in DOM
      // (other courses loaded in regMap, this code was observed then removed, or the registered
      // container rendered an explicit empty-result state). Never complete on an empty AJAX shell.
      if (
        (regMap && regMap.size > 0) ||
        seenRegisteredCodes.has(target.code) ||
        hasSettledEmptyRegisteredListInDom()
      ) {
        return true;
      }
      return false;
    }
    if (!target.to_group) return false;
    const groups = regMap ? regMap.get(target.code) : null;
    if (!groups || groups.size === 0) return false;
    for (const domGrp of groups) {
      if (groupsMatch(target.to_group, domGrp)) return true;
    }
    return false;
  }

  function getEffectiveTargets(regMap) {
    const mapToUse = regMap || liveRegisteredMap;
    return resolveEffectiveTargets(state.targets, mapToUse, state.source === "share");
  }

  function orderTargetsForShare(list) {
    if (!Array.isArray(list) || state.source !== "share") return list || [];
    const rank = { drop_d1: 0, swap_d1: 1, new: 2, keep_d1: 3 };
    const decorated = list.map((t, idx) => ({ t, idx }));
    decorated.sort((a, b) => {
      const ra = a.t && a.t.action in rank ? rank[a.t.action] : 9;
      const rb = b.t && b.t.action in rank ? rank[b.t.action] : 9;
      if (ra !== rb) return ra - rb;
      return a.idx - b.idx;
    });
    return decorated.map((x) => x.t);
  }

  function getActionableTargets(effectiveTargets) {
    const src = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(liveRegisteredMap);
    const out = [];
    for (let i = 0; i < src.length; i++) {
      const t = src[i];
      if (t.action === "new" || t.action === "swap_d1" || t.action === "drop_d1") {
        out.push(t);
      }
    }
    return orderTargetsForShare(out);
  }

  function isTargetDoneOrCompleted(target, regMap) {
    if (!target) return true;
    return Boolean(state.doneCodes[target.code]) || isTargetLiveCompleted(target, regMap);
  }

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

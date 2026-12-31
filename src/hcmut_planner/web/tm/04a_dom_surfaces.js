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


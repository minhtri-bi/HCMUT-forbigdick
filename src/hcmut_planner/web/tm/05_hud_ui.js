  /* ---- Floating Liquid-Glass HUD (Strictly createElement + textContent) ---- */

  function setStatus(message, tone) {
    if (!statusEl) return;
    statusEl.textContent = message || "";
    statusEl.classList.remove("is-ok", "is-err", "is-info");
    if (tone) statusEl.classList.add("is-" + tone);
    statusEl.hidden = !message;
    if (statusTimer) {
      clearTimeout(statusTimer);
      statusTimer = null;
    }
    if (message && tone !== "err") {
      statusTimer = setTimeout(() => {
        if (statusEl) {
          statusEl.textContent = "";
          statusEl.hidden = true;
        }
      }, 3600);
    }
  }

  function updateHudHeader(effectiveTargets) {
    if (!hudEl || !hudSubtitleEl || !hudBodyEl || !hudCollapseBtn) return;
    const list = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : liveEffectiveTargets.length > 0 || state.targets.length === 0
        ? liveEffectiveTargets
        : getEffectiveTargets(liveRegisteredMap);
    const total = list.length;
    let doneCount = 0;
    for (let i = 0; i < total; i++) {
      if (isTargetDoneOrCompleted(list[i], liveRegisteredMap)) doneCount += 1;
    }
    if (hudDupWarnEl) {
      hudDupWarnEl.hidden = !duplicateLegacyScriptDetected;
    }
    const dupSuffix = duplicateLegacyScriptDetected ? " · ⚠ Trùng bản cũ" : "";
    let nextSubtitle = "Chưa nạp phương án" + dupSuffix;
    if (total > 0) {
      const parts = [];
      if (state.dotCode) parts.push(state.dotCode);
      if (state.planLabel) parts.push(state.planLabel);
      parts.push(`${doneCount}/${total} xong`);
      nextSubtitle = parts.join(" · ") + dupSuffix;
    }
    if (hudSubtitleEl.textContent !== nextSubtitle) {
      hudSubtitleEl.textContent = nextSubtitle;
    }

    const collapsed = Boolean(state.prefs.collapsed);
    hudEl.classList.toggle("is-collapsed", collapsed);
    if (hudBodyEl.hidden !== collapsed) {
      hudBodyEl.hidden = collapsed;
    }
    const nextCollapseChar = collapsed ? "+" : "−";
    if (hudCollapseBtn.textContent !== nextCollapseChar) {
      hudCollapseBtn.textContent = nextCollapseChar;
    }
    hudCollapseBtn.setAttribute("aria-expanded", String(!collapsed));
    hudCollapseBtn.setAttribute(
      "title",
      collapsed ? "Mở rộng bảng BK Plan" : "Thu gọn bảng BK Plan"
    );
  }

  function computeChecklistSignature(displayTargets, hasScreen3Search) {
    if (!Array.isArray(displayTargets) || displayTargets.length === 0) {
      return "EMPTY";
    }
    const parts = [hasScreen3Search ? "S3:1" : "S3:0", String(state.source || "plan")];
    for (let i = 0; i < displayTargets.length; i++) {
      const item = displayTargets[i];
      const isLiveCompleted = isTargetLiveCompleted(item, liveRegisteredMap);
      const isDone = Boolean(state.doneCodes[item.code]) || isLiveCompleted;
      const isSeen = seenCodes.has(item.code);
      const btnKind = hasPanelSwapButtonForTarget(item)
        ? "swap"
        : hasScreen3Search && (item.action === "new" || item.action === "swap_d1")
          ? "find"
          : item.action === "drop_d1" &&
              (hasScreen3Search || Boolean(findRegisteredPanelByCode(item.code)))
            ? "drop"
            : "";
      parts.push(
        [
          item.code,
          item.action,
          item.from_group || "",
          item.to_group || "",
          item.name || "",
          item.schedule || "",
          item.tight ? "1" : "0",
          item._reconciled ? "1" : "0",
          isLiveCompleted ? "1" : "0",
          isDone ? "1" : "0",
          isSeen ? "1" : "0",
          btnKind,
        ].join("|")
      );
    }
    return parts.join("\n");
  }

  function renderChecklist(effectiveTargets, extraConflicts, hasScreen3SearchArg) {
    if (!listEl) return;
    const effRaw = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(liveRegisteredMap);
    const displayTargets = orderTargetsForShare(effRaw);
    const conflicts = Array.isArray(extraConflicts) ? extraConflicts : liveExtraConflicts;
    updateHudHeader(displayTargets);

    if (hudWarnEl) {
      const warnText = formatExtraConflictsWarning(conflicts, state.source === "share");
      if (hudWarnEl.textContent !== warnText) {
        hudWarnEl.textContent = warnText;
      }
      const nextWarnHidden = !warnText;
      if (hudWarnEl.hidden !== nextWarnHidden) {
        hudWarnEl.hidden = nextWarnHidden;
      }
    }

    const hasScreen3Search =
      typeof hasScreen3SearchArg === "boolean"
        ? hasScreen3SearchArg
        : Boolean(findScreen3SearchControls());
    const nextSig = computeChecklistSignature(displayTargets, hasScreen3Search);
    if (nextSig === lastChecklistSig && listEl.firstChild) {
      return;
    }

    const prevScrollTop = typeof listEl.scrollTop === "number" ? listEl.scrollTop : 0;
    while (listEl.firstChild) {
      listEl.removeChild(listEl.firstChild);
    }

    if (displayTargets.length === 0) {
      const empty = createNode(
        "div",
        "bkplan-tm-empty",
        "Mở từ Trợ lý ĐKMH trên BK Plan hoặc dán JSON vào ô trên."
      );
      listEl.appendChild(empty);
      lastChecklistSig = nextSig;
      return;
    }

    for (let i = 0; i < displayTargets.length; i++) {
      const item = displayTargets[i];
      const isLiveCompleted = isTargetLiveCompleted(item, liveRegisteredMap);
      const isDone = Boolean(state.doneCodes[item.code]) || isLiveCompleted;
      const isSeen = seenCodes.has(item.code);

      const row = createNode("div", "bkplan-tm-item" + (isDone ? " is-done" : ""));

      const chk = createNode("input", "bkplan-tm-done-chk");
      chk.setAttribute("type", "checkbox");
      chk.checked = isDone;
      chk.setAttribute("aria-label", `Đánh dấu đã xong ${item.code}`);
      chk.addEventListener("change", () => {
        const nextDone = Boolean(chk.checked) || isLiveCompleted;
        state.doneCodes[item.code] = Boolean(chk.checked);
        if (chk.checked !== nextDone) {
          chk.checked = nextDone;
        }
        saveState();
        row.classList.toggle("is-done", nextDone);
        lastChecklistSig = computeChecklistSignature(
          displayTargets,
          Boolean(findScreen3SearchControls())
        );
        updateHudHeader(displayTargets);
      });
      row.appendChild(chk);

      const codeBtn = createNode("button", "bkplan-tm-code-btn", item.code);
      codeBtn.setAttribute("type", "button");
      codeBtn.setAttribute("title", `Bấm để copy mã ${item.code} vào clipboard`);
      codeBtn.addEventListener("click", () => {
        copyTextToClipboard(item.code, (ok) => {
          setStatus(
            ok ? `Đã copy mã ${item.code} — dán vào ô tìm môn MyBK` : `Mã môn: ${item.code}`,
            ok ? "ok" : "info"
          );
        });
      });
      row.appendChild(codeBtn);

      const itemHasPanelSwap = hasPanelSwapButtonForTarget(item);
      if (itemHasPanelSwap) {
        const swapScrollBtn = createNode("button", "bkplan-tm-find-btn bkplan-tm-swap-btn", "⇄");
        swapScrollBtn.setAttribute("type", "button");
        swapScrollBtn.setAttribute(
          "title",
          `Cuộn tới nút ⇄ đổi nhóm ${item.code} → ${item.to_group || "?"}`
        );
        swapScrollBtn.setAttribute("aria-label", `Cuộn tới nút đổi nhóm ${item.code}`);
        swapScrollBtn.addEventListener("click", () => {
          if (findScreen3SearchControls()) {
            triggerSearchForTarget(item);
          } else {
            const swapCtx = scrollToSwapPanel(item, true);
            if (!swapCtx) {
              setStatus(`Không thấy khung môn ${item.code} trong Danh sách đã đăng ký.`, "info");
            }
          }
        });
        row.appendChild(swapScrollBtn);
      } else if (hasScreen3Search && (item.action === "new" || item.action === "swap_d1")) {
        const findBtn = createNode("button", "bkplan-tm-find-btn", "🔍");
        findBtn.setAttribute("type", "button");
        findBtn.setAttribute("title", `Tìm nhanh ${item.code} trong khung tìm kiếm MyBK`);
        findBtn.setAttribute("aria-label", `Tìm nhanh ${item.code}`);
        findBtn.addEventListener("click", () => {
          triggerSearchForTarget(item);
        });
        row.appendChild(findBtn);
      } else if (
        item.action === "drop_d1" &&
        (hasScreen3Search || Boolean(findRegisteredPanelByCode(item.code)))
      ) {
        const dropBtn = createNode("button", "bkplan-tm-find-btn bkplan-tm-drop-btn", "↓");
        dropBtn.setAttribute("type", "button");
        dropBtn.setAttribute(
          "title",
          `Cuộn nhanh tới môn ${item.code} cần hủy trong Danh sách đã đăng ký`
        );
        dropBtn.setAttribute("aria-label", `Cuộn tới môn cần hủy ${item.code}`);
        dropBtn.addEventListener("click", () => {
          if (findScreen3SearchControls()) {
            triggerSearchForTarget(item);
          } else {
            const panel = scrollToDropPanel(item, true);
            if (!panel) {
              setStatus(`Không thấy khung môn ${item.code} trong Danh sách đã đăng ký.`, "info");
            }
          }
        });
        row.appendChild(dropBtn);
      }

      const info = createNode("div", "bkplan-tm-item-info");
      const topLine = createNode("div", "bkplan-tm-item-top");

      const grpText =
        item.action === "drop_d1"
          ? item.from_group
            ? `Hủy Đ1: ${item.from_group}`
            : "Hủy Đ1"
          : item.action === "swap_d1"
            ? `${item.from_group || "Đ1"} → ${item.to_group || "?"}`
            : item.action === "keep_d1"
              ? item._reconciled
                ? item.to_group || "Đ1"
                : `Giữ ${item.to_group || "Đ1"}`
              : item.to_group || "Mới";
      const grpCls =
        item.action === "drop_d1"
          ? "bkplan-tm-pill is-rose"
          : item.action === "swap_d1"
            ? "bkplan-tm-pill is-amber"
            : item.action === "keep_d1"
              ? "bkplan-tm-pill is-teal"
              : "bkplan-tm-pill is-emerald";
      topLine.appendChild(createNode("span", grpCls, grpText));

      if (isLiveCompleted) {
        topLine.appendChild(
          createNode(
            "span",
            "bkplan-tm-pill is-emerald",
            item.action === "drop_d1" ? "✓ Đã hủy trên MyBK" : "✓ Đã đúng nhóm"
          )
        );
      } else {
        if (item.tight) {
          topLine.appendChild(createNode("span", "bkplan-tm-pill is-rose", "⚡ Sát chỗ"));
        }
        if (isSeen) {
          topLine.appendChild(createNode("span", "bkplan-tm-seen", "● Đã thấy"));
        }
      }
      info.appendChild(topLine);

      if (item.name || item.schedule) {
        const subText = item.name || item.schedule;
        const sub = createNode("div", "bkplan-tm-item-sub", subText);
        if (item.schedule && item.name) {
          sub.setAttribute("title", `${item.name} — ${item.schedule}`);
        }
        info.appendChild(sub);
      }

      row.appendChild(info);
      listEl.appendChild(row);
    }
    if (prevScrollTop > 0 && typeof listEl.scrollTop === "number") {
      listEl.scrollTop = prevScrollTop;
    }
    lastChecklistSig = nextSig;
  }

  function injectStyles() {
    const existing = document.getElementById(STYLE_ID);
    if (existing) {
      const existingVer = String(existing.getAttribute("data-bkplan-tm-version") || "").trim();
      if (existingVer && compareSemver(existingVer, SCRIPT_VERSION) >= 0) {
        return;
      }
      duplicateLegacyScriptDetected = true;
      try {
        existing.remove();
      } catch {
        if (existing.parentElement) existing.parentElement.removeChild(existing);
      }
    }
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.setAttribute("data-bkplan-tm-version", SCRIPT_VERSION);
    style.textContent = `
/* __TM_INLINE_CSS__ */
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function mountHud() {
    const existing = document.getElementById(HUD_ID);
    if (existing) {
      const existingVer = String(existing.getAttribute("data-bkplan-tm-version") || "").trim();
      if (existingVer && compareSemver(existingVer, SCRIPT_VERSION) >= 0) {
        return;
      }
      duplicateLegacyScriptDetected = true;
      try {
        existing.remove();
      } catch {
        if (existing.parentElement) existing.parentElement.removeChild(existing);
      }
    }

    hudEl = createNode("aside");
    hudEl.id = HUD_ID;
    hudEl.setAttribute("data-bkplan-tm-version", SCRIPT_VERSION);
    hudEl.setAttribute("aria-label", "BK Plan Trợ lý tô sáng MyBK DKMH");

    const head = createNode("div", "bkplan-tm-head");
    const headInfo = createNode("div", "bkplan-tm-head-info");
    const titleRow = createNode("div", "bkplan-tm-title-row");
    titleRow.appendChild(createNode("span", "bkplan-tm-shield-dot"));
    titleRow.appendChild(createNode("span", "", "BK Plan · Chỉ đọc 100%"));
    headInfo.appendChild(titleRow);
    hudSubtitleEl = createNode("div", "bkplan-tm-sub", "Chưa nạp phương án");
    headInfo.appendChild(hudSubtitleEl);
    head.appendChild(headInfo);

    hudCollapseBtn = createNode("button", "bkplan-tm-collapse-btn", "−");
    hudCollapseBtn.setAttribute("type", "button");
    hudCollapseBtn.addEventListener("click", () => {
      state.prefs.collapsed = !state.prefs.collapsed;
      saveState();
      updateHudHeader();
    });
    head.appendChild(hudCollapseBtn);
    hudEl.appendChild(head);

    hudBodyEl = createNode("div", "bkplan-tm-body");

    hudDupWarnEl = createNode(
      "div",
      "bkplan-tm-dup-warn",
      "⚠ Phát hiện bản script BK Plan cũ (v1.0/v1.1) đang chạy song song! Mở Tampermonkey Dashboard và xóa bản cũ (@namespace onrender.com) rồi F5 để hết giật/nhảy."
    );
    hudDupWarnEl.setAttribute("data-tm-role", "dup-warn");
    hudDupWarnEl.setAttribute("role", "alert");
    hudDupWarnEl.hidden = !duplicateLegacyScriptDetected;
    hudBodyEl.appendChild(hudDupWarnEl);

    textareaEl = createNode("textarea", "bkplan-tm-textarea");
    textareaEl.setAttribute("rows", "3");
    textareaEl.setAttribute("spellcheck", "false");
    textareaEl.setAttribute(
      "placeholder",
      "Dán JSON BK Plan hoặc nhập mỗi dòng:\nSP1033:A01\nMT1005:A04->A01"
    );
    textareaEl.value = state.rawInput || "";
    hudBodyEl.appendChild(textareaEl);

    const actions = createNode("div", "bkplan-tm-actions");
    const applyBtn = createNode("button", "bkplan-tm-btn bkplan-tm-btn-primary", "Áp dụng tô sáng");
    applyBtn.setAttribute("type", "button");
    applyBtn.addEventListener("click", () => {
      const res = parseUserInput(textareaEl.value);
      if (!res.ok) {
        setStatus(res.error, "err");
        return;
      }
      const prevDotCode = state.dotCode;
      const prevTargets = state.targets;
      state.doneCodes = reconcileDoneCodes(
        prevDotCode,
        prevTargets,
        res.dotCode || "",
        res.targets,
        state.doneCodes
      );
      state.source = normalizeSource(res.source);
      state.rawInput = textareaEl.value;
      state.planLabel = res.planLabel;
      state.dotCode = res.dotCode || "";
      state.dotLabel = res.dotLabel || res.dotCode || "";
      state.targets = res.targets;
      state.updatedAt = Date.now();
      resetAutoSessionGuards();
      resetStepMachine("");
      saveState();
      if (res.targets.length > 0) {
        safeGmSetValue(STORAGE_KEY, JSON.stringify(buildCanonicalPayloadFromState()));
      } else {
        safeGmSetValue(STORAGE_KEY, "");
      }
      applyHighlights();
      if (res.targets.length > 0) {
        setStatus(`Đã áp dụng tô sáng ${res.targets.length} môn (${res.planLabel}).`, "ok");
      } else {
        setStatus("Đã xóa cấu hình tô sáng.", "info");
      }
    });
    actions.appendChild(applyBtn);

    const clearBtn = createNode("button", "bkplan-tm-btn bkplan-tm-btn-ghost", "Xóa");
    clearBtn.setAttribute("type", "button");
    clearBtn.addEventListener("click", () => {
      textareaEl.value = "";
      state.source = "plan";
      state.rawInput = "";
      state.planLabel = "";
      state.dotCode = "";
      state.dotLabel = "";
      state.targets = [];
      state.doneCodes = {};
      state.updatedAt = Date.now();
      resetAutoSessionGuards();
      resetStepMachine("");
      saveState();
      safeGmSetValue(STORAGE_KEY, "");
      applyHighlights();
      setStatus("Đã xóa danh sách tô sáng.", "info");
    });
    actions.appendChild(clearBtn);
    hudBodyEl.appendChild(actions);

    statusEl = createNode("div", "bkplan-tm-status");
    statusEl.hidden = true;
    statusEl.setAttribute("role", "status");
    statusEl.setAttribute("aria-live", "polite");
    hudBodyEl.appendChild(statusEl);

    hudWarnEl = createNode("div", "bkplan-tm-extra-warn");
    hudWarnEl.setAttribute("data-tm-role", "extra-warn");
    hudWarnEl.setAttribute("role", "status");
    hudWarnEl.hidden = true;
    hudBodyEl.appendChild(hudWarnEl);

    lastChecklistSig = "";
    listEl = createNode("div", "bkplan-tm-list");
    hudBodyEl.appendChild(listEl);

    const toggles = createNode("div", "bkplan-tm-toggles");

    const dimLabel = createNode("label", "bkplan-tm-toggle");
    dimCheckboxEl = createNode("input");
    dimCheckboxEl.setAttribute("type", "checkbox");
    dimCheckboxEl.checked = Boolean(state.prefs.dimUnrelated);
    dimCheckboxEl.addEventListener("change", () => {
      state.prefs.dimUnrelated = Boolean(dimCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    dimLabel.appendChild(dimCheckboxEl);
    dimLabel.appendChild(createNode("span", "", "Làm mờ môn khác"));
    toggles.appendChild(dimLabel);

    const scrollLabel = createNode("label", "bkplan-tm-toggle");
    scrollCheckboxEl = createNode("input");
    scrollCheckboxEl.setAttribute("type", "checkbox");
    scrollCheckboxEl.checked = Boolean(state.prefs.autoScroll);
    scrollCheckboxEl.addEventListener("change", () => {
      state.prefs.autoScroll = Boolean(scrollCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    scrollLabel.appendChild(scrollCheckboxEl);
    scrollLabel.appendChild(createNode("span", "", "Tự cuộn tới nhóm đúng"));
    toggles.appendChild(scrollLabel);

    const autoStepLabel = createNode("label", "bkplan-tm-toggle");
    autoStepCheckboxEl = createNode("input");
    autoStepCheckboxEl.setAttribute("type", "checkbox");
    autoStepCheckboxEl.checked = Boolean(state.prefs.autoStepSearch);
    autoStepCheckboxEl.addEventListener("change", () => {
      state.prefs.autoStepSearch = Boolean(autoStepCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    autoStepLabel.appendChild(autoStepCheckboxEl);
    autoStepLabel.appendChild(createNode("span", "", "Tự điền & tìm theo thứ tự"));
    toggles.appendChild(autoStepLabel);

    hudBodyEl.appendChild(toggles);
    hudEl.appendChild(hudBodyEl);
    document.body.appendChild(hudEl);

    renderChecklist();
  }

  /* ---- MutationObserver & Live Sync Listeners ---- */

  function isOwnMutationNode(node) {
    if (!node) return false;
    if (node.nodeType === 3) {
      return Boolean(node.parentElement && isOwnMutationNode(node.parentElement));
    }
    if (node.nodeType !== 1) return false;
    if (
      node.id === HUD_ID ||
      node.id === STYLE_ID ||
      node.id === SEARCH_GUIDE_ID ||
      node.id === SCREEN2_CALLOUT_ID
    ) {
      return true;
    }
    if (node.classList && node.classList.contains("bkplan-tm-badge")) return true;
    if (hudEl && hudEl.contains(node)) return true;
    const guide = document.getElementById(SEARCH_GUIDE_ID);
    if (guide && guide.contains(node)) return true;
    const callout = document.getElementById(SCREEN2_CALLOUT_ID);
    if (callout && callout.contains(node)) return true;
    if (
      typeof node.closest === "function" &&
      (node.closest("#" + SCREEN2_CALLOUT_ID) || node.closest(".bkplan-tm-badge"))
    ) {
      return true;
    }
    return false;
  }

  function startObserver() {
    if (typeof MutationObserver === "undefined" || !document.body) return;
    if (mutationObserver) {
      try {
        mutationObserver.disconnect();
      } catch {
        // Ignore observer disconnect errors.
      }
      mutationObserver = null;
    }
    const observer = new MutationObserver((mutations) => {
      if (isApplying) return;
      const guide = document.getElementById(SEARCH_GUIDE_ID);
      const callout = document.getElementById(SCREEN2_CALLOUT_ID);
      for (let i = 0; i < mutations.length; i++) {
        const m = mutations[i];
        const target = m.target;
        if (target) {
          if (hudEl && hudEl.contains(target)) continue;
          if (guide && guide.contains(target)) continue;
          if (callout && callout.contains(target)) continue;
          if (
            target.nodeType === 1 &&
            ((target.classList && target.classList.contains("bkplan-tm-badge")) ||
              (typeof target.closest === "function" &&
                (target.closest("#" + SCREEN2_CALLOUT_ID) ||
                  target.closest(".bkplan-tm-badge"))))
          ) {
            continue;
          }
          if (
            target.nodeType === 3 &&
            target.parentElement &&
            isOwnMutationNode(target.parentElement)
          ) {
            continue;
          }
        }
        let externalChange = false;
        const added = m.addedNodes || [];
        for (let a = 0; a < added.length; a++) {
          if (!isOwnMutationNode(added[a])) {
            externalChange = true;
            break;
          }
        }
        if (!externalChange) {
          const removed = m.removedNodes || [];
          for (let r = 0; r < removed.length; r++) {
            if (!isOwnMutationNode(removed[r])) {
              externalChange = true;
              break;
            }
          }
        }
        if (externalChange) {
          scheduleHighlights();
          return;
        }
      }
    });
    mutationObserver = observer;
    observer.observe(document.body, { childList: true, subtree: true });
  }

  function startMybkLiveSyncListeners() {
    safeGmAddValueChangeListener(STORAGE_KEY, (_key, _oldVal, newVal) => {
      if (!newVal) return;
      const norm = normalizeV1Payload(newVal);
      if (!norm || norm.targets.length === 0) return;
      if (norm.updated_at && norm.updated_at < state.updatedAt) return;
      if (hasSamePlanTargets(state, norm) && (norm.updated_at || 0) <= (state.updatedAt || 0)) {
        return;
      }
      adoptIncomingPayload(norm, { persistGm: false });
      setStatus(`Đã đồng bộ từ BK Plan · ${norm.targets.length} môn`, "ok");
    });

    window.addEventListener("message", (ev) => {
      if (!ev || ev.source !== window || ev.origin !== window.location.origin) return;
      if (!ev.data || typeof ev.data !== "object" || ev.data.type !== "bkplan-local-sync") return;
      const norm = normalizeV1Payload(ev.data.payload);
      if (!norm || norm.targets.length === 0) return;
      if (hasSamePlanTargets(state, norm) && (norm.updated_at || 0) <= (state.updatedAt || 0)) {
        return;
      }
      adoptIncomingPayload(norm, { persistGm: false });
      setStatus(`Đã đồng bộ từ BK Plan · ${norm.targets.length} môn`, "ok");
    });
  }

  function bootMybkSurface() {
    const activeVer =
      document.documentElement && document.documentElement.dataset
        ? String(document.documentElement.dataset.bkplanTmActiveVersion || "").trim()
        : "";
    if (activeVer && compareSemver(activeVer, SCRIPT_VERSION) >= 0) {
      return;
    }
    if (activeVer && compareSemver(activeVer, SCRIPT_VERSION) < 0) {
      duplicateLegacyScriptDetected = true;
    }
    try {
      if (document.documentElement && document.documentElement.dataset) {
        document.documentElement.dataset.bkplanTmActiveVersion = SCRIPT_VERSION;
      }
    } catch {
      // Ignore dataset write errors.
    }

    attachUserScrollListeners();

    state = loadState();
    let initialStatus = "";

    const hashPayload = readHashPayload();
    if (hashPayload && hashPayload.targets.length > 0) {
      const shouldPersistGm =
        state.targets.length === 0 || hasSamePlanTargets(state, hashPayload);
      adoptIncomingPayload(hashPayload, { persistGm: shouldPersistGm });
      stripBkplanHash();
      initialStatus = shouldPersistGm
        ? `Đã nhận từ BK Plan · Tô sáng ${hashPayload.targets.length} môn`
        : `Đã nhận từ liên kết · Tô sáng ${hashPayload.targets.length} môn (chỉ áp dụng tab này)`;
    } else {
      const gmRaw = safeGmGetValue(STORAGE_KEY, null);
      const gmPayload = normalizeV1Payload(gmRaw);
      if (
        gmPayload &&
        gmPayload.targets.length > 0 &&
        (gmPayload.updated_at > state.updatedAt || state.targets.length === 0)
      ) {
        adoptIncomingPayload(gmPayload, { persistGm: false });
        initialStatus = `Đã nhận từ BK Plan · Tô sáng ${gmPayload.targets.length} môn`;
      } else if (state.targets.length > 0) {
        initialStatus = `Đang tô sáng ${state.targets.length} môn đã lưu`;
      }
    }

    injectStyles();
    mountHud();
    if (initialStatus) {
      setStatus(initialStatus, "ok");
    }
    startObserver();
    startMybkLiveSyncListeners();
    applyHighlights();
  }

  /* ---- Entrypoint ---- */

  function boot() {
    if (!document.body) return;
    if (isBkPlanOrigin()) {
      bootBkPlanBridge();
      return;
    }
    if (isMybkDkmhSurface()) {
      bootMybkSurface();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }

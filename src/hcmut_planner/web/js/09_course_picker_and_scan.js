  /* ---- Official Catalog Free Elective (TCTD) Picker Modal ---- */
  const TCTD_MAX_SELECT = 10;

  function renderTctdAuditAndCombos() {
    const tm = state.tctdModal;
    const isAuxMode = tm.mode === "aux";
    const fe = tm.audit || state.result?.free_elective_summary || null;
    const quotaBadge = $("tctdQuotaBadge");
    const stripEl = $("tctdAuditStrip");
    const comboEl = $("tctdComboBar");
    const ineligWrap = $("chkTctdIncludeIneligible")?.closest(".tctd-ineligible-toggle");
    if (ineligWrap) ineligWrap.hidden = isAuxMode;

    if (isAuxMode) {
      if (quotaBadge) {
        quotaBadge.hidden = false;
        quotaBadge.textContent = "Môn phụ / 0 TC";
        quotaBadge.classList.remove("pill-amber", "pill-emerald");
      }
      if (stripEl) {
        stripEl.hidden = true;
        stripEl.innerHTML = "";
      }
      if (comboEl) {
        comboEl.hidden = true;
        comboEl.innerHTML = "";
      }
      if ($("btnTctdQuickPick")) $("btnTctdQuickPick").hidden = true;
      return;
    }

    const quota = Number(fe?.quota || 0);
    const done = Number(fe?.done || 0);
    const rem = Number(fe?.remaining || 0);
    const status = String(
      fe?.status || (quota <= 0 ? "not_required" : rem > 0 ? "needs_plan" : "satisfied")
    );

    if (quotaBadge) {
      if (quota > 0) {
        quotaBadge.hidden = false;
        quotaBadge.textContent = rem > 0 ? `Thiếu ${rem}/${quota} TC` : `Đủ ${done}/${quota} TC ✓`;
        quotaBadge.classList.toggle("pill-amber", rem > 0);
        quotaBadge.classList.toggle("pill-emerald", rem <= 0);
      } else if (fe) {
        quotaBadge.hidden = false;
        quotaBadge.textContent = "Không yêu cầu TCTD";
        quotaBadge.classList.remove("pill-amber", "pill-emerald");
      } else {
        quotaBadge.hidden = true;
      }
    }

    if (stripEl) {
      if (!fe) {
        stripEl.hidden = true;
        stripEl.innerHTML = "";
      } else if (status === "not_required") {
        stripEl.hidden = false;
        stripEl.innerHTML = `<div class="tctd-audit-metrics"><span>CTĐT hiện tại không tách khối Tự chọn tự do riêng (0 TC). Bạn vẫn có thể tra cứu môn ngoài ngành nếu cần.</span></div>`;
      } else {
        const bd = fe.breakdown || {};
        const earned = Number(bd.earned_total ?? done);
        const pending = Number(bd.active || 0) + Number(bd.d1 || 0);
        const pct = quota > 0 ? Math.min(100, Math.round((done / quota) * 100)) : 100;
        const counted = Array.isArray(fe.counted_courses) ? fe.counted_courses : [];
        const inelig = Array.isArray(fe.ineligible_outside_courses)
          ? fe.ineligible_outside_courses
          : [];
        const srcLabels = {
          grade: "Bảng điểm",
          overflow: "Tràn TCCN",
          overflow_pending: "Tràn TCCN (dự kiến)",
          active: "Đang học",
          d1: "Đợt 1",
          plan: "Phương án",
        };
        let detailsHtml = "";
        if (counted.length || inelig.length) {
          const rows = [
            ...counted.map(
              (c) =>
                `<div class="tctd-audit-course-row"><span><strong class="mono">${escapeHtml(c.code)}</strong> · ${escapeHtml(c.name || c.code)}</span><span class="num">+${Number(c.credits || 0)} TC · ${escapeHtml(srcLabels[c.source] || "TCTD")}</span></div>`
            ),
            ...inelig.map(
              (c) =>
                `<div class="tctd-audit-course-row is-ineligible" title="${escapeHtml(c.reason || "")}"><span><strong class="mono">${escapeHtml(c.code)}</strong> · ${escapeHtml(c.name || c.code)}</span><span>⚠ Không tính TCTD</span></div>`
            ),
          ].join("");
          detailsHtml = `<details class="tctd-audit-details"><summary>Chi tiết nguồn tín chỉ (${counted.length} đã tính${inelig.length ? ` · ${inelig.length} chưa tính` : ""}) ▾</summary><div class="tctd-audit-course-list">${rows}</div></details>`;
        }
        stripEl.hidden = false;
        stripEl.innerHTML = `
          <div class="tctd-audit-top">
            <div class="tctd-audit-metrics num">
              <span class="tctd-audit-pill ${earned > 0 ? "is-done" : ""}">Đã đạt ${earned} TC</span>
              ${pending > 0 ? `<span class="tctd-audit-pill">Đang học / Đ1: ${pending} TC</span>` : ""}
              <span class="tctd-audit-pill ${rem > 0 ? "is-need" : "is-done"}">${rem > 0 ? `Còn thiếu ${rem}/${quota} TC` : `Đã đủ ${done}/${quota} TC ✓`}</span>
            </div>
          </div>
          <div class="tctd-audit-bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Tiến độ tín chỉ tự chọn tự do">
            <div class="tctd-audit-fill ${rem <= 0 ? "is-complete" : ""}" style="width:${pct}%"></div>
          </div>
          ${detailsHtml}`;
      }
    }

    if (comboEl) {
      const combos = Array.isArray(fe?.combos) ? fe.combos : [];
      if (rem > 0 && combos.length) {
        comboEl.hidden = false;
        comboEl.innerHTML = combos
          .map((cb) => {
            const isActive = tm.activeCombo && tm.activeCombo === cb.id;
            const isZero = cb.risk_level === "zero";
            return `<button type="button" class="tctd-combo-chip ${isZero ? "is-zero-risk" : ""} ${isActive ? "is-active" : ""}" data-tctd-combo-action="${escapeHtml(cb.action || "")}" data-tctd-combo-id="${escapeHtml(cb.id || "")}" title="${escapeHtml(cb.hint || cb.title || "")}">${escapeHtml(cb.title || "")}</button>`;
          })
          .join("");
      } else {
        comboEl.hidden = true;
        comboEl.innerHTML = "";
      }
    }

    const quickBtn = $("btnTctdQuickPick");
    if (quickBtn) {
      const picks = Array.isArray(tm.quickPicks) ? tm.quickPicks : [];
      const blockedByPublicDemo = Boolean(state.publicDemo && !tm.isDemo);
      if (rem > 0 && picks.length && !blockedByPublicDemo) {
        const codesTip = picks.map((p) => p.code).join(", ");
        quickBtn.hidden = false;
        quickBtn.disabled = Boolean(tm.submitting || tm.loading);
        quickBtn.textContent = tm.isDemo
          ? `⚡ Xếp nhanh ${picks.length} môn`
          : `⚡ Quét & xếp ${picks.length} môn`;
        quickBtn.title = `Tự chọn top ${picks.length} môn ưu tiên (${codesTip}) để quét lớp mở và đẩy môn khớp giờ vào xếp lịch`;
      } else {
        quickBtn.hidden = true;
      }
    }
  }

  function renderTctdModeTabs() {
    const tm = state.tctdModal;
    const isAux = tm.mode === "aux";
    document.querySelectorAll("#tctdModeTabs [data-tctd-mode]").forEach((btn) => {
      const on = btn.dataset.tctdMode === tm.mode;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    const facWrap = $("tctdFacultyChips");
    if (facWrap) {
      facWrap.hidden = !isAux && tm.mode === "recommended" && !tm.faculty;
    }
    const searchInp = $("inpTctdSearch");
    if (searchInp) {
      searchInp.placeholder = isAux
        ? "Tìm SK1001, SA0004, LA0017, PE1003, Tiếng Nhật hoặc nhập mã..."
        : "Tìm mã hoặc tên môn (IM1021, GE1013, ME4625...)";
    }
  }

  function renderTctdFacultyChips() {
    const container = $("tctdFacultyChips");
    if (!container) return;
    const isAux = state.tctdModal.mode === "aux";
    const active = isAux
      ? String(state.tctdModal.faculty || "").toLowerCase()
      : String(state.tctdModal.faculty || "").toUpperCase();
    const facs = Array.isArray(state.tctdModal.faculties) ? state.tctdModal.faculties : [];
    const allChip = `<button type="button" class="credit-chip tctd-fac-chip ${active === "" ? "is-active" : ""}" data-tctd-faculty="" role="tab" aria-selected="${active === ""}">Tất cả</button>`;
    const facChips = facs
      .map((f) => {
        const rawCode = String(f.code || f.id || f.prefix || "").trim();
        const code = isAux ? rawCode.toLowerCase() : rawCode.toUpperCase();
        if (!code) return "";
        const label = String(f.label || f.name || `${code}*`).trim();
        const cnt = Number(f.count ?? 0);
        const on = active === code;
        const cntHtml = cnt > 0 ? `<span class="tctd-fac-chip-count num">${cnt}</span>` : "";
        return `<button type="button" class="credit-chip tctd-fac-chip ${on ? "is-active" : ""}" data-tctd-faculty="${escapeHtml(code)}" role="tab" aria-selected="${on}">${escapeHtml(label)}${cntHtml}</button>`;
      })
      .join("");
    container.innerHTML = allChip + facChips;
    renderTctdModeTabs();
  }

  function renderTctdSelectedTray() {
    const tray = $("tctdSelectedTray");
    const countEl = $("tctdSelectedCount");
    const chipsEl = $("tctdSelectedChips");
    const submitBtn = $("btnTctdSubmit");
    const footHint = $("tctdFootHint");
    const tm = state.tctdModal;
    const selList = Array.from(tm.selected.values());
    const selCount = selList.length;

    if (tray) tray.hidden = selCount === 0;
    if (countEl) countEl.textContent = `Đã chọn ${selCount}/${TCTD_MAX_SELECT} môn`;
    if (chipsEl) {
      chipsEl.innerHTML = selList
        .map(
          (item) =>
            `<button type="button" class="tctd-sel-chip num" data-tctd-remove="${escapeHtml(item.code)}" title="Bỏ chọn ${escapeHtml(item.code)} — ${escapeHtml(item.name || "")}"><span class="mono">${escapeHtml(item.code)}</span>${item.credits ? ` · ${item.credits} TC` : ""} <span aria-hidden="true">×</span></button>`
        )
        .join("");
    }

    const isDemo = Boolean(tm.isDemo);
    const blockedByPublicDemo = Boolean(state.publicDemo && !isDemo);
    const hasLive = Boolean(tm.hasLiveSession || (!isDemo && !state.publicDemo && state.hasMybkSession));
    if (submitBtn) {
      submitBtn.disabled = blockedByPublicDemo || selCount === 0 || tm.submitting;
      if (blockedByPublicDemo) {
        submitBtn.textContent = "Chỉ xem";
        submitBtn.title = "Demo công khai chỉ đọc không quét lớp mở MyBK";
      } else if (tm.submitting) {
        submitBtn.textContent = isDemo ? "Đang thêm..." : "Đang quét...";
      } else if (isDemo) {
        submitBtn.textContent = selCount > 0 ? `Thêm ${selCount} môn` : "Thêm thử";
        submitBtn.title = "Thêm thử các môn mẫu đã chọn vào lịch";
      } else {
        submitBtn.textContent = selCount > 0 ? `Quét ${selCount} môn` : "Quét thêm";
        submitBtn.title = "Quét lớp mở trên MyBK và thêm các môn đã chọn vào lịch";
      }
    }
    if (footHint) {
      if (blockedByPublicDemo) {
        footHint.textContent = "Demo chỉ đọc — không quét MyBK cho file tải lên.";
      } else if (isDemo) {
        footHint.textContent = "Chế độ Demo · tạo lớp mẫu để xếp lịch ngay.";
      } else if (hasLive) {
        footHint.textContent = "Đang giữ phiên MyBK · chỉ quét lớp mở cho môn đã chọn.";
      } else {
        footHint.textContent = "Chưa đăng nhập MyBK · sẽ mở khung đăng nhập sẵn mã môn.";
      }
    }
  }

  function renderTctdResultsList() {
    const listEl = $("tctdResultsList");
    const countEl = $("tctdResultCount");
    const modeNoteEl = $("tctdModeNote");
    const errEl = $("tctdError");
    const tm = state.tctdModal;
    if (!listEl) return;

    if (errEl) {
      errEl.hidden = !tm.error;
      errEl.textContent = tm.error || "";
    }

    if (modeNoteEl) {
      modeNoteEl.textContent = tm.isQlcnStudent ? "SV Khoa QLCN · ưu tiên TCCN khoa khác" : "";
    }

    if (tm.loading && !tm.items.length) {
      if (countEl) countEl.textContent = "Đang tìm...";
      listEl.innerHTML = `<div class="empty-state">Đang tải...</div>`;
      return;
    }

    const items = Array.isArray(tm.items) ? tm.items : [];
    const customCand =
      tm.customCodeCandidate && typeof tm.customCodeCandidate === "object"
        ? tm.customCodeCandidate
        : null;
    const total = Number(tm.totalMatched || items.length);
    if (countEl) {
      if (!items.length && customCand) {
        countEl.textContent = "1 mã ngoài danh mục";
      } else {
        countEl.textContent =
          total > items.length ? `${items.length}/${total} môn` : `${total} môn`;
      }
    }

    if (!items.length && !customCand) {
      const emptyMsg =
        tm.mode === "aux"
          ? "Không có môn phụ/0 TC khớp. Nhập trực tiếp mã 6 ký tự (VD: SK1001, SA0004, LA2015) để quét trên MyBK."
          : "Không có môn khớp. Thử tab “Tất cả theo Khoa” hoặc bật “Môn không hợp lệ”.";
      listEl.innerHTML = `<div class="empty-state">${emptyMsg}</div>`;
      return;
    }

    const atLimit = tm.selected.size >= TCTD_MAX_SELECT;
    const renderCard = (it, isCustom = false) => {
      const code = String(it.code || "").trim().toUpperCase();
      const name = String(it.name || code).trim();
      const credits = Number(it.credits ?? 0);
      const status = String(it.tctd_status || "needs_approval");
      const kind = String(it.eligibility_kind || "");
      const isAuxItem = kind === "aux_zero_credit" || kind === "aux_custom" || tm.mode === "aux";
      const isWarn = !isAuxItem && (status === "warning" || kind === "conflict" || kind === "blocked");
      const isCautionFound = !isAuxItem && kind === "caution_foundation";
      const gateWarn = String(it.gate_warning || "").trim();
      const conflictWith = String(it.conflict_with || "").trim();
      const note = String(it.tctd_note || it.note || "").trim();
      const fitTags = Array.isArray(it.fit_tags) ? it.fit_tags : [];
      const isSel = tm.selected.has(code);

      let badgeHtml = `<span class="pill pill-neutral tctd-status-badge">Ngoài CTĐT</span>`;
      if (isCustom) {
        badgeHtml = `<span class="pill pill-blue tctd-status-badge">Quét MyBK</span>`;
      } else if (isAuxItem) {
        const auxLbl = String(it.bucket_label || it.eligibility_tag || "Môn phụ").trim();
        badgeHtml = `<span class="pill pill-blue tctd-status-badge">${escapeHtml(auxLbl)}</span>`;
      } else if (kind === "conflict") {
        badgeHtml = `<span class="pill pill-amber tctd-status-badge">⚠ Trùng ${escapeHtml(conflictWith || "CTĐT")}</span>`;
      } else if (isWarn) {
        badgeHtml = `<span class="pill pill-amber tctd-status-badge">⚠ Không hợp lệ</span>`;
      } else if (kind === "exempt") {
        badgeHtml = `<span class="pill pill-emerald tctd-status-badge">Đặc cách</span>`;
      } else if (kind === "qlcn" || String(it.recommended_group || "") === "qlcn_im") {
        const qlcnLabel = tm.programKnown && !tm.isQlcnStudent ? "QLCN · Hợp lệ" : "QLCN";
        badgeHtml = `<span class="pill pill-emerald tctd-status-badge">${qlcnLabel}</span>`;
      } else if (isCautionFound) {
        badgeHtml = `<span class="pill pill-amber tctd-status-badge">⚠ CSN khoa khác</span>`;
      } else if (kind === "major_elective") {
        badgeHtml = `<span class="pill pill-neutral tctd-status-badge">TCCN khoa khác</span>`;
      }

      const gateBadgeHtml = gateWarn
        ? `<span class="pill pill-amber tctd-status-badge">⚠ ${escapeHtml(gateWarn)}</span>`
        : "";
      const inlineTagsHtml = fitTags
        .filter((t) => t && t !== gateWarn)
        .slice(0, 2)
        .map((t) => {
          const low = String(t).toLowerCase();
          const cls =
            low.includes("vừa khít") || low.includes("khớp giờ")
              ? "is-good"
              : low.includes("dư +") ||
                  low.includes("nặng") ||
                  low.includes("csn") ||
                  low.includes("có phí") ||
                  low.includes("cần ") ||
                  low.includes("trùng")
                ? "is-caution"
                : "";
          return `<span class="tctd-fit-tag ${cls}">${escapeHtml(t)}</span>`;
        })
        .join("");

      const demoBlocksCustom = isCustom && Boolean(tm.isDemo);
      const disablePick = (!isSel && atLimit) || demoBlocksCustom;
      const btnTitle = demoBlocksCustom
        ? "Chế độ Demo chỉ hỗ trợ môn trong danh mục; đăng nhập MyBK để quét mã ngoài danh mục."
        : !isSel && atLimit
          ? `Đã đạt giới hạn ${TCTD_MAX_SELECT} môn mỗi lượt`
          : "";
      const creditText =
        credits > 0
          ? `<span class="tctd-item-credits num">${credits} TC</span>`
          : isAuxItem
            ? `<span class="tctd-item-credits num">0 TC</span>`
            : "";
      const inWsTag =
        isAuxItem && it.in_workspace
          ? `<span class="tctd-fit-tag is-good">Đã có trong CTĐT</span>`
          : "";
      const showInlineNote = Boolean(note && (isWarn || isCautionFound || isCustom || isAuxItem));

      return `
          <div class="tctd-item ${isSel ? "is-selected" : ""} ${isWarn || isCautionFound ? "is-warning" : ""} ${isCustom ? "is-custom" : ""}" title="${escapeHtml(note || name)}">
            <div class="tctd-item-main">
              <div class="tctd-item-top">
                <span class="tctd-item-code mono">${escapeHtml(code)}</span>
                ${creditText}
                ${badgeHtml}
                ${inWsTag}
                ${gateBadgeHtml}
                ${inlineTagsHtml}
              </div>
              <div class="tctd-item-name">${escapeHtml(name)}</div>
              ${showInlineNote ? `<div class="tctd-item-note ${isWarn ? "is-warning" : ""}">${escapeHtml(note)}</div>` : ""}
            </div>
            <button
              type="button"
              class="btn btn-sm ${isSel ? "btn-primary" : "btn-secondary"} tctd-pick-btn"
              data-tctd-toggle="${escapeHtml(code)}"
              ${disablePick ? `disabled title="${escapeHtml(btnTitle)}"` : ""}
            >${isSel ? "✓ Đã chọn" : isCustom ? "+ Quét" : "+ Chọn"}</button>
          </div>`;
    };

    const htmlParts = items.map((it) => renderCard(it, false));
    if (customCand) {
      htmlParts.push(renderCard(customCand, true));
    }
    listEl.innerHTML = htmlParts.join("");
  }

  async function fetchTctdCatalogSearch() {
    const tm = state.tctdModal;
    tm.reqSeq += 1;
    const mySeq = tm.reqSeq;
    tm.loading = true;
    tm.error = "";
    renderTctdResultsList();

    const params = new URLSearchParams();
    const effMode = tm.mode || "recommended";
    params.set("mode", effMode);
    if (tm.query) params.set("q", tm.query);
    if (tm.faculty) {
      params.set(effMode === "aux" ? "bucket" : "faculty", tm.faculty);
    }
    params.set("include_ineligible", tm.includeIneligible ? "1" : "0");
    params.set("limit", effMode === "aux" ? "60" : "40");

    try {
      const data = await apiGet(`/api/catalog/tctd-search?${params.toString()}`);
      if (mySeq !== tm.reqSeq) return;
      tm.items = Array.isArray(data?.items) ? data.items : [];
      tm.faculties = Array.isArray(data?.faculties)
        ? data.faculties
        : Array.isArray(data?.buckets)
          ? data.buckets
          : [];
      tm.audit = data?.audit && typeof data.audit === "object" ? data.audit : state.result?.free_elective_summary || null;
      if (Array.isArray(data?.quick_picks) && !tm.query && !tm.faculty) {
        tm.quickPicks = data.quick_picks;
      }
      tm.customCodeCandidate =
        data?.custom_code_candidate && typeof data.custom_code_candidate === "object"
          ? data.custom_code_candidate
          : null;
      tm.totalMatched = Number(data?.total_matched ?? data?.total_matches ?? tm.items.length);
      tm.isQlcnStudent = Boolean(data?.is_qlcn_student);
      tm.programKnown = Boolean(data?.program_known);
      tm.isDemo = Boolean(data?.is_demo);
      if (data?.public_demo !== undefined) state.publicDemo = Boolean(data.public_demo);
      tm.hasLiveSession = Boolean(data?.has_live_session && !state.publicDemo);
      tm.loading = false;
      renderTctdAuditAndCombos();
      renderTctdFacultyChips();
      renderTctdResultsList();
      renderTctdSelectedTray();
    } catch (err) {
      if (mySeq !== tm.reqSeq) return;
      tm.loading = false;
      tm.error = `Không thể tải danh mục TCTD: ${err.message}`;
      renderTctdResultsList();
      renderTctdSelectedTray();
    }
  }

  function openTctdPickerModal(triggerEl) {
    const tm = state.tctdModal;
    if (tm.debounceTimer) {
      clearTimeout(tm.debounceTimer);
      tm.debounceTimer = null;
    }
    tm.mode = "recommended";
    tm.query = "";
    tm.faculty = "";
    tm.includeIneligible = false;
    tm.activeCombo = "";
    tm.quickPicks = [];
    tm.customCodeCandidate = null;
    tm.audit = state.result?.free_elective_summary || null;
    tm.error = "";
    tm.submitting = false;
    tm.selected.clear();
    tm.isDemo = Boolean(state.isDemoWorkspace);
    tm.hasLiveSession = Boolean(!tm.isDemo && !state.publicDemo && state.hasMybkSession);

    if ($("inpTctdSearch")) $("inpTctdSearch").value = "";
    if ($("chkTctdIncludeIneligible")) $("chkTctdIncludeIneligible").checked = false;
    if ($("tctdError")) $("tctdError").hidden = true;

    renderTctdAuditAndCombos();
    renderTctdModeTabs();
    renderTctdSelectedTray();
    openModal($("tctdPickerModal"), triggerEl, $("inpTctdSearch"));
    fetchTctdCatalogSearch();
  }

  function openLoginModalWithExtraCodes(codes, message) {
    if (state.publicDemo) {
      const msg =
        message ||
        "Chế độ Demo công khai chỉ đọc không hỗ trợ quét lớp mở MyBK cho file JSON tải lên. Hãy chuyển sang dữ liệu mẫu (Demo) hoặc chạy ứng dụng cục bộ.";
      state.tctdModal.error = msg;
      renderTctdResultsList();
      renderTctdSelectedTray();
      showToast(msg, "error");
      return;
    }
    const cleanCodes = parseExtraCourseCodesInput(
      Array.isArray(codes) ? codes.join(", ") : String(codes || "")
    );
    closeModal($("tctdPickerModal"), false);
    const extraInput = $("inpScanExtraCodes");
    if (extraInput && cleanCodes.length) {
      const merged = parseExtraCourseCodesInput(`${extraInput.value || ""}, ${cleanCodes.join(", ")}`);
      extraInput.value = merged.join(", ");
    }
    state.forceAccountSwitch = false;
    state.loginContext = "default";
    state.quickRefreshCodes = [];
    state.tkbOnlyScan = false;
    const qrBanner = $("quickRefreshBanner");
    if (qrBanner) {
      qrBanner.hidden = false;
      qrBanner.textContent =
        message ||
        `Đã điền sẵn ${cleanCodes.length} mã môn TCTD (${cleanCodes.join(", ")}). Đăng nhập MyBK để quét lớp mở.`;
    }
    if ($("loginFormError")) $("loginFormError").hidden = true;
    applyDeploymentModeUi();
    openModal(
      $("loginModal"),
      $("btnOpenTctdPicker"),
      state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
    );
    showToast(message || "Cần đăng nhập MyBK để quét lớp mở cho các mã môn vừa chọn.");
  }

  async function submitTctdSelectedCourses() {
    const tm = state.tctdModal;
    const codes = Array.from(tm.selected.keys());
    if (!codes.length || tm.submitting) return;
    if (state.publicDemo && !tm.isDemo) {
      tm.error =
        "Chế độ Demo công khai chỉ đọc không hỗ trợ quét lớp mở MyBK cho file JSON tải lên. Hãy chuyển sang dữ liệu mẫu (Demo) hoặc chạy ứng dụng cục bộ.";
      renderTctdResultsList();
      renderTctdSelectedTray();
      showToast(tm.error, "error");
      return;
    }

    tm.submitting = true;
    tm.error = "";
    renderTctdSelectedTray();
    if ($("tctdError")) $("tctdError").hidden = true;

    try {
      const data = await apiPost("/api/workspace/fetch-extra-courses", {
        codes,
        force_include: false,
      });

      if (data && data.needs_login) {
        tm.submitting = false;
        openLoginModalWithExtraCodes(data.codes || codes, data.message);
        return;
      }

      if (!data || !data.ok) {
        throw new Error(data?.message || data?.error || "Không thể thêm môn TCTD.");
      }

      tm.selected.clear();
      closeModal($("tctdPickerModal"), false);
      if (data.state && typeof data.state === "object") {
        applyStatePayload(data.state, { applyHash: false });
      } else {
        await refreshState();
      }
      sfx()?.playPop("in");

      const added = Array.isArray(data.added_codes) ? data.added_codes : [];
      const unhidden = Array.isArray(data.unhidden_codes) ? data.unhidden_codes : [];
      const missing = Array.isArray(data.not_found_codes) ? data.not_found_codes : [];
      const excludedByCode = new Map(
        (state.result?.excluded || []).map((ex) => [String(ex?.code || "").toUpperCase(), ex])
      );
      const prefixBlockedCodes = [];
      const prefixBlockedReasons = [];
      const usableAdded = [];
      for (const code of added) {
        const cu = String(code || "").toUpperCase();
        const exItem = excludedByCode.get(cu);
        if (exItem && exItem.reason_tag === "Ngoài khoa / nhóm") {
          prefixBlockedCodes.push(cu);
          if (exItem.reason) prefixBlockedReasons.push(String(exItem.reason));
        } else {
          usableAdded.push(cu);
        }
      }
      const recSet = new Set(
        (state.result?.candidates || [])
          .filter((c) => c && c.tctd_recommended)
          .map((c) => String(c.code || "").toUpperCase())
      );
      const recAdded = usableAdded.filter((code) => recSet.has(code));
      const tctdPlanCount = (state.result?.clusters || []).filter(
        (cl) => Number(cl.tctd_count || 0) > 0
      ).length;
      const planSuffix = tctdPlanCount > 0 ? ` · đã xếp vào ${tctdPlanCount} phương án` : "";
      const recSuffix = recAdded.length
        ? ` · đã ưu tiên xếp ${recAdded.join(", ")}${planSuffix}`
        : planSuffix;
      const prefixSuffix = prefixBlockedCodes.length
        ? ` · ${prefixBlockedCodes.join(", ")} không mở đúng hệ lớp`
        : "";
      if (usableAdded.length && missing.length) {
        showToast(
          `Đã thêm ${usableAdded.join(", ")}${recSuffix}${prefixSuffix} (${missing.join(", ")} chưa có lớp mở).`
        );
      } else if (usableAdded.length) {
        showToast(
          data.mode === "demo"
            ? `Đã thêm ${usableAdded.join(", ")} (Demo)${recSuffix}${prefixSuffix}`
            : `Đã quét & thêm ${usableAdded.join(", ")}${recSuffix}${prefixSuffix}`
        );
      } else if (prefixBlockedCodes.length) {
        const detail = prefixBlockedReasons[0] || "Ngoài khoa / nhóm";
        showToast(
          `${prefixBlockedCodes.join(", ")}: ${detail} — xem chi tiết ở mục Môn bị loại.${
            missing.length ? ` (${missing.join(", ")} chưa mở lớp)` : ""
          }`,
          "warn"
        );
      } else if (unhidden.length && !missing.length) {
        showToast(`Đã bỏ ẩn và khôi phục ${unhidden.join(", ")} vào danh sách môn.`);
      } else if (unhidden.length && missing.length) {
        showToast(`Đã khôi phục ${unhidden.join(", ")} (${missing.join(", ")} chưa có lớp mở).`);
      } else if (missing.length) {
        showToast(`Chưa tìm thấy lớp mở cho: ${missing.join(", ")}`, "error");
      } else {
        showToast("Các môn đã chọn đã có sẵn trong danh sách môn.");
      }
    } catch (err) {
      if (err?.status === 409 && err?.data?.needs_login) {
        tm.submitting = false;
        openLoginModalWithExtraCodes(err.data.codes || codes, err.data.message);
        return;
      }
      if (err?.status === 403 && err?.data?.code === "PUBLIC_DEMO") {
        state.publicDemo = true;
        tm.isDemo = false;
      }
      tm.error = err.message || "Không thể thêm môn TCTD.";
      renderTctdResultsList();
      showToast(tm.error, "error");
    } finally {
      tm.submitting = false;
      renderTctdSelectedTray();
    }
  }

  $("btnOpenTctdPicker")?.addEventListener("click", (e) => {
    openTctdPickerModal(e.currentTarget);
  });
  $("btnCloseTctdModal")?.addEventListener("click", () => {
    closeModal($("tctdPickerModal"), true);
  });
  $("btnCancelTctdModal")?.addEventListener("click", () => {
    closeModal($("tctdPickerModal"), true);
  });
  $("tctdPickerModal")?.addEventListener("click", (e) => {
    if (e.target === $("tctdPickerModal")) {
      closeModal($("tctdPickerModal"), true);
    }
  });
  $("inpTctdSearch")?.addEventListener("input", (e) => {
    const tm = state.tctdModal;
    tm.query = String(e.target.value || "").trim();
    if (tm.debounceTimer) clearTimeout(tm.debounceTimer);
    tm.debounceTimer = setTimeout(() => {
      tm.debounceTimer = null;
      fetchTctdCatalogSearch();
    }, 220);
  });
  $("tctdModeTabs")?.addEventListener("click", (e) => {
    const tab = e.target.closest("[data-tctd-mode]");
    if (!tab) return;
    const rawMode = String(tab.dataset.tctdMode || "recommended");
    const nextMode = rawMode === "all" || rawMode === "aux" ? rawMode : "recommended";
    if (state.tctdModal.mode === nextMode) return;
    state.tctdModal.mode = nextMode;
    state.tctdModal.faculty = "";
    renderTctdAuditAndCombos();
    renderTctdModeTabs();
    fetchTctdCatalogSearch();
  });
  $("tctdComboBar")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tctd-combo-action]");
    if (!btn) return;
    const action = String(btn.dataset.tctdComboAction || "");
    const comboId = String(btn.dataset.tctdComboId || "");
    const tm = state.tctdModal;
    if (action === "filter_major_elective") {
      closeModal($("tctdPickerModal"), false);
      state.candidateRoleFilter = "elective";
      state.candidateQuery = "";
      if ($("inpCandidateSearch")) $("inpCandidateSearch").value = "";
      if (window.innerWidth <= 768) {
        state.mobileTab = "courses";
        applyMobileState();
      } else if ($("railTabCourses")) {
        $("railTabCourses").click();
      }
      renderCoursePickerRail();
      showToast("Đã lọc các môn Tự chọn chuyên ngành đang mở của ngành bạn.");
      return;
    }
    tm.activeCombo = comboId;
    if (action === "focus_ge1013") {
      tm.mode = "all";
      tm.faculty = "";
      tm.query = "GE1013";
      if ($("inpTctdSearch")) $("inpTctdSearch").value = "GE1013";
    } else if (action === "filter_3tc") {
      tm.mode = "recommended";
      tm.faculty = "";
      tm.query = "";
      if ($("inpTctdSearch")) $("inpTctdSearch").value = "";
    }
    renderTctdAuditAndCombos();
    renderTctdModeTabs();
    fetchTctdCatalogSearch();
  });
  $("chkTctdIncludeIneligible")?.addEventListener("change", (e) => {
    state.tctdModal.includeIneligible = Boolean(e.target.checked);
    fetchTctdCatalogSearch();
  });
  $("tctdFacultyChips")?.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-tctd-faculty]");
    if (!chip) return;
    const isAux = state.tctdModal.mode === "aux";
    const nextFac = isAux
      ? String(chip.dataset.tctdFaculty || "").toLowerCase()
      : String(chip.dataset.tctdFaculty || "").toUpperCase();
    if (state.tctdModal.faculty === nextFac && (isAux || state.tctdModal.mode === "all")) return;
    state.tctdModal.faculty = nextFac;
    if (!isAux) state.tctdModal.mode = "all";
    renderTctdFacultyChips();
    fetchTctdCatalogSearch();
  });
  $("tctdResultsList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tctd-toggle]");
    if (!btn) return;
    const code = String(btn.dataset.tctdToggle || "").trim().toUpperCase();
    if (!code) return;
    const tm = state.tctdModal;
    if (tm.selected.has(code)) {
      tm.selected.delete(code);
      sfx()?.playPop("out");
    } else {
      if (tm.selected.size >= TCTD_MAX_SELECT) {
        showToast(`Chỉ chọn tối đa ${TCTD_MAX_SELECT} môn mỗi lượt.`);
        return;
      }
      const match =
        tm.items.find((it) => String(it.code || "").trim().toUpperCase() === code) ||
        (tm.customCodeCandidate && String(tm.customCodeCandidate.code || "").toUpperCase() === code
          ? tm.customCodeCandidate
          : null);
      tm.selected.set(code, {
        code,
        name: match?.name || code,
        credits: Number(match?.credits ?? 0),
      });
      sfx()?.playPop("in");
    }
    renderTctdResultsList();
    renderTctdSelectedTray();
  });
  $("tctdSelectedChips")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tctd-remove]");
    if (!btn) return;
    const code = String(btn.dataset.tctdRemove || "").trim().toUpperCase();
    if (!code) return;
    state.tctdModal.selected.delete(code);
    sfx()?.playPop("out");
    renderTctdResultsList();
    renderTctdSelectedTray();
  });
  $("btnClearTctdSelected")?.addEventListener("click", () => {
    state.tctdModal.selected.clear();
    sfx()?.playPop("out");
    renderTctdResultsList();
    renderTctdSelectedTray();
  });
  $("btnTctdSubmit")?.addEventListener("click", () => {
    submitTctdSelectedCourses();
  });
  $("btnTctdQuickPick")?.addEventListener("click", () => {
    const tm = state.tctdModal;
    const picks = Array.isArray(tm.quickPicks) ? tm.quickPicks : [];
    if (!picks.length || tm.submitting) return;
    tm.selected.clear();
    for (const p of picks.slice(0, TCTD_MAX_SELECT)) {
      const code = String(p.code || "").trim().toUpperCase();
      if (!code) continue;
      tm.selected.set(code, {
        code,
        name: String(p.name || code),
        credits: Number(p.credits ?? 3),
      });
    }
    renderTctdSelectedTray();
    submitTctdSelectedCourses();
  });

  $("smartProfileStrip")?.addEventListener("click", (e) => {
    const whyBtn = e.target.closest("[data-smart-why]");
    if (whyBtn) {
      const body = whyBtn.closest(".smart-strip-rationale")?.querySelector("[data-smart-why-body]");
      if (body) {
        const willOpen = body.hidden;
        body.hidden = !willOpen;
        whyBtn.setAttribute("aria-expanded", String(willOpen));
        whyBtn.textContent = willOpen ? "Ẩn" : "Vì sao?";
      }
      return;
    }
    if (e.target.closest("#btnApplySmartPreset")) {
      const rec = state.result?.student_profile?.recommended_preset;
      if (rec) applySmartPreset(rec);
      return;
    }
    const altBtn = e.target.closest("[data-smart-preset]");
    if (altBtn) {
      const presetId = altBtn.dataset.smartPreset;
      const sp = state.result?.student_profile;
      const allPresets = [
        ...(sp?.recommended_preset ? [sp.recommended_preset] : []),
        ...(Array.isArray(sp?.alternative_presets) ? sp.alternative_presets : []),
      ];
      const match = allPresets.find((p) => String(p.id) === String(presetId));
      if (match) applySmartPreset(match);
    }
  });

  $("btnOpenSettings").addEventListener("click", (e) => {
    openModal($("settingsDrawer"), e.currentTarget, $("btnCloseSettings"));
  });
  $("btnCloseSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("btnDoneSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("settingsDrawer").addEventListener("click", (e) => {
    if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
      if (!e.target.closest(".inline-help-btn") && !e.target.closest("#inlineHelpPopover")) {
        closeInlineHelpPopover();
      }
      if (e.target === $("settingsDrawer")) return;
    }
    if ($("rubricPopover") && !$("rubricPopover").hidden) {
      if (!e.target.closest("#btnRubric")) {
        closeRubricPopover();
      }
      return;
    }
    if (e.target === $("settingsDrawer")) closeModal($("settingsDrawer"), true);
  });

  $("btnOpenLogin").addEventListener("click", (e) => {
    state.forceAccountSwitch = false;
    state.loginContext = "default";
    state.quickRefreshCodes = [];
    state.tkbOnlyScan = false;
    if ($("quickRefreshBanner")) $("quickRefreshBanner").hidden = true;
    $("loginFormError").hidden = true;
    applyDeploymentModeUi();
    openModal(
      $("loginModal"),
      e.currentTarget,
      state.hasMybkSession && !state.publicDemo
        ? $("btnRescanWithSession")
        : state.loginMode === "credentials"
          ? $("inpMybkUser")
          : $("btnCloseModal")
    );
  });

  $("btnRescanWithSession")?.addEventListener("click", async () => {
    await submitMybkScan({
      mode: "session",
      username: "",
      password: "",
      headless: true,
      targetDotHint: $("inpDotHint").value,
      onlyCodes: state.quickRefreshCodes,
      extraCodes: parseExtraCourseCodesInput($("inpScanExtraCodes")?.value || ""),
      tkbOnly: state.tkbOnlyScan,
      errorEl: $("loginFormError"),
      submitBtnEl: $("btnRescanWithSession"),
      closeLoginModal: true,
    });
  });

  $("btnSwitchAccount")?.addEventListener("click", () => {
    state.forceAccountSwitch = true;
    applyDeploymentModeUi();
    $("inpMybkUser")?.focus();
  });

  $("headerDotWindow")?.addEventListener("click", () => {
    state.stageView = "steps";
    state.lastPlannerView = "steps";
    state.mobileTab = "steps";
    renderApp();
  });
  $("btnCloseModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("btnCancelModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("loginModal").addEventListener("click", (e) => {
    if (e.target === $("loginModal")) closeModal($("loginModal"), true);
  });

  function normalizeHcmutUsernameClient(raw) {
    return String(raw || "")
      .trim()
      .replace(/@hcmut\.edu\.vn$/i, "");
  }

  function resetPassVisibility(btnId, inputId) {
    const inp = $(inputId);
    const btn = $(btnId);
    if (inp) inp.type = "password";
    if (btn) {
      btn.setAttribute("aria-pressed", "false");
      btn.setAttribute("aria-label", "Hiện mật khẩu");
      const lbl = btn.querySelector(".pass-toggle-label");
      if (lbl) lbl.textContent = "Hiện";
      else btn.textContent = "Hiện";
    }
  }

  function wirePassToggle(btnId, inputId) {
    const btn = $(btnId);
    btn?.addEventListener("click", () => {
      const inp = $(inputId);
      if (!inp) return;
      const showPlain = inp.type === "password";
      inp.type = showPlain ? "text" : "password";
      btn.setAttribute("aria-pressed", String(showPlain));
      btn.setAttribute("aria-label", showPlain ? "Ẩn mật khẩu" : "Hiện mật khẩu");
      const lbl = btn.querySelector(".pass-toggle-label");
      if (lbl) lbl.textContent = showPlain ? "Ẩn" : "Hiện";
      else btn.textContent = showPlain ? "Ẩn" : "Hiện";
      sfx()?.playToggle(showPlain);
    });
  }
  wirePassToggle("btnToggleMybkPass", "inpMybkPass");
  wirePassToggle("btnToggleLandingPass", "inpLandingPass");

  function updateUsernameInlineHint(inputEl, hintEl) {
    if (!inputEl || !hintEl) return;
    const raw = String(inputEl.value || "").trim();
    hintEl.classList.remove("is-warn", "is-info");
    if (!raw) {
      hintEl.hidden = true;
      hintEl.textContent = "";
      return;
    }
    if (/^\d{6,9}$/.test(raw)) {
      hintEl.hidden = false;
      hintEl.classList.add("is-warn");
      hintEl.textContent = "Lưu ý: MyBK SSO dùng BKNetID (vd: ten.nguyen123), không dùng MSSV.";
      return;
    }
    if (/@hcmut\.edu\.vn$/i.test(raw)) {
      hintEl.hidden = false;
      hintEl.classList.add("is-info");
      hintEl.textContent = "Sẽ tự bỏ đuôi @hcmut.edu.vn khi đăng nhập.";
      return;
    }
    if (raw.includes("@")) {
      hintEl.hidden = false;
      hintEl.classList.add("is-warn");
      hintEl.textContent = "Không dùng email ngoài — hãy nhập BKNetID của trường.";
      return;
    }
    hintEl.hidden = true;
    hintEl.textContent = "";
  }

  function wireUsernameInlineHint(inputId, hintId) {
    const inp = $(inputId);
    const hint = $(hintId);
    if (!inp || !hint) return;
    const sync = () => updateUsernameInlineHint(inp, hint);
    inp.addEventListener("input", sync);
    inp.addEventListener("blur", sync);
  }
  wireUsernameInlineHint("inpLandingUser", "landingUserHint");
  wireUsernameInlineHint("inpMybkUser", "loginUserHint");

  document.querySelectorAll("#loginModal .mode-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.loginMode = b.dataset.mode;
      document.querySelectorAll("#loginModal .mode-btn").forEach((m) => {
        const on = m.dataset.mode === state.loginMode;
        m.classList.toggle("is-active", on);
        m.setAttribute("aria-selected", String(on));
      });
      $("credFields").hidden = state.loginMode !== "credentials";
      $("interactiveNote").hidden = state.loginMode !== "interactive";
      syncAuthSubmitLabels();
    });
  });

  document.querySelectorAll("#landingModeSwitch [data-landing-mode]").forEach((b) => {
    b.addEventListener("click", () => {
      state.landingLoginMode = b.dataset.landingMode;
      document.querySelectorAll("#landingModeSwitch [data-landing-mode]").forEach((m) => {
        const on = m.dataset.landingMode === state.landingLoginMode;
        m.classList.toggle("is-active", on);
        m.setAttribute("aria-selected", String(on));
      });
      $("landingCredFields").hidden = state.landingLoginMode !== "credentials";
      $("landingInteractiveNote").hidden = state.landingLoginMode !== "interactive";
      syncAuthSubmitLabels();
    });
  });

  async function submitMybkScan({
    mode,
    username,
    password,
    headless,
    targetDotHint,
    onlyCodes,
    extraCodes = [],
    tkbOnly = false,
    errorEl,
    passInputEl,
    submitBtnEl,
    closeLoginModal,
  }) {
    if (errorEl) errorEl.hidden = true;
    const resolvedMode =
      mode === "session" ? "session" : state.allowInteractiveBrowser ? mode : "credentials";
    const normalizedOnlyCodes = Array.isArray(onlyCodes) ? [...onlyCodes] : [];
    const normalizedExtraCodes = parseExtraCourseCodesInput(extraCodes);
    const busySlots = getCustomBusySlotsPayload();
    const payload = {
      mode: resolvedMode,
      username: normalizeHcmutUsernameClient(username),
      password: password || "",
      headless: state.allowInteractiveBrowser ? Boolean(headless) : true,
      target_dot_hint: (targetDotHint || "").trim(),
      tkb_only: Boolean(tkbOnly),
    };
    if (normalizedOnlyCodes.length) {
      payload.only_codes = normalizedOnlyCodes;
    }
    if (normalizedExtraCodes.length) {
      payload.extra_codes = normalizedExtraCodes;
    }
    if (busySlots.length) {
      payload.custom_busy_slots = busySlots;
    }
    if (payload.mode === "credentials" && (!payload.username || !payload.password)) {
      if (errorEl) {
        errorEl.hidden = false;
        errorEl.textContent = "Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.";
      }
      return;
    }
    let submitLabelTarget = null;
    let submitOrigLabel = "";
    if (submitBtnEl) {
      submitBtnEl.disabled = true;
      submitLabelTarget =
        submitBtnEl.querySelector?.("#quickSeatLabel, span:not(.session-live-dot)") || submitBtnEl;
      submitOrigLabel = submitLabelTarget.textContent || "";
      submitLabelTarget.textContent = resolvedMode === "interactive" ? "Đang mở Edge..." : "Đang quét...";
    }
    const useInlineBanner =
      normalizedOnlyCodes.length > 0 && !tkbOnly && Boolean(state.hasWorkspace && state.result);
    state.scanInlineMode = useInlineBanner;
    state.scanRunToken += 1;
    const runToken = state.scanRunToken;
    state.activeScanOnlyCodes = normalizedOnlyCodes;
    state.activeScanTkbOnly = Boolean(tkbOnly);
    state.lastScanMeta = {
      mode: resolvedMode,
      targetDotHint: payload.target_dot_hint,
      onlyCodes: normalizedOnlyCodes,
      extraCodes: normalizedExtraCodes,
      tkbOnly: Boolean(tkbOnly),
    };
    if (closeLoginModal) closeModal($("loginModal"), false);
    renderScanProgressUi("running", {
      status: "running",
      stage: "login",
      percent: 5,
      message: tkbOnly
        ? "Đang khởi chạy quét nhanh TKB hiện tại từ MyBK..."
        : normalizedOnlyCodes.length
          ? `Đang kiểm tra nhanh sĩ số cho ${normalizedOnlyCodes.length} môn...`
          : "Đang khởi chạy phiên quét MyBK chỉ đọc...",
      allowed_requests: 0,
      blocked_requests: 0,
      blocked_urls: [],
      student_name: state.studentName,
    });
    try {
      const startRes = await apiPost("/api/scan/start", payload);
      if (passInputEl) {
        passInputEl.value = "";
        resetPassVisibility(
          passInputEl.id === "inpLandingPass" ? "btnToggleLandingPass" : "btnToggleMybkPass",
          passInputEl.id
        );
      }
      if (startRes && startRes.stage === "queued" && Number(startRes.queue_position) > 0) {
        renderScanProgressUi("running", {
          status: "running",
          stage: "queued",
          percent: Number(startRes.percent || 5),
          message: startRes.message || "Đang chờ tới lượt quét MyBK...",
          queue_position: Number(startRes.queue_position || 0),
          queue_total: Number(startRes.queue_total || 0),
          queue_eta_seconds: Number(startRes.queue_eta_seconds || 0),
          allowed_requests: 0,
          blocked_requests: 0,
          blocked_urls: [],
          student_name: state.studentName,
        });
      }
      startScanProgressStream(runToken);
    } catch (err) {
      if (passInputEl) {
        passInputEl.value = "";
        resetPassVisibility(
          passInputEl.id === "inpLandingPass" ? "btnToggleLandingPass" : "btnToggleMybkPass",
          passInputEl.id
        );
      }
      state.activeScanOnlyCodes = [];
      state.activeScanTkbOnly = false;
      state.scanInlineMode = false;
      const isQueueFull = err?.status === 503 || err?.code === "QUEUE_FULL";
      const errMsg = String(
        err?.message ||
          (isQueueFull
            ? "Hàng đợi quét MyBK đang đầy — vui lòng đợi ít giây rồi thử lại."
            : "Không thể khởi chạy phiên quét MyBK.")
      );
      if (errMsg.includes("SESSION_EXPIRED") || err?.code === "SESSION_EXPIRED" || err?.status === 401) {
        state.hasMybkSession = false;
        state.mybkSessionAgeSeconds = null;
        state.studentName = "";
        state.forceAccountSwitch = true;
        state.loginContext = "session_expired";
        applyDeploymentModeUi();
        if (useInlineBanner) {
          renderInlineScanBanner("hidden");
          handleSessionExpired(normalizedOnlyCodes, Boolean(tkbOnly));
          return;
        }
      }
      if (useInlineBanner) {
        renderInlineScanBanner("error", { error: errMsg });
        showToast(errMsg, "error");
        setTimeout(() => {
          if (!isScanStreamActive()) renderInlineScanBanner("hidden");
        }, 4500);
        return;
      }
      renderScanScreen("error", {
        status: "error",
        stage: isQueueFull ? "queued" : "login",
        code: isQueueFull ? "QUEUE_FULL" : String(err?.code || ""),
        error: errMsg,
        allowed_requests: 0,
        blocked_requests: 0,
        blocked_urls: [],
      });
    } finally {
      if (submitBtnEl) {
        submitBtnEl.disabled = false;
        if (submitLabelTarget && submitOrigLabel) {
          submitLabelTarget.textContent = submitOrigLabel;
        }
        syncAuthSubmitLabels();
      }
    }
  }

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const extraCodes = parseExtraCourseCodesInput($("inpScanExtraCodes")?.value || "");
    if (state.hasMybkSession && !state.forceAccountSwitch && !state.publicDemo) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: $("inpDotHint").value,
        onlyCodes: state.quickRefreshCodes,
        extraCodes,
        tkbOnly: state.tkbOnlyScan,
        errorEl: $("loginFormError"),
        submitBtnEl: $("btnRescanWithSession"),
        closeLoginModal: true,
      });
      return;
    }
    await submitMybkScan({
      mode: state.loginMode,
      username: $("inpMybkUser").value,
      password: $("inpMybkPass").value,
      headless: $("chkHeadless").checked,
      targetDotHint: $("inpDotHint").value,
      onlyCodes: state.quickRefreshCodes,
      extraCodes,
      tkbOnly: state.tkbOnlyScan,
      errorEl: $("loginFormError"),
      passInputEl: $("inpMybkPass"),
      submitBtnEl: $("btnStartScan"),
      closeLoginModal: true,
    });
  });

  $("landingLoginForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    await submitMybkScan({
      mode: state.landingLoginMode,
      username: $("inpLandingUser").value,
      password: $("inpLandingPass").value,
      headless: $("chkLandingHeadless")?.checked,
      targetDotHint: $("inpLandingDotHint")?.value || "",
      extraCodes: parseExtraCourseCodesInput($("inpLandingExtraCodes")?.value || ""),
      errorEl: $("landingFormError"),
      passInputEl: $("inpLandingPass"),
      submitBtnEl: $("btnLandingSubmit"),
      closeLoginModal: false,
    });
  });

  $("btnLoadCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingUploadJson")?.addEventListener("click", () => $("inpJsonUpload")?.click());

  $("btnScanEnterNow")?.addEventListener("click", () => {
    enterWorkspaceFromScanScreen(Boolean(state.lastScanMeta?.tkbOnly), {
      alreadyRendered: state.handledDoneScanToken === state.scanRunToken,
    });
  });

  $("btnScanRetryEdge")?.addEventListener("click", async () => {
    if (!state.allowInteractiveBrowser || state.publicDemo) return;
    const meta = state.lastScanMeta || {};
    await submitMybkScan({
      mode: "interactive",
      username: "",
      password: "",
      headless: false,
      targetDotHint: meta.targetDotHint || state.workspaceMeta?.dot_dk_name || "",
      onlyCodes: Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
      extraCodes: Array.isArray(meta.extraCodes) ? meta.extraCodes : [],
      tkbOnly: Boolean(meta.tkbOnly),
      submitBtnEl: $("btnScanRetryEdge"),
      closeLoginModal: false,
    });
  });

  $("btnScanRetry")?.addEventListener("click", async () => {
    const meta = state.lastScanMeta || {};
    const lastErr = String(state.lastScanError || "");
    const needsRelogin =
      lastErr.includes("SESSION_EXPIRED") || !state.hasMybkSession || state.publicDemo;
    if (!needsRelogin) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: meta.targetDotHint || state.workspaceMeta?.dot_dk_name || "",
        onlyCodes: Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
        extraCodes: Array.isArray(meta.extraCodes) ? meta.extraCodes : [],
        tkbOnly: Boolean(meta.tkbOnly),
        submitBtnEl: $("btnScanRetry"),
        closeLoginModal: false,
      });
      return;
    }
    renderScanScreen("hidden");
    if (state.hasWorkspace && state.result) {
      handleSessionExpired(
        Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
        Boolean(meta.tkbOnly)
      );
    } else {
      renderApp();
      if ($("landingFormError")) $("landingFormError").hidden = true;
      const userVal = String($("inpLandingUser")?.value || "").trim();
      if (userVal) {
        $("inpLandingPass")?.focus();
      } else {
        $("inpLandingUser")?.focus();
      }
    }
  });

  $("btnScanBack")?.addEventListener("click", () => {
    renderScanScreen("hidden");
    renderApp();
  });

  // Filter Bar & Drawer Auto-Solve
  $("quickPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-preset]");
    if (!btn) return;
    const preset = QUICK_PRESETS[btn.dataset.preset];
    if (!preset) return;
    const cur = readFilterFromControls();
    const nextFlt = {
      ...cur,
      max_workload: preset.max_workload,
      tier2_mode: preset.tier2_mode,
      rank_mode: preset.rank_mode || "balanced",
      min_credits: preset.min_credits,
      max_credits: preset.max_credits,
      forbid_same_day_switch: preset.forbid_same_day_switch,
      allow_retake: preset.tier2_mode !== "new_only",
      prefer_retake_over_hard_specialty: preset.tier2_mode === "prefer_retake",
    };
    if (preset.retake_min_grade) {
      nextFlt.retake_min_grade = preset.retake_min_grade;
    }
    applyFilterToControls(nextFlt);
    scheduleAutoSolve(0);
    showToast("Đã chọn chế độ: " + preset.label);
  });

  $("selFocus").addEventListener("change", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("selRankMode")?.addEventListener("change", () => {
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("selMaxWorkload").addEventListener("change", () => {
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    updateFilterSummary();
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("selPrefix").addEventListener("change", () => {
    renderPrefixMultiChips(parsePrefixListValue($("selPrefix")?.value));
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("inpMinTc").addEventListener("input", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("inpMaxTc").addEventListener("input", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });

  $("advancedForm").addEventListener("click", (e) => {
    const segBtn = e.target.closest("[data-sync-select] .seg-btn");
    if (segBtn) {
      const group = segBtn.closest("[data-sync-select]");
      const selEl = group ? $(group.dataset.syncSelect) : null;
      if (!selEl) return;
      const nextVal = segBtn.dataset.val ?? "";
      if (selEl.value !== nextVal) {
        selEl.value = nextVal;
        selEl.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        syncDrawerUi(readFilterFromControls());
      }
      return;
    }

    const prefChip = e.target.closest("#prefixMultiChips [data-prefix-toggle]");
    if (prefChip) {
      const code = String(prefChip.dataset.prefixToggle || "").trim().toUpperCase();
      if (!code) return;
      const curList = parsePrefixListValue($("selPrefix")?.value);
      const nextList = curList.includes(code)
        ? curList.filter((c) => c !== code)
        : [...curList, code].slice(0, 8);
      renderPrefixOptions(nextList);
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      updateFilterSummary();
      syncDrawerUi(flt);
      scheduleAutoSolve(0);
      return;
    }

    const zcChip = e.target.closest("#zeroCreditBucketChips [data-zc-bucket]");
    if (zcChip) {
      const bid = String(zcChip.dataset.zcBucket || "").trim().toLowerCase();
      if (!bid) return;
      if (state.zeroCreditBuckets.has(bid)) {
        state.zeroCreditBuckets.delete(bid);
      } else {
        state.zeroCreditBuckets.add(bid);
      }
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      updateFilterSummary();
      syncDrawerUi(flt);
      scheduleAutoSolve(0);
      return;
    }

    const stepBtn = e.target.closest("[data-stepper-for] .stepper-btn");
    if (stepBtn && !stepBtn.disabled) {
      const wrap = stepBtn.closest("[data-stepper-for]");
      const inp = wrap ? $(wrap.dataset.stepperFor) : null;
      if (!inp || inp.disabled) return;
      const delta = Number(stepBtn.dataset.step) || 0;
      const minVal = inp.min !== "" ? Number(inp.min) : 0;
      const maxVal = inp.max !== "" ? Number(inp.max) : 99;
      const curVal = Number.isFinite(Number(inp.value)) ? Number(inp.value) : minVal;
      const nextVal = Math.max(minVal, Math.min(maxVal, Math.round(curVal + delta)));
      inp.value = String(nextVal);
      if (inp.id === "inpMaxD1Edits" && nextVal === 0) {
        $("chkKeepD1").checked = true;
      }
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      syncDrawerUi(flt);
      scheduleAutoSolve(120);
    }
  });

  $("advancedForm").addEventListener("change", (e) => {
    if (["selFocus", "selRankMode", "selMaxWorkload", "selPrefix"].includes(e.target.id)) {
      return;
    }
    if (e.target.id === "chkKeepD1") {
      $("inpMaxD1Edits").value = e.target.checked ? "0" : "2";
    }
    if (e.target.id === "selTier2Mode") {
      syncRetakeSubRow();
    }
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    updateFilterSummary();
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("inpMaxD1Edits").addEventListener("input", () => {
    $("chkKeepD1").checked = Number($("inpMaxD1Edits").value) === 0;
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("inpMinGap").addEventListener("input", () => {
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("btnDrawerRelax")?.addEventListener("click", (e) => {
    const action = e.currentTarget.dataset.relax || "reset";
    if (action === "reset") {
      resetToDefaultFilter();
      showToast("Đã đặt lại bộ lọc mặc định");
      return;
    }
    const cur = readFilterFromControls();
    clearEditStabilityAnchor();
    cur.anchor_mode = state.anchorMode;
    cur.anchor_plan_courses = state.anchorMode === "none" ? [] : state.anchorPlanCourses;
    if (action === "raise_max_credits") {
      const d1Credits = Number(state.result?.summary?.d1_credits || 0);
      cur.max_credits = Math.min(
        30,
        Math.max(Number(cur.max_credits) || 18, Number.isFinite(d1Credits) ? d1Credits : 18)
      );
    } else if (action === "allow_d1") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = 2;
    } else if (action === "allow_switch") {
      cur.forbid_same_day_switch = false;
    } else if (action === "gap0") {
      cur.forbid_same_day_switch = false;
      cur.min_gap_periods = 0;
    } else if (action === "workload4") {
      cur.max_workload = Math.max(Number(cur.max_workload) || 0, 4);
    } else if (action === "workload5") {
      cur.max_workload = 5;
    }
    applyFilterToControls(cur);
    runSolve();
  });
  $("btnResetFilters").addEventListener("click", () => {
    resetToDefaultFilter();
    showToast("Đã đặt lại bộ lọc mặc định");
  });

  // Left Rail Controls
  document.querySelectorAll(".rail-tab").forEach((b) => {
    b.addEventListener("click", () => {
      state.railMode = b.dataset.rail;
      renderApp();
    });
  });

  $("creditFilterChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tc]");
    if (!btn) return;
    state.creditFilter = btn.dataset.tc;
    renderCreditChips();
    renderPlansRail();
    syncUrlHash();
  });

  $("inpClusterSearch").addEventListener("input", (e) => {
    state.clusterQuery = e.target.value;
    renderPlansRail();
    syncUrlHash();
  });

  $("clusterList").addEventListener("click", (e) => {
    const cmpBtn = e.target.closest("[data-compare-rank]");
    if (cmpBtn) {
      e.stopPropagation();
      const targetRank = Number(cmpBtn.dataset.compareRank);
      if (Number.isFinite(targetRank)) {
        openComparePlansModal(state.selectedRank, targetRank, cmpBtn);
      }
      return;
    }
    const card = e.target.closest("[data-select-rank]");
    if (!card) return;
    closeVariantPopover();
    state.selectedRank = Number(card.dataset.selectRank);
    if (window.innerWidth <= 768) {
      state.mobileTab = "calendar";
      state.stageView = "calendar";
      renderApp();
      syncSelectedPlanReminders({ refreshPreview: true });
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    renderPlansRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: true });
    syncUrlHash();
  });

  // Mobile Bottom Nav, Filter Strip, Day Agenda & JSON File Upload
  $("mobileBottomNav")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mobile-tab]");
    if (!btn) return;
    const tab = btn.dataset.mobileTab;
    if (tab === "bkalendar") {
      closeCoursePopover();
      openBkalendarView();
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    state.mobileTab = tab;
    if (tab === "plans") {
      state.railMode = "plans";
      if (state.stageView !== "calendar") {
        state.stageView = "calendar";
      }
    } else if (tab === "courses") {
      state.railMode = "courses";
      if (state.stageView !== "calendar") {
        state.stageView = "calendar";
      }
    } else if (tab === "calendar") {
      state.stageView = "calendar";
      state.lastPlannerView = "calendar";
    } else if (tab === "steps") {
      state.stageView = "steps";
      state.lastPlannerView = "calendar";
    } else if (tab === "gpa") {
      state.stageView = "gpa";
    }
    closeCoursePopover();
    renderApp();
    window.scrollTo({ top: 0, behavior: "auto" });
  });

  $("mobileDayTabs")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mob-day]");
    if (!btn) return;
    const val = btn.dataset.mobDay;
    if (val === "GRID") {
      state.mobileCalendarGrid = !state.mobileCalendarGrid;
    } else {
      state.mobileCalendarGrid = false;
      state.mobileDay = val;
    }
    renderSelectedPlanStage();
  });

  $("mobileAgendaList")?.addEventListener("click", (e) => {
    const customCard = e.target.closest("[data-custom-block-id]");
    if (customCard && customCard.dataset.customBlockId) {
      openCustomBlockModal({
        tab: "custom",
        editId: customCard.dataset.customBlockId,
        sourceGrid: "timetable",
        triggerEl: customCard,
      });
      return;
    }
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
    } catch {
      // Ignore parse errors.
    }
  });

  $("btnUploadJson")?.addEventListener("click", () => {
    $("inpJsonUpload")?.click();
  });

  $("inpJsonUpload")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      await apiPost("/api/workspace/load", { source: "json", workspace: parsed });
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
      closeModal($("loginModal"), false);
      await refreshState();
      applyBkalAutoDefaults(true);
      showToast(`Đã nạp dữ liệu từ ${file.name}`);
    } catch (err) {
      showToast(err.message || "File JSON không đúng định dạng WorkspaceData", "error");
    } finally {
      e.target.value = "";
    }
  });

  $("candidateRoleChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cand-role]");
    if (!btn) return;
    state.candidateRoleFilter = btn.dataset.candRole;
    renderCoursePickerRail();
  });

  $("inpCandidateSearch").addEventListener("input", (e) => {
    state.candidateQuery = e.target.value;
    renderCoursePickerRail();
  });

  $("courseCardsList").addEventListener("click", (e) => {
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const pinBtn = e.target.closest("[data-toggle-pin]");
    if (pinBtn) {
      const code = pinBtn.dataset.togglePin;
      if (state.pinnedCodes.has(code)) {
        captureEditStabilityAnchor({ excludeCodes: [code] });
        state.pinnedCodes.delete(code);
        sfx()?.playPop("out");
        showToast(`Đã bỏ ghim ${code}`);
      } else {
        captureEditStabilityAnchor();
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
        sfx()?.playPop("in");
        showToast(`Đã ghim ${code}`);
      }
      resetVariantState();
      renderPinChips();
      runSolve();
      return;
    }
    const excBtn = e.target.closest("[data-add-exclude]");
    if (excBtn) {
      const code = excBtn.dataset.addExclude;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.excludedCodes.add(code);
      state.pinnedCodes.delete(code);
      state.forceIncludeCodes.delete(code);
      delete state.lockedGroups[code];
      resetVariantState();
      sfx()?.playPop("out");
      showToast(`Đã bỏ ${code}`);
      renderPinChips();
      runSolve();
    }
  });

  $("pinChips").addEventListener("click", (e) => {
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const unlockBtn = e.target.closest("[data-unlock-group]");
    if (unlockBtn) {
      const code = unlockBtn.dataset.unlockGroup;
      if (code && state.lockedGroups[code]) {
        captureEditStabilityAnchor({ excludeCodes: [code] });
        delete state.lockedGroups[code];
        resetVariantState();
        sfx()?.playPop("out");
        showToast(`Đã bỏ khóa nhóm ${code}`);
        renderPinChips();
        runSolve();
      }
      return;
    }
    const unpin = e.target.closest("[data-unpin]");
    if (unpin) {
      const code = unpin.dataset.unpin;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.pinnedCodes.delete(code);
      resetVariantState();
      sfx()?.playPop("out");
      renderPinChips();
      runSolve();
      return;
    }
    const unex = e.target.closest("[data-unexclude]");
    if (unex) {
      const code = unex.dataset.unexclude;
      const wasD1 = isKnownD1CourseCode(code);
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.excludedCodes.delete(code);
      resetVariantState();
      sfx()?.playPop("in");
      renderPinChips();
      if (wasD1) showToast(`Đã khôi phục môn Đ1 ${code} — đang giải lại lịch!`);
      runSolve();
    }
  });

  $("btnClearPins").addEventListener("click", () => {
    state.pinnedCodes.clear();
    state.excludedCodes.clear();
    state.forceIncludeCodes.clear();
    state.lockedGroups = {};
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    resetVariantState();
    renderPinChips();
    runSolve();
  });

  // Topbar Primary Mode Switcher & Stage Sub-Views
  $("btnToggleSidebar")?.addEventListener("click", (e) => {
    if (isPointerTrigger(e)) sfx()?.playToggle(state.railCollapsed);
    state.railCollapsed = !state.railCollapsed;
    applyRailCollapsedState(true);
  });

  $("btnStepsPrevPlan")?.addEventListener("click", () => {
    $("btnPrevPlan")?.click();
  });

  $("btnStepsNextPlan")?.addEventListener("click", () => {
    $("btnNextPlan")?.click();
  });

  $("btnStepsMoreMenu")?.addEventListener("click", (e) => {
    const pop = $("stepsMorePopover");
    if (!pop) return;
    const willOpen = pop.hidden;
    if (willOpen) {
      closeThemePopover(false);
      closeUpdatesPopover();
      closeInlineHelpPopover();
    }
    pop.hidden = !willOpen;
    e.currentTarget.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) sfx()?.playTap();
  });

  $("stepsMorePopover")?.addEventListener("click", (e) => {
    if (e.target.closest("button")) {
      $("stepsMorePopover").hidden = true;
      $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
    }
  });

  $("btnToggleTmSettings")?.addEventListener("click", (e) => {
    const adv = $("tmAdvancedActions");
    if (!adv) return;
    const willOpen = adv.hidden;
    adv.hidden = !willOpen;
    e.currentTarget.setAttribute("aria-expanded", String(willOpen));
    e.currentTarget.classList.toggle("is-active", willOpen);
    sfx()?.playToggle(willOpen);
  });

  $("btnExcludedOpenFilter")?.addEventListener("click", () => {
    $("btnOpenSettings")?.click();
  });

  $("btnAddCustomBlockMobile")?.addEventListener("click", () => {
    $("btnAddCustomBlock")?.click();
  });

  $("conflictsSection")?.querySelector(".conflicts-head-left")?.addEventListener("click", () => {
    state.conflictsCollapsed = !state.conflictsCollapsed;
    renderExcludedView();
  });

  let lastStageSwitchAt = 0;

  function markStageSwitchSpeed(isInstant) {
    // Keep body.is-instant-stage-switch active until the next slow switch to a different view.
    // Removing it via a timer while the view is visible causes animation-name none -> stageViewEnter
    // and replays the entrance keyframe late.
    document.body.classList.toggle("is-instant-stage-switch", Boolean(isInstant));
  }

  document.querySelectorAll(".view-btn").forEach((b) => {
    b.addEventListener("click", (e) => {
      const nextView = b.dataset.view;
      if (!nextView) return;
      const pointer = isPointerTrigger(e);
      if (pointer) sfx()?.playTap();
      const isAlreadyActive = state.stageView === nextView;
      const now = performance.now();
      const isHighFreq = lastStageSwitchAt > 0 && now - lastStageSwitchAt < 900;
      const isInstantSwitch = !pointer || isHighFreq;
      lastStageSwitchAt = now;
      if (!isAlreadyActive) {
        markStageSwitchSpeed(isInstantSwitch);
      }

      const isTopModeSwitch = b.classList.contains("workspace-mode-btn");
      const useViewTransition = isTopModeSwitch && !isInstantSwitch && !isAlreadyActive;
      if (nextView === "bkalendar") {
        if (useViewTransition) {
          runWithViewTransition(() => openBkalendarView());
        } else {
          openBkalendarView();
        }
        return;
      }
      const applyView = () => {
        state.stageView = nextView;
        if (state.stageView === "calendar") {
          state.lastPlannerView = "calendar";
        }
        if (state.stageView === "gpa") state.mobileTab = "gpa";
        else if (state.stageView === "calendar") state.mobileTab = "calendar";
        else if (state.stageView === "steps") state.mobileTab = "steps";
        else if (state.stageView === "excluded") state.mobileTab = "excluded";
        else if (state.stageView === "roadmap") state.mobileTab = "roadmap";
        renderApp();
      };
      if (useViewTransition) {
        runWithViewTransition(applyView);
      } else {
        applyView();
      }
    });
  });

  $("gpaScaleTrackBand")?.addEventListener("click", (e) => {
    const milestoneBtn = e.target.closest("[data-track-target]");
    if (milestoneBtn) {
      const val = Number(milestoneBtn.dataset.trackTarget);
      if (!Number.isFinite(val)) return;
      state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, val));
      if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }
    if (e.target.closest("#gpaTrackTargetPin")) {
      const cycle = [3.0, 3.2, 3.6];
      const cur = Number(state.gpa.targetCumGpa4) || 3.2;
      const idx = cycle.findIndex((v) => Math.abs(v - cur) < 0.01);
      const nextVal = cycle[(idx + 1) % cycle.length];
      state.gpa.targetCumGpa4 = nextVal;
      if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = nextVal.toFixed(2);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  // GPA Studio Interactive Bindings (Focus-Preserving In-Place Updates)
  $("inpGpaTargetCum")?.addEventListener("input", (e) => {
    const raw = e.target.value;
    if (raw === "") return;
    const num = Number(raw);
    if (!Number.isFinite(num)) return;
    state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, num));
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaTargetPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-target]");
    if (!btn) return;
    const val = Number(btn.dataset.gpaTarget);
    if (!Number.isFinite(val)) return;
    state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, val));
    if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnAutoAssignTargets")?.addEventListener("click", () => {
    autoAssignCourseTargets();
  });

  $("btnGpaChangeProgram")?.addEventListener("click", () => {
    if (state.gpa.programPickerOpen) {
      closeGpaProgramPicker();
    } else {
      openGpaProgramPicker();
    }
  });

  $("btnGpaCancelProgram")?.addEventListener("click", () => {
    closeGpaProgramPicker();
    $("btnGpaChangeProgram")?.focus();
  });

  $("inpGpaProgSearch")?.addEventListener("input", (e) => {
    state.gpa.programPickerQuery = e.target.value || "";
    renderGpaProgramPickerOptions();
  });

  $("selGpaProgFaculty")?.addEventListener("change", (e) => {
    state.gpa.programPickerFacultyId = e.target.value || "ALL";
    renderGpaProgramPickerOptions();
  });

  $("selGpaProgMajor")?.addEventListener("change", (e) => {
    state.gpa.programPickerMajorKey = e.target.value || null;
    renderGpaProgramPickerCohorts();
  });

  $("selGpaProgCohort")?.addEventListener("change", () => {
    if ($("btnGpaApplyProgram")) {
      $("btnGpaApplyProgram").disabled = !$("selGpaProgCohort")?.value || state.gpa.programPickerSaving;
    }
  });

  $("btnGpaApplyProgram")?.addEventListener("click", () => {
    const pid = String($("selGpaProgCohort")?.value || "").trim();
    if (!pid) return;
    applyGpaProgramOverride(pid);
  });

  $("btnGpaResetProgram")?.addEventListener("click", () => {
    applyGpaProgramOverride("");
  });

  $("btnGpaImportPlan")?.addEventListener("click", () => {
    importSelectedPlanCoursesToGpa();
  });

  $("gpaAuditFilters")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-audit-filter]");
    if (!btn) return;
    const nextFilter = btn.dataset.gpaAuditFilter || "all";
    if (state.gpa.auditFilter === nextFilter) return;
    state.gpa.auditFilter = nextFilter;
    renderGpaAuditTable();
  });

  $("btnAddSelectedGpaCourse")?.addEventListener("click", () => {
    const sel = $("selAddGpaCourse");
    const code = String(sel?.value || "").trim().toUpperCase();
    if (!code) {
      showToast("Hãy chọn một môn từ danh sách trước khi thêm.");
      return;
    }
    if (state.gpa.activeCourses.some((c) => String(c.code || "").toUpperCase() === code)) {
      showToast(`Môn ${code} đã có trong bảng tính GPA.`);
      return;
    }
    const summary = getFallbackGpaSummary();
    const d1Match = (summary.d1_extra_courses || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const planMatch = (summary.planned_courses || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const candMatch = (state.result?.candidates || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const retakeMatch = (summary.retake_candidates || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const src = d1Match || planMatch || candMatch || retakeMatch;
    if (!src) return;

    const rawCredits = Number(src.credits);
    if (!Number.isFinite(rawCredits) || rawCredits <= 0 || isNonGpaCourseClient(src)) {
      showToast(`Môn ${code} có 0 TC hoặc không tính GPA nên không thể thêm vào bảng tính.`, "warn");
      return;
    }

    const gradedMatch = (summary.graded_courses || []).find(
      (g) => String(g.code || "").toUpperCase() === code
    );
    const isRetake = Boolean(
      src.is_retake || retakeMatch || (gradedMatch && gradedMatch.counted_in_gpa)
    );
    const priorGpa4 =
      src.prior_gpa4 != null
        ? Number(src.prior_gpa4)
        : retakeMatch?.current_gpa4 != null
          ? Number(retakeMatch.current_gpa4)
          : gradedMatch?.gpa4 != null
            ? Number(gradedMatch.gpa4)
            : null;
    const priorScore =
      src.prior_score != null
        ? Number(src.prior_score)
        : retakeMatch?.current_score != null
          ? Number(retakeMatch.current_score)
          : gradedMatch?.score != null
            ? Number(gradedMatch.score)
            : null;

    state.gpa.activeCourses.push({
      id: nextGpaUid("crs"),
      code,
      name: String(src.name || code),
      credits: rawCredits,
      catalog: String(src.catalog || ""),
      source: src.source || (d1Match ? "d1" : planMatch ? "plan" : "catalog"),
      is_custom: false,
      is_user_added: true,
      is_retake: isRetake,
      prior_gpa4: priorGpa4,
      prior_score: priorScore,
      included: true,
      targetLetter: "B+",
      manualScore: null,
      components: cloneDefaultComponents(src.default_components),
    });

    renderGpaAddCourseSelect();
    renderGpaActiveCoursesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
    showToast(`Đã thêm ${src.name || code} (${code}) vào bảng tính GPA`);
  });

  let gpaCustomPresetKey = "20/30/50";

  function syncGpaCustomModalUi() {
    const crVal = Math.max(1, Math.min(12, Math.round(Number($("inpGpaCustomCredits")?.value) || 3)));
    document.querySelectorAll("#gpaCustomCourseModal [data-custom-tc]").forEach((btn) => {
      const match = Number(btn.dataset.customTc) === crVal;
      btn.classList.toggle("is-active", match);
      btn.setAttribute("aria-pressed", String(match));
    });
    document.querySelectorAll("#gpaCustomWeightPresets [data-custom-preset]").forEach((btn) => {
      const match = btn.dataset.customPreset === gpaCustomPresetKey;
      btn.classList.toggle("is-active", match);
      btn.setAttribute("aria-pressed", String(match));
    });
    const isRetake = Boolean($("chkGpaCustomRetake")?.checked);
    if ($("gpaCustomPriorRow")) $("gpaCustomPriorRow").hidden = !isRetake;
  }

  function openGpaCustomCourseModal(triggerEl = null) {
    const modal = $("gpaCustomCourseModal");
    if (!modal) return;
    const customNum = state.gpa.activeCourses.filter((c) => c.is_custom).length + 1;
    gpaCustomPresetKey = "20/30/50";
    if ($("inpGpaCustomName")) {
      $("inpGpaCustomName").value = "";
      $("inpGpaCustomName").placeholder = `vd: Môn tùy chỉnh ${customNum}`;
    }
    if ($("inpGpaCustomCode")) $("inpGpaCustomCode").value = "";
    if ($("inpGpaCustomCredits")) $("inpGpaCustomCredits").value = "3";
    if ($("selGpaCustomTarget")) $("selGpaCustomTarget").value = "B+";
    if ($("inpGpaCustomScore10")) $("inpGpaCustomScore10").value = "";
    if ($("chkGpaCustomRetake")) $("chkGpaCustomRetake").checked = false;
    if ($("selGpaCustomPrior")) $("selGpaCustomPrior").value = "C";
    if ($("gpaCustomModalErr")) {
      $("gpaCustomModalErr").hidden = true;
      $("gpaCustomModalErr").textContent = "";
    }
    syncGpaCustomModalUi();
    openModal(modal, triggerEl, $("inpGpaCustomName"));
  }

  $("btnAddCustomGpaCourse")?.addEventListener("click", (e) => {
    openGpaCustomCourseModal(e.currentTarget);
  });

  $("btnCloseGpaCustomModal")?.addEventListener("click", () => closeModal($("gpaCustomCourseModal"), true));
  $("btnCancelGpaCustomModal")?.addEventListener("click", () => closeModal($("gpaCustomCourseModal"), true));
  $("gpaCustomCourseModal")?.addEventListener("click", (e) => {
    if (e.target === $("gpaCustomCourseModal")) closeModal($("gpaCustomCourseModal"), true);
    const tcBtn = e.target.closest("[data-custom-tc]");
    if (tcBtn) {
      if ($("inpGpaCustomCredits")) $("inpGpaCustomCredits").value = String(tcBtn.dataset.customTc || 3);
      sfx()?.playTap();
      syncGpaCustomModalUi();
      return;
    }
    const presetBtn = e.target.closest("[data-custom-preset]");
    if (presetBtn) {
      gpaCustomPresetKey = String(presetBtn.dataset.customPreset || "20/30/50");
      sfx()?.playTap();
      syncGpaCustomModalUi();
    }
  });
  $("inpGpaCustomCredits")?.addEventListener("input", syncGpaCustomModalUi);
  $("chkGpaCustomRetake")?.addEventListener("change", () => {
    sfx()?.playToggle(Boolean($("chkGpaCustomRetake")?.checked));
    syncGpaCustomModalUi();
  });

  $("gpaCustomCourseForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const errEl = $("gpaCustomModalErr");
    const showErr = (msg) => {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = msg;
      }
    };
    if (errEl) errEl.hidden = true;

    const customNum = state.gpa.activeCourses.filter((c) => c.is_custom).length + 1;
    const rawName = String($("inpGpaCustomName")?.value || "").trim();
    const name = rawName || `Môn tùy chỉnh ${customNum}`;
    const code = String($("inpGpaCustomCode")?.value || "").trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "");
    if (code) {
      const isNonGpaCustomCode =
        /^(?:PE|MI|SK|SA)\d{3}[0-9A-Z]?$/.test(code) ||
        code === "LA0017" ||
        code === "LA0019" ||
        /^SP104[13579]$|^SP105[13579]$/.test(code);
      if (isNonGpaCustomCode) {
        showErr(`Mã ${code} thuộc nhóm không tính vào GPA tích lũy (GDTC / GDQP / 0 TC / Tiếng Anh dự bị).`);
        $("inpGpaCustomCode")?.focus();
        return;
      }
      const dupActive = state.gpa.activeCourses.find(
        (c) => String(c.code || "").trim().toUpperCase() === code
      );
      if (dupActive) {
        showErr(`Môn ${code} đã có trong danh sách học kỳ hiện tại — hãy chỉnh trực tiếp thẻ môn đó.`);
        $("inpGpaCustomCode")?.focus();
        return;
      }
    }
    const credits = Math.round(Number($("inpGpaCustomCredits")?.value));
    if (!Number.isFinite(credits) || credits < 1 || credits > 12) {
      showErr("Số tín chỉ phải nằm trong khoảng 1 – 12 TC.");
      $("inpGpaCustomCredits")?.focus();
      return;
    }
    const targetLetter = String($("selGpaCustomTarget")?.value || "B+").trim();
    const rawScore = String($("inpGpaCustomScore10")?.value || "").trim();
    let manualScore = null;
    if (rawScore !== "") {
      const parsed = Number(rawScore);
      if (!Number.isFinite(parsed) || parsed < 0 || parsed > 10) {
        showErr("Điểm hệ 10 phải nằm trong khoảng 0 – 10.");
        $("inpGpaCustomScore10")?.focus();
        return;
      }
      manualScore = Math.round(parsed * 100) / 100;
    }
    const isRetake = Boolean($("chkGpaCustomRetake")?.checked);
    const priorLetter = String($("selGpaCustomPrior")?.value || "C").trim();
    const priorGpa4 = isRetake ? (GPA_LETTER_4[priorLetter] ?? 2.0) : null;
    const priorScore = isRetake ? (GPA_LETTER_REP10[priorLetter] ?? 6.0) : null;
    const presetDefs = GPA_WEIGHT_PRESETS[gpaCustomPresetKey] || GPA_WEIGHT_PRESETS["20/30/50"];

    const newCourse = {
      id: nextGpaUid("crs"),
      code,
      name,
      credits,
      catalog: "Tùy chỉnh",
      source: "custom",
      is_custom: true,
      is_user_added: true,
      is_retake: isRetake,
      prior_gpa4: priorGpa4,
      prior_score: priorScore,
      included: true,
      targetLetter,
      manualScore,
      components: cloneDefaultComponents(presetDefs),
    };
    state.gpa.activeCourses.push(newCourse);
    if (manualScore !== null && state.gpa.calcMode !== "manual") {
      state.gpa.calcMode = "manual";
      syncGpaCalcModeUi();
    }
    closeModal($("gpaCustomCourseModal"), false);
    renderGpaActiveCoursesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
    sfx()?.playPop("in");
    showToast(`Đã thêm ${name}${code ? ` (${code})` : ""} · ${credits} TC vào bảng tính GPA`);
    const insertedCard = document.querySelector(`[data-gpa-course-id="${newCourse.id}"]`);
    insertedCard?.scrollIntoView?.({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
  });

  $("btnResetGpaState")?.addEventListener("click", () => {
    const summary = getFallbackGpaSummary();
    const key = getGpaStorageKey(summary);
    try {
      localStorage.removeItem(key);
    } catch {
      // Ignore storage errors.
    }
    initGpaStateForWorkspace(key, summary, true);
    renderGpaFull();
    showToast("Đã đặt lại Công cụ Tính GPA về mặc định");
  });

  $("gpaCalcModeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-calc-mode]");
    if (!btn) return;
    const nextMode = btn.dataset.gpaCalcMode === "manual" ? "manual" : "components";
    if (state.gpa.calcMode === nextMode) return;
    state.gpa.calcMode = nextMode;
    syncGpaCalcModeUi();
    for (const c of state.gpa.activeCourses) {
      updateGpaCourseCardInPlace(c.id);
    }
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnGpaCompactToggle")?.addEventListener("click", () => {
    state.gpa.compactCards = !state.gpa.compactCards;
    if (!(state.gpa.expandedCardIds instanceof Set)) {
      state.gpa.expandedCardIds = new Set();
    } else {
      state.gpa.expandedCardIds.clear();
    }
    syncGpaCalcModeUi();
    renderGpaActiveCoursesList();
    saveGpaStateToStorage();
    sfx()?.playToggle(state.gpa.compactCards);
  });

  $("gpaActiveList")?.addEventListener("input", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-manual-score]")) {
      const raw = e.target.value.trim();
      const parsed = raw === "" ? null : Number(raw);
      course.manualScore = parsed !== null && Number.isFinite(parsed) ? parsed : null;
      if (course.manualScore !== null && course.manualScore >= 0 && course.manualScore <= 10) {
        course.targetLetter = scoreToHcmutGrade(course.manualScore).letter;
      }
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const customField = e.target.dataset.customField;
    if (customField === "name") {
      course.name = e.target.value;
      saveGpaStateToStorage();
      return;
    }
    if (customField === "credits") {
      const n = Number(e.target.value);
      course.credits = Number.isFinite(n) && n >= 0 ? Math.min(12, n) : 0;
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const compField = e.target.dataset.compField;
    if (!compField) return;
    const row = e.target.closest("[data-comp-id]");
    if (!row) return;
    const comp = course.components.find((cm) => cm.id === row.dataset.compId);
    if (!comp) return;

    if (compField === "name") {
      comp.name = e.target.value;
    } else if (compField === "weight") {
      const raw = e.target.value;
      comp.weight = raw === "" ? 0 : Number.isFinite(Number(raw)) ? Math.max(0, Number(raw)) : 0;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
    } else if (compField === "score") {
      const raw = e.target.value.trim();
      comp.score = raw === "" ? null : Number.isFinite(Number(raw)) ? Number(raw) : null;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
    }

    // Focus-safe in-place update: NEVER rebuild <input> DOM nodes here!
    updateGpaCourseCardInPlace(courseId);
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaActiveList")?.addEventListener("change", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-course-include]")) {
      course.included = Boolean(e.target.checked);
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }
    if (e.target.matches("[data-course-target]")) {
      course.targetLetter = e.target.value;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("gpaActiveList")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    const expandBtn = e.target.closest("[data-toggle-course-expand]");
    if (expandBtn) {
      if (!(state.gpa.expandedCardIds instanceof Set)) {
        state.gpa.expandedCardIds = new Set();
      }
      const nextExpanded = !state.gpa.expandedCardIds.has(courseId);
      if (nextExpanded) state.gpa.expandedCardIds.add(courseId);
      else state.gpa.expandedCardIds.delete(courseId);
      card.classList.toggle("is-card-expanded", nextExpanded);
      expandBtn.setAttribute("aria-expanded", String(nextExpanded));
      expandBtn.title = getGpaExpandTooltip(nextExpanded);
      expandBtn.setAttribute(
        "aria-label",
        `${nextExpanded ? "Thu gọn" : "Mở rộng"} chi tiết điểm môn ${course.name}`
      );
      sfx()?.playTap();
      return;
    }

    const bumpBtn = e.target.closest("[data-bump-grade]");
    if (bumpBtn && !bumpBtn.disabled) {
      const nextLetter = String(bumpBtn.dataset.bumpGrade || "").trim();
      if (nextLetter && GPA_TARGET_LETTERS.includes(nextLetter)) {
        course.targetLetter = nextLetter;
        const targetSel = card.querySelector("[data-course-target]");
        if (targetSel) targetSel.value = nextLetter;
        updateGpaCourseCardInPlace(courseId);
        updateGpaSummaryInPlace();
        saveGpaStateToStorage();
        sfx()?.playTap();
      }
      return;
    }

    const removeCourseBtn = e.target.closest("[data-remove-course]");
    if (removeCourseBtn) {
      state.gpa.activeCourses = state.gpa.activeCourses.filter((c) => c.id !== courseId);
      renderGpaAddCourseSelect();
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const presetBtn = e.target.closest("[data-weight-preset]");
    if (presetBtn) {
      const preset = GPA_WEIGHT_PRESETS[presetBtn.dataset.weightPreset];
      if (!preset) return;
      const oldScores = course.components.map((cm) => cm.score);
      course.components = preset.map((pItem, idx) => ({
        id: nextGpaUid("cmp"),
        name: pItem.name,
        weight: pItem.weight,
        score: idx < oldScores.length ? oldScores[idx] : null,
      }));
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const autoFillBtn = e.target.closest("[data-auto-fill-weight]");
    if (autoFillBtn) {
      const comps = course.components;
      if (!comps.length) return;
      const getW = (cm) => (Number.isFinite(Number(cm.weight)) ? Math.max(0, Number(cm.weight)) : 0);
      const lastIdx = comps.length - 1;
      const lastWeight = getW(comps[lastIdx]);
      const sumBeforeLast = comps.slice(0, lastIdx).reduce((acc, cm) => acc + getW(cm), 0);
      const total = sumBeforeLast + lastWeight;
      if (sumBeforeLast < 100) {
        comps[lastIdx].weight = Math.round((100 - sumBeforeLast) * 100) / 100;
      } else if (lastWeight > 0 && total > 100 && lastIdx > 0) {
        const excess = Math.round((total - 100) * 100) / 100;
        let largestIdx = 0;
        for (let i = 1; i < lastIdx; i++) {
          if (getW(comps[i]) > getW(comps[largestIdx])) largestIdx = i;
        }
        if (getW(comps[largestIdx]) >= excess) {
          comps[largestIdx].weight = Math.round((getW(comps[largestIdx]) - excess) * 100) / 100;
        } else if (total > 0) {
          let running = 0;
          for (let i = 0; i < lastIdx; i++) {
            const scaled = Math.round((getW(comps[i]) / total) * 100);
            comps[i].weight = scaled;
            running += scaled;
          }
          comps[lastIdx].weight = Math.max(0, 100 - running);
        }
      } else if (total > 0) {
        let running = 0;
        for (let i = 0; i < lastIdx; i++) {
          const scaled = Math.round((getW(comps[i]) / total) * 100);
          comps[i].weight = scaled;
          running += scaled;
        }
        comps[lastIdx].weight = Math.max(0, 100 - running);
      }
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const addCompBtn = e.target.closest("[data-add-comp]");
    if (addCompBtn) {
      if (course.components.length >= 10) return;
      const newComp = {
        id: nextGpaUid("cmp"),
        name: `Thành phần ${course.components.length + 1}`,
        weight: 0,
        score: null,
      };
      if (course.components.length >= 2) {
        course.components.splice(course.components.length - 1, 0, newComp);
      } else {
        course.components.push(newComp);
      }
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const removeCompBtn = e.target.closest("[data-remove-comp]");
    if (removeCompBtn) {
      if (course.components.length <= 1) return;
      const compId = removeCompBtn.dataset.removeComp;
      course.components = course.components.filter((cm) => cm.id !== compId);
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const clearManualBtn = e.target.closest("[data-clear-manual]");
    if (clearManualBtn) {
      course.manualScore = null;
      const mInp = card.querySelector("[data-manual-score]");
      if (mInp) mInp.value = "";
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("chkGpaShowB")?.addEventListener("change", (e) => {
    state.gpa.showBRetakes = Boolean(e.target.checked);
    renderGpaRetakesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnClearGpaRetakes")?.addEventListener("click", () => {
    for (const sel of Object.values(state.gpa.retakeSelections)) {
      sel.selected = false;
    }
    renderGpaRetakesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaRetakeList")?.addEventListener("change", (e) => {
    const toggleCb = e.target.closest("[data-retake-toggle]");
    if (toggleCb) {
      const code = toggleCb.dataset.retakeToggle;
      const summary = getFallbackGpaSummary();
      const cand = (summary.retake_candidates || []).find(
        (c) => String(c.code || "").toUpperCase() === code
      );
      if (!state.gpa.retakeSelections[code]) {
        state.gpa.retakeSelections[code] = {
          selected: false,
          targetLetter: defaultRetakeTarget(cand?.current_letter),
        };
      }
      state.gpa.retakeSelections[code].selected = Boolean(toggleCb.checked);
      toggleCb.closest("[data-retake-code]")?.classList.toggle("is-selected", Boolean(toggleCb.checked));
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const targetSel = e.target.closest("[data-retake-target]");
    if (targetSel) {
      const code = targetSel.dataset.retakeTarget;
      const summary = getFallbackGpaSummary();
      const cand = (summary.retake_candidates || []).find(
        (c) => String(c.code || "").toUpperCase() === code
      );
      if (!state.gpa.retakeSelections[code]) {
        state.gpa.retakeSelections[code] = {
          selected: false,
          targetLetter: targetSel.value,
        };
      } else {
        state.gpa.retakeSelections[code].targetLetter = targetSel.value;
      }
      const p = computeGpaProjection();
      const rowEl = targetSel.closest("[data-retake-code]");
      const impactEl = rowEl?.querySelector("[data-retake-impact]");
      if (impactEl && cand) {
        const info = formatRetakeImpactInfo(cand, targetSel.value, p.baseGpaCredits, p.curGpa4);
        impactEl.textContent = info.text;
        const helpBtn = rowEl?.querySelector(".inline-help-btn");
        if (helpBtn) {
          const termTag = state.workspaceMeta?.term || state.workspaceMeta?.dot_dk_name || "kỳ này";
          helpBtn.dataset.helpBody = [
            cand.priority_label || "",
            cand.catalog ? `Khối ${cand.catalog}` : "",
            cand.workload != null ? `Độ nặng ${cand.workload}/5` : "",
            cand.open_in_term ? `Đang mở lớp ${termTag}` : "",
            info.title || "",
          ]
            .filter(Boolean)
            .join(" · ");
        }
      }
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("gpaRetakeList")?.addEventListener("click", (e) => {
    const pinBtn = e.target.closest("[data-pin-retake]");
    if (!pinBtn) return;
    const code = pinBtn.dataset.pinRetake;
    if (!code) return;
    const wasPinned = state.pinnedCodes.has(code);
    if (wasPinned) {
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.pinnedCodes.delete(code);
      sfx()?.playPop("out");
      showToast(`Đã bỏ ghim ${code}`);
    } else {
      captureEditStabilityAnchor();
      state.pinnedCodes.add(code);
      state.excludedCodes.delete(code);
      sfx()?.playPop("in");
      showToast(`Đã ghim ${code} vào lịch ĐKMH`);
    }
    resetVariantState();
    renderPinChips();
    syncGpaRetakeRowsInPlace(computeGpaProjection().activeCodeSet);
    runSolve();
  });

  $("btnPrevPlan").addEventListener("click", () => stepSelectedPlan(-1));
  $("btnNextPlan").addEventListener("click", () => stepSelectedPlan(1));

  $("btnVariantLabel")?.addEventListener("click", async () => {
    const pop = $("variantPopover");
    if (!pop) return;
    const open = pop.hidden;
    if (!open) {
      closeVariantPopover();
      return;
    }
    closeThemePopover(false);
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
    closeCoursePopover();

    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const reqRank = baseCluster.rank;
    const reqSeq = state.solveSeq;
    const cacheKey = `${reqSeq}:${reqRank}`;

    pop.hidden = false;
    $("btnVariantLabel").setAttribute("aria-expanded", "true");

    if (state.variantsCache.has(cacheKey)) {
      renderVariantPopoverList(reqRank, state.variantsCache.get(cacheKey));
      return;
    }

    if ($("variantList")) {
      $("variantList").innerHTML = `<div class="variant-loading-row"><span class="spinner spinner-sm"></span> Đang tải các cách xếp...</div>`;
    }
    try {
      const variants = await fetchVariantsForRank(reqRank);
      if (state.solveSeq !== reqSeq || state.selectedRank !== reqRank || pop.hidden) return;
      renderVariantPopoverList(reqRank, variants);
    } catch (err) {
      if (state.solveSeq !== reqSeq || pop.hidden) return;
      if ($("variantList")) {
        $("variantList").innerHTML = `<div class="variant-loading-row">Không thể tải cách xếp: ${escapeHtml(err.message || "Lỗi kết nối")}</div>`;
      }
    }
  });

  $("btnCloseVariant")?.addEventListener("click", () => {
    closeVariantPopover();
  });

  $("btnPrevVariant")?.addEventListener("click", () => {
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const active = getSelectedPlan();
    const curIdx = Number(active?.variant_index || 1);
    if (curIdx <= 1) return;
    selectVariantByIndex(baseCluster.rank, curIdx - 1);
  });

  $("btnNextVariant")?.addEventListener("click", () => {
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const active = getSelectedPlan();
    const curIdx = Number(active?.variant_index || 1);
    const total = Math.max(1, Number(active?.variant_total || baseCluster.variant_count || 1));
    if (curIdx >= total) return;
    selectVariantByIndex(baseCluster.rank, curIdx + 1);
  });

  $("variantList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-select-variant-idx]");
    if (!btn) return;
    const targetIdx = Number(btn.dataset.selectVariantIdx);
    if (!Number.isFinite(targetIdx) || targetIdx < 1) return;
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    sfx()?.playTap();
    closeVariantPopover();
    selectVariantByIndex(baseCluster.rank, targetIdx);
  });

  $("timetableGrid").addEventListener("click", (e) => {
    if (
      Date.now() - (state.slotCtxOpenedAt || 0) <= 280 ||
      Date.now() - (state.coursePopOpenedAt || 0) <= 280
    ) {
      return;
    }
    const customBtn = e.target.closest("[data-custom-block-id]");
    if (customBtn) {
      closeSlotContextMenu();
      closeCoursePopover();
      openCustomBlockModal({
        tab: "custom",
        editId: customBtn.dataset.customBlockId,
        sourceGrid: "timetable",
        triggerEl: customBtn,
      });
      return;
    }
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    closeSlotContextMenu();
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
    } catch {
      // Ignore parse errors.
    }
  });

  $("btnDockOpenSteps")?.addEventListener("click", () => {
    state.stageView = "steps";
    state.lastPlannerView = "steps";
    state.mobileTab = "steps";
    renderApp();
  });

  // Tampermonkey live detection (DOM attribute observer + same-origin postMessage ack)
  if (typeof MutationObserver !== "undefined" && document.documentElement) {
    const tmAttrObserver = new MutationObserver(() => {
      syncTampermonkeyInstallBadge();
    });
    tmAttrObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-bkplan-tm-version"],
    });
  }

  window.addEventListener("message", (ev) => {
    if (ev.source !== window || ev.origin !== window.location.origin) return;
    const msg = ev.data;
    if (!msg || typeof msg !== "object" || msg.type !== "bkplan-tm-ack") return;
    if (msg.version && document.documentElement) {
      document.documentElement.dataset.bkplanTmVersion = String(msg.version).trim();
    }
    syncTampermonkeyInstallBadge();
  });

  syncTampermonkeyInstallBadge();

  $("btnOpenMybkDkmh")?.addEventListener("click", () => {
    const payload = buildTampermonkeyPayload(getSelectedPlan());
    if (payload && payload.targets.length) {
      pushPayloadToTampermonkey(payload);
    }
  });

  $("btnLaunchMybkHighlight")?.addEventListener("click", () => {
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để gửi sang MyBK ĐKMH.", "error");
      return;
    }
    pushPayloadToTampermonkey(payload);
    const hashB64 = encodePayloadToBase64Url(payload);
    const targetUrl = hashB64 ? `${MYBK_DKMH_URL}#bkplan=${hashB64}` : MYBK_DKMH_URL;
    window.open(targetUrl, "_blank", "noopener,noreferrer");
    sfx()?.playSuccess();
    const installedVer = detectInstalledTampermonkeyVersion();
    showToast(
      installedVer
        ? `Đã đồng bộ ${payload.targets.length} môn sang trợ lý Tampermonkey & mở MyBK ĐKMH!`
        : `Đã mở MyBK ĐKMH kèm cấu hình ${payload.targets.length} môn — bấm "Cài trợ lý" để tự tô sáng!`
    );
  });

  $("btnOpenLocalCachedDkmh")?.addEventListener("click", async (e) => {
    if (!state.allowLocalDkmhBrowser || state.publicDemo || state.cloudMode) return;
    const btn = e.currentTarget;
    if (!state.hasMybkSession) {
      state.loginContext = "local_cache_quick";
      if ($("quickRefreshBanner")) {
        $("quickRefreshBanner").hidden = false;
        $("quickRefreshBanner").textContent =
          "Đăng nhập MyBK 1 lần để mở Edge mang sẵn phiên + tự tô sáng.";
      }
      if ($("loginFormError")) $("loginFormError").hidden = true;
      applyDeploymentModeUi();
      showToast("Cần đăng nhập MyBK 1 lần trong app để mở Edge đã đăng nhập sẵn.");
      openModal(
        $("loginModal"),
        btn,
        state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
      );
      return;
    }
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để nạp vào cửa sổ Edge MyBK.", "error");
      return;
    }
    const origLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Đang mở Edge...";
    try {
      const res = await apiPost("/api/local/open-dkmh-highlighter", { payload });
      sfx()?.playSuccess();
      const count = Number(res?.targets_count || payload.targets.length);
      showToast(
        res?.reused
          ? `Đã đồng bộ trực tiếp ${count} môn vào cửa sổ Edge MyBK đang mở!`
          : `Đã mở Edge mang sẵn phiên MyBK + tự tô sáng ${count} môn (chỉ đọc 100%)!`
      );
    } catch (err) {
      const msg = String(err?.message || "Không thể mở cửa sổ Edge MyBK.");
      showToast(msg, "error");
      if (/NO_MYBK_SESSION|SESSION_EXPIRED|chưa có phiên/i.test(msg)) {
        state.loginContext = "local_cache_quick";
        applyDeploymentModeUi();
        openModal($("loginModal"), btn);
      }
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
      syncTampermonkeyHelper(getSelectedPlan());
    }
  });

  const extCopyBtnTimers = new WeakMap();
  const handleCopyExtUrlClick = async (btn) => {
    const extTarget = detectBrowserExtensionsTarget(
      typeof navigator !== "undefined" ? navigator.userAgent : ""
    );
    const copied = await copyTextToClipboard(extTarget.url);
    if (copied) {
      sfx()?.playPop("in");
      if (btn) {
        const prevTimer = extCopyBtnTimers.get(btn);
        if (prevTimer) clearTimeout(prevTimer);
        btn.classList.add("is-copied");
        btn.textContent = "Đã copy";
        const tid = setTimeout(() => {
          btn.classList.remove("is-copied");
          btn.textContent = "Copy";
          extCopyBtnTimers.delete(btn);
        }, 1800);
        extCopyBtnTimers.set(btn, tid);
      }
      showToast(
        `Đã copy ${extTarget.url} — dán lên thanh địa chỉ → Chi tiết Tampermonkey → bật Allow User Scripts!`
      );
    } else {
      showToast(
        `Không tự copy được — hãy mở ${extTarget.url} trên thanh địa chỉ rồi bật Allow User Scripts.`,
        "error"
      );
    }
  };
  $("btnCopyExtUrl")?.addEventListener("click", (e) => {
    handleCopyExtUrlClick(e.currentTarget);
  });
  $("btnShareCopyExtUrl")?.addEventListener("click", (e) => {
    handleCopyExtUrlClick(e.currentTarget);
  });

  const handleInstallTmExtensionClick = () => {
    sfx()?.playPop("in");
    const extTarget = detectBrowserExtensionsTarget(
      typeof navigator !== "undefined" ? navigator.userAgent : ""
    );
    if (extTarget.needsAllowUserScripts) {
      showToast(
        `Sau khi cài Tampermonkey xong, mở ${extTarget.url} → Chi tiết Tampermonkey → bật Allow User Scripts rồi quay lại bấm 'Cài trợ lý'.`
      );
    } else {
      showToast("Sau khi cài Tampermonkey xong, quay lại đây bấm 'Cài trợ lý'.");
    }
  };

  $("btnInstallTmExtension")?.addEventListener("click", handleInstallTmExtensionClick);

  const handleInstallTmClick = () => {
    sfx()?.playPop("in");
    showToast('Đang mở trang cài trợ lý Tampermonkey — bấm "Install / Update" trong tab mới.');
  };
  $("btnInstallTampermonkey")?.addEventListener("click", handleInstallTmClick);
  $("btnTmMoreUpdate")?.addEventListener("click", handleInstallTmClick);

  $("btnCopyTampermonkey")?.addEventListener("click", async () => {
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để sao chép cấu hình tô sáng.", "error");
      return;
    }
    const jsonText = JSON.stringify(payload, null, 2);
    const copied = await copyTextToClipboard(jsonText);
    if (copied) {
      sfx()?.playPop("in");
      showToast(`Đã copy cấu hình tô sáng (${payload.targets.length} môn) — dán vào hộp BK Plan trên MyBK ĐKMH`);
    } else {
      showToast("Trình duyệt chặn tự động copy — hãy cấp quyền clipboard rồi thử lại.", "error");
    }
  });

  $("btnDownloadTampermonkey")?.addEventListener("click", () => {
    sfx()?.playSuccess();
    showToast("Đang tải bkplan-dkmh-highlighter.user.js (chỉ đọc 100%)");
  });

  $("btnToggleTmGuide")?.addEventListener("click", () => {
    const guide = $("tmHelperGuide");
    const btn = $("btnToggleTmGuide");
    if (!guide || !btn) return;
    const willOpen = guide.hidden;
    guide.hidden = !willOpen;
    btn.setAttribute("aria-expanded", String(willOpen));
    sfx()?.playToggle(willOpen);
  });

  $("btnCloseCoursePop").addEventListener("click", closeCoursePopover);

  $("solveErrorBanner").addEventListener("click", (e) => {
    const recBtn = e.target.closest("[data-recover]");
    if (!recBtn) return;
    const action = recBtn.dataset.recover;
    if (action === "reset") {
      resetToDefaultFilter();
      return;
    }
    const cur = readFilterFromControls();
    clearEditStabilityAnchor();
    cur.anchor_mode = state.anchorMode;
    cur.anchor_plan_courses = state.anchorMode === "none" ? [] : state.anchorPlanCourses;
    if (action === "raise_max_credits") {
      const targetMax = Number(recBtn.dataset.targetMax || state.result?.summary?.d1_credits || 18);
      cur.max_credits = Math.min(
        30,
        Math.max(Number(cur.max_credits) || 18, Number.isFinite(targetMax) ? targetMax : 18)
      );
    } else if (action === "workload4") {
      cur.max_workload = Math.max(Number(cur.max_workload) || 0, 4);
    } else if (action === "workload5") {
      cur.max_workload = 5;
    } else if (action === "allow_switch") {
      cur.forbid_same_day_switch = false;
    } else if (action === "gap0") {
      cur.forbid_same_day_switch = false;
      cur.min_gap_periods = 0;
    } else if (action === "d1edits3") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = Math.max(Number(cur.max_d1_edits) || 0, 3);
    } else if (action === "notctl") {
      cur.enforce_tctl_gate = false;
      cur.exclude_unmet_kn_specialty = false;
      cur.exclude_political_skip = false;
    } else if (action === "include_full") {
      cur.exclude_full = false;
    } else if (action === "clearpins") {
      cur.pinned_codes = [];
      cur.locked_groups = {};
    }
    applyFilterToControls(cur);
    runSolve();
  });

  $("inpExcludedSearch").addEventListener("input", (e) => {
    state.excludedQuery = e.target.value;
    renderExcludedView();
  });

  $("btnClearExcludedSearch")?.addEventListener("click", () => {
    state.excludedQuery = "";
    if ($("inpExcludedSearch")) {
      $("inpExcludedSearch").value = "";
      $("inpExcludedSearch").focus();
    }
    renderExcludedView();
  });

  $("btnToggleConflicts")?.addEventListener("click", () => {
    state.conflictsCollapsed = !state.conflictsCollapsed;
    renderExcludedView();
  });

  $("btnExpandAllConflicts")?.addEventListener("click", () => {
    state.conflictsExpandedAll = !state.conflictsExpandedAll;
    renderExcludedView();
  });

  $("excludedCategoryChips")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-excl-cat]");
    if (!btn) return;
    state.excludedCategory = btn.dataset.exclCat || "all";
    renderExcludedView();
  });

  $("excludedCrossMatchList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-jump-candidate]");
    if (!btn) return;
    const code = btn.dataset.jumpCandidate || "";
    if (!code) return;
    state.stageView = "calendar";
    state.railCollapsed = false;
    applyRailCollapsedState(true);
    state.railMode = "courses";
    state.candidateRoleFilter = "all";
    state.candidateQuery = code;
    if (window.innerWidth <= 768) {
      state.mobileTab = "courses";
    }
    if ($("inpCandidateSearch")) {
      $("inpCandidateSearch").value = code;
    }
    renderApp();
    $("inpCandidateSearch")?.focus();
    $("railCoursesPane")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });

  $("excludedTableBody")?.addEventListener("click", (e) => {
    const forceBtn = e.target.closest("[data-force-include-code]");
    if (forceBtn) {
      const code = String(forceBtn.dataset.forceIncludeCode || "").trim().toUpperCase();
      if (!code) return;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.forceIncludeCodes.add(code);
      state.excludedCodes.delete(code);
      resetVariantState();
      renderPinChips();
      sfx()?.playPop("in");
      showToast(`Đã đưa ${code} vào danh sách ứng viên & xếp lại lịch!`);
      runSolve();
      return;
    }
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const btn = e.target.closest("[data-unhide-code]");
    if (!btn) return;
    const code = btn.dataset.unhideCode || "";
    if (!code) return;
    const wasD1 = isKnownD1CourseCode(code);
    captureEditStabilityAnchor({ excludeCodes: [code] });
    state.excludedCodes.delete(code);
    resetVariantState();
    renderPinChips();
    sfx()?.playPop("in");
    showToast(wasD1 ? `Đã khôi phục môn Đ1 ${code} — đang giải lại lịch!` : `Đã bỏ ẩn môn ${code}`);
    runSolve();
  });

  $("btnResetExcludedFilters")?.addEventListener("click", () => {
    state.excludedQuery = "";
    state.excludedCategory = "all";
    if ($("inpExcludedSearch")) $("inpExcludedSearch").value = "";
    renderExcludedView();
  });

  async function handleExportPlan() {
    try {
      const plan = getSelectedPlan();
      const rank = Number(plan?.rank || state.selectedRank || 1);
      const variantIndex = getSelectedVariantIndex(rank);
      const { blob, disposition } = await apiPost("/api/export/plan.csv", {
        rank,
        variant_index: variantIndex,
      });
      const fallbackName =
        variantIndex > 1
          ? `hcmut_plan_${rank}_v${variantIndex}.csv`
          : `hcmut_plan_${rank}.csv`;
      downloadCsvBlob(blob, fallbackName, disposition);
    } catch (err) {
      showToast(`Không thể xuất CSV phương án: ${err?.message || "Lỗi kết nối"}`, "error");
    }
  }

  $("btnExportPlanCsv2")?.addEventListener("click", handleExportPlan);
  $("btnExportAllCsv").addEventListener("click", async () => {
    try {
      const { blob, disposition } = await apiPost("/api/export/clusters.csv", {});
      downloadCsvBlob(blob, "hcmut_clusters.csv", disposition);
    } catch (err) {
      showToast(`Không thể xuất CSV tất cả phương án: ${err?.message || "Lỗi kết nối"}`, "error");
    }
  });


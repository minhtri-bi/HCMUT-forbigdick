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
      tm.error = err.code === "QUEUE_FULL" && err.retryAfter
        ? `Hàng đợi quét đã đầy. Thử lại sau ${err.retryAfter} giây.`
        : err.message || "Không thể thêm môn TCTD.";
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
  $("btnDoneSettings").addEventListener("click", () => {
    if (!showBudgetValidation()) {
      $("inpBudgetVnd").focus();
      return;
    }
    closeModal($("settingsDrawer"), true);
  });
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
    resetLoginModalTransientState();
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
      targetDotHint: resolveLoginModalDotHint(),
      onlyCodes: state.quickRefreshCodes,
      extraCodes: parseExtraCourseCodesInput($("inpScanExtraCodes")?.value || ""),
      tkbOnly: state.tkbOnlyScan,
      errorEl: $("loginFormError"),
      submitBtnEl: $("btnRescanWithSession"),
      closeLoginModal: true,
    });
  });

  $("btnSwitchAccount")?.addEventListener("click", () => {
    resetLoginModalTransientState({ keepAccountSwitch: true });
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


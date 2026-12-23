  /* ---- BKalendar Timetable & Google Calendar Export Modal ---- */
  const GCAL_CALENDAR_REGISTRY_KEY = "bkplan_gcal_pushed_calendars_v1";
  const GCAL_CALENDAR_OWNERSHIP_PREFIX = "BKPLAN_MANAGED_V1:";
  let calendarPreviewSeq = 0;

  function buildGcalCalendarTargetKey(preview, source) {
    const sem = String(preview.semester || "").trim().toUpperCase();
    if (!sem) throw new Error("Chưa xác định được học kỳ để xuất lịch.");
    if (source === "exam_schedule") return `${source}::${sem}::${preview.exam_kind}`;
    const summary = String(preview?.calendar_name || "BK Plan — Thời khóa biểu")
      .trim()
      .toLowerCase()
      .replace(/\s+/g, " ");
    return `${source}::${sem}::${summary}`;
  }

  function loadGcalCalendarRegistry() {
    const fallback =
      state.calExport?.pushedCalendars && typeof state.calExport.pushedCalendars === "object"
        ? { ...state.calExport.pushedCalendars }
        : {};
    try {
      const raw = localStorage.getItem(GCAL_CALENDAR_REGISTRY_KEY);
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return fallback;
      return { ...fallback, ...parsed };
    } catch {
      return fallback;
    }
  }

  function saveGcalCalendarRegistry(registry) {
    const clean = registry && typeof registry === "object" && !Array.isArray(registry) ? { ...registry } : {};
    if (state.calExport) {
      state.calExport.pushedCalendars = clean;
    }
    try {
      localStorage.setItem(GCAL_CALENDAR_REGISTRY_KEY, JSON.stringify(clean));
    } catch {
      // Ignore storage quota or private-mode errors.
    }
  }

  function tagGcalEventBody(evBody, { targetKey, batchId, kind = "" }) {
    const prevExt = evBody?.extendedProperties && typeof evBody.extendedProperties === "object"
      ? evBody.extendedProperties
      : {};
    const prevPriv = prevExt.private && typeof prevExt.private === "object" ? prevExt.private : {};
    const nextPriv = {
      ...prevPriv,
      bkplanManaged: "1",
      bkplanKey: targetKey,
      bkplanBatch: batchId,
    };
    if (kind) nextPriv.bkplanKind = String(kind).slice(0, 40);
    return {
      ...evBody,
      extendedProperties: {
        ...prevExt,
        private: nextPriv,
      },
    };
  }

  async function* gcalListPages(url, params, accessToken, fetchFn) {
    const seenTokens = new Set();
    while (true) {
      const res = await fetchFn(`${url}?${params}`, {
        method: "GET",
        headers: { Authorization: `Bearer ${accessToken}` },
      });
      if (!res.ok) throw new Error(`Không đọc được danh sách trên Google Calendar (HTTP ${res.status}).`);
      const data = await res.json();
      if (!Array.isArray(data?.items)) throw new Error("Google Calendar trả về danh sách không hợp lệ.");
      yield data.items;
      if (!data.nextPageToken) return;
      if (seenTokens.has(data.nextPageToken)) throw new Error("Google Calendar trả lại cùng một trang.");
      seenTokens.add(data.nextPageToken);
      params.set("pageToken", data.nextPageToken);
    }
  }

  async function resolveOrCreateSecondaryGoogleCalendar({
    accessToken,
    calSummary,
    targetKey,
    registry,
    fetchFn = fetchGcalWithRetry,
  }) {
    const authHeaders = {
      Authorization: `Bearer ${accessToken}`,
    };
    const writable = (cal) => cal?.id && cal.id !== "primary" && !cal.deleted && !cal.primary
      && (cal.accessRole === "owner" || cal.accessRole === "writer");
    const ownershipMarker = `${GCAL_CALENDAR_OWNERSHIP_PREFIX}${targetKey}`;
    const listUrl = "https://www.googleapis.com/calendar/v3/users/me/calendarList";
    const savedId = registry[targetKey]?.calendarId;
    if (savedId && savedId !== "primary") {
      const res = await fetchFn(`${listUrl}/${encodeURIComponent(savedId)}`, { method: "GET", headers: authHeaders });
      if (res.ok) {
        const cal = await res.json();
        if (cal.id === savedId && writable(cal)) return { calendarId: savedId, reused: true };
      } else if (res.status !== 404 && res.status !== 410) {
        throw new Error(`Chưa kiểm tra được lịch đã lưu (HTTP ${res.status}).`);
      }
    }

    let ownedId = "";
    const params = new URLSearchParams({ minAccessRole: "writer", showHidden: "true", maxResults: "250" });
    for await (const items of gcalListPages(listUrl, params, accessToken, fetchFn)) {
      for (const cal of items) {
        if (!writable(cal) || cal.description !== ownershipMarker) continue;
        if (ownedId && ownedId !== cal.id) {
          throw new Error("Có nhiều lịch mang cùng dấu nhận diện BK Plan. Chưa ghi sự kiện nào.");
        }
        ownedId = cal.id;
      }
    }
    if (ownedId) return { calendarId: ownedId, reused: true };

    const createRes = await fetchFn("https://www.googleapis.com/calendar/v3/calendars", {
      method: "POST",
      headers: {
        ...authHeaders,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        summary: calSummary,
        description: ownershipMarker,
        timeZone: "Asia/Ho_Chi_Minh",
      }),
    });
    const calData = await createRes.json().catch(() => ({}));
    if (!createRes.ok || !calData.id) {
      throw new Error(calData?.error?.message || `Không thể tạo lịch (HTTP ${createRes.status})`);
    }
    return {
      calendarId: calData.id,
      reused: false,
    };
  }

  async function listManagedGcalEvents({ accessToken, calendarId, targetKey, priorBatchIds }) {
    const events = new Map();
    const url = `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(calendarId)}/events`;
    for (const batchId of priorBatchIds) {
      const params = new URLSearchParams({ maxResults: "250" });
      for (const filter of ["bkplanManaged=1", `bkplanKey=${targetKey}`, `bkplanBatch=${batchId}`]) {
        params.append("privateExtendedProperty", filter);
      }
      for await (const items of gcalListPages(url, params, accessToken, fetchGcalWithRetry)) {
        for (const event of items) {
          const tags = event?.extendedProperties?.private;
          if (event?.id && event.status !== "cancelled" && tags?.bkplanManaged === "1"
              && tags.bkplanKey === targetKey && tags.bkplanBatch === batchId) {
            events.set(event.id, { batchId, etag: event.etag });
          }
        }
      }
    }
    return events;
  }


  function getEffectiveGcalClientId() {
    return String(state.googleClientId || "").trim();
  }

  function setCalGapiStatus(message, tone = "info", techDetail = "") {
    const el = $("calGapiStatus");
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.textContent = "";
      el.className = "cal-gapi-status";
      return;
    }
    el.hidden = false;
    el.className =
      tone === "done"
        ? "cal-gapi-status is-done"
        : tone === "error"
          ? "cal-gapi-status is-error"
          : "cal-gapi-status";
    if (techDetail) {
      el.innerHTML = `<div>${escapeHtml(message)}</div><details class="bkal-err-details"><summary>Chi tiết kỹ thuật</summary><div class="mono">${escapeHtml(techDetail)}</div></details>`;
    } else {
      el.textContent = message;
    }
  }

  function effectiveCalSource(uiSource = state.calExport.source, rawPaste = $("inpCalPaste")?.value || "") {
    return uiSource === "current_tkb" && state.calExport.pasteExpanded && rawPaste.trim() ? "paste" : uiSource;
  }

  function buildCalendarExportPayload(overrides = {}) {
    const rawPaste = String($("inpCalPaste")?.value || "");
    const effectiveSource = effectiveCalSource(overrides.source ?? state.calExport.source, rawPaste);
    if (effectiveSource === "exam_schedule") {
      const exam = state.examSchedule;
      return {
        source: effectiveSource,
        semester: exam?.term || "",
        exam_kind: exam?.kind || "midterm",
        exam_revision: exam?.revision || "",
        reminder_minutes: Number($("selExamReminder").value),
        include_dkmh_window: false,
      };
    }
    const reminderVal = Number(overrides.reminder_minutes ?? $("selCalReminder")?.value ?? 15);
    const safeReminder = Number.isFinite(reminderVal)
      ? Math.max(0, Math.min(1440, Math.round(reminderVal)))
      : 15;
    const rankVal = Number(overrides.rank ?? state.selectedRank ?? 1);
    const safeRank = Number.isFinite(rankVal) ? Math.max(1, Math.min(200, Math.round(rankVal))) : 1;
    const varVal = Number(overrides.variant_index ?? getSelectedVariantIndex(safeRank));
    const safeVariantIndex = Number.isFinite(varVal)
      ? Math.max(1, Math.min(30, Math.round(varVal)))
      : 1;
    const active = state.activeVariantByRank?.[safeRank];
    const plan = active && Number(active.variant_index || 1) === safeVariantIndex
      ? active
      : state.result?.clusters?.find((c) => c.rank === safeRank);

    return {
      source: effectiveSource,
      plan_scope: overrides.plan_scope || state.calExport.planScope || "current_week",
      rank: safeRank,
      variant_index: safeVariantIndex,
      selection_id: plan?.selection_id || "",
      raw_paste: effectiveSource === "paste" ? rawPaste.slice(0, 120000) : "",
      semester: String(overrides.semester ?? $("inpCalSemester")?.value ?? "").trim().slice(0, 32),
      include_dkmh_window:
        overrides.include_dkmh_window !== undefined
          ? Boolean(overrides.include_dkmh_window)
          : effectiveSource === "dkmh_window"
            ? true
            : Boolean($("chkCalIncludeDkmh")?.checked),
      reminder_minutes: safeReminder,
      color_mode: state.calExport.colorMode === "mono" ? "mono" : "rainbow",
      calendar_name: String(overrides.calendar_name ?? $("inpCalName")?.value ?? "").trim().slice(0, 120),
      custom_dkmh_start: String(overrides.custom_dkmh_start ?? $("inpDkmhStart")?.value ?? "").trim().slice(0, 40),
      custom_dkmh_end: String(overrides.custom_dkmh_end ?? $("inpDkmhEnd")?.value ?? "").trim().slice(0, 40),
      custom_blocks: getCustomCalendarBlocksPayload(),
    };
  }

  function computeCalPayloadKey(overrides = {}) {
    const payload = buildCalendarExportPayload(overrides);
    if (payload.source === "exam_schedule") return JSON.stringify(payload);
    const clusters = state.result?.clusters || [];
    const selectedPlan = getSelectedPlan();
    const activeForRank = state.activeVariantByRank?.[payload.rank] || null;
    const plan =
      selectedPlan &&
      Number(selectedPlan.rank) === payload.rank &&
      Number(selectedPlan.variant_index || 1) === payload.variant_index
        ? selectedPlan
        : activeForRank && Number(activeForRank.variant_index || 1) === payload.variant_index
          ? activeForRank
          : clusters.find((c) => c.rank === payload.rank) || selectedPlan;
    const stepsSig = (plan?.steps || [])
      .map((s) => `${s.code || ""}:${s.group || s.to_group || ""}:${s.action_label || s.action || ""}`)
      .join("|");
    return JSON.stringify({
      payload,
      planRank: plan?.rank ?? null,
      planVariant: Number(plan?.variant_index || payload.variant_index || 1),
      planCredits: plan?.total_credits ?? null,
      stepsSig,
    });
  }

  function syncSelectedPlanReminders({ refreshPreview = true } = {}) {
    state.calExport.preview = null;
    state.calExport.previewKey = "";

    const meta = state.workspaceMeta;
    const plan = getSelectedPlan();

    const quickGcal = $("btnDkmhGcalQuick");
    if (quickGcal && meta && (meta.dot_start || "").trim()) {
      quickGcal.href = buildDkmhGcalUrlForPlan(meta, plan);
    }

    if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
      syncExportMenuPopover();
    } else if ($("btnQuickExportDkmhGcal") && meta && (meta.dot_start || "").trim()) {
      $("btnQuickExportDkmhGcal").href = buildDkmhGcalUrlForPlan(meta, plan);
    }

    if (state.calExport.source === "plan") {
      applyBkalAutoDefaults(false);
    }
    syncCalendarModalUi();

    if (
      refreshPreview &&
      state.stageView === "bkalendar" &&
      (state.calExport.source === "plan" ||
        state.calExport.source === "dkmh_window" ||
        Boolean($("chkCalIncludeDkmh")?.checked))
    ) {
      scheduleCalendarPreview(80);
    }
  }

  function formatCalEventTimeRange(startIso, endIso) {
    if (!startIso) return "";
    const s = new Date(startIso);
    const e = endIso ? new Date(endIso) : null;
    if (Number.isNaN(s.getTime())) return String(startIso);
    const dayNames = ["CN", "T2", "T3", "T4", "T5", "T6", "T7"];
    const pad = (n) => String(n).padStart(2, "0");
    // Render in GMT+7 (Vietnam / HCMUT) regardless of host timezone
    const sVn = new Date(s.getTime() + 7 * 3600 * 1000);
    const dayLbl = dayNames[sVn.getUTCDay()] || "";
    const dateStr = `${pad(sVn.getUTCDate())}/${pad(sVn.getUTCMonth() + 1)}/${sVn.getUTCFullYear()}`;
    const t1 = `${pad(sVn.getUTCHours())}:${pad(sVn.getUTCMinutes())}`;
    if (e && !Number.isNaN(e.getTime())) {
      const eVn = new Date(e.getTime() + 7 * 3600 * 1000);
      const t2 = `${pad(eVn.getUTCHours())}:${pad(eVn.getUTCMinutes())}`;
      return `${dayLbl} · ${t1}–${t2} (${dateStr})`;
    }
    return `${dayLbl} · ${t1} (${dateStr})`;
  }

  function formatTermShort(raw) {
    const clean = String(raw || "").trim().toUpperCase();
    if (!clean) return "";
    if (/^HK\d{3}$/.test(clean)) return clean;
    const m4 = /^20(\d{2})([123])$/.exec(clean);
    if (m4) return `HK${m4[1]}${m4[2]}`;
    const m3 = /^(\d{2})([123])$/.exec(clean);
    if (m3) return `HK${m3[1]}${m3[2]}`;
    return clean;
  }

  function applyBkalAutoDefaults(force = false) {
    if (force) {
      state.calExport.userEditedName = false;
      state.calExport.userEditedSemester = false;
      state.calExport.userEditedDkmhStart = false;
      state.calExport.userEditedDkmhEnd = false;
    }
    const src = state.calExport.source;
    const meta = state.workspaceMeta;
    const plan = getSelectedPlan();

    let defaultName = "TKB Bách Khoa";
    let defaultSem = state.activeTerm || meta?.term || "";
    if (src === "current_tkb") {
      const termShort = formatTermShort(state.activeTerm || meta?.term);
      defaultName = termShort ? `TKB Bách Khoa ${termShort}` : "TKB Bách Khoa";
      defaultSem = state.activeTerm || meta?.term || "";
    } else if (src === "plan") {
      const termShort = formatTermShort(meta?.term);
      const varIdx = Number(plan?.variant_index || 1);
      const varPart = plan?.repair ? " (Nhóm đã chỉnh)" : varIdx > 1 ? ` (Cách ${varIdx})` : "";
      defaultName = `TKB Phương án #${plan?.rank || 1}${varPart}${termShort ? ` · ${termShort}` : ""}`;
      defaultSem = meta?.term || "";
    } else if (src === "dkmh_window") {
      const dotName = (meta?.dot_dk_name || meta?.term || "").trim();
      defaultName = dotName ? `Mở ĐKMH ${dotName}` : "Mở ĐKMH";
      defaultSem = meta?.term || "";
    }

    if ($("inpCalName") && (force || !state.calExport.userEditedName)) {
      $("inpCalName").value = defaultName;
    }
    if ($("inpCalSemester") && (force || !state.calExport.userEditedSemester)) {
      $("inpCalSemester").value = defaultSem;
    }
    if ($("inpDkmhStart") && (force || !state.calExport.userEditedDkmhStart)) {
      $("inpDkmhStart").value = (meta?.dot_start || "").trim();
    }
    if ($("inpDkmhEnd") && (force || !state.calExport.userEditedDkmhEnd)) {
      $("inpDkmhEnd").value = (meta?.dot_end || "").trim();
    }
  }

  async function triggerCurrentTkbScan(triggerBtn = null) {
    if (state.publicDemo) {
      showToast("Bản demo công khai chỉ hỗ trợ dán tay hoặc xem Phương án.");
      state.calExport.pasteExpanded = true;
      syncCalendarModalUi();
      $("inpCalPaste")?.focus();
      return;
    }
    if (state.hasMybkSession && !state.publicDemo) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: state.workspaceMeta?.dot_dk_name || "",
        onlyCodes: [],
        tkbOnly: true,
        submitBtnEl: triggerBtn,
        closeLoginModal: false,
      });
      return;
    }
    state.tkbOnlyScan = true;
    state.quickRefreshCodes = [];
    const bannerEl = $("quickRefreshBanner");
    if (bannerEl) {
      bannerEl.hidden = false;
      bannerEl.textContent = "Chỉ quét TKB kỳ này cho BKalendar.";
    }
    if ($("loginFormError")) $("loginFormError").hidden = true;
    applyDeploymentModeUi();
    openModal(
      $("loginModal"),
      triggerBtn || $("btnScanCurrentTkb"),
      state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
    );
  }

  function syncCampusExamNote() {
    // The scene clock also wakes at Vietnam midnight, even during a long session.
    const days = state.examSchedule?.days;
    const local = Date.now() + 7 * 3600000;
    const soon = days?.includes(new Date(local).toISOString().slice(0, 10)) ||
      days?.includes(new Date(local + 86400000).toISOString().slice(0, 10));
    const wish = document.querySelector(".campus-wish");
    if (wish) wish.hidden = !soon;
  }

  function resetExamSchedule() {
    state.examSchedule = null;
    syncCampusExamNote();
    $("inpExamTerm").value = "";
    $("calExamTerms").replaceChildren();
    const warnings = $("calExamWarnings");
    warnings.open = false;
    warnings.querySelector("ul").replaceChildren();
    if (state.calExport.source === "exam_schedule") {
      state.calExport.preview = null;
      state.calExport.previewKey = "";
      setCalGapiStatus("");
      renderCalendarPreview(null);
      syncCalendarModalUi();
    }
  }

  function syncExamControls() {
    const exam = state.examSchedule;
    const counts = exam?.terms?.[exam.term];
    const demo = state.publicDemo || state.isDemoWorkspace;
    const busy = Boolean(exam?.loading || state.calExport.loading || state.calExport.pushing);
    const scan = $("btnScanExam");
    scan.disabled = demo || busy;
    scan.textContent = !state.hasMybkSession && !demo ? "Đăng nhập MyBK"
      : exam?.loading ? "Đang quét…" : exam?.revision ? "Quét lại" : "Quét lịch thi";
    $("inpExamTerm").disabled = busy;
    $("selExamReminder").disabled = busy;
    $("calExamKinds").querySelectorAll("[data-exam-kind]").forEach((btn) => {
      const kind = btn.dataset.examKind;
      const active = kind === (exam?.kind || "midterm");
      const label = kind === "midterm" ? "Giữa kỳ" : "Cuối kỳ";
      btn.textContent = counts ? `${label} · ${counts[kind]}` : label;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
      btn.disabled = busy || !counts?.[kind];
    });
    $("calExamStatus").textContent = demo ? "Lịch thi chỉ có khi dùng tài khoản MyBK."
      : !state.hasMybkSession ? "Đăng nhập MyBK để xem lịch thi."
      : exam?.loading ? "Đang đọc lịch thi MyBK…"
      : exam?.error || (counts ? `${exam.term} · Giờ Việt Nam` : exam?.revision
        ? "Không có ca thi hợp lệ trong học kỳ này." : "Chọn học kỳ rồi quét lịch thi.");
    $("calExamWarnings").hidden = !exam?.warnings?.length;
    const ready = Boolean(counts?.[exam.kind] && state.calExport.preview?.event_count
      && state.calExport.previewKey === computeCalPayloadKey());
    $("btnPushGcalApi").disabled = busy || !ready;
    $("btnDownloadCalIcs").disabled = busy || !ready;
  }

  function selectExamPeriod(exam, term, kind) {
    const counts = exam.terms[term];
    exam.term = term;
    exam.kind = counts?.[kind] ? kind : counts?.midterm ? "midterm" : "final";
    $("inpExamTerm").value = term;
    state.calExport.preview = null;
    state.calExport.previewKey = "";
    renderCalendarPreview(null);
    setCalGapiStatus("");
    syncCalendarModalUi();
    refreshCalendarPreview();
  }

  async function scanExamSchedule() {
    if (state.publicDemo || state.isDemoWorkspace || state.examSchedule?.loading || state.calExport.pushing) return;
    if (!state.hasMybkSession) {
      $("btnOpenLogin").click();
      return;
    }
    const term = formatTermShort($("inpExamTerm").value);
    const exam = { term, kind: state.examSchedule?.kind || "midterm", loading: true };
    state.examSchedule = exam;
    syncCampusExamNote();
    state.calExport.preview = null;
    state.calExport.previewKey = "";
    clearCalendarPreviewError();
    setCalGapiStatus("");
    renderCalendarPreview(null);
    syncCalendarModalUi();
    try {
      if (term && !/^HK\d{2}[123]$/.test(term)) throw new Error("Nhập học kỳ theo mẫu HK261.");
      const data = await apiPost("/api/calendar/exams/scan", { semester: term });
      if (state.examSchedule !== exam) return;
      Object.assign(exam, { revision: data.revision, terms: data.terms, warnings: data.warnings, loading: false });
      exam.days = data.exam_days;
      syncCampusExamNote();
      const terms = Object.keys(data.terms).sort().reverse();
      $("calExamTerms").replaceChildren(...terms.map((value) => new Option(value, value)));
      const warnings = $("calExamWarnings");
      warnings.querySelector("summary").textContent = `Bỏ qua ${data.warnings.length} dòng · Xem lý do`;
      warnings.querySelector("ul").innerHTML = data.warnings.map((msg) => `<li>${escapeHtml(msg)}</li>`).join("");
      if (state.calExport.source !== "exam_schedule") return;
      selectExamPeriod(exam, term || terms[0] || "", exam.kind);
    } catch (err) {
      if (state.examSchedule !== exam) return;
      exam.loading = false;
      exam.error = err.message || "Không đọc được lịch thi. Hãy quét lại.";
      if (state.calExport.source === "exam_schedule") syncCalendarModalUi();
    }
  }

  function isCalendarExportReady(overrides = {}) {
    const payload = buildCalendarExportPayload(overrides);
    const exam = state.examSchedule;
    if (
      payload.source === "exam_schedule" &&
      !exam?.terms?.[payload.semester]?.[payload.exam_kind]
    ) {
      return false;
    }
    const preview = state.calExport.preview;
    return Boolean(
      preview &&
        state.calExport.previewKey &&
        state.calExport.previewKey === computeCalPayloadKey(overrides) &&
        Array.isArray(preview.events) &&
        preview.events.length > 0 &&
        !state.calExport.loading &&
        !state.calExport.pushing
    );
  }

  function syncCalendarModalUi() {
    const src = state.calExport.source;
    const plan = getSelectedPlan();

    document.querySelectorAll("#calSourceTabs [data-cal-source]").forEach((btn) => {
      const on = btn.dataset.calSource === src;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    const planVarIdx = Number(plan?.variant_index || 1);
    const planVarTag = plan?.repair ? " · Nhóm đã chỉnh" : planVarIdx > 1 ? ` · C${planVarIdx}` : "";
    if ($("tabCalPlan")) {
      $("tabCalPlan").textContent = plan ? `Phương án #${plan.rank}${planVarTag}` : "Phương án";
    }

    if ($("calPaneCurrentTkb")) $("calPaneCurrentTkb").hidden = src !== "current_tkb";
    if ($("calPanePlan")) $("calPanePlan").hidden = src !== "plan";
    if ($("calPaneDkmh")) $("calPaneDkmh").hidden = src !== "dkmh_window";
    const isExam = src === "exam_schedule";
    $("calPaneExam").hidden = !isExam;
    $("calExportActions").hidden = src === "dkmh_window";
    $("btnBkalAddCustomBlock").hidden = isExam;
    if ($("bkalTimetableControls")) $("bkalTimetableControls").hidden = isExam || src === "dkmh_window";
    if (isExam) {
      syncExamControls();
    } else if (src !== "dkmh_window") {
      const ready = isCalendarExportReady();
      $("btnPushGcalApi").disabled = !ready;
      $("btnDownloadCalIcs").disabled = !ready;
    }
    if ($("calPlanScopeWrap")) $("calPlanScopeWrap").hidden = src !== "plan";
    document.querySelectorAll("#calPlanScopeSwitch [data-cal-scope]").forEach((btn) => {
      const on = btn.dataset.calScope === (state.calExport.planScope || "current_week");
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
    if ($("calIncludeDkmhWrap")) $("calIncludeDkmhWrap").hidden = src === "dkmh_window";

    const showPaste = Boolean(state.calExport.pasteExpanded);
    if ($("calPasteWrap")) $("calPasteWrap").hidden = !showPaste;
    if ($("btnToggleCalPaste")) {
      $("btnToggleCalPaste").setAttribute("aria-expanded", String(showPaste));
      $("btnToggleCalPaste").textContent = showPaste ? "Ẩn dán tay" : "Dán tay";
    }

    if ($("calCurrentTkbStatus")) {
      const termShort = formatTermShort(state.activeTerm || state.workspaceMeta?.term);
      $("calCurrentTkbStatus").textContent =
        state.currentTkbCount > 0
          ? `${termShort || "MyBK"} · ${state.currentTkbCount} buổi`
          : "Chưa quét TKB kỳ này";
    }
    if ($("btnScanCurrentTkb")) {
      $("btnScanCurrentTkb").textContent = state.currentTkbCount > 0 ? "Quét lại" : "Quét TKB";
    }

    if ($("calPlanStatus")) {
      if (plan) {
        const courseCount = Array.isArray(plan.steps) ? plan.steps.length : 0;
        $("calPlanStatus").textContent = `${plan.total_credits} TC · ${courseCount} môn`;
      } else {
        $("calPlanStatus").textContent = "Chưa có phương án";
      }
    }

    const meta = state.workspaceMeta;
    const dotName = meta?.dot_dk_name || meta?.term || "ĐKMH";
    if ($("calDkmhTitle")) $("calDkmhTitle").textContent = dotName;
    if ($("calDkmhPlanBadge")) {
      $("calDkmhPlanBadge").textContent = plan
        ? `Kèm PA #${plan.rank}${planVarTag} (${plan.total_credits} TC · ${plan.steps?.length || 0} môn)`
        : "Chỉ nhắc giờ mở";
    }

    const curKey = computeCalPayloadKey();
    const freshPreviewDkmhUrl =
      state.calExport.previewKey === curKey
        ? state.calExport.preview?.dkmh_reminder?.google_url
        : "";
    const gcalHref =
      freshPreviewDkmhUrl ||
      buildDkmhGcalUrlForPlan(meta, plan, $("inpDkmhStart")?.value || "", $("inpDkmhEnd")?.value || "");
    if ($("btnCalDkmhGcal")) {
      $("btnCalDkmhGcal").href = gcalHref;
    }

    document.querySelectorAll("#calColorModeSwitch [data-cal-color]").forEach((btn) => {
      const on = btn.dataset.calColor === state.calExport.colorMode;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });

    const isDkmh = src === "dkmh_window";
    if ($("bkalPreviewViewSwitch")) {
      $("bkalPreviewViewSwitch").hidden = isDkmh || isExam;
      document.querySelectorAll("#bkalPreviewViewSwitch [data-bkal-view]").forEach((btn) => {
        const on = btn.dataset.bkalView === state.calExport.previewView;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-selected", String(on));
      });
    }
    const showGrid = !isDkmh && !isExam && state.calExport.previewView === "grid";
    if ($("bkalWeekGridWrap")) $("bkalWeekGridWrap").hidden = !showGrid;
    if ($("calPreviewList")) $("calPreviewList").hidden = showGrid;
  }

  function buildBkalEmptyScanHtml() {
    const hasPlans = Boolean(state.result?.clusters?.length);
    return `
      <div class="bkal-empty-scan">
        <p class="muted">Chưa có TKB hiện tại từ MyBK</p>
        <button type="button" class="btn btn-primary btn-sm" id="btnScanCurrentTkbEmpty" title="Quét nhanh thời khóa biểu hiện tại từ MyBK">Quét TKB</button>
        ${hasPlans ? `<button type="button" class="text-btn" data-bkal-switch-plan="1">Xem lịch Phương án →</button>` : ""}
      </div>`;
  }

  function renderBkalWeekGrid(preview) {
    const wrap = $("bkalWeekGridWrap");
    if (!wrap) return;

    if (!preview && state.calExport.source === "current_tkb" && state.currentTkbCount <= 0) {
      wrap.innerHTML = buildBkalEmptyScanHtml();
      return;
    }
    if (!preview) {
      wrap.innerHTML = `<div class="empty-state">Chưa có dữ liệu xem trước.</div>`;
      return;
    }

    const courseEvents = (Array.isArray(preview.events) ? preview.events : []).filter(
      (ev) =>
        !ev.is_dkmh_reminder &&
        Number(ev.weekday) >= 2 &&
        Number(ev.weekday) <= 8 &&
        Number(ev.start_period) >= 1 &&
        Number(ev.end_period) >= 1
    );
    if (!courseEvents.length) {
      wrap.innerHTML = `<div class="empty-state">Chưa có buổi học nào để hiển thị trên lưới tuần.</div>`;
      return;
    }

    const days = [2, 3, 4, 5, 6];
    if (courseEvents.some((ev) => Number(ev.weekday) === 7)) days.push(7);
    if (courseEvents.some((ev) => Number(ev.weekday) === 8)) days.push(8);

    let minStart = 16;
    let maxEnd = 1;
    const byDayStart = new Map();
    const byDayPeriod = new Map();
    for (const ev of courseEvents) {
      const d = Number(ev.weekday);
      const s = Math.max(1, Math.min(16, Number(ev.start_period)));
      const e = Math.max(s, Math.min(16, Number(ev.end_period)));
      if (s < minStart) minStart = s;
      if (e > maxEnd) maxEnd = e;
      const sKey = `${d}_${s}`;
      if (!byDayStart.has(sKey)) byDayStart.set(sKey, []);
      byDayStart.get(sKey).push(ev);
      for (let p = s; p <= e; p++) {
        const pKey = `${d}_${p}`;
        if (!byDayPeriod.has(pKey)) byDayPeriod.set(pKey, []);
        byDayPeriod.get(pKey).push(ev);
      }
    }

    const startP = Math.max(1, Math.min(2, minStart));
    const endP = Math.min(16, Math.max(12, maxEnd));
    const covered = new Set();

    const renderGridCard = (ev, gridStyle = "") => {
      const styleAttr = gridStyle ? ` style="${gridStyle}"` : "";
      const colorNum = Math.max(1, Math.min(11, Number(ev.colorId) || 9));
      const titleText = ev.name || ev.summary || ev.code || "Môn học";
      const codeGroup = [ev.code, ev.group].filter(Boolean).join(" · ");
      const roomLoc = ev.room || ev.campus || ev.location || "";
      const pLabel =
        Number(ev.start_period) === Number(ev.end_period)
          ? `Tiết ${ev.start_period}`
          : `Tiết ${ev.start_period}–${ev.end_period}`;
      const timeTip = formatCalEventTimeRange(ev.start_iso, ev.end_iso);
      const weeksTip = ev.weeks_count ? `${ev.weeks_count} tuần` : "";
      if (ev.is_custom_block) {
        const customId = String(ev.custom_block_id || "");
        const kindTag = ev.custom_kind === "busy" ? "Bận" : "Tự tạo";
        const tip = [
          `${titleText}${codeGroup ? ` (${codeGroup})` : ""}`,
          `${pLabel}${roomLoc ? ` · ${roomLoc}` : ""}`,
          timeTip,
          weeksTip,
          "Nhấn để sửa hoặc xóa khối tự tạo",
        ]
          .filter(Boolean)
          .join(" · ");
        return `
          <button type="button" class="bkal-grid-card is-gcal-${colorNum} is-custom-block" data-custom-block-id="${escapeHtml(customId)}"${styleAttr} title="${escapeHtml(tip)}">
            <span class="bkal-grid-head">
              <span class="cal-color-dot is-gcal-${colorNum}" aria-hidden="true"></span>
              <span class="bkal-grid-name">${escapeHtml(titleText)}</span>
            </span>
            <span class="bkal-grid-meta">${escapeHtml(kindTag)}${roomLoc ? ` · ${escapeHtml(roomLoc)}` : ""}</span>
          </button>`;
      }
      const tip = [
        `${titleText}${codeGroup ? ` (${codeGroup})` : ""}`,
        `${pLabel}${roomLoc ? ` · ${roomLoc}` : ""}`,
        timeTip,
        weeksTip,
        "Nhấn để mở trên Google Calendar",
      ]
        .filter(Boolean)
        .join(" · ");
      return `
        <a class="bkal-grid-card is-gcal-${colorNum}" href="${escapeHtml(ev.google_url || "#")}" target="_blank" rel="noopener noreferrer" data-day="${Number(ev.weekday)}" data-start-period="${Number(ev.start_period)}" data-end-period="${Number(ev.end_period)}"${styleAttr} title="${escapeHtml(tip)}">
          <span class="bkal-grid-head">
            <span class="cal-color-dot is-gcal-${colorNum}" aria-hidden="true"></span>
            <span class="bkal-grid-name">${escapeHtml(titleText)}</span>
          </span>
          ${codeGroup ? `<span class="bkal-grid-meta mono">${escapeHtml(codeGroup)}</span>` : ""}
          ${roomLoc ? `<span class="bkal-grid-meta">${escapeHtml(roomLoc)}</span>` : ""}
        </a>`;
    };

    const headerCells = days.map((d) => `<th>${d === 8 ? "CN" : `Thứ ${d}`}</th>`).join("");
    let rowsHtml = `<thead><tr><th class="col-period">Tiết</th>${headerCells}</tr></thead><tbody>`;
    for (let p = startP; p <= endP; p++) {
      rowsHtml += `<tr class="${p === 6 ? "is-lunch-after" : ""}"><td class="col-period mono">T${p}</td>`;
      for (const d of days) {
        if (covered.has(`${d}_${p}`)) continue;
        const starters = byDayStart.get(`${d}_${p}`) || [];
        const allAtP = byDayPeriod.get(`${d}_${p}`) || [];
        if (starters.length === 1 && allAtP.length === 1) {
          const ev = starters[0];
          const s = Math.max(startP, Number(ev.start_period));
          const e = Math.min(endP, Number(ev.end_period));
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
            rowsHtml += `<td rowspan="${span}" data-day="${d}" data-period="${p}" class="${span > 1 ? "bkal-cell-merged" : ""}">${renderGridCard(ev)}</td>`;
            continue;
          }
        }
        if (allAtP.length === 0) {
          rowsHtml += `<td class="bkal-cell-empty" data-day="${d}" data-period="${p}" title="Kéo / chuột phải để thêm khối"></td>`;
        } else {
          let clusterEnd = p;
          const uniqueEvents = [];
          const seenEvents = new Set();
          for (let q = p; q <= clusterEnd; q++) {
            for (const ev of byDayPeriod.get(`${d}_${q}`) || []) {
              if (!seenEvents.has(ev)) {
                seenEvents.add(ev);
                uniqueEvents.push(ev);
                const iEnd = Math.min(endP, Math.max(q, Number(ev.end_period) || q));
                if (iEnd > clusterEnd) clusterEnd = iEnd;
              }
            }
          }
          for (let q = p; q <= clusterEnd; q++) covered.add(`${d}_${q}`);
          const clusterSpan = Math.max(1, clusterEnd - p + 1);
          const tdCls = [clusterSpan > 1 ? "bkal-cell-merged" : "", uniqueEvents.length > 1 ? "is-overlap-cell" : ""]
            .filter(Boolean)
            .join(" ");
          let cellHtml;
          if (uniqueEvents.length > 1) {
            const { laneCount, placed } = assignOverlapLanes(
              uniqueEvents,
              p,
              clusterEnd,
              (ev) => ev.start_period,
              (ev) => ev.end_period
            );
            const gridStyle = `--cluster-span: ${clusterSpan}; grid-template-columns: repeat(${laneCount}, minmax(0, 1fr)); grid-template-rows: repeat(${clusterSpan}, minmax(0, 1fr));`;
            const inner = placed
              .map(({ item, lane, rowStart, rowSpan }) =>
                renderGridCard(
                  item,
                  `grid-column: ${lane + 1}; grid-row: ${rowStart} / span ${rowSpan};`
                )
              )
              .join("");
            cellHtml = `<div class="bkal-cell-overlap-grid" style="${gridStyle}">${inner}</div>`;
          } else {
            cellHtml = uniqueEvents.map((ev) => renderGridCard(ev)).join("");
          }
          rowsHtml += `<td rowspan="${clusterSpan}" data-day="${d}" data-period="${p}"${tdCls ? ` class="${tdCls}"` : ""}>${cellHtml}</td>`;
        }
      }
      rowsHtml += `</tr>`;
    }
    rowsHtml += `</tbody>`;
    wrap.innerHTML = `<table class="bkal-week-grid" id="bkalWeekGrid">${rowsHtml}</table>`;
  }

  function renderCalendarPreview(preview) {
    const sumEl = $("calPreviewSummary");
    const listEl = $("calPreviewList");
    if (!sumEl || !listEl) return;

    const src = state.calExport.source;
    const isDkmh = src === "dkmh_window";
    const isExam = src === "exam_schedule";
    const showGrid = !isDkmh && !isExam && state.calExport.previewView === "grid";
    if ($("bkalWeekGridWrap")) $("bkalWeekGridWrap").hidden = !showGrid;
    listEl.hidden = showGrid;

    if (!isExam) renderBkalWeekGrid(preview);

    if (!preview) {
      sumEl.textContent = "";
      if (isExam) {
        listEl.innerHTML = `<div class="empty-state">Chưa có ca thi để xem trước.</div>`;
      } else if (src === "current_tkb" && state.currentTkbCount <= 0) {
        listEl.innerHTML = buildBkalEmptyScanHtml();
      } else {
        listEl.innerHTML = `<div class="empty-state">Chưa có dữ liệu xem trước.</div>`;
      }
      return;
    }

    const events = Array.isArray(preview.events) ? preview.events : [];
    const courseEvents = events.filter((ev) => !ev.is_dkmh_reminder);
    const courseCount = courseEvents.length || Number(preview.event_count ?? events.length);
    const holidays = Number(preview.excluded_holiday_weeks || 0);
    const parts = [];
    if (isExam) {
      parts.push(preview.calendar_name, `${events.length} ca thi`);
    } else if (isDkmh) {
      parts.push(`${events.length} nhắc nhở`);
    } else if (preview.single_week_current) {
      const rangeLbl = preview.week_range_label || preview.start_monday || "";
      parts.push(`${courseCount} buổi`);
      parts.push(rangeLbl ? `Tuần này (${rangeLbl})` : "Tuần này");
    } else {
      parts.push(`${courseCount} buổi`);
      if (holidays > 0) parts.push(`Lọc ${holidays} tuần nghỉ`);
    }
    sumEl.textContent = parts.join(" · ");

    if ($("btnCalDkmhGcal") && preview.dkmh_reminder?.google_url) {
      $("btnCalDkmhGcal").href = preview.dkmh_reminder.google_url;
    }

    if (!events.length) {
      listEl.innerHTML = `<div class="empty-state">Chưa tìm thấy sự kiện nào.</div>`;
      return;
    }

    listEl.innerHTML = events
      .map((ev) => {
        const colorNum = Math.max(1, Math.min(11, Number(ev.colorId) || 9));
        const isDkmhEv = Boolean(ev.is_dkmh_reminder);
        const recArr = Array.isArray(ev.recurrence) ? ev.recurrence : [];
        const exdateCount = recArr
          .filter((r) => String(r).toUpperCase().startsWith("EXDATE"))
          .reduce((acc, line) => {
            const raw = String(line);
            const colonIdx = raw.indexOf(":");
            const datesPart = colonIdx >= 0 ? raw.slice(colonIdx + 1) : "";
            const dates = datesPart
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean);
            return acc + (dates.length || 1);
          }, 0);
        const badges = [];
        if (isDkmhEv) {
          badges.push(`<span class="cal-ev-badge is-dkmh">Nhắc ĐKMH</span>`);
        } else if (exdateCount > 0) {
          badges.push(`<span class="cal-ev-badge is-holiday">Trừ ${exdateCount} tuần nghỉ</span>`);
        }
        const timeStr = formatCalEventTimeRange(ev.start_iso, ev.end_iso);
        const locStr = ev.location ? ` · ${ev.location}` : "";
        const hasExdate = exdateCount > 0 || Boolean(ev.has_exdate);
        const ggTitle = hasExdate
          ? "Lưu ý: link GG ↗ không tự loại ngày nghỉ lễ (EXDATE) — nên dùng Tải .ics hoặc Đồng bộ Google Calendar để giữ đúng tuần nghỉ"
          : "Thêm nhanh sự kiện này vào Google Calendar";
        const ggBtn = ev.google_url
          ? `<a class="btn btn-ghost btn-xs cal-ev-gg-btn" href="${escapeHtml(ev.google_url)}" target="_blank" rel="noopener noreferrer" data-has-exdate="${hasExdate ? "1" : "0"}" title="${escapeHtml(ggTitle)}">GG ↗</a>`
          : "";
        return `
          <div class="cal-ev-row${isDkmhEv ? " is-dkmh" : ""}">
            <div class="cal-ev-main">
              <span class="cal-color-dot is-gcal-${colorNum}" aria-hidden="true"></span>
              <div class="cal-ev-copy">
                <div class="cal-ev-title-line">
                  <span class="cal-ev-summary">${escapeHtml(ev.summary || "Sự kiện")}</span>
                  ${badges.join("")}
                </div>
                <div class="cal-ev-meta num">${escapeHtml(`${timeStr}${locStr}`)}</div>
              </div>
            </div>
            ${ggBtn}
          </div>`;
      })
      .join("");
  }

  function setCalendarPreviewError(message = "", { recovery = false } = {}) {
    const errEl = $("calPreviewError");
    const textEl = $("calPreviewErrorText");
    if (textEl) textEl.textContent = message;
    else if (errEl) errEl.textContent = message;
    if (errEl) errEl.hidden = !message;
    const recoveryBtn = $("btnCalPreviewRecover");
    if (recoveryBtn) recoveryBtn.hidden = !message || !recovery;
  }

  function clearCalendarPreviewError() {
    setCalendarPreviewError();
  }

  async function refreshCalendarPreview(sourceOverride = null) {
    const sumEl = $("calPreviewSummary");
    const overrides = sourceOverride ? { source: sourceOverride } : {};
    const payload = buildCalendarExportPayload(overrides);
    const reqKey = computeCalPayloadKey(overrides);
    const requestSeq = ++calendarPreviewSeq;
    const isCurrentRequest = () =>
      requestSeq === calendarPreviewSeq &&
      effectiveCalSource() === payload.source &&
      computeCalPayloadKey(overrides) === reqKey;
    const invalidInput =
      (payload.source === "exam_schedule" && !state.examSchedule?.terms?.[payload.semester]?.[payload.exam_kind]) ||
      (payload.source === "current_tkb" && state.currentTkbCount <= 0) ||
      (payload.source === "paste" && !payload.raw_paste.trim());
    if (invalidInput) {
      state.calExport.preview = null;
      state.calExport.previewKey = "";
      state.calExport.loading = false;
      renderCalendarPreview(null);
      syncCalendarModalUi();
      return null;
    }
    if (sumEl) sumEl.textContent = "Đang phân tích lịch...";
    state.calExport.preview = null;
    state.calExport.previewKey = "";
    state.calExport.loading = true;
    renderCalendarPreview(null);
    syncCalendarModalUi();
    try {
      const data = await apiPost("/api/calendar/preview", payload);
      if (!isCurrentRequest()) return null;
      state.calExport.preview = data;
      state.calExport.previewKey = reqKey;
      renderCalendarPreview(data);
      clearCalendarPreviewError();
      return data;
    } catch (err) {
      if (!isCurrentRequest()) return null;
      state.calExport.preview = null;
      state.calExport.previewKey = "";
      const rawMessage = String(err?.message || "Không thể tạo xem trước lịch.");
      const isStale = rawMessage.startsWith("Lịch đã thay đổi");
      setCalendarPreviewError(
        isStale ? "Lịch đã thay đổi. Hãy xem lại phương án trước khi xuất." : rawMessage,
        { recovery: payload.source === "current_tkb" || payload.source === "plan" }
      );
      if (sumEl) sumEl.textContent = "";
      if ($("bkalWeekGridWrap")) $("bkalWeekGridWrap").innerHTML = "";
      if ($("calPreviewList")) $("calPreviewList").innerHTML = "";
      return null;
    } finally {
      if (requestSeq === calendarPreviewSeq) {
        state.calExport.loading = false;
        syncCalendarModalUi();
      }
    }
  }

  function scheduleCalendarPreview(delayMs = 240) {
    if (state.calExport.previewTimer) clearTimeout(state.calExport.previewTimer);
    state.calExport.previewTimer = setTimeout(() => {
      state.calExport.previewTimer = null;
      refreshCalendarPreview();
    }, delayMs);
  }

  async function downloadCalendarIcs(overrides = {}, triggerBtn = null) {
    const payload = buildCalendarExportPayload(overrides);
    const key = computeCalPayloadKey(overrides);
    const source = effectiveCalSource(overrides.source ?? state.calExport.source);
    if (source !== "dkmh_window" && !isCalendarExportReady(overrides)) {
      showToast("Hãy xem trước lịch mới nhất trước khi xuất.", "error");
      syncCalendarModalUi();
      return;
    }
    if (triggerBtn) triggerBtn.disabled = true;
    try {
      const { blob, disposition } = await apiPost("/api/export/calendar.ics", payload);
      if (computeCalPayloadKey(overrides) !== key) throw new Error("Lịch đã thay đổi. Hãy xuất lại.");
      downloadCsvBlob(blob, "BKPlan_TKB.ics", disposition);
    } catch (err) {
      showToast(`Không thể xuất file .ics: ${err.message}`, "error");
    } finally {
      if (triggerBtn) triggerBtn.disabled = false;
      syncCalendarModalUi();
    }
  }

  function loadGoogleGsiScript() {
    if (window.google?.accounts?.oauth2?.initTokenClient) {
      return Promise.resolve();
    }
    if (state.calExport.gsiLoadPromise) {
      return state.calExport.gsiLoadPromise;
    }
    state.calExport.gsiLoadPromise = new Promise((resolve, reject) => {
      const fail = (node, msg) => {
        state.calExport.gsiLoadPromise = null;
        if (node && typeof node.remove === "function") node.remove();
        reject(new Error(msg));
      };
      const existing = document.querySelector(`script[src="${GCAL_GSI_SCRIPT_URL}"]`);
      if (existing) {
        existing.addEventListener(
          "load",
          () => {
            if (window.google?.accounts?.oauth2?.initTokenClient) resolve();
            else fail(existing, "Google Identity Services chưa sẵn sàng.");
          },
          { once: true }
        );
        existing.addEventListener(
          "error",
          () => fail(existing, "Không thể tải Google Identity Services."),
          { once: true }
        );
        return;
      }
      const script = document.createElement("script");
      script.src = GCAL_GSI_SCRIPT_URL;
      script.async = true;
      script.defer = true;
      script.onload = () => {
        if (window.google?.accounts?.oauth2?.initTokenClient) resolve();
        else fail(script, "Google Identity Services chưa sẵn sàng.");
      };
      script.onerror = () => {
        fail(script, "Không thể tải thư viện Google OAuth (kiểm tra kết nối mạng).");
      };
      document.head.appendChild(script);
    });
    return state.calExport.gsiLoadPromise;
  }

  async function fetchGcalWithRetry(url, init) {
    const res = await fetch(url, init);
    if (res.status === 429 || (res.status === 503 && init.method !== "POST")) {
      await new Promise((resolve) => setTimeout(resolve, 700));
      return fetch(url, init);
    }
    return res;
  }

  async function pushToGoogleCalendarApi() {
    if (state.calExport.pushing) return;
    const clientId = getEffectiveGcalClientId();
    if (!clientId) {
      const msg = "Chưa kết nối được Google Calendar — bạn có thể dùng Tải .ics hoặc GG ↗.";
      setCalGapiStatus(msg, "info");
      if (state.stageView !== "bkalendar") showToast(msg, "info");
      return;
    }

    const source = effectiveCalSource();
    if (source !== "dkmh_window" && !isCalendarExportReady()) {
      const msg = "Hãy xem lại phương án trước khi xuất.";
      setCalGapiStatus(msg, "error");
      if (state.stageView !== "bkalendar") showToast(msg, "error");
      syncCalendarModalUi();
      return;
    }
    const pushBtn = $("btnPushGcalApi");
    state.calExport.pushing = true;
    if (pushBtn) pushBtn.disabled = true;
    if (state.calExport.source === "exam_schedule") syncExamControls();
    let failureMessage = "Chưa kết nối được Google Calendar — bạn có thể dùng Tải .ics hoặc GG ↗.";
    try {
      const wantKey = computeCalPayloadKey();
      const source = effectiveCalSource();
      const payload = buildCalendarExportPayload();
      failureMessage = "Lịch đã thay đổi. Hãy tải lại trước khi xuất.";
      const preview = await apiPost("/api/calendar/preview", payload);
      if (wantKey !== computeCalPayloadKey()) {
        setCalGapiStatus("Lịch đã thay đổi. Hãy xem lại trước khi xuất.", "error");
        return;
      }
      const events = Array.isArray(preview?.events) ? preview.events : [];
      if (!events.length) {
        setCalGapiStatus("Chưa có sự kiện nào để đẩy lên Google Calendar.", "error");
        return;
      }

      const isSingleDkmhReminder = events.length === 1 && Boolean(events[0]?.is_dkmh_reminder);
      const calSummary = preview.calendar_name || "BK Plan — Thời khóa biểu";
      const targetKey = buildGcalCalendarTargetKey(preview, source);
      if (source === "exam_schedule" && state.examSchedule?.warnings?.length
          && loadGcalCalendarRegistry()[targetKey]?.batchId) {
        setCalGapiStatus("MyBK có dòng chưa đọc được. Chưa thay lịch cũ. Kiểm tra các dòng bị bỏ qua rồi quét lại.", "error");
        return;
      }
      setCalGapiStatus("Đang tải Google OAuth...", "info");
      await loadGoogleGsiScript();

      setCalGapiStatus("Đang yêu cầu quyền ghi Google Calendar...", "info");
      const accessToken = await new Promise((resolve, reject) => {
        const tokenClient = window.google.accounts.oauth2.initTokenClient({
          client_id: clientId,
          scope: "https://www.googleapis.com/auth/calendar",
          callback: (resp) => {
            if (resp && resp.access_token) resolve(resp.access_token);
            else {
              reject(
                new Error(
                  resp?.error_description || resp?.error || "Không nhận được token từ Google Calendar."
                )
              );
            }
          },
          error_callback: (err) => {
            reject(new Error(err?.message || "Cửa sổ đăng nhập Google bị đóng hoặc bị trình duyệt chặn."));
          },
        });
        tokenClient.requestAccessToken({ prompt: "select_account" });
      });
      if (wantKey !== computeCalPayloadKey()) throw new Error(failureMessage);

      failureMessage = "Chưa xác định được lịch đích. Chưa ghi sự kiện nào.";
      const registry = loadGcalCalendarRegistry();
      const batchId = Array.from(crypto.getRandomValues(new Uint32Array(4)), (n) => n.toString(16).padStart(8, "0")).join("");
      let targetCalendarId = "primary";
      let reusedExistingCalendar = false;

      if (!isSingleDkmhReminder) {
        setCalGapiStatus(`Đang kiểm tra hoặc tạo lịch "${calSummary}" trên Google Calendar...`, "info");
        const resolved = await resolveOrCreateSecondaryGoogleCalendar({
          accessToken,
          calSummary,
          targetKey,
          registry,
          fetchFn: fetchGcalWithRetry,
        });
        targetCalendarId = resolved.calendarId;
        reusedExistingCalendar = resolved.reused;
      }
      // The marker recovers a calendar, never the authority to replace an unknown batch.
      const saved = registry[targetKey]?.calendarId === targetCalendarId ? registry[targetKey] : null;
      const priorBatchIds = new Set([saved?.batchId, ...(Array.isArray(saved?.cleanupBatchIds) ? saved.cleanupBatchIds : [])]
        .filter((id) => typeof id === "string" && id));
      failureMessage = "Chưa kiểm tra được sự kiện cũ. Chưa ghi hay xóa sự kiện nào.";
      const priorEvents = await listManagedGcalEvents({ accessToken, calendarId: targetCalendarId, targetKey, priorBatchIds });
      if (wantKey !== computeCalPayloadKey()) {
        setCalGapiStatus("Lịch đã thay đổi. Chưa ghi hay xóa sự kiện nào.", "error");
        return;
      }
      const saveBatches = (current, pending) => {
        registry[targetKey] = { calendarId: targetCalendarId, batchId: current, cleanupBatchIds: [...pending] };
        saveGcalCalendarRegistry(registry);
      };
      // Journal before the first write: a retry can recognize a partial batch even if a response was lost.
      saveBatches(saved?.batchId || "", new Set([...priorBatchIds, batchId]));

      let inserted = 0;
      const insertedIds = new Set();
      let updatedPrimaryReminder = false;
      try {
        for (let i = 0; i < events.length; i++) {
          const ev = events[i];
          setCalGapiStatus(
            isSingleDkmhReminder
              ? `Đang cập nhật lời nhắc mở ĐKMH vào lịch chính (Primary)...`
              : `Đang đẩy sự kiện ${i + 1}/${events.length}: ${ev.summary || ""}...`,
            "info"
          );
          const rawBody = ev.gapi_event || {
            summary: ev.summary,
            location: ev.location || "",
            description: ev.description || "",
            start: { dateTime: ev.start_iso, timeZone: "Asia/Ho_Chi_Minh" },
            end: { dateTime: ev.end_iso, timeZone: "Asia/Ho_Chi_Minh" },
          };
          const evBody = tagGcalEventBody(rawBody, {
            targetKey,
            batchId,
            kind: source === "exam_schedule" ? preview.exam_kind : isSingleDkmhReminder ? "dkmh_reminder" : "schedule",
          });

          let insRes = null;
          if (isSingleDkmhReminder && priorEvents.size) {
            const [existingId, { etag }] = priorEvents.entries().next().value;
            const putRes = await fetchGcalWithRetry(
              `https://www.googleapis.com/calendar/v3/calendars/primary/events/${encodeURIComponent(existingId)}`,
              {
                method: "PUT",
                headers: {
                  Authorization: `Bearer ${accessToken}`,
                  "Content-Type": "application/json",
                  ...(etag ? { "If-Match": etag } : {}),
                },
                body: JSON.stringify({ ...evBody, status: "confirmed" }),
              }
            );
            if (putRes.ok) {
              insRes = putRes;
              updatedPrimaryReminder = true;
            } else if (putRes.status !== 404 && putRes.status !== 410) {
              throw new Error(`Không cập nhật được lời nhắc (HTTP ${putRes.status}).`);
            }
          }
          if (!insRes) {
            insRes = await fetchGcalWithRetry(
              `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(targetCalendarId)}/events`,
              {
                method: "POST",
                headers: {
                  Authorization: `Bearer ${accessToken}`,
                  "Content-Type": "application/json",
                },
                body: JSON.stringify(evBody),
              }
            );
          }
          if (!insRes.ok) {
            const insErr = await insRes.json().catch(() => ({}));
            throw new Error(
              insErr?.error?.message || `Lỗi thêm sự kiện #${i + 1} (HTTP ${insRes.status})`
            );
          }
          const insData = await insRes.json().catch(() => ({}));
          if (!insData?.id || insertedIds.has(insData.id)) {
            throw new Error("Google Calendar chưa xác nhận mã riêng cho từng sự kiện.");
          }
          insertedIds.add(insData.id);
          inserted += 1;
          if (events.length > 3 && i + 1 < events.length) {
            await new Promise((resolve) => setTimeout(resolve, 120));
          }
        }
      } catch (insertErr) {
        setCalGapiStatus(`Đã xác nhận ${inserted}/${events.length} sự kiện mới. Chưa xóa sự kiện cũ.`, "error", insertErr.message);
        return;
      }
      saveBatches(batchId, priorBatchIds);

      let removedOld = 0;
      let failedDeletes = 0;
      const failedBatches = new Set();
      if (priorEvents.size) {
        setCalGapiStatus(`Đang dọn sự kiện cũ trên lịch "${calSummary}"...`, "info");
        for (const [oldId, { batchId: oldBatch, etag }] of priorEvents) {
          if (insertedIds.has(oldId)) continue;
          try {
            const delRes = await fetchGcalWithRetry(
              `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(targetCalendarId)}/events/${encodeURIComponent(oldId)}`,
              {
                method: "DELETE",
                headers: { Authorization: `Bearer ${accessToken}`, ...(etag ? { "If-Match": etag } : {}) },
              }
            );
            if (delRes.ok || delRes.status === 410 || delRes.status === 404) {
              removedOld += 1;
              continue;
            }
          } catch {
            // Keep the batch pending if the deletion was not acknowledged.
          }
          failedBatches.add(oldBatch);
          failedDeletes += 1;
        }
      }
      saveBatches(batchId, failedBatches);
      if (failedDeletes) {
        setCalGapiStatus(`Đã ghi ${inserted} sự kiện mới; chưa dọn xong ${failedDeletes} sự kiện cũ. Bạn có thể thử lại.`, "error");
        return;
      }

      const doneMsg = isSingleDkmhReminder
        ? updatedPrimaryReminder
          ? "Đã cập nhật lời nhắc mở ĐKMH trên lịch chính (Primary) — không tạo sự kiện trùng!"
          : "Đã thêm lời nhắc mở ĐKMH vào lịch chính (Primary) trên Google Calendar!"
        : reusedExistingCalendar
          ? priorBatchIds.size
            ? `Đã cập nhật lịch "${calSummary}" (${inserted} sự kiện${removedOld > 0 ? `, thay ${removedOld} sự kiện cũ` : ""}) — không tạo lịch trùng!`
            : `Đã thêm ${inserted} sự kiện vào lịch "${calSummary}". Không có thông tin đợt xuất trước nên không xóa sự kiện cũ.`
          : `Đã tạo lịch "${calSummary}" và đẩy thành công ${inserted} sự kiện lên Google Calendar!`;
      sfx()?.playSuccess();
      setCalGapiStatus(doneMsg, "done");
      showToast(doneMsg);
    } catch (err) {
      const msg = err?.message || "Không thể đẩy lên Google Calendar.";
      setCalGapiStatus(
        failureMessage,
        "error",
        msg
      );
    } finally {
      state.calExport.pushing = false;
      if (pushBtn) pushBtn.disabled = false;
      syncCalendarModalUi();
    }
  }

  function initBkalendarViewState(preferredSource = null) {
    if (state.examSchedule) resetExamSchedule();
    const hasPlans = Boolean(state.result?.clusters?.length);
    const defaultSrc =
      preferredSource ||
      (state.currentTkbCount > 0 ? "current_tkb" : hasPlans ? "plan" : "current_tkb");
    state.calExport.source = defaultSrc;
    state.calExport.pasteExpanded = false;
    applyBkalAutoDefaults(false);
    setCalGapiStatus("");
    syncCalendarModalUi();
    refreshCalendarPreview();
  }

  function openBkalendarView(preferredSource = null) {
    state.stageView = "bkalendar";
    state.mobileTab = "bkalendar";
    syncUrlHash();
    renderApp();
    initBkalendarViewState(preferredSource);
    const stageScroll = $("stageScroll");
    if (stageScroll) {
      stageScroll.scrollTop = 0;
    }
  }

  function closeExportMenuPopover() {
    if ($("exportMenuPopover")) $("exportMenuPopover").hidden = true;
    $("btnExportMenu")?.setAttribute("aria-expanded", "false");
  }

  function syncExportMenuPopover() {
    const plan = getSelectedPlan();
    const planLabelEl = $("exportMenuPlanLabel");
    if (planLabelEl) {
      const varIdx = Number(plan?.variant_index || 1);
      const varTotal = Math.max(1, Number(plan?.variant_total || plan?.variant_count || 1));
      const varPart = plan?.repair ? " (Nhóm đã chỉnh)" : varIdx > 1 && varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
      planLabelEl.textContent = plan
        ? `Phương án #${plan.rank}${varPart} · ${plan.total_credits} TC`
        : "Phương án đang chọn";
    }
    const dkmhLink = $("btnQuickExportDkmhGcal");
    if (dkmhLink) {
      const dotStart = (state.workspaceMeta?.dot_start || "").trim();
      if (dotStart) {
        dkmhLink.hidden = false;
        dkmhLink.href = buildDkmhGcalUrlForPlan(state.workspaceMeta, plan);
        if ($("exportMenuDkmhSub")) {
          $("exportMenuDkmhSub").textContent = dotStart;
        }
      } else {
        dkmhLink.hidden = true;
      }
    }
  }

  $("btnExportMenu")?.addEventListener("click", () => {
    const pop = $("exportMenuPopover");
    if (!pop) return;
    const open = pop.hidden;
    if (open) {
      closeThemePopover(false);
      if ($("scorePopover") && !$("scorePopover").hidden) {
        $("scorePopover").hidden = true;
        $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      }
      if ($("alertsPopover") && !$("alertsPopover").hidden) {
        $("alertsPopover").hidden = true;
        $("btnPlanAlerts")?.setAttribute("aria-expanded", "false");
      }
      if ($("profilePopover") && !$("profilePopover").hidden) {
        $("profilePopover").hidden = true;
        $("btnProfile")?.setAttribute("aria-expanded", "false");
      }
      if ($("rubricPopover") && !$("rubricPopover").hidden) {
        closeRubricPopover();
      }
      if ($("coursePopover") && !$("coursePopover").hidden) {
        closeCoursePopover();
      }
      closeVariantPopover();
      syncExportMenuPopover();
    }
    pop.hidden = !open;
    $("btnExportMenu").setAttribute("aria-expanded", String(open));
  });

  $("btnQuickExportIcs")?.addEventListener("click", async () => {
    closeExportMenuPopover();
    if (!state.result?.clusters?.length) {
      showToast("Chưa có phương án xếp lịch nào để xuất.", "error");
      return;
    }
    state.calExport.source = "plan";
    state.calExport.pasteExpanded = false;
    if (!isCalendarExportReady({ source: "plan" })) {
      await refreshCalendarPreview("plan");
    }
    downloadCalendarIcs({ source: "plan" }, $("btnExportMenu"));
  });

  $("btnQuickExportGcal")?.addEventListener("click", async () => {
    closeExportMenuPopover();
    if (!state.result?.clusters?.length) {
      showToast("Chưa có phương án xếp lịch nào để xuất.", "error");
      return;
    }
    const clientId = getEffectiveGcalClientId();
    if (clientId) {
      state.calExport.source = "plan";
      state.calExport.pasteExpanded = false;
      if (!isCalendarExportReady()) {
        await refreshCalendarPreview("plan");
      }
      showToast("Đang kết nối Google Calendar...");
      await pushToGoogleCalendarApi();
      return;
    }
    openBkalendarView("plan");
    $("btnImportGcalLink")?.focus();
  });

  $("btnOpenCalendarModal")?.addEventListener("click", () => {
    closeExportMenuPopover();
    openBkalendarView();
  });

  $("regWindowBanner")?.addEventListener("click", (e) => {
    const icsBtn = e.target.closest("#btnDkmhIcsQuick");
    if (!icsBtn) return;
    downloadCalendarIcs(
      { source: "dkmh_window", include_dkmh_window: true, rank: state.selectedRank },
      icsBtn
    );
  });

  $("calSourceTabs")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cal-source]");
    if (!btn) return;
    const nextSrc = btn.dataset.calSource;
    if (!nextSrc || state.calExport.source === nextSrc) return;
    if (state.calExport.pushing) return;
    if (state.calExport.source === "exam_schedule") resetExamSchedule();
    state.calExport.source = nextSrc;
    setCalGapiStatus("");
    clearCalendarPreviewError();
    if (nextSrc === "exam_schedule") {
      const term = formatTermShort(state.activeTerm);
      $("inpExamTerm").value = /^HK\d{2}[123]$/.test(term) ? term : "";
      syncCalendarModalUi();
      if (state.hasMybkSession && !state.publicDemo && !state.isDemoWorkspace) {
        scanExamSchedule();
      } else {
        renderCalendarPreview(null);
      }
      return;
    }
    applyBkalAutoDefaults(false);
    syncCalendarModalUi();
    refreshCalendarPreview();
  });

  $("btnScanExam").addEventListener("click", scanExamSchedule);
  $("inpExamTerm").addEventListener("input", (e) => {
    const term = formatTermShort(e.target.value);
    const exam = state.examSchedule;
    if (exam?.terms?.[term]) {
      selectExamPeriod(exam, term, exam.kind);
    } else if (exam) {
      exam.term = term;
      state.calExport.preview = null;
      state.calExport.previewKey = "";
      setCalGapiStatus("");
      renderCalendarPreview(null);
      syncExamControls();
    }
  });
  $("inpExamTerm").addEventListener("keydown", (e) => {
    if (e.key === "Enter") scanExamSchedule();
  });
  $("selExamReminder").addEventListener("change", () => refreshCalendarPreview());
  $("calExamKinds").addEventListener("click", (e) => {
    const kind = e.target.closest("[data-exam-kind]")?.dataset.examKind;
    const exam = state.examSchedule;
    if (kind && exam && exam.kind !== kind) selectExamPeriod(exam, exam.term, kind);
  });

  $("btnScanCurrentTkb")?.addEventListener("click", (e) => {
    triggerCurrentTkbScan(e.currentTarget);
  });

  function handleBkalEmptyPreviewAction(e) {
    if (Date.now() - (state.slotCtxOpenedAt || 0) <= 280) {
      e.preventDefault();
      return;
    }
    const customBtn = e.target.closest("[data-custom-block-id]");
    if (customBtn && customBtn.dataset.customBlockId) {
      closeSlotContextMenu();
      openCustomBlockModal({
        tab: "custom",
        editId: customBtn.dataset.customBlockId,
        sourceGrid: "bkalendar",
        triggerEl: customBtn,
      });
      return;
    }
    const scanBtn = e.target.closest("#btnScanCurrentTkbEmpty");
    if (scanBtn) {
      triggerCurrentTkbScan(scanBtn);
      return;
    }
    const switchPlanBtn = e.target.closest("[data-bkal-switch-plan]");
    if (switchPlanBtn) {
      state.calExport.source = "plan";
      clearCalendarPreviewError();
      applyBkalAutoDefaults(false);
      syncCalendarModalUi();
      refreshCalendarPreview();
    }
  }
  $("bkalWeekGridWrap")?.addEventListener("click", handleBkalEmptyPreviewAction);
  $("calPreviewList")?.addEventListener("click", handleBkalEmptyPreviewAction);

  $("bkalPreviewViewSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-bkal-view]");
    if (!btn) return;
    const nextView = btn.dataset.bkalView === "list" ? "list" : "grid";
    if (state.calExport.previewView === nextView) return;
    state.calExport.previewView = nextView;
    syncCalendarModalUi();
    renderCalendarPreview(state.calExport.preview);
  });

  $("btnCalPreviewRecover")?.addEventListener("click", () => {
    calendarPreviewSeq += 1;
    state.calExport.preview = null;
    state.calExport.previewKey = "";
    state.calExport.loading = false;
    $("btnModePlanner")?.click();
  });

  $("btnToggleCalPaste")?.addEventListener("click", () => {
    state.calExport.pasteExpanded = !state.calExport.pasteExpanded;
    syncCalendarModalUi();
    if (state.calExport.pasteExpanded) $("inpCalPaste")?.focus();
    else refreshCalendarPreview();
  });

  $("btnParseCalPaste")?.addEventListener("click", () => {
    const raw = String($("inpCalPaste")?.value || "").trim();
    if (!raw) {
      setCalendarPreviewError("Hãy dán bảng Thời khóa biểu từ MyBK (Ctrl+A → Ctrl+V) vào ô trên trước.");
      $("inpCalPaste")?.focus();
      return;
    }
    state.calExport.pasteExpanded = true;
    refreshCalendarPreview("paste");
  });

  $("btnClearCalPaste")?.addEventListener("click", () => {
    if ($("inpCalPaste")) $("inpCalPaste").value = "";
    refreshCalendarPreview();
  });

  $("btnCalDkmhIcs")?.addEventListener("click", (e) => {
    downloadCalendarIcs({ source: "dkmh_window", include_dkmh_window: true }, e.currentTarget);
  });

  $("inpCalName")?.addEventListener("input", (e) => {
    state.calExport.userEditedName = Boolean(e.target.value.trim());
    scheduleCalendarPreview(260);
  });
  $("inpCalSemester")?.addEventListener("input", (e) => {
    state.calExport.userEditedSemester = Boolean(e.target.value.trim());
    scheduleCalendarPreview(260);
  });
  $("inpDkmhStart")?.addEventListener("input", (e) => {
    state.calExport.userEditedDkmhStart = Boolean(e.target.value.trim());
    state.calExport.previewKey = "";
    syncCalendarModalUi();
    scheduleCalendarPreview(300);
  });
  $("inpDkmhEnd")?.addEventListener("input", (e) => {
    state.calExport.userEditedDkmhEnd = Boolean(e.target.value.trim());
    state.calExport.previewKey = "";
    syncCalendarModalUi();
    scheduleCalendarPreview(300);
  });
  $("selCalReminder")?.addEventListener("change", () => refreshCalendarPreview());
  $("chkCalIncludeDkmh")?.addEventListener("change", () => refreshCalendarPreview());

  $("calPlanScopeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cal-scope]");
    if (!btn) return;
    const nextScope = btn.dataset.calScope === "full_semester" ? "full_semester" : "current_week";
    if (state.calExport.planScope === nextScope) return;
    state.calExport.planScope = nextScope;
    syncCalendarModalUi();
    refreshCalendarPreview();
  });

  $("calColorModeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cal-color]");
    if (!btn) return;
    const nextMode = btn.dataset.calColor === "mono" ? "mono" : "rainbow";
    if (state.calExport.colorMode === nextMode) return;
    state.calExport.colorMode = nextMode;
    syncCalendarModalUi();
    refreshCalendarPreview();
  });

  $("btnDownloadCalIcs")?.addEventListener("click", (e) => {
    downloadCalendarIcs({}, e.currentTarget);
  });

  $("btnPushGcalApi")?.addEventListener("click", () => {
    pushToGoogleCalendarApi();
  });

  $("calPreviewList")?.addEventListener("click", (e) => {
    const ggLink = e.target.closest("a.cal-ev-gg-btn[data-has-exdate='1']");
    if (!ggLink) return;
    showToast(
      "Link GG ↗ của Google không hỗ trợ tự trừ tuần nghỉ lễ (EXDATE) — hãy dùng Tải .ics hoặc Đồng bộ Google Calendar để giữ nguyên ngày nghỉ.",
      "info"
    );
  });


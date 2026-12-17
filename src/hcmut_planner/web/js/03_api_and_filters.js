  /* ---- API Helpers ---- */
  const PLAN_TRANSPORT_HEADERS = { "X-BKPlan-Transport": "rows-v1" };

  function unpackPlanResponse(data) {
    if (data?.state?.plan_rows_v1) unpackPlanResponse(data.state);
    const rows = data?.plan_rows_v1;
    if (!rows) return data; // Legacy server, error, or small snapshot.
    delete data.plan_rows_v1;
    if (data.audit_from_result) {
      delete data.audit_from_result;
      data.requirements_audit = data.result.requirements_audit;
    }

    // Rows belong only to this response. Decode each read-only record at first use
    // and release its JSON string; other plans can reuse it without another parse.
    function rowAt(index) {
      const row = rows[index];
      return typeof row === "string" ? (rows[index] = JSON.parse(row)) : row;
    }
    function expandList(ids) {
      for (let i = 0; i < ids.length; i++) ids[i] = rowAt(ids[i]);
      return ids;
    }
    function expandSchedule(days) {
      for (const day of Object.keys(days)) expandList(days[day]);
      return days;
    }
    function defer(plan, key, expand) {
      const refs = plan[key];
      if (!refs || (Array.isArray(refs) && !refs.length)) return;
      Object.defineProperty(plan, key, {
        configurable: true,
        enumerable: true,
        get() {
          const value = expand(refs);
          Object.defineProperty(this, key, {
            configurable: true, enumerable: true, writable: true, value,
          });
          return value;
        },
      });
    }
    for (const plan of data.result?.clusters || data.variants) {
      defer(plan, "added_courses", expandList);
      defer(plan, "steps", expandList);
      defer(plan, "rubric_breakdown", expandList);
      defer(plan, "day_schedule", expandSchedule);
    }
    return data;
  }

  // The public feed must not send MyBK cookies or trigger workspace recovery.
  // One visible reading session owns one request chain and one cancellation handle.
  function pollCampusNews(onSnapshot, onError) {
    const controller = new AbortController();
    const { signal } = controller;
    const refreshMs = 60_000;
    const startupMs = 2_000;
    let timer;

    async function poll() {
      let snapshot;
      try {
        const response = await fetch("/api/campus-news", { credentials: "omit", signal });
        if (!response.ok) throw new Error(`Campus news: HTTP ${response.status}`);
        snapshot = await response.json();
        if (!Array.isArray(snapshot?.items)) throw new Error("Invalid campus news response");
      } catch (error) {
        if (signal.aborted) return;
        onError(error);
        timer = setTimeout(poll, refreshMs);
        return;
      }
      if (signal.aborted) return;
      onSnapshot(snapshot);
      const warmingUp = !snapshot.checked_at && !snapshot.partial;
      timer = setTimeout(poll, warmingUp ? startupMs : refreshMs);
    }

    poll();
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }

  async function apiGet(url) {
    let res;
    try {
      res = await fetch(url, { cache: "no-store", headers: PLAN_TRANSPORT_HEADERS });
    } catch (fetchErr) {
      throw createNetworkError(fetchErr);
    }
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    const freshToken = String(data?.csrf_token || "").trim();
    if (freshToken) {
      csrfToken = freshToken;
      if (typeof document !== "undefined") {
        document.querySelector('meta[name="csrf-token"]')?.setAttribute("content", freshToken);
      }
    }
    if (!res.ok) {
      const code = String(data.code || "");
      const retryAfter = parseRetryAfterSeconds(res, data);
      const rawErr = String(data.error || "");
      const apiErr = new Error(rawErr || buildHttpErrorFallback(res.status, code, retryAfter));
      apiErr.status = res.status;
      apiErr.code = code;
      apiErr.data = data;
      if (retryAfter != null) apiErr.retryAfter = retryAfter;
      if (res.status === 503 && code !== "QUEUE_FULL") {
        reportConnectionLost({ reason: "maintenance", retryAfter });
      } else if (res.status === 401 || code === "SESSION_EXPIRED") {
        if (!String(url).startsWith("/api/scan/")) {
          handleSessionExpired();
        }
      }
      throw apiErr;
    }
    markConnectionRecoveredIfNeeded();
    return unpackPlanResponse(data);
  }

  async function refreshCsrfTokenFromState() {
    try {
      const data = await apiGet("/api/state");
      return Boolean(String(data?.csrf_token || "").trim());
    } catch {
      return false;
    }
  }

  async function apiPost(url, payload) {
    let csrfRetried = false;
    for (;;) {
      let res;
      try {
        res = await fetch(url, {
          method: "POST",
          headers: {
            ...PLAN_TRANSPORT_HEADERS,
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify(payload),
        });
      } catch (fetchErr) {
        throw createNetworkError(fetchErr);
      }
      const contentType = res.headers.get("content-type") || "";
      if (contentType.includes("text/csv") || contentType.includes("text/calendar")) {
        if (!res.ok) {
          if (
            res.status === 403 &&
            !csrfRetried &&
            (await refreshCsrfTokenFromState())
          ) {
            csrfRetried = true;
            continue;
          }
          if (res.status === 403) {
            throw createCsrfError(403, "CSRF_INVALID");
          }
          throw new Error(`HTTP ${res.status}`);
        }
        markConnectionRecoveredIfNeeded();
        return { blob: await res.blob(), disposition: res.headers.get("content-disposition") || "" };
      }
      let data = {};
      try {
        data = await res.json();
      } catch {
        data = {};
      }
      if (!res.ok) {
        const rawErr = String(data.error || "");
        const code = String(data.code || "");
        const retryAfter = parseRetryAfterSeconds(res, data);
        const isCsrf =
          res.status === 403 &&
          (code === "CSRF_INVALID" || !rawErr || /csrf|token|forbidden/i.test(rawErr));
        if (isCsrf && !csrfRetried && (await refreshCsrfTokenFromState())) {
          csrfRetried = true;
          continue;
        }
        if (isCsrf) {
          throw createCsrfError(res.status, code);
        }
        const apiErr = new Error(rawErr || buildHttpErrorFallback(res.status, code, retryAfter));
        apiErr.status = res.status;
        apiErr.code = code;
        apiErr.data = data;
        if (retryAfter != null) apiErr.retryAfter = retryAfter;
        if (res.status === 503 && code !== "QUEUE_FULL") {
          reportConnectionLost({ reason: "maintenance", retryAfter });
        } else if (res.status === 401 || code === "SESSION_EXPIRED") {
          if (!String(url).startsWith("/api/scan/")) {
            handleSessionExpired();
          }
        }
        throw apiErr;
      }
      markConnectionRecoveredIfNeeded();
      return unpackPlanResponse(data);
    }
  }

  function downloadCsvBlob(blob, fallbackName, disposition) {
    const match = /filename="([^"]+)"/.exec(disposition || "");
    const fname = match ? match[1] : fallbackName;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    sfx()?.playSuccess();
    showToast(`Đã tải xuống ${fname}`);
  }

  /* ---- Populate Official HCMUT Prefix Select ---- */
  function abbreviatePrefixLabel(rawLabel) {
    const clean = String(rawLabel || "").replace(/\s*\([^)]*\)/g, "").trim();
    if (!clean) return "";
    const low = foldVi(clean);
    if (low.includes("nhat")) return "ĐHNB";
    if (low.includes("tai nang")) return "KSTN";
    if (low.includes("chat luong cao") || low === "clc") return "CLC";
    if (low.includes("tien tien")) return "TT";
    if (low.includes("tieng anh")) return "CTTA";
    if (low.includes("chuyen tiep") || low.includes("quoc te") || low.includes("lien ket")) return "CTQT";
    if (low.includes("viet phap") || low.includes("pfiev")) return "PFIEV";
    if (low.includes("chuan") || low.includes("dai tra")) return "Đại trà";
    return clean;
  }

  function parsePrefixListValue(rawVal) {
    const arr = Array.isArray(rawVal)
      ? rawVal
      : String(rawVal || "")
          .split(/[,+\s]+/)
          .filter(Boolean);
    const out = [];
    for (const item of arr) {
      const code = String(item || "").trim().toUpperCase();
      if (code && !out.includes(code)) out.push(code);
      if (out.length >= 8) break;
    }
    return out;
  }

  function formatPrefixListValue(prefixes) {
    return parsePrefixListValue(prefixes).join(",");
  }

  function getDefaultPrefixes() {
    const metaDefaults = parsePrefixListValue(state.workspaceMeta?.default_prefixes);
    if (metaDefaults.length) return metaDefaults;
    const fallback = String(state.workspaceMeta?.detected_prefix || "L").trim().toUpperCase();
    return fallback ? [fallback] : ["L"];
  }

  function renderPrefixMultiChips(selectedList) {
    const wrap = $("prefixMultiChips");
    if (!wrap) return;
    const avail = state.workspaceMeta?.available_prefixes || [];
    const selectedSet = new Set(parsePrefixListValue(selectedList));
    const chipCodes = [];
    const seen = new Set();
    for (const item of avail) {
      const code = String(item?.code || "").trim().toUpperCase();
      if (code && !seen.has(code)) {
        seen.add(code);
        chipCodes.push({ code, count: Number(item?.count || 0), label: abbreviatePrefixLabel(item?.label) || code });
      }
    }
    for (const code of selectedSet) {
      if (!seen.has(code)) {
        seen.add(code);
        chipCodes.push({ code, count: 0, label: code });
      }
    }
    if (chipCodes.length < 2) {
      wrap.hidden = true;
      wrap.innerHTML = "";
      return;
    }
    wrap.hidden = false;
    wrap.innerHTML = chipCodes
      .slice(0, 12)
      .map((it) => {
        const active = selectedSet.has(it.code);
        return `<button type="button" class="prefix-chip ${active ? "is-active" : ""}" data-prefix-toggle="${escapeHtml(it.code)}" aria-pressed="${active}" title="Bật/tắt nhóm lớp ${escapeHtml(it.code)} (${escapeHtml(it.label)})">${escapeHtml(it.code)}${it.count > 0 ? `<span class="num">·${it.count}</span>` : ""}</button>`;
      })
      .join("");
  }

  function renderPrefixOptions(selectedPrefix) {
    const sel = $("selPrefix");
    if (!sel) return;
    const selectedList = parsePrefixListValue(selectedPrefix);
    const selectedVal = formatPrefixListValue(selectedList);
    const avail = state.workspaceMeta?.available_prefixes || [];
    const availCodes = new Set(
      avail.map((item) => String(item?.code || "").trim().toUpperCase()).filter(Boolean)
    );
    const seen = new Set();
    const opts = [];
    for (const item of avail) {
      const code = String(item?.code || "").trim().toUpperCase();
      if (!code || seen.has(code)) continue;
      seen.add(code);
      const shortLabel = abbreviatePrefixLabel(item.label) || code;
      opts.push(
        `<option value="${escapeHtml(code)}">Lớp ${escapeHtml(code)} · ${escapeHtml(shortLabel)} (${item.count})</option>`
      );
    }

    const presets = Array.isArray(state.workspaceMeta?.track_prefix_presets)
      ? state.workspaceMeta.track_prefix_presets
      : [];
    const presetOpts = [];
    for (const pr of presets) {
      const pList = parsePrefixListValue(pr?.prefixes || []);
      if (pList.length < 2) continue;
      const pVal = formatPrefixListValue(pList);
      if (seen.has(pVal)) continue;
      const hasAnyAvail = !availCodes.size || pList.some((c) => availCodes.has(c));
      if (!hasAnyAvail && pVal !== selectedVal) continue;
      seen.add(pVal);
      const pLabel = String(pr?.label || `${pr?.track || ""} (${pList.join(" + ")})`).trim();
      presetOpts.push(`<option value="${escapeHtml(pVal)}">${escapeHtml(pLabel)}</option>`);
    }
    if (presetOpts.length) {
      opts.push(`<optgroup label="Tổ hợp liên hệ (đa nhóm)">${presetOpts.join("")}</optgroup>`);
    }

    if (selectedVal && !seen.has(selectedVal)) {
      const customLabel =
        selectedList.length > 1
          ? `Nhóm ${selectedList.join(" + ")}`
          : `Lớp ${selectedList[0]}`;
      opts.unshift(`<option value="${escapeHtml(selectedVal)}">${escapeHtml(customLabel)}</option>`);
    }
    opts.push(`<option value="">Tất cả nhóm lớp</option>`);
    sel.innerHTML = opts.join("");
    sel.value = selectedVal;
    renderPrefixMultiChips(selectedList);
  }

  function getDefaultFocusTrack() {
    const tracks = state.result?.focus_tracks;
    if (Array.isArray(tracks) && tracks.length) {
      if (tracks.some((t) => t.id === "all")) return "all";
      return String(tracks[0].id || "all");
    }
    const sel = $("selFocus");
    if (sel) {
      const vals = Array.from(sel.options).map((o) => o.value);
      if (vals.includes("all")) return "all";
      if (vals.length) return vals[0];
    }
    return "all";
  }

  function renderFocusTrackOptions(focusTracks, preferredValue) {
    const sel = $("selFocus");
    if (!sel) return;
    if (!Array.isArray(focusTracks) || !focusTracks.length) {
      if (preferredValue && Array.from(sel.options).some((o) => o.value === preferredValue)) {
        sel.value = preferredValue;
      }
      return;
    }
    const prevValue = sel.value;
    const validIds = new Set(focusTracks.map((t) => String(t.id)));
    sel.innerHTML = focusTracks
      .map(
        (t) =>
          `<option value="${escapeHtml(String(t.id))}">${escapeHtml(String(t.label || t.id))}</option>`
      )
      .join("");
    const resFilterTrack = state.result?.filter?.focus_track;
    let nextVal;
    if (preferredValue && validIds.has(String(preferredValue))) {
      nextVal = String(preferredValue);
    } else if (prevValue && validIds.has(String(prevValue))) {
      nextVal = String(prevValue);
    } else if (resFilterTrack && validIds.has(String(resFilterTrack))) {
      nextVal = String(resFilterTrack);
    } else if (validIds.has("all")) {
      nextVal = "all";
    } else {
      nextVal = String(focusTracks[0].id);
    }
    sel.value = nextVal;
  }

  const COMPACT_RANK_MODE_LABELS = {
    balanced: "Hợp lý nhất",
    on_track: "Đúng tiến độ",
    capstone_prep: "Dọn đường Đồ án",
    free_days: "Trống tuần tối đa",
    max_credits: "Ưu tiên đủ TC",
    keep_d1: "Giữ Đợt 1",
    light_load: "Nhẹ & gọn lịch",
    gpa_boost: "Tối ưu kéo GPA",
    exam_safe: "An toàn thi cử",
  };

  function renderRankModeOptions(modes, preferredValue) {
    const sel = $("selRankMode");
    if (!sel) return;
    if (!Array.isArray(modes) || !modes.length) {
      if (preferredValue && Array.from(sel.options).some((o) => o.value === preferredValue)) {
        sel.value = preferredValue;
      }
      return;
    }
    const prevValue = sel.value;
    const validIds = new Set(modes.map((m) => String(m.id)));
    sel.innerHTML = modes
      .map((m) => {
        const id = String(m.id);
        const rawLabel = String(m.label || id).trim();
        const shortLabel =
          COMPACT_RANK_MODE_LABELS[id] ||
          rawLabel.replace(/\s*\([^)]*\)\s*$/g, "").trim() ||
          rawLabel;
        const fullTip = String(m.description || m.label || shortLabel).trim();
        const tipAttr = fullTip ? ` title="${escapeHtml(fullTip)}"` : "";
        return `<option value="${escapeHtml(id)}"${tipAttr}>${escapeHtml(shortLabel)}</option>`;
      })
      .join("");
    let nextVal;
    if (preferredValue && validIds.has(String(preferredValue))) {
      nextVal = String(preferredValue);
    } else if (prevValue && validIds.has(String(prevValue))) {
      nextVal = String(prevValue);
    } else if (validIds.has("balanced")) {
      nextVal = "balanced";
    } else {
      nextVal = String(modes[0].id);
    }
    sel.value = nextVal;
    const activeOpt = sel.selectedOptions[0];
    if (activeOpt?.title) sel.title = activeOpt.title;
  }

  function formatCohortLabel(rawCohort) {
    const s = String(rawCohort ?? "").trim();
    if (!s) return "";
    if (/^k\d{2,4}/i.test(s)) return s.toUpperCase();
    if (/^\d{4}$/.test(s)) return `K${s}`;
    return s;
  }

  function formatProgramMetaSummary(facultyName, programName, cohortRaw) {
    const fac = String(facultyName || "").trim();
    const major = String(programName || "HCMUT").trim();
    const cohortLabel = formatCohortLabel(cohortRaw);
    const majorFold = foldVi(major);

    const parts = [];
    if (fac && !majorFold.includes(foldVi(fac))) {
      parts.push(fac);
    }
    if (major) {
      parts.push(major);
    }
    if (cohortLabel) {
      const yearMatch = /\b(20\d{2})\b/.exec(String(cohortRaw ?? ""));
      const hasYearInMajor = Boolean(
        yearMatch && new RegExp(`(?:^|[^0-9])${yearMatch[1]}(?:$|[^0-9])`).test(major)
      );
      const hasCohortInMajor = majorFold.includes(foldVi(cohortLabel)) || hasYearInMajor;
      if (!hasCohortInMajor) {
        parts.push(cohortLabel);
      }
    }
    return parts.join(" · ");
  }

  /* ---- Filter Controls <-> State ---- */
  function resolveEffectiveTier2Mode(flt) {
    if (!flt) return DEFAULT_TIER2_MODE;
    if (
      flt.allow_retake === false &&
      (!flt.tier2_mode || flt.tier2_mode === "balanced" || flt.tier2_mode === DEFAULT_TIER2_MODE)
    ) {
      return "new_only";
    }
    return flt.tier2_mode || DEFAULT_TIER2_MODE;
  }

  function syncRetakeSubRow() {
    const mode = $("selTier2Mode")?.value || DEFAULT_TIER2_MODE;
    if ($("retakeSubRow")) {
      $("retakeSubRow").hidden = mode === "new_only";
    }
  }

  // Old saved workspaces can predate term_policy. Never infer summer from a registration round.
  function plannerTermPolicy() {
    return state.result?.term_policy || {
      kind: "unknown", credit_cap: 30, default_min_credits: 14, default_max_credits: 18,
    };
  }

  function resetCreditMaximum(policy) {
    return Math.min(policy.credit_cap, Math.max(policy.default_max_credits, Number(state.result?.summary?.d1_credits) || 0));
  }

  function budgetInputValid() {
    const input = $("inpBudgetVnd");
    return input.disabled || (input.validity.valid && (input.value === "" || /^\d+$/.test(input.value)));
  }

  function showBudgetValidation() {
    const valid = budgetInputValid();
    $("inpBudgetVnd").setAttribute("aria-invalid", String(!valid));
    $("budgetValidation").textContent = valid
      ? "Để trống nếu không lọc theo học phí."
      : "Nhập số đồng nguyên từ 0 đến 1.000.000.000, không dùng dấu phân cách.";
    return valid;
  }

  function summerBudgetIssue(result) {
    return {
      unknown: "Chưa đủ dữ liệu học phí để xác nhận phương án trong ngân sách.",
      over: "Không có phương án trong ngân sách đã nhập.",
      unverified: "Chưa xác nhận được phương án trong ngân sách đã nhập.",
    }[result?.budget_issue] || "";
  }

  function syncPresetChips(flt) {
    if (!flt) return;
    const maxW = Number(flt.max_workload ?? DEFAULT_MAX_WORKLOAD);
    const forbidSwitch = Boolean(flt.forbid_same_day_switch);
    const rankMode = flt.rank_mode || "balanced";
    const effTier2 = resolveEffectiveTier2Mode(flt);

    let activePreset = null;
    if (
      rankMode === "gpa_boost" ||
      ((effTier2 === "prefer_retake" || effTier2 === "retake_only") && rankMode === "balanced")
    ) {
      activePreset = "gpa";
    } else if (maxW <= 2 && forbidSwitch && (rankMode === "light_load" || rankMode === "balanced")) {
      activePreset = "light";
    } else if (
      maxW === DEFAULT_MAX_WORKLOAD &&
      effTier2 === DEFAULT_TIER2_MODE &&
      !forbidSwitch &&
      rankMode === "balanced"
    ) {
      activePreset = "balanced";
    }

    document.querySelectorAll("#quickPresets [data-preset]").forEach((btn) => {
      const on = btn.dataset.preset === activePreset;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
  }

  function computeFilterOverrides(flt) {
    const f = flt || {};
    const tier2 = resolveEffectiveTier2Mode(f);
    const retakeMin = f.retake_min_grade || "C+";
    const maxRetakes =
      f.max_retakes != null && f.max_retakes !== "" ? String(f.max_retakes) : "";
    const keepD1 = !f.allow_d1_edits || Number(f.max_d1_edits) === 0;
    const maxD1 = Number.isFinite(Number(f.max_d1_edits)) ? Number(f.max_d1_edits) : 2;
    const forbidSwitch = Boolean(f.forbid_same_day_switch);
    const minGap = Number.isFinite(Number(f.min_gap_periods)) ? Number(f.min_gap_periods) : 2;
    const excludeProjects = f.exclude_projects !== undefined ? Boolean(f.exclude_projects) : true;
    const excludeFull = f.exclude_full !== undefined ? Boolean(f.exclude_full) : true;
    const assumePassed =
      f.assume_current_term_passed !== undefined ? Boolean(f.assume_current_term_passed) : true;
    const hasStrictField =
      f.enforce_tctl_gate !== undefined ||
      f.exclude_unmet_kn_specialty !== undefined ||
      f.exclude_political_skip !== undefined;
    const strictRules = hasStrictField
      ? Boolean(
          f.enforce_tctl_gate ||
            f.exclude_unmet_kn_specialty ||
            f.exclude_political_skip
        )
      : true;

    const g1 =
      (tier2 !== DEFAULT_TIER2_MODE ? 1 : 0) +
      (tier2 !== "new_only" && retakeMin !== "C+" ? 1 : 0) +
      (tier2 !== "new_only" && maxRetakes !== "" ? 1 : 0);
    const g2 =
      (keepD1 ? 1 : maxD1 !== 2 ? 1 : 0) +
      (forbidSwitch ? 1 : minGap !== 2 ? 1 : 0) +
      (!excludeProjects ? 1 : 0);
    const zcMode = String(f.zero_credit_mode || "auto").trim().toLowerCase() || "auto";
    const zcBucketsActive = zcMode !== "pin_only" && zcMode !== "exclude";
    const zcBuckets =
      zcBucketsActive && Array.isArray(f.zero_credit_buckets)
        ? f.zero_credit_buckets.filter((b) => String(b || "").trim())
        : [];
    const advCount =
      (f.budget_vnd != null ? 1 : 0) +
      (!excludeFull ? 1 : 0) +
      (!assumePassed ? 1 : 0) +
      (!strictRules ? 1 : 0) +
      (zcMode !== "auto" ? 1 : 0) +
      (zcBuckets.length > 0 ? 1 : 0);
    return { g1, g2, advCount, drawerCount: g1 + g2 + advCount };
  }

  function syncDrawerUi(flt) {
    const cur = flt || readFilterFromControls();

    // 1. Two-way sync segmented button groups from native <select> values
    document.querySelectorAll("#advancedForm [data-sync-select]").forEach((group) => {
      const selEl = $(group.dataset.syncSelect);
      if (!selEl) return;
      const val = selEl.value;
      group.querySelectorAll(".seg-btn").forEach((btn) => {
        const on = btn.dataset.val === val;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", String(on));
      });
    });

    // 2. Conditional retake subpanel & zero-credit bucket selector
    const tier2Val = $("selTier2Mode")?.value || DEFAULT_TIER2_MODE;
    syncRetakeSubRow();
    const zcModeVal = ($("selZeroCreditMode")?.value || cur.zero_credit_mode || "auto")
      .trim()
      .toLowerCase();
    const zcBucketsField = $("zeroCreditBucketsField");
    if (zcBucketsField) {
      zcBucketsField.hidden = zcModeVal === "pin_only" || zcModeVal === "exclude";
    }
    document.querySelectorAll("#zeroCreditBucketChips [data-zc-bucket]").forEach((btn) => {
      const bid = String(btn.dataset.zcBucket || "").trim().toLowerCase();
      const on = state.zeroCreditBuckets.has(bid);
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });

    // 3. Nielsen Error Prevention on Stepper Rows
    const keepD1 = Boolean($("chkKeepD1")?.checked);
    const inpD1 = $("inpMaxD1Edits");
    const rowD1 = $("stepperMaxD1Edits");
    const hintD1 = $("hintMaxD1Edits");
    if (rowD1) rowD1.classList.toggle("is-disabled", keepD1);
    if (inpD1) inpD1.disabled = keepD1;
    const d1Val = Number(inpD1?.value ?? 2);
    document.querySelectorAll('[data-stepper-for="inpMaxD1Edits"] .stepper-btn').forEach((btn) => {
      const step = Number(btn.dataset.step);
      btn.disabled = keepD1 || (step < 0 ? d1Val <= 0 : d1Val >= 6);
    });
    if (hintD1) {
      hintD1.textContent = keepD1
        ? "Đang khóa ở 0 (Giữ Đợt 1)"
        : "Giới hạn số môn Đ1 đổi nhóm.";
    }

    const forbidSwitch = Boolean($("chkForbidSwitch")?.checked);
    const inpGap = $("inpMinGap");
    const rowGap = $("stepperMinGap");
    const hintGap = $("hintMinGap");
    if (rowGap) rowGap.classList.toggle("is-disabled", forbidSwitch);
    if (inpGap) inpGap.disabled = forbidSwitch;
    const gapVal = Number(inpGap?.value ?? 2);
    document.querySelectorAll('[data-stepper-for="inpMinGap"] .stepper-btn').forEach((btn) => {
      const step = Number(btn.dataset.step);
      btn.disabled = forbidSwitch || (step < 0 ? gapVal <= 0 : gapVal >= 8);
    });
    if (hintGap) {
      hintGap.textContent = forbidSwitch
        ? "Không cần (Cấm chuyển CS)"
        : "Tiết trống tối thiểu giữa CS1 và CS2.";
    }

    // 4. Live override count badge, section summary pills, suggest dot, and reset button state
    const { g1, g2, advCount, drawerCount } = computeFilterOverrides(cur);
    const deskBadge = $("settingsActiveCount");
    if (deskBadge) {
      deskBadge.hidden = drawerCount === 0;
      deskBadge.textContent = String(drawerCount);
    }
    $("btnOpenSettings")?.classList.toggle("has-active-filters", drawerCount > 0);

    const tier2Pill = $("drawerTier2SummaryPill");
    if (tier2Pill) {
      tier2Pill.classList.toggle("pill-blue", g1 > 0);
      const baseTier2 = TIER2_MODE_LABELS[tier2Val] || TIER2_MODE_LABELS[DEFAULT_TIER2_MODE];
      const retakeMin = $("selRetakeMinGrade")?.value || cur.retake_min_grade || "C+";
      const retakeSuffix =
        tier2Val !== "new_only" && retakeMin !== "C+"
          ? retakeMin === "D"
            ? " · Chỉ D"
            : ` · ≤ ${retakeMin}`
          : "";
      tier2Pill.textContent = `${baseTier2}${retakeSuffix}`;
    }

    const schedPill = $("drawerScheduleSummaryPill");
    if (schedPill) {
      schedPill.classList.toggle("pill-blue", g2 > 0);
      if (g2 === 0) {
        schedPill.textContent = "Mặc định";
      } else {
        const excludeProjects = $("chkExcludeProjects")
          ? Boolean($("chkExcludeProjects").checked)
          : true;
        const parts = [keepD1 ? "Giữ Đ1" : `Đổi ≤ ${d1Val} Đ1`];
        if (forbidSwitch) parts.push("Cấm CS");
        else if (gapVal !== 2) parts.push(`Cách ${gapVal} tiết`);
        if (!excludeProjects) parts.push("Gồm ĐA");
        schedPill.textContent = parts.join(" · ");
      }
    }

    const advPill = $("drawerAdvSummaryPill");
    if (advPill) {
      advPill.classList.remove("pill-emerald", "pill-amber");
      if (advCount === 0) {
        advPill.classList.add("pill-emerald");
        advPill.textContent = "Chuẩn Bách Khoa";
      } else {
        advPill.classList.add("pill-amber");
        advPill.textContent = `Đã chỉnh ${advCount}`;
      }
    }

    const sp = state.result?.student_profile || null;
    if ($("filterSuggestDot")) {
      const recPatch = sp?.recommended_preset?.filter_patch;
      const isRecApplied = Boolean(recPatch && filterMatchesPatch(cur, recPatch));
      $("filterSuggestDot").hidden = !sp || isRecApplied;
    }

    const resetBtn = $("btnResetFilters");
    if (resetBtn) {
      const defaultPref = formatPrefixListValue(getDefaultPrefixes());
      const curPref = formatPrefixListValue($("selPrefix")?.value);
      const defaultFocus = getDefaultFocusTrack();
      const policy = plannerTermPolicy();
      const isCoreDefault =
        ($("selFocus")?.value || defaultFocus) === defaultFocus &&
        Number($("inpMinTc")?.value) === policy.default_min_credits &&
        Number($("inpMaxTc")?.value) === resetCreditMaximum(policy) &&
        Number($("selMaxWorkload")?.value) === DEFAULT_MAX_WORKLOAD &&
        ($("selRankMode")?.value || "balanced") === "balanced" &&
        curPref === defaultPref;
      resetBtn.disabled =
        drawerCount === 0 &&
        isCoreDefault &&
        state.pinnedCodes.size === 0 &&
        state.excludedCodes.size === 0 &&
        state.forceIncludeCodes.size === 0 &&
        state.zeroCreditBuckets.size === 0 &&
        Object.keys(state.lockedGroups || {}).length === 0 &&
        state.friendMatchMode === "off" &&
        state.blockedSections.length === 0 &&
        state.anchorMode === "none";
    }
  }

  function updateDrawerLiveStatus() {
    const statusEl = $("drawerLiveStatus");
    const textEl = $("drawerLiveStatusText");
    const relaxBtn = $("btnDrawerRelax");
    const doneBtn = $("btnDoneSettings");
    if (!statusEl || !textEl) return;

    statusEl.classList.remove("is-solving", "is-ok", "is-empty");
    if (state.isSolving) {
      statusEl.classList.add("is-solving");
      textEl.textContent = "Đang xếp lại phương án...";
      if (relaxBtn) relaxBtn.hidden = true;
      if (doneBtn) doneBtn.textContent = "Đang xếp lịch...";
      return;
    }

    const clusters = state.result?.clusters || [];
    const n = clusters.length;
    const hasPinErr = Boolean(state.result?.pin_errors?.length);
    const res = state.result;
    const demandCount = res?.demand_plans?.length || 0;
    const budgetIssue = summerBudgetIssue(res);
    if (budgetIssue || ["demand", "unavailable"].includes(res?.planning_state)) {
      statusEl.classList.add(demandCount ? "is-ok" : "is-empty");
      textEl.textContent = budgetIssue || (demandCount ? `${demandCount} tổ hợp nhu cầu · chưa có lịch lớp` :
        res.pin_errors?.join(" · ") || "Chưa có lịch lớp để xếp");
      if (relaxBtn) relaxBtn.hidden = true;
      if (doneBtn) doneBtn.textContent = demandCount ? "Xem tổ hợp" : "Đóng";
      return;
    }
    if (n > 0 && !hasPinErr) {
      statusEl.classList.add("is-ok");
      textEl.textContent = `✓ ${n} phương án phù hợp`;
      if (relaxBtn) relaxBtn.hidden = true;
      if (doneBtn) doneBtn.textContent = `Xem ${n} lịch`;
      return;
    }

    statusEl.classList.add("is-empty");
    const hasD1 = Array.isArray(state.result?.d1_courses) && state.result.d1_courses.length > 0;
    const d1Credits = Number(state.result?.summary?.d1_credits || 0);
    const policy = plannerTermPolicy();
    const curMaxTc = Number($("inpMaxTc")?.value ?? state.filter?.max_credits ?? policy.default_max_credits);
    const d1ExceedsMax =
      !hasPinErr &&
      hasD1 &&
      Number.isFinite(d1Credits) &&
      Number.isFinite(curMaxTc) &&
      d1Credits > curMaxTc;
    const curMinGap = Number($("inpMinGap")?.value ?? state.filter?.min_gap_periods ?? 2);
    textEl.textContent = hasPinErr
      ? "Môn đang ghim không xếp được"
      : d1ExceedsMax
        ? `Đã ĐK ${d1Credits} TC vượt trần ${curMaxTc} TC`
        : "Không tìm thấy lịch phù hợp";
    if (relaxBtn) {
      relaxBtn.hidden = false;
      if (d1ExceedsMax && curMaxTc < policy.credit_cap && d1Credits <= policy.credit_cap) {
        const targetMax = d1Credits;
        relaxBtn.textContent = `Nới trần ${targetMax} TC`;
        relaxBtn.dataset.relax = "raise_max_credits";
      } else if ($("chkKeepD1")?.checked) {
        relaxBtn.textContent = "Cho đổi lớp Đợt 1";
        relaxBtn.dataset.relax = "allow_d1";
      } else if ($("chkForbidSwitch")?.checked) {
        relaxBtn.textContent = "Bỏ cấm chuyển CS";
        relaxBtn.dataset.relax = "allow_switch";
      } else if (Number($("selMaxWorkload")?.value) < 4) {
        relaxBtn.textContent = "Nới độ nặng ≤ 4";
        relaxBtn.dataset.relax = "workload4";
      } else if (Number($("selMaxWorkload")?.value) === 4) {
        relaxBtn.textContent = "Độ nặng mọi mức";
        relaxBtn.dataset.relax = "workload5";
      } else if (!$("chkForbidSwitch")?.checked && Number.isFinite(curMinGap) && curMinGap > 0) {
        relaxBtn.textContent = "Giảm trống CS (0 tiết)";
        relaxBtn.dataset.relax = "gap0";
      } else {
        relaxBtn.textContent = "Đặt lại";
        relaxBtn.dataset.relax = "reset";
      }
    }
    if (doneBtn) doneBtn.textContent = "Đóng (0 lịch)";
  }

  function pulsePlanRank() {
    const el = $("planRankLabel");
    if (!el) return;
    el.classList.remove("is-updated");
    void el.offsetWidth;
    el.classList.add("is-updated");
  }

  function applyFilterToControls(flt) {
    if (!flt) return;
    if (Array.isArray(state.result?.focus_tracks) && state.result.focus_tracks.length) {
      renderFocusTrackOptions(state.result.focus_tracks, flt.focus_track);
    } else {
      const defFocus = getDefaultFocusTrack();
      const targetFocus = flt.focus_track || defFocus;
      if (Array.from($("selFocus").options).some((o) => o.value === targetFocus)) {
        $("selFocus").value = targetFocus;
      } else {
        $("selFocus").value = defFocus;
      }
    }
    const policy = plannerTermPolicy();
    const max = Math.min(policy.credit_cap, flt.max_credits ?? policy.default_max_credits);
    $("inpMinTc").max = $("inpMaxTc").max = String(policy.credit_cap);
    $("inpMinTc").value = flt.min_credits > max ? policy.default_min_credits : (flt.min_credits ?? policy.default_min_credits);
    $("inpMaxTc").value = max;
    const summer = policy.kind === "summer";
    $("summerBudgetField").hidden = !summer;
    $("inpBudgetVnd").disabled = !summer;
    $("inpBudgetVnd").value = summer ? flt.budget_vnd ?? "" : "";
    showBudgetValidation();
    $("selMaxWorkload").value = String(flt.max_workload ?? DEFAULT_MAX_WORKLOAD);
    if ($("selRankMode")) {
      if (Array.isArray(state.result?.plan_ranking_modes) && state.result.plan_ranking_modes.length) {
        renderRankModeOptions(state.result.plan_ranking_modes, flt.rank_mode || "balanced");
      } else {
        $("selRankMode").value = flt.rank_mode || "balanced";
      }
    }
    const chosenPrefs = parsePrefixListValue(flt.allowed_prefixes);
    renderPrefixOptions(chosenPrefs);
    $("inpMaxD1Edits").value = flt.max_d1_edits ?? 2;
    $("inpMinGap").value = flt.min_gap_periods ?? 2;

    const effTier2 = resolveEffectiveTier2Mode(flt);
    $("selTier2Mode").value = effTier2;
    $("selRetakeMinGrade").value = flt.retake_min_grade || "C+";
    $("selMaxRetakes").value = flt.max_retakes != null ? String(flt.max_retakes) : "";
    syncRetakeSubRow();

    $("chkExcludeProjects").checked = Boolean(flt.exclude_projects);
    $("chkKeepD1").checked = !flt.allow_d1_edits || flt.max_d1_edits === 0;
    $("chkForbidSwitch").checked = Boolean(flt.forbid_same_day_switch);
    $("chkExcludeFull").checked = Boolean(flt.exclude_full);
    $("chkAssumePassed").checked = Boolean(flt.assume_current_term_passed);
    $("chkStrictRules").checked = Boolean(
      flt.enforce_tctl_gate ||
        flt.exclude_unmet_kn_specialty ||
        flt.exclude_political_skip
    );

    const zcModeRaw = String(flt.zero_credit_mode || "auto").trim().toLowerCase();
    const validZcModes = new Set(["auto", "include", "pin_only", "exclude"]);
    if ($("selZeroCreditMode")) {
      $("selZeroCreditMode").value = validZcModes.has(zcModeRaw) ? zcModeRaw : "auto";
    }
    state.zeroCreditBuckets = new Set(
      (Array.isArray(flt.zero_credit_buckets) ? flt.zero_credit_buckets : [])
        .map((b) => String(b || "").trim().toLowerCase())
        .filter(Boolean)
    );

    state.pinnedCodes = new Set(flt.pinned_codes || []);
    state.excludedCodes = new Set(flt.excluded_codes || []);
    state.forceIncludeCodes = new Set(
      (Array.isArray(flt.force_include_codes) ? flt.force_include_codes : [])
        .map((c) => String(c || "").trim().toUpperCase())
        .filter(Boolean)
    );
    state.lockedGroups =
      flt.locked_groups && typeof flt.locked_groups === "object"
        ? { ...flt.locked_groups }
        : {};
    if (typeof flt.friend_match_mode === "string") {
      state.friendMatchMode = ["off", "important_first", "balanced", "max_match"].includes(flt.friend_match_mode)
        ? flt.friend_match_mode
        : "off";
    }
    if (Array.isArray(flt.friend_targets)) {
      if (state.friendMatchMode !== "off") {
        state.friendTargets = flt.friend_targets
          .filter((t) => t && t.code)
          .slice(0, 25)
          .map((t) => ({
            code: String(t.code).trim().toUpperCase(),
            group: String(t.group || "").trim().toUpperCase(),
          }));
      } else if (flt.friend_targets.length === 0) {
        state.friendTargets = [];
      }
    }
    if (Array.isArray(flt.blocked_sections)) {
      const prevNames = new Map(
        (state.blockedSections || []).map((b) => [
          `${b.code}::${normalizeGroupKey(b.group)}`,
          b.name || b.code,
        ])
      );
      state.blockedSections = flt.blocked_sections
        .filter((b) => b && b.code && b.group)
        .slice(0, 60)
        .map((b) => {
          const code = String(b.code).trim().toUpperCase();
          const group = String(b.group).trim().toUpperCase();
          return {
            code,
            group,
            name: prevNames.get(`${code}::${normalizeGroupKey(group)}`) || code,
          };
        });
    }
    if (Array.isArray(flt.anchor_plan_courses)) {
      state.anchorPlanCourses = flt.anchor_plan_courses
        .filter((a) => a && a.code)
        .slice(0, 25)
        .map((a) => ({
          code: String(a.code).trim().toUpperCase(),
          group: String(a.group || "").trim().toUpperCase(),
        }));
    }
    if (typeof flt.anchor_mode === "string") {
      const m = flt.anchor_mode.trim().toLowerCase();
      state.anchorMode = ["none", "edit", "backup", "auto"].includes(m) ? m : "none";
    }
    if ((state.blockedSections || []).length > 0) {
      state.anchorMode = "backup";
    } else if (state.anchorMode === "auto") {
      state.anchorMode = state.anchorPlanCourses.length > 0 ? "edit" : "none";
    } else if (state.anchorMode !== "edit" || !state.anchorPlanCourses.length) {
      state.anchorMode = "none";
    }
    renderPinChips();
    syncPresetChips(flt);
    syncDrawerUi(flt);
    updateFilterSummary();
  }

  function readFilterFromControls() {
    const prefList = parsePrefixListValue($("selPrefix")?.value);
    const keepD1 = $("chkKeepD1").checked;
    const tier2Mode = $("selTier2Mode")?.value || DEFAULT_TIER2_MODE;
    const retakeMinGrade = $("selRetakeMinGrade")?.value || "C+";
    const maxRetakesRaw = $("selMaxRetakes")?.value ?? "";
    const maxRetakes = maxRetakesRaw === "" ? null : Number(maxRetakesRaw);
    const strictRules = $("chkStrictRules").checked;
    const rawMinStr = String($("inpMinTc")?.value ?? "").trim();
    const rawMaxStr = String($("inpMaxTc")?.value ?? "").trim();
    const minTc = rawMinStr === "" ? NaN : Number(rawMinStr);
    const maxTc = rawMaxStr === "" ? NaN : Number(rawMaxStr);
    const policy = plannerTermPolicy();
    const safeMin = Number.isFinite(minTc) ? Math.max(0, Math.min(policy.credit_cap, Math.round(minTc))) : policy.default_min_credits;
    const safeMax = Number.isFinite(maxTc) ? Math.max(1, Math.min(policy.credit_cap, Math.round(maxTc))) : policy.default_max_credits;
    const rawEdits = Number($("inpMaxD1Edits").value);
    const safeEdits = Number.isFinite(rawEdits) ? Math.max(1, Math.min(6, Math.round(rawEdits))) : 2;
    const rawGap = Number($("inpMinGap").value);
    const minGap = Number.isFinite(rawGap) ? Math.max(0, Math.min(8, Math.round(rawGap))) : 2;
    const effAnchorMode =
      (state.blockedSections || []).length > 0
        ? "backup"
        : state.anchorMode === "edit" && (state.anchorPlanCourses || []).length > 0
          ? "edit"
          : "none";
    const zcModeCtrl = $("selZeroCreditMode")?.value || "auto";
    const zcBucketsActiveCtrl = zcModeCtrl !== "pin_only" && zcModeCtrl !== "exclude";
    return {
      focus_track: $("selFocus").value,
      rank_mode: $("selRankMode")?.value || "balanced",
      min_credits: Math.min(safeMin, safeMax),
      max_credits: Math.max(1, safeMax, safeMin),
      budget_vnd: policy.kind === "summer" && $("inpBudgetVnd").value !== "" && budgetInputValid()
        ? Number($("inpBudgetVnd").value) : null,
      allowed_prefixes: prefList,
      max_workload: Number($("selMaxWorkload").value) || DEFAULT_MAX_WORKLOAD,
      allow_d1_edits: !keepD1,
      max_d1_edits: keepD1 ? 0 : safeEdits,
      min_gap_periods: minGap,
      exclude_projects: $("chkExcludeProjects").checked,
      tier2_mode: tier2Mode,
      retake_min_grade: retakeMinGrade,
      max_retakes: maxRetakes,
      allow_retake: tier2Mode !== "new_only",
      prefer_retake_over_hard_specialty: tier2Mode === "prefer_retake",
      exclude_full: $("chkExcludeFull").checked,
      assume_current_term_passed: $("chkAssumePassed").checked,
      enforce_tctl_gate: strictRules,
      exclude_unmet_kn_specialty: strictRules,
      exclude_political_skip: strictRules,
      enforce_dhnb_japanese_groups: true,
      zero_credit_mode: zcModeCtrl,
      zero_credit_buckets: zcBucketsActiveCtrl ? Array.from(state.zeroCreditBuckets) : [],
      forbid_same_day_switch: $("chkForbidSwitch").checked,
      pinned_codes: Array.from(state.pinnedCodes),
      excluded_codes: Array.from(state.excludedCodes),
      force_include_codes: Array.from(state.forceIncludeCodes),
      locked_groups: { ...state.lockedGroups },
      blocked_sections: (state.blockedSections || []).slice(0, 60).map((b) => ({
        code: String(b.code || "").trim().toUpperCase(),
        group: String(b.group || "").trim().toUpperCase(),
      })),
      anchor_plan_courses:
        effAnchorMode === "none"
          ? []
          : (state.anchorPlanCourses || []).slice(0, 25).map((a) => ({
              code: String(a.code || "").trim().toUpperCase(),
              group: String(a.group || "").trim().toUpperCase(),
            })),
      anchor_mode: effAnchorMode,
      custom_busy_slots: getCustomBusySlotsPayload(),
      friend_targets:
        state.friendMatchMode !== "off"
          ? (state.friendTargets || []).slice(0, 25).map((t) => ({
              code: String(t.code || "").trim().toUpperCase(),
              group: String(t.group || "").trim().toUpperCase(),
            }))
          : [],
      friend_match_mode: state.friendMatchMode || "off",
      max_clusters: 60,
      time_limit_seconds: 8.0,
    };
  }

  function getDroppedD1CodeSet() {
    const out = new Set();
    for (const d of state.result?.d1_dropped || []) {
      if (d?.code) out.add(String(d.code).trim().toUpperCase());
    }
    return out;
  }

  function isKnownD1CourseCode(code) {
    const up = String(code || "").trim().toUpperCase();
    if (!up) return false;
    if (getDroppedD1CodeSet().has(up)) return true;
    for (const d of state.result?.d1_courses || []) {
      if (String(d?.code || "").trim().toUpperCase() === up) return true;
    }
    const secs = state.result?.course_sections?.[up];
    if (Array.isArray(secs) && secs.some((s) => s?.is_d1_original)) return true;
    return false;
  }

  function renderPinChips() {
    const box = $("pinBox");
    const wrap = $("pinChips");
    const items = [];
    for (const [code, grp] of Object.entries(state.lockedGroups || {})) {
      if (!code || !grp) continue;
      items.push(
        `<button type="button" class="pill pill-btn pill-blue mono" data-unlock-group="${escapeHtml(code)}" title="Bỏ khóa nhóm ${escapeHtml(grp)} cho ${escapeHtml(code)}">🔒 ${escapeHtml(code)}: ${escapeHtml(grp)} ×</button>`
      );
    }
    for (const code of state.forceIncludeCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-amber" data-unforce-include-code="${escapeHtml(code)}" title="Bỏ ép môn ${escapeHtml(code)} vào danh sách nghiệm">Đang ép vào nghiệm: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.pinnedCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-emerald" data-unpin="${escapeHtml(code)}">Ghim: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.excludedCodes) {
      const isD1 = isKnownD1CourseCode(code);
      items.push(
        isD1
          ? `<button type="button" class="pill pill-btn pill-crimson is-drop-d1-chip" data-unexclude="${escapeHtml(code)}" title="Bấm để khôi phục môn Đợt 1 ${escapeHtml(code)} vào lịch">Hủy Đ1: ${escapeHtml(code)} ×</button>`
          : `<button type="button" class="pill pill-btn pill-crimson" data-unexclude="${escapeHtml(code)}">Bỏ: ${escapeHtml(code)} ×</button>`
      );
    }
    box.hidden = items.length === 0;
    wrap.innerHTML = items.join("");
  }

  function unforceIncludeCourse(rawCode) {
    const code = String(rawCode || "").trim().toUpperCase();
    if (!code) return;
    captureEditStabilityAnchor({ excludeCodes: [code] });
    state.forceIncludeCodes.delete(code);
    state.pinnedCodes.delete(code);
    delete state.lockedGroups[code];
    resetVariantState();
    sfx()?.playPop("out");
    renderPinChips();
    showToast(`Đã bỏ ép ${code} khỏi danh sách nghiệm`);
    runSolve();
  }

  /* ---- D2 Checklist Storage ---- */
  function stepStorageKey(plan) {
    const dot = state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || "HK";
    if (plan.repair) return `hcmut_d2_checks::${dot}::repair::${plan.selection_id}`;
    const varIdx = Number(plan?.variant_index || 1);
    return `hcmut_d2_checks::${dot}::${plan.cluster_id}::v${varIdx}`;
  }

  function readStepChecks(plan) {
    try {
      const raw = localStorage.getItem(stepStorageKey(plan));
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
    } catch {
      return {};
    }
  }

  function writeStepChecks(plan, map) {
    try {
      localStorage.setItem(stepStorageKey(plan), JSON.stringify(map));
    } catch {
      // Ignore storage errors.
    }
  }

  function computeStudentInitials(fullName) {
    const parts = String(fullName || "")
      .trim()
      .split(/\s+/)
      .filter(Boolean);
    if (!parts.length) return "BK";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    const lastTwo = parts.slice(-2);
    return (lastTwo[0][0] + lastTwo[1][0]).toUpperCase();
  }

  function updateHeaderStudentGreeting() {
    const greetingEl = $("headerStudentGreeting");
    const nameEl = $("headerStudentName");
    const avatarEl = $("profileAvatar");
    const isLanding = !state.hasWorkspace || !state.result;
    const isScanning = state.scanScreenMode !== "hidden";
    const cleanName = String(state.studentName || "").trim();
    if (avatarEl) {
      avatarEl.textContent = computeStudentInitials(cleanName);
    }
    if (!greetingEl || !nameEl) return;
    nameEl.textContent = cleanName;
    greetingEl.hidden = isLanding || isScanning || !cleanName;
    greetingEl.title = cleanName ? `Xin chào, ${cleanName}` : "";
  }

  function applyRailCollapsedState(persist = false) {
    const collapsed = Boolean(state.railCollapsed);
    document.body.classList.toggle("is-rail-collapsed", collapsed);
    const btn = $("btnToggleSidebar");
    if (btn) {
      btn.setAttribute("aria-pressed", String(collapsed));
      btn.classList.toggle("is-active", collapsed);
      btn.title = collapsed ? "Mở lại cột phương án (B)" : "Thu gọn cột phương án (B)";
    }
    if (persist) {
      try {
        localStorage.setItem("bkplan_rail_collapsed", collapsed ? "1" : "0");
      } catch {
        // Ignore storage errors.
      }
    }
  }

  try {
    state.railCollapsed = localStorage.getItem("bkplan_rail_collapsed") === "1";
  } catch {
    state.railCollapsed = false;
  }


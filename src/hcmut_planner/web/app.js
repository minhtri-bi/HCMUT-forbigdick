/* HCMUT DKMH Planner — Local Interactive Workbench Client */

(() => {
  const CSRF = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

  const PERIOD_TIMES = {
    1: ["06:00", "06:50"],
    2: ["07:00", "07:50"],
    3: ["08:00", "08:50"],
    4: ["09:00", "09:50"],
    5: ["10:00", "10:50"],
    6: ["11:00", "11:50"],
    7: ["12:00", "12:50"],
    8: ["13:00", "13:50"],
    9: ["14:00", "14:50"],
    10: ["15:00", "15:50"],
    11: ["16:00", "16:50"],
    12: ["17:00", "17:50"],
    13: ["18:00", "18:50"],
    14: ["19:00", "19:50"],
  };

  const ADV_CHECKBOX_IDS = [
    "chkPreferRetake",
    "chkExcludeFull",
    "chkAssumePassed",
    "chkEnforceTctl",
    "chkExcludeUnmetKn",
    "chkExcludePolSkip",
    "chkForbidSwitch",
  ];

  const state = {
    hasWorkspace: false,
    hasCache: false,
    workspaceMeta: null,
    filter: null,
    result: null,
    activeTab: "clusters",
    creditFilter: "ALL",
    clusterQuery: "",
    candidateRoleFilter: "all",
    candidateQuery: "",
    excludedQuery: "",
    selectedRank: 1,
    pinnedCodes: new Set(),
    excludedCodes: new Set(),
    loginMode: "credentials",
    scanPollTimer: null,
    isSolving: false,
    modalTrigger: null,
    activeModal: null,
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function foldVi(str) {
    return String(str ?? "")
      .toLowerCase()
      .replaceAll("đ", "d")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "");
  }

  /* ---- Toast Notifications ---- */
  function showToast(message, type = "info") {
    const region = $("toastRegion");
    if (!region) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type === "error" ? "is-error" : ""}`;
    toast.innerHTML = `<span>${escapeHtml(message)}</span><button type="button" class="toast-close" aria-label="Đóng thông báo">×</button>`;
    toast.querySelector(".toast-close")?.addEventListener("click", () => toast.remove());
    region.appendChild(toast);
    if (type !== "error") {
      setTimeout(() => {
        if (toast.isConnected) toast.remove();
      }, 3200);
    }
  }

  /* ---- URL Hash State Sync ---- */
  function syncUrlHash() {
    if (!state.hasWorkspace) return;
    const params = new URLSearchParams();
    if (state.activeTab !== "clusters") params.set("tab", state.activeTab);
    if (state.selectedRank > 1) params.set("rank", String(state.selectedRank));
    if (state.creditFilter !== "ALL") params.set("tc", state.creditFilter);
    if (state.clusterQuery.trim()) params.set("q", state.clusterQuery.trim());
    const nextHash = params.toString() ? `#${params.toString()}` : "#";
    const curHash = window.location.hash || "#";
    if (curHash !== nextHash) {
      history.replaceState(null, "", nextHash === "#" ? window.location.pathname + window.location.search : nextHash);
    }
  }

  function applyHashToState() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) return;
    const params = new URLSearchParams(raw);
    const tab = params.get("tab");
    if (tab && ["clusters", "schedule", "audit"].includes(tab)) {
      state.activeTab = tab;
    } else {
      state.activeTab = "clusters";
    }
    const rank = Number(params.get("rank") || "1");
    if (Number.isFinite(rank) && rank >= 1) {
      state.selectedRank = rank;
    }
    const tc = params.get("tc");
    state.creditFilter = tc || "ALL";
    const q = params.get("q") || "";
    state.clusterQuery = q;
    if ($("inpClusterSearch")) $("inpClusterSearch").value = q;
  }

  /* ---- API Helpers ---- */
  async function apiGet(url) {
    const res = await fetch(url, { cache: "no-store" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function apiPost(url, payload) {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": CSRF,
      },
      body: JSON.stringify(payload),
    });
    const contentType = res.headers.get("content-type") || "";
    if (contentType.includes("text/csv")) {
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return { blob: await res.blob(), disposition: res.headers.get("content-disposition") || "" };
    }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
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
    showToast(`Đã tải xuống tệp ${fname}`);
  }

  /* ---- Form <-> State Synchronization & Presets ---- */
  function updateAdvancedCount() {
    const count = ADV_CHECKBOX_IDS.filter((id) => $(id)?.checked).length;
    $("advActiveCount").textContent = `${count}/${ADV_CHECKBOX_IDS.length} bật`;
  }

  function updatePresetHighlight() {
    const cur = readFilterFromForm();
    document.querySelectorAll(".preset-btn").forEach((btn) => {
      const p = btn.dataset.preset;
      let match = false;
      if (p === "data_retake") {
        match =
          cur.focus_track === "data" &&
          cur.min_credits === 14 &&
          cur.max_credits === 18 &&
          cur.max_workload === 3 &&
          cur.allow_retake &&
          cur.prefer_retake_over_hard_specialty &&
          cur.allow_d1_edits &&
          cur.max_d1_edits === 2 &&
          !cur.excluded_codes.includes("MT1005");
      } else if (p === "data_no_gt2") {
        match =
          cur.focus_track === "data" &&
          cur.max_credits === 17 &&
          cur.excluded_codes.includes("MT1005");
      } else if (p === "keep_d1") {
        match = !cur.allow_d1_edits || cur.max_d1_edits === 0;
      }
      btn.classList.toggle("is-active", match);
    });
  }

  function updateDirtyIndicator() {
    updateAdvancedCount();
    updatePresetHighlight();
    if (!state.filter) {
      $("dirtyHint").hidden = true;
      return;
    }
    const cur = readFilterFromForm();
    const keys = [
      "focus_track",
      "min_credits",
      "max_credits",
      "max_workload",
      "max_d1_edits",
      "min_gap_periods",
      "exclude_projects",
      "allow_retake",
      "prefer_retake_over_hard_specialty",
      "allow_d1_edits",
      "exclude_full",
      "assume_current_term_passed",
      "enforce_tctl_gate",
      "exclude_unmet_kn_specialty",
      "exclude_political_skip",
      "forbid_same_day_switch",
    ];
    let dirty = keys.some((k) => cur[k] !== state.filter[k]);
    if (!dirty) {
      const p1 = (cur.allowed_prefixes || []).join(",");
      const p2 = (state.filter.allowed_prefixes || []).join(",");
      const pin1 = cur.pinned_codes.slice().sort().join(",");
      const pin2 = (state.filter.pinned_codes || []).slice().sort().join(",");
      const exc1 = cur.excluded_codes.slice().sort().join(",");
      const exc2 = (state.filter.excluded_codes || []).slice().sort().join(",");
      dirty = p1 !== p2 || pin1 !== pin2 || exc1 !== exc2;
    }
    $("dirtyHint").hidden = !dirty;
  }

  function applyFilterToForm(flt) {
    if (!flt) return;
    $("selFocus").value = flt.focus_track || "data";
    $("inpMinTc").value = flt.min_credits ?? 14;
    $("inpMaxTc").value = flt.max_credits ?? 18;
    $("inpPrefixes").value = (flt.allowed_prefixes || ["A"]).join(",");
    $("selMaxWorkload").value = String(flt.max_workload ?? 3);
    $("inpMaxD1Edits").value = flt.max_d1_edits ?? 2;
    $("inpMinGap").value = flt.min_gap_periods ?? 2;
    $("chkExcludeProjects").checked = Boolean(flt.exclude_projects);
    $("chkAllowRetake").checked = Boolean(flt.allow_retake);
    $("chkPreferRetake").checked = Boolean(flt.prefer_retake_over_hard_specialty);
    $("chkAllowD1Edits").checked = Boolean(flt.allow_d1_edits);
    $("chkExcludeFull").checked = Boolean(flt.exclude_full);
    $("chkAssumePassed").checked = Boolean(flt.assume_current_term_passed);
    $("chkEnforceTctl").checked = Boolean(flt.enforce_tctl_gate);
    $("chkExcludeUnmetKn").checked = Boolean(flt.exclude_unmet_kn_specialty);
    $("chkExcludePolSkip").checked = Boolean(flt.exclude_political_skip);
    $("chkForbidSwitch").checked = Boolean(flt.forbid_same_day_switch);
    state.pinnedCodes = new Set(flt.pinned_codes || []);
    state.excludedCodes = new Set(flt.excluded_codes || []);
    renderPinChips();
    updateDirtyIndicator();
  }

  function readFilterFromForm() {
    const prefixes = $("inpPrefixes")
      .value.split(",")
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    return {
      focus_track: $("selFocus").value,
      min_credits: Number($("inpMinTc").value) || 14,
      max_credits: Number($("inpMaxTc").value) || 18,
      allowed_prefixes: prefixes.length ? prefixes : ["A"],
      max_workload: Number($("selMaxWorkload").value) || 3,
      max_d1_edits: Number($("inpMaxD1Edits").value) || 0,
      min_gap_periods: Number($("inpMinGap").value) || 2,
      exclude_projects: $("chkExcludeProjects").checked,
      allow_retake: $("chkAllowRetake").checked,
      prefer_retake_over_hard_specialty: $("chkPreferRetake").checked,
      allow_d1_edits: $("chkAllowD1Edits").checked,
      exclude_full: $("chkExcludeFull").checked,
      assume_current_term_passed: $("chkAssumePassed").checked,
      enforce_tctl_gate: $("chkEnforceTctl").checked,
      exclude_unmet_kn_specialty: $("chkExcludeUnmetKn").checked,
      exclude_political_skip: $("chkExcludePolSkip").checked,
      forbid_same_day_switch: $("chkForbidSwitch").checked,
      pinned_codes: Array.from(state.pinnedCodes),
      excluded_codes: Array.from(state.excludedCodes),
      max_clusters: 60,
      time_limit_seconds: 8.0,
    };
  }

  function renderPinChips() {
    const box = $("pinBox");
    const wrap = $("pinChips");
    const items = [];
    for (const code of state.pinnedCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-teal" data-unpin="${escapeHtml(code)}">Ghim: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.excludedCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-crimson" data-unexclude="${escapeHtml(code)}">Loại: ${escapeHtml(code)} ×</button>`
      );
    }
    box.hidden = items.length === 0;
    wrap.innerHTML = items.join("");
  }

  function applyStrategyPreset(presetId) {
    const pref = state.workspaceMeta?.detected_prefix || "A";
    const base = {
      ...readFilterFromForm(),
      allowed_prefixes: [pref],
      exclude_projects: true,
      exclude_full: true,
      assume_current_term_passed: true,
      enforce_tctl_gate: true,
      exclude_unmet_kn_specialty: true,
      exclude_political_skip: true,
    };
    if (presetId === "data_retake") {
      Object.assign(base, {
        focus_track: "data",
        min_credits: 14,
        max_credits: 18,
        max_workload: 3,
        allow_retake: true,
        prefer_retake_over_hard_specialty: true,
        allow_d1_edits: true,
        max_d1_edits: 2,
        excluded_codes: base.excluded_codes.filter((c) => c !== "MT1005"),
      });
      showToast("Áp dụng mẫu: Trọng tâm Data + Học cải thiện (14–18 TC)");
    } else if (presetId === "data_no_gt2") {
      const nextExcluded = new Set(base.excluded_codes);
      nextExcluded.add("MT1005");
      Object.assign(base, {
        focus_track: "data",
        min_credits: 14,
        max_credits: 17,
        max_workload: 3,
        allow_retake: true,
        prefer_retake_over_hard_specialty: true,
        allow_d1_edits: true,
        max_d1_edits: 2,
        excluded_codes: Array.from(nextExcluded),
      });
      showToast("Áp dụng mẫu: Trọng tâm Data không Giải tích 2 (14–17 TC)");
    } else if (presetId === "keep_d1") {
      Object.assign(base, {
        allow_d1_edits: false,
        max_d1_edits: 0,
      });
      showToast("Áp dụng mẫu: Giữ nguyên toàn bộ nhóm lớp Đợt 1");
    }
    applyFilterToForm(base);
    runSolve();
  }

  /* ---- D2 Safe Checklist Persistence ---- */
  function stepStorageKey(plan) {
    const dot = state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || "HK";
    return `hcmut_d2_checks::${dot}::${plan.cluster_id}`;
  }

  function readStepChecks(plan) {
    try {
      const raw = localStorage.getItem(stepStorageKey(plan));
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function writeStepChecks(plan, map) {
    try {
      localStorage.setItem(stepStorageKey(plan), JSON.stringify(map));
    } catch {
      // Ignore storage quota errors in restricted mode.
    }
  }

  /* ---- Render Main App ---- */
  function renderApp() {
    $("btnLoadCache").hidden = !state.hasCache;
    $("btnLandingCache").hidden = !state.hasCache;
    $("btnExportAllCsv").disabled = !(state.result && state.result.clusters?.length);

    if (!state.hasWorkspace || !state.result) {
      $("landingView").hidden = false;
      $("workbenchView").hidden = true;
      return;
    }

    $("landingView").hidden = true;
    $("workbenchView").hidden = false;

    const meta = state.workspaceMeta;
    const res = state.result;
    const st = res.standing;

    if (meta) {
      $("headerProgram").textContent = `${meta.dot_dk_name || meta.term} · ${meta.program_name || "HCMUT"}`;
      const audit = meta.scan_audit;
      if (audit && audit.allowed_requests > 0) {
        $("roBadgeText").textContent = `Chỉ đọc · ${audit.allowed_requests} đọc / ${audit.blocked_requests} chặn`;
      } else {
        $("roBadgeText").textContent = "100% Chỉ đọc";
      }
    }

    // Academic Passport
    $("standingYearBadge").textContent = st.year_level;
    if (st.gpa_4 != null) {
      $("metricGpa").hidden = false;
      $("metricGpa").textContent = `GPA ${st.gpa_4.toFixed(2)}`;
    } else {
      $("metricGpa").hidden = true;
    }
    $("metricEarned").textContent = `${st.earned_credits} TC`;
    $("metricActive").textContent = `+${st.active_credits} TC`;
    $("metricProjected").textContent = `${st.projected_tctl} TC`;
    $("metricD1").textContent = `${res.summary.d1_count} môn · ${res.summary.d1_credits} TC`;

    $("standingGates").innerHTML = [
      st.unlocks_3xxx
        ? `<span class="pill pill-teal">Mở 3xxx (≥55 TC)</span>`
        : `<span class="pill pill-amber">Khóa 3xxx (&lt;55 TC)</span>`,
      st.unlocks_4xxx
        ? `<span class="pill pill-teal">Mở 4xxx (≥85 TC)</span>`
        : `<span class="pill pill-neutral">Chưa mở 4xxx (&lt;85 TC)</span>`,
    ].join("");

    const d1El = $("d1CourseList");
    if (res.d1_courses && res.d1_courses.length) {
      $("d1Details").hidden = false;
      d1El.innerHTML = res.d1_courses
        .map(
          (c) =>
            `<li><span>${escapeHtml(c.name)} <strong class="mono">(${escapeHtml(c.code)})</strong></span><span class="mono">${escapeHtml(c.group)} · ${c.credits}TC</span></li>`
        )
        .join("");
    } else {
      $("d1Details").hidden = true;
    }

    // Status & counts
    $("countClusters").textContent = String(res.clusters.length);
    $("countCandidates").textContent = String(res.candidates.length);
    $("solveTermTag").textContent = `${res.status} · ${res.summary.dot_dk_name || res.summary.term} · ${res.summary.eligible_count} môn khả thi`;

    // Smart Error / Infeasible Recovery Card
    renderRecoveryBanner(res);

    // Ensure selectedRank points to an existing cluster
    if (res.clusters.length && !res.clusters.some((c) => c.rank === state.selectedRank)) {
      state.selectedRank = res.clusters[0].rank;
    }

    renderCreditChips();
    renderActiveFilterBar();
    renderClusters();
    renderSelectedPlan();
    renderAuditTab();
    updateDirtyIndicator();

    // Apply active tab DOM sync cleanly
    document.querySelectorAll(".tab").forEach((btn) => {
      const on = btn.dataset.tab === state.activeTab;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    $("paneClusters").hidden = state.activeTab !== "clusters";
    $("paneSchedule").hidden = state.activeTab !== "schedule";
    $("paneAudit").hidden = state.activeTab !== "audit";

    syncUrlHash();
  }

  function renderRecoveryBanner(res) {
    const errBox = $("solveErrorBanner");
    if (res.pin_errors && res.pin_errors.length) {
      errBox.hidden = false;
      errBox.innerHTML = `
        <div><strong>Môn đang ghim không khả thi:</strong> ${escapeHtml(res.pin_errors.join(" ; "))}</div>
        <div class="recovery-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-recover="clearpins">Bỏ hết môn ghim &amp; giải lại</button>
          <button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Khôi phục mặc định</button>
        </div>`;
      return;
    }
    if (!res.clusters.length) {
      errBox.hidden = false;
      errBox.innerHTML = `
        <div><strong>Không tìm thấy lịch thỏa mãn với ràng buộc hiện tại.</strong> Chọn nhanh một hướng nới lỏng bên dưới để CP-SAT tìm nghiệm khả thi:</div>
        <div class="recovery-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-recover="workload4">Nới độ nặng lên 4/5</button>
          <button type="button" class="btn btn-secondary btn-sm" data-recover="d1edits3">Cho đổi Đ1 tối đa 3 lớp</button>
          <button type="button" class="btn btn-secondary btn-sm" data-recover="notctl">Tạm tắt cổng TCTL</button>
          <button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Khôi phục mặc định</button>
        </div>`;
      return;
    }
    errBox.hidden = true;
  }

  function renderCreditChips() {
    const counts = state.result?.summary?.credit_counts || {};
    const total = state.result?.clusters?.length || 0;
    const chips = [
      `<button type="button" class="credit-chip ${state.creditFilter === "ALL" ? "is-active" : ""}" data-tc="ALL">Tất cả (${total})</button>`,
    ];
    const ordered = Object.entries(counts).sort((a, b) => Number(b[0]) - Number(a[0]));
    for (const [tc, cnt] of ordered) {
      chips.push(
        `<button type="button" class="credit-chip ${state.creditFilter === tc ? "is-active" : ""}" data-tc="${tc}">${tc} TC (${cnt})</button>`
      );
    }
    $("creditFilterChips").innerHTML = chips.join("");
  }

  function getFilteredClusters() {
    const clusters = state.result?.clusters || [];
    const q = foldVi(state.clusterQuery);
    return clusters.filter((cl) => {
      if (state.creditFilter !== "ALL" && String(cl.total_credits) !== state.creditFilter) {
        return false;
      }
      if (!q) return true;
      const hay = foldVi(
        cl.added_courses.map((c) => `${c.code} ${c.name} ${c.group}`).join(" ") + " " + cl.specialty
      );
      return hay.includes(q);
    });
  }

  function renderActiveFilterBar() {
    const bar = $("activeFilterBar");
    const total = state.result?.clusters?.length || 0;
    const shown = getFilteredClusters().length;
    const chips = [];
    if (state.creditFilter !== "ALL") {
      chips.push(
        `<button type="button" class="pill pill-btn pill-neutral" data-clear-filter="tc">Tổng: ${escapeHtml(state.creditFilter)} TC ×</button>`
      );
    }
    if (state.clusterQuery.trim()) {
      chips.push(
        `<button type="button" class="pill pill-btn pill-neutral" data-clear-filter="query">Từ khóa: "${escapeHtml(state.clusterQuery.trim())}" ×</button>`
      );
    }
    for (const code of state.pinnedCodes) {
      chips.push(
        `<button type="button" class="pill pill-btn pill-teal" data-unpin="${escapeHtml(code)}">Ghim: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.excludedCodes) {
      chips.push(
        `<button type="button" class="pill pill-btn pill-crimson" data-unexclude="${escapeHtml(code)}">Loại: ${escapeHtml(code)} ×</button>`
      );
    }

    if (!chips.length) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;
    bar.innerHTML = `
      <div class="active-filter-chips">
        <span class="muted">Đang lọc (${shown}/${total} cụm):</span>
        ${chips.join("")}
      </div>
      <button type="button" class="link-btn" id="btnClearViewFilters">Xóa lọc hiển thị</button>`;
  }

  /* ---- Build Inline 5-Day Mini Occupancy Sparkbar ---- */
  function buildWeekSparkHtml(daySchedule) {
    const days = [2, 3, 4, 5, 6];
    if (daySchedule && daySchedule["7"]) days.push(7);
    return `<div class="week-spark" title="Phân bố tiết học Thứ 2 đến Thứ ${days[days.length - 1]}">` +
      days
        .map((d) => {
          const items = daySchedule?.[String(d)] || [];
          const segs = items
            .map((it) => {
              const s = Math.max(1, Number(it.start || 1));
              const e = Math.min(12, Math.max(s, Number(it.end || s)));
              const left = ((s - 1) / 12) * 100;
              const width = Math.max(8, ((e - s + 1) / 12) * 100);
              return `<span class="spark-seg slot-${escapeHtml(it.role)}" style="left:${left.toFixed(1)}%;width:${width.toFixed(1)}%"></span>`;
            })
            .join("");
          return `<span class="spark-day mono"><span>T${d}</span><span class="spark-track">${segs}</span></span>`;
        })
        .join("") +
      `</div>`;
  }

  function renderClusters() {
    const listEl = $("clusterList");
    const filtered = getFilteredClusters();

    if (!filtered.length) {
      const hasClientFilter = state.creditFilter !== "ALL" || Boolean(state.clusterQuery.trim());
      listEl.innerHTML = hasClientFilter
        ? `<div class="empty-state"><p>Không có cụm môn nào khớp điều kiện tìm kiếm hiện tại.</p><button type="button" class="btn btn-secondary btn-sm" id="btnEmptyResetView">Xóa tìm kiếm &amp; bộ lọc tín chỉ</button></div>`
        : `<div class="empty-state"><p>Chưa có phương án khả thi với cấu hình CP-SAT hiện tại.</p></div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map((cl) => {
        const isSel = cl.rank === state.selectedRank;
        const knBadge = cl.kn_warnings.length
          ? `<span class="pill pill-amber" title="${escapeHtml(cl.kn_warnings.join("; "))}">${cl.kn_warnings.length} KN mềm</span>`
          : "";
        const retakeBadge = cl.has_retake
          ? `<span class="pill pill-indigo">Cải thiện (${escapeHtml(cl.retake_codes.join(", "))})</span>`
          : "";
        const tightBadge = cl.tight_warnings.length
          ? `<span class="pill pill-amber" title="${escapeHtml(cl.tight_warnings.join("; "))}">Sát chỗ</span>`
          : "";

        const editsText = cl.d1_edits.length
          ? `Đổi ${cl.d1_edits_count} Đ1: ${cl.d1_edits.map((e) => `${e.code} (${e.from}→${e.to})`).join(", ")}`
          : "Giữ 100% Đ1";

        const courseRows = cl.added_courses
          .map((c) => {
            const dotCls = c.is_retake ? "is-retake" : c.focus_score >= 2 ? "is-focus" : "is-light";
            const roleLabel = c.is_retake ? "Cải thiện" : c.focus_score >= 2 ? "Trọng tâm" : "Hỗ trợ";
            return `
              <div class="course-line">
                <div class="course-line-main">
                  <span class="role-dot ${dotCls}" aria-hidden="true"></span>
                  <span class="course-name">${escapeHtml(c.name)}</span>
                  <span class="course-code-tag mono">${escapeHtml(c.code)} · ${c.credits} TC · ${escapeHtml(c.group)}</span>
                </div>
                <div class="course-meta-right mono">
                  <span>${roleLabel}</span>
                  <span>·</span>
                  <span>Nặng ${c.workload}/5</span>
                  <span>·</span>
                  <span class="${c.tight ? "pill pill-amber" : ""}">${escapeHtml(c.seats)}</span>
                </div>
              </div>`;
          })
          .join("");

        return `
          <article class="cluster-card ${isSel ? "is-selected" : ""}" data-select-rank="${cl.rank}">
            <div class="cluster-top">
              <div class="cluster-title-group">
                <span class="rank-tag mono">#${String(cl.rank).padStart(2, "0")} · ${cl.total_credits} TC</span>
                <span class="spec-label">${escapeHtml(cl.specialty)}</span>
                ${retakeBadge}
                ${knBadge}
                ${tightBadge}
              </div>
              <div class="cluster-actions">
                <button type="button" class="btn btn-secondary btn-sm" data-export-rank="${cl.rank}">CSV</button>
                <button type="button" class="btn ${isSel ? "btn-primary" : "btn-dark"} btn-sm" data-inspect-rank="${cl.rank}">
                  Xem lịch &amp; Đ2
                </button>
              </div>
            </div>
            <div class="cluster-courses">${courseRows}</div>
            <div class="cluster-foot">
              <div class="foot-left">
                ${buildWeekSparkHtml(cl.day_schedule)}
                <span>${escapeHtml(editsText)}</span>
              </div>
              <span class="mono">Chờ ${cl.idle_periods} tiết · Chuyển CS ${cl.campus_switches} · Max ${cl.max_workload}/5</span>
            </div>
          </article>`;
      })
      .join("");
  }

  function renderSelectedPlan() {
    const clusters = state.result?.clusters || [];
    const plan = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!plan) {
      $("selectedPlanHeader").innerHTML = `<div class="muted">Chưa có phương án nào để hiển thị.</div>`;
      $("stepsTableBody").innerHTML = "";
      $("timetableGrid").innerHTML = "";
      $("lunchAlerts").innerHTML = "";
      $("stepProgressBadge").hidden = true;
      $("btnResetChecks").hidden = true;
      return;
    }

    const idx = clusters.findIndex((c) => c.rank === plan.rank);
    const hasPrev = idx > 0;
    const hasNext = idx >= 0 && idx < clusters.length - 1;

    $("selectedPlanHeader").innerHTML = `
      <div>
        <div class="cluster-title-group" style="margin-bottom:6px">
          <div class="plan-stepper">
            <button type="button" class="icon-btn" id="btnPrevPlan" ${hasPrev ? "" : "disabled"} aria-label="Phương án trước" title="Phương án trước ([)">←</button>
            <span class="mono" style="padding:0 6px;font-weight:600;font-size:12.5px">#${plan.rank} / ${clusters.length}</span>
            <button type="button" class="icon-btn" id="btnNextPlan" ${hasNext ? "" : "disabled"} aria-label="Phương án tiếp" title="Phương án tiếp (])">→</button>
          </div>
          <span class="pill pill-ink mono">${plan.total_credits} TC</span>
          <span class="pill pill-neutral">${escapeHtml(plan.specialty)}</span>
          <span class="pill pill-neutral mono">Đổi Đ1: ${plan.d1_edits_count}</span>
          <span class="pill pill-neutral mono">Chờ: ${plan.idle_periods} tiết</span>
          <span class="pill ${plan.kn_warnings.length ? "pill-amber" : "pill-teal"}">${plan.kn_warnings.length ? `${plan.kn_warnings.length} KN mềm` : "0 KN sạch"}</span>
        </div>
        <div class="muted">${escapeHtml(plan.added_courses.map((c) => `${c.name} (${c.code}, ${c.credits}TC, ${c.group})`).join(" + "))}</div>
      </div>
      <div class="cluster-actions">
        <button type="button" class="btn btn-secondary btn-sm" id="btnBackClusters">← Cụm môn</button>
      </div>`;

    $("btnBackClusters")?.addEventListener("click", () => switchTab("clusters"));
    $("btnPrevPlan")?.addEventListener("click", () => stepSelectedPlan(-1));
    $("btnNextPlan")?.addEventListener("click", () => stepSelectedPlan(1));

    // Alerts
    const alerts = [];
    for (const tip of plan.lunch_tips || []) {
      alerts.push(`<div class="alert alert-amber"><strong>Lưu ý giờ ăn trưa:</strong> ${escapeHtml(tip)}</div>`);
    }
    if (plan.kn_warnings && plan.kn_warnings.length) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Cảnh báo khuyến nghị (KN mềm):</strong> ${escapeHtml(plan.kn_warnings.join(" ; "))}</div>`
      );
    }
    $("lunchAlerts").innerHTML = alerts.join("");

    // Interactive Safe D2 Registration Checklist
    const checksMap = readStepChecks(plan);
    const actionableSteps = plan.steps.filter((s) => String(s.step).startsWith("Bước"));
    const updateStepBadge = (curMap) => {
      const doneCount = actionableSteps.filter((s, i) => Boolean(curMap[`${s.code}__${i}`])).length;
      if (actionableSteps.length) {
        $("stepProgressBadge").hidden = false;
        $("stepProgressBadge").textContent = `Đã xong ${doneCount}/${actionableSteps.length}`;
        $("btnResetChecks").hidden = doneCount === 0;
      } else {
        $("stepProgressBadge").hidden = true;
        $("btnResetChecks").hidden = true;
      }
    };
    updateStepBadge(checksMap);

    let actionIndex = 0;
    $("stepsTableBody").innerHTML = plan.steps
      .map((st) => {
        const isActionable = String(st.step).startsWith("Bước");
        const stepKey = isActionable ? `${st.code}__${actionIndex++}` : null;
        const isDone = Boolean(stepKey && checksMap[stepKey]);
        const badgeCls =
          st.action === "ĐỔI NHÓM Đ1"
            ? "pill-amber"
            : st.action === "ĐĂNG KÝ MỚI Đ2"
            ? "pill-teal"
            : "pill-neutral";
        const transition =
          st.action === "ĐỔI NHÓM Đ1" ? `${st.from_group} → ${st.to_group}` : st.to_group;
        return `
          <tr class="${isDone ? "is-step-done" : ""}">
            <td class="col-check">
              ${
                stepKey
                  ? `<input type="checkbox" class="step-check" data-step-key="${escapeHtml(stepKey)}" ${isDone ? "checked" : ""} aria-label="Đánh dấu xong ${escapeHtml(st.step)} ${escapeHtml(st.code)}">`
                  : `<span class="muted">—</span>`
              }
            </td>
            <td class="mono"><strong>${escapeHtml(st.step)}</strong></td>
            <td><span class="pill ${badgeCls}">${escapeHtml(st.action)}</span></td>
            <td class="step-name-cell"><strong>${escapeHtml(st.name)}</strong> <span class="mono muted">(${escapeHtml(st.code)})</span></td>
            <td class="mono">${st.credits}</td>
            <td class="mono">${escapeHtml(transition)}</td>
            <td class="mono">${st.tight ? `<span class="pill pill-amber">${escapeHtml(st.seats)}</span>` : escapeHtml(st.seats)}</td>
            <td class="mono">${escapeHtml(st.schedule)}</td>
            <td>${escapeHtml(st.note)}</td>
          </tr>`;
      })
      .join("");

    // Bind checklist state per plan instance
    $("stepsTableBody").onchange = (e) => {
      const cb = e.target.closest("[data-step-key]");
      if (!cb) return;
      const cur = readStepChecks(plan);
      cur[cb.dataset.stepKey] = cb.checked;
      writeStepChecks(plan, cur);
      cb.closest("tr")?.classList.toggle("is-step-done", cb.checked);
      updateStepBadge(cur);
    };
    $("btnResetChecks").onclick = () => {
      writeStepChecks(plan, {});
      renderSelectedPlan();
      showToast("Đã đặt lại dấu checklist Đợt 2");
    };

    // Build True Merged Rowspan Weekly Timetable Grid
    renderMergedTimetable(plan);
  }

  function renderMergedTimetable(plan) {
    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"]) days.push(7);
    if (plan.day_schedule["8"]) days.push(8);

    const byDayStart = new Map();
    const byDayPeriod = new Map();
    let hasP1 = false;
    let maxEnd = 12;

    for (const [dStr, items] of Object.entries(plan.day_schedule || {})) {
      const d = Number(dStr);
      for (const it of items) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (s <= 1) hasP1 = true;
        if (e > maxEnd) maxEnd = Math.min(14, e);
        const sKey = `${d}_${s}`;
        if (!byDayStart.has(sKey)) byDayStart.set(sKey, []);
        byDayStart.get(sKey).push(it);
        for (let p = s; p <= e; p++) {
          const pKey = `${d}_${p}`;
          if (!byDayPeriod.has(pKey)) byDayPeriod.set(pKey, []);
          byDayPeriod.get(pKey).push(it);
        }
      }
    }

    const startP = hasP1 ? 1 : 2;
    const covered = new Set();

    const formatClock = (s, e) => {
      const t1 = PERIOD_TIMES[s]?.[0] || "";
      const t2 = PERIOD_TIMES[e]?.[1] || "";
      return t1 && t2 ? `${t1}–${t2}` : "";
    };

    const headerCells = days
      .map((d) => `<th>${d === 8 ? "Chủ nhật" : `Thứ ${d}`}</th>`)
      .join("");
    let rowsHtml = `<thead><tr><th class="col-period">Tiết</th>${headerCells}</tr></thead><tbody>`;

    for (let p = startP; p <= maxEnd; p++) {
      const clock = PERIOD_TIMES[p] ? `${PERIOD_TIMES[p][0]}–${PERIOD_TIMES[p][1]}` : "";
      rowsHtml += `<tr class="${p === 6 ? "is-lunch-after" : ""}"><td class="col-period mono">Tiết ${p}<span class="period-clock">${clock}</span></td>`;

      for (const d of days) {
        if (covered.has(`${d}_${p}`)) {
          continue;
        }
        const starters = byDayStart.get(`${d}_${p}`) || [];
        const allAtP = byDayPeriod.get(`${d}_${p}`) || [];

        if (starters.length === 1 && allAtP.length === 1) {
          const it = starters[0];
          const s = Number(it.start);
          const e = Math.min(maxEnd, Number(it.end));
          const span = Math.max(1, e - s + 1);

          // Check whether any overlapping period within [p+1..e] has another course/item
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
            const pLabel = s === e ? `T${s}` : `T${s}–${e}`;
            const timeLabel = formatClock(s, e);
            rowsHtml += `
              <td rowspan="${span}" class="${span > 1 ? "tt-cell-merged" : ""}">
                <div class="slot-block slot-${escapeHtml(it.role)}">
                  <div class="slot-top mono">
                    <span>${pLabel} (${timeLabel})</span>
                    <span>${escapeHtml(it.room || it.campus)}</span>
                  </div>
                  <div class="slot-title">${escapeHtml(it.name)}</div>
                  <div class="slot-sub mono">${escapeHtml(it.code)} · ${escapeHtml(it.group)} · ${escapeHtml(it.campus)}</div>
                </div>
              </td>`;
            continue;
          }
        }

        // Fallback for empty cell or rare overlapping start
        const cellHtml = allAtP
          .map(
            (it) => `
              <div class="slot-block slot-${escapeHtml(it.role)}">
                <div class="slot-top mono">
                  <span>T${it.start}–${it.end}</span>
                  <span>${escapeHtml(it.room || it.campus)}</span>
                </div>
                <div class="slot-title">${escapeHtml(it.name)}</div>
                <div class="slot-sub mono">${escapeHtml(it.code)} · ${escapeHtml(it.group)}</div>
              </div>`
          )
          .join("");
        rowsHtml += `<td>${cellHtml}</td>`;
      }
      rowsHtml += `</tr>`;
    }
    rowsHtml += `</tbody>`;
    $("timetableGrid").innerHTML = rowsHtml;
  }

  function renderAuditTab() {
    const res = state.result;
    if (!res) return;

    const conflicts = res.pairwise_conflicts || [];
    $("conflictsSection").hidden = conflicts.length === 0;
    const renderCf = (cf) => `
      <div class="conflict-card">
        <div class="conflict-pair">${escapeHtml(cf.name_a)} (${escapeHtml(cf.code_a)}) × ${escapeHtml(cf.name_b)} (${escapeHtml(cf.code_b)})</div>
        <div>${escapeHtml(cf.reason)}</div>
      </div>`;
    const primaryCfs = conflicts.slice(0, 6).map(renderCf).join("");
    const extraCfs =
      conflicts.length > 6
        ? `<details class="d1-details" style="grid-column:1/-1"><summary>Xem thêm ${conflicts.length - 6} cặp xung đột khác</summary><div class="conflict-grid" style="margin-top:8px">${conflicts.slice(6).map(renderCf).join("")}</div></details>`
        : "";
    $("conflictList").innerHTML = primaryCfs + extraCfs;

    // Candidate role filter chips sync
    document.querySelectorAll("[data-cand-role]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.candRole === state.candidateRoleFilter);
    });

    const qC = foldVi(state.candidateQuery);
    const cands = (res.candidates || []).filter((c) => {
      if (state.candidateRoleFilter === "focus" && c.focus_score < 2) return false;
      if (state.candidateRoleFilter === "retake" && !c.is_retake) return false;
      if (state.candidateRoleFilter === "pinned" && !state.pinnedCodes.has(c.code)) return false;
      if (!qC) return true;
      return foldVi(`${c.code} ${c.name} ${c.reason}`).includes(qC);
    });

    $("candidatesTableBody").innerHTML = cands.length
      ? cands
          .map((c) => {
            const isPinned = state.pinnedCodes.has(c.code);
            const secsHtml = c.open_sections
              .map(
                (s) =>
                  `<div class="mono" style="font-size:12px"><strong>${escapeHtml(s.group)}</strong> (${escapeHtml(s.seats)}): ${escapeHtml(s.slots)}</div>`
              )
              .join("");
            const roleBadges = [];
            if (c.is_retake) roleBadges.push(`<span class="pill pill-indigo">Cải thiện (${escapeHtml(c.retake_grade || "")})</span>`);
            if (c.focus_score >= 2) roleBadges.push(`<span class="pill pill-teal">Trọng tâm</span>`);
            if (c.specialty_groups.length) roleBadges.push(`<span class="pill pill-neutral">${escapeHtml(c.specialty_groups.join("/"))}</span>`);
            return `
              <tr>
                <td><strong>${escapeHtml(c.name)}</strong> <span class="mono muted">(${escapeHtml(c.code)})</span><div class="muted" style="font-size:12px">${escapeHtml(c.reason)}</div></td>
                <td class="mono">${c.credits}</td>
                <td><span class="pill ${c.workload >= 4 ? "pill-amber" : "pill-neutral"} mono">${c.workload}/5 ${escapeHtml(c.workload_label)}</span></td>
                <td><div class="chip-wrap">${roleBadges.join("") || '<span class="pill pill-neutral">Chung</span>'}</div></td>
                <td>${secsHtml}</td>
                <td>
                  <div class="cluster-actions">
                    <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" data-toggle-pin="${escapeHtml(c.code)}">${isPinned ? "Bỏ ghim" : "Ghim"}</button>
                    <button type="button" class="btn btn-ghost btn-sm" data-add-exclude="${escapeHtml(c.code)}">Loại</button>
                  </div>
                </td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="6" class="muted">Không có môn ứng viên nào khớp điều kiện lọc này.</td></tr>`;

    const qE = foldVi(state.excludedQuery);
    const excl = (res.excluded || []).filter((e) => {
      if (!qE) return true;
      return foldVi(`${e.code} ${e.name} ${e.reason}`).includes(qE);
    });
    $("excludedTableBody").innerHTML = excl
      .map(
        (e) => `
          <tr>
            <td class="mono"><strong>${escapeHtml(e.code)}</strong></td>
            <td>${escapeHtml(e.name)}</td>
            <td class="mono">${e.credits}</td>
            <td>${escapeHtml(e.reason)}</td>
          </tr>`
      )
      .join("");
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab").forEach((btn) => {
      const on = btn.dataset.tab === tabName;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    $("paneClusters").hidden = tabName !== "clusters";
    $("paneSchedule").hidden = tabName !== "schedule";
    $("paneAudit").hidden = tabName !== "audit";
    syncUrlHash();
  }

  function stepSelectedPlan(delta) {
    const clusters = state.result?.clusters || [];
    if (!clusters.length) return;
    const idx = clusters.findIndex((c) => c.rank === state.selectedRank);
    const nextIdx = Math.max(0, Math.min(clusters.length - 1, (idx < 0 ? 0 : idx) + delta));
    state.selectedRank = clusters[nextIdx].rank;
    renderClusters();
    renderSelectedPlan();
    syncUrlHash();
    if (state.activeTab === "clusters") {
      document.querySelector(`[data-select-rank="${state.selectedRank}"]`)?.scrollIntoView({
        block: "nearest",
      });
    }
  }

  /* ---- API Flows (Non-destructive Solving) ---- */
  async function refreshState() {
    const data = await apiGet("/api/state");
    state.hasWorkspace = data.has_workspace;
    state.hasCache = data.has_cache;
    state.workspaceMeta = data.workspace_meta;
    state.filter = data.filter;
    state.result = data.result;
    if (data.filter) applyFilterToForm(data.filter);
    applyHashToState();
    renderApp();
    if (data.scan && data.scan.status === "running") {
      showScanBanner(data.scan);
      startScanPolling();
    }
  }

  async function runSolve() {
    if (state.isSolving) return;
    state.isSolving = true;
    const btn = $("btnSolve");
    btn.disabled = true;
    btn.textContent = "Đang giải CP-SAT...";
    $("solvingPill").hidden = false;
    $("workspaceScroll").classList.add("is-busy");
    try {
      const flt = readFilterFromForm();
      const data = await apiPost("/api/solve", flt);
      state.filter = data.filter;
      state.result = data.result;
      state.creditFilter = "ALL";
      renderApp();
    } catch (err) {
      $("solveErrorBanner").hidden = false;
      $("solveErrorBanner").textContent = `Lỗi giải CP-SAT: ${err.message}`;
      showToast(`Lỗi giải CP-SAT: ${err.message}`, "error");
    } finally {
      state.isSolving = false;
      btn.disabled = false;
      btn.textContent = "Giải lại CP-SAT";
      $("solvingPill").hidden = true;
      $("workspaceScroll").classList.remove("is-busy");
    }
  }

  async function loadWorkspace(source) {
    try {
      const data = await apiPost("/api/workspace/load", { source });
      state.filter = data.filter;
      state.result = data.result;
      state.creditFilter = "ALL";
      state.clusterQuery = "";
      state.selectedRank = 1;
      await refreshState();
      switchTab("clusters");
      showToast(source === "demo" ? "Đã nạp dữ liệu mẫu offline" : "Đã nạp bản quét MyBK gần nhất");
    } catch (err) {
      showToast(`Không thể nạp dữ liệu: ${err.message}`, "error");
    }
  }

  function showScanBanner(scan) {
    const banner = $("scanBanner");
    banner.hidden = false;
    const isErr = scan.status === "error";
    banner.classList.toggle("is-error", isErr);
    $("scanSpinner").hidden = isErr || scan.status === "done";
    $("scanMessage").textContent = isErr ? `Lỗi quét MyBK: ${scan.error}` : scan.message || "Đang quét MyBK...";
    $("scanAuditMeta").textContent = `Chỉ đọc 100%: ${scan.allowed_requests || 0} cho phép · ${scan.blocked_requests || 0} bị chặn`;
    const pct = Math.max(0, Math.min(100, Number(scan.percent || 0)));
    $("scanProgressBar").style.width = `${pct}%`;
    $("scanPct").textContent = `${pct}%`;
  }

  function startScanPolling() {
    if (state.scanPollTimer) clearInterval(state.scanPollTimer);
    state.scanPollTimer = setInterval(async () => {
      try {
        const scan = await apiGet("/api/scan/status");
        showScanBanner(scan);
        if (scan.status === "done") {
          clearInterval(state.scanPollTimer);
          state.scanPollTimer = null;
          await refreshState();
          switchTab("clusters");
          showToast("Quét MyBK hoàn tất (100% chỉ đọc)");
          setTimeout(() => {
            $("scanBanner").hidden = true;
          }, 3500);
        } else if (scan.status === "error") {
          clearInterval(state.scanPollTimer);
          state.scanPollTimer = null;
        }
      } catch {
        clearInterval(state.scanPollTimer);
        state.scanPollTimer = null;
      }
    }, 800);
  }

  /* ---- Accessible Modal Engine (Focus Trap + Esc + Focus Return) ---- */
  function getFocusable(container) {
    return Array.from(
      container.querySelectorAll(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])'
      )
    ).filter((el) => el.offsetParent !== null);
  }

  function openModal(modalEl, triggerEl, initialFocusEl) {
    if (state.activeModal && state.activeModal !== modalEl) {
      closeModal(state.activeModal, false);
    }
    state.modalTrigger = triggerEl || document.activeElement;
    state.activeModal = modalEl;
    modalEl.hidden = false;
    const focusTarget = initialFocusEl || getFocusable(modalEl)[0];
    if (focusTarget) focusTarget.focus();
  }

  function closeModal(modalEl, restoreFocus = true) {
    if (!modalEl || modalEl.hidden) return;
    modalEl.hidden = true;
    if (modalEl === $("loginModal")) {
      $("inpMybkPass").value = "";
    }
    if (state.activeModal === modalEl) {
      state.activeModal = null;
    }
    if (restoreFocus && state.modalTrigger && typeof state.modalTrigger.focus === "function") {
      state.modalTrigger.focus();
      state.modalTrigger = null;
    }
  }

  function trapModalTab(e) {
    if (!state.activeModal || e.key !== "Tab") return;
    const focusables = getFocusable(state.activeModal);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  function setLoginMode(mode) {
    state.loginMode = mode;
    document.querySelectorAll(".mode-btn").forEach((b) => {
      const on = b.dataset.mode === mode;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $("credFields").hidden = mode !== "credentials";
    $("interactiveNote").hidden = mode !== "interactive";
  }

  /* ---- Global Keyboard Shortcuts ---- */
  document.addEventListener("keydown", (e) => {
    if (state.activeModal) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeModal(state.activeModal, true);
        return;
      }
      trapModalTab(e);
      return;
    }

    const active = document.activeElement;
    const isTyping =
      active &&
      (["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName) || active.isContentEditable);

    if (e.key === "Escape" && isTyping) {
      active.blur();
      return;
    }
    if (isTyping || e.ctrlKey || e.metaKey || e.altKey) return;

    if (e.key === "?" || (e.shiftKey && e.key === "/")) {
      e.preventDefault();
      openModal($("shortcutsModal"), $("btnShortcuts"), $("btnCloseShortcuts"));
      return;
    }

    if (!state.hasWorkspace) return;

    if (e.key === "/") {
      e.preventDefault();
      const targetSearch = state.activeTab === "audit" ? $("inpCandidateSearch") : $("inpClusterSearch");
      targetSearch?.focus();
    } else if (e.key === "1") {
      e.preventDefault();
      switchTab("clusters");
    } else if (e.key === "2") {
      e.preventDefault();
      switchTab("schedule");
    } else if (e.key === "3") {
      e.preventDefault();
      switchTab("audit");
    } else if ((e.key === "j" || e.key === "ArrowDown") && state.activeTab === "clusters") {
      e.preventDefault();
      const filtered = getFilteredClusters();
      if (!filtered.length) return;
      const idx = filtered.findIndex((c) => c.rank === state.selectedRank);
      const next = filtered[Math.min(filtered.length - 1, idx < 0 ? 0 : idx + 1)];
      state.selectedRank = next.rank;
      renderClusters();
      renderSelectedPlan();
      syncUrlHash();
      document.querySelector(`[data-select-rank="${next.rank}"]`)?.scrollIntoView({ block: "nearest" });
    } else if ((e.key === "k" || e.key === "ArrowUp") && state.activeTab === "clusters") {
      e.preventDefault();
      const filtered = getFilteredClusters();
      if (!filtered.length) return;
      const idx = filtered.findIndex((c) => c.rank === state.selectedRank);
      const prev = filtered[Math.max(0, idx < 0 ? 0 : idx - 1)];
      state.selectedRank = prev.rank;
      renderClusters();
      renderSelectedPlan();
      syncUrlHash();
      document.querySelector(`[data-select-rank="${prev.rank}"]`)?.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter" && state.activeTab === "clusters") {
      const onButton = active && active.closest("button, a");
      if (!onButton) {
        e.preventDefault();
        renderSelectedPlan();
        switchTab("schedule");
      }
    } else if (e.key === "[" && state.activeTab === "schedule") {
      e.preventDefault();
      stepSelectedPlan(-1);
    } else if (e.key === "]" && state.activeTab === "schedule") {
      e.preventDefault();
      stepSelectedPlan(1);
    }
  });

  window.addEventListener("hashchange", () => {
    if (!state.hasWorkspace) return;
    applyHashToState();
    renderApp();
  });

  /* ---- Event Bindings ---- */
  $("btnOpenLogin").addEventListener("click", (e) => {
    $("loginFormError").hidden = true;
    openModal(
      $("loginModal"),
      e.currentTarget,
      state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
    );
  });
  $("btnLandingLogin").addEventListener("click", (e) => {
    $("loginFormError").hidden = true;
    openModal(
      $("loginModal"),
      e.currentTarget,
      state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
    );
  });
  $("btnShortcuts").addEventListener("click", (e) => {
    openModal($("shortcutsModal"), e.currentTarget, $("btnCloseShortcuts"));
  });

  $("btnCloseModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("btnCancelModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("btnCloseShortcuts").addEventListener("click", () => closeModal($("shortcutsModal"), true));

  $("loginModal").addEventListener("click", (e) => {
    if (e.target === $("loginModal")) closeModal($("loginModal"), true);
  });
  $("shortcutsModal").addEventListener("click", (e) => {
    if (e.target === $("shortcutsModal")) closeModal($("shortcutsModal"), true);
  });

  document.querySelectorAll(".mode-btn").forEach((b) => {
    b.addEventListener("click", () => setLoginMode(b.dataset.mode));
  });

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("loginFormError");
    errEl.hidden = true;
    const payload = {
      mode: state.loginMode,
      username: $("inpMybkUser").value.trim(),
      password: $("inpMybkPass").value,
      headless: $("chkHeadless").checked,
      target_dot_hint: $("inpDotHint").value.trim(),
    };
    if (payload.mode === "credentials" && (!payload.username || !payload.password)) {
      errEl.hidden = false;
      errEl.textContent = "Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.";
      return;
    }
    try {
      await apiPost("/api/scan/start", payload);
      $("inpMybkPass").value = "";
      closeModal($("loginModal"), false);
      showScanBanner({
        status: "running",
        percent: 5,
        message: "Đang khởi chạy phiên quét MyBK chỉ đọc...",
        allowed_requests: 0,
        blocked_requests: 0,
      });
      startScanPolling();
    } catch (err) {
      errEl.hidden = false;
      errEl.textContent = err.message;
    }
  });

  $("btnLoadCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLoadDemo").addEventListener("click", () => loadWorkspace("demo"));
  $("btnLandingDemo").addEventListener("click", () => loadWorkspace("demo"));

  $("filterForm").addEventListener("input", updateDirtyIndicator);
  $("filterForm").addEventListener("change", updateDirtyIndicator);
  $("filterForm").addEventListener("submit", (e) => {
    e.preventDefault();
    runSolve();
  });

  document.querySelectorAll(".preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyStrategyPreset(btn.dataset.preset));
  });

  function resetToDefaultFilter() {
    const pref = state.workspaceMeta?.detected_prefix || "A";
    applyFilterToForm({
      focus_track: "data",
      min_credits: 14,
      max_credits: 18,
      allowed_prefixes: [pref],
      max_workload: 3,
      max_d1_edits: 2,
      min_gap_periods: 2,
      exclude_projects: true,
      allow_retake: true,
      prefer_retake_over_hard_specialty: true,
      allow_d1_edits: true,
      exclude_full: true,
      assume_current_term_passed: true,
      enforce_tctl_gate: true,
      exclude_unmet_kn_specialty: true,
      exclude_political_skip: true,
      forbid_same_day_switch: false,
      pinned_codes: [],
      excluded_codes: [],
    });
    runSolve();
  }

  $("btnResetFilters").addEventListener("click", resetToDefaultFilter);

  // Infeasible 1-click recovery actions
  $("solveErrorBanner").addEventListener("click", (e) => {
    const recBtn = e.target.closest("[data-recover]");
    if (!recBtn) return;
    const action = recBtn.dataset.recover;
    if (action === "reset") {
      resetToDefaultFilter();
      return;
    }
    const cur = readFilterFromForm();
    if (action === "workload4") cur.max_workload = 4;
    else if (action === "d1edits3") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = 3;
    } else if (action === "notctl") cur.enforce_tctl_gate = false;
    else if (action === "clearpins") cur.pinned_codes = [];
    applyFilterToForm(cur);
    runSolve();
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("creditFilterChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tc]");
    if (!btn) return;
    state.creditFilter = btn.dataset.tc;
    renderCreditChips();
    renderActiveFilterBar();
    renderClusters();
    syncUrlHash();
  });

  $("inpClusterSearch").addEventListener("input", (e) => {
    state.clusterQuery = e.target.value;
    renderActiveFilterBar();
    renderClusters();
    syncUrlHash();
  });

  $("activeFilterBar").addEventListener("click", (e) => {
    if (e.target.id === "btnClearViewFilters") {
      state.creditFilter = "ALL";
      state.clusterQuery = "";
      $("inpClusterSearch").value = "";
      renderCreditChips();
      renderActiveFilterBar();
      renderClusters();
      syncUrlHash();
      return;
    }
    const clr = e.target.closest("[data-clear-filter]");
    if (clr) {
      if (clr.dataset.clearFilter === "tc") state.creditFilter = "ALL";
      if (clr.dataset.clearFilter === "query") {
        state.clusterQuery = "";
        $("inpClusterSearch").value = "";
      }
      renderCreditChips();
      renderActiveFilterBar();
      renderClusters();
      syncUrlHash();
      return;
    }
    const unpin = e.target.closest("[data-unpin]");
    if (unpin) {
      state.pinnedCodes.delete(unpin.dataset.unpin);
      renderPinChips();
      runSolve();
      return;
    }
    const unex = e.target.closest("[data-unexclude]");
    if (unex) {
      state.excludedCodes.delete(unex.dataset.unexclude);
      renderPinChips();
      runSolve();
    }
  });

  $("clusterList").addEventListener("click", async (e) => {
    if (e.target.id === "btnEmptyResetView") {
      state.creditFilter = "ALL";
      state.clusterQuery = "";
      $("inpClusterSearch").value = "";
      renderCreditChips();
      renderActiveFilterBar();
      renderClusters();
      syncUrlHash();
      return;
    }
    const expBtn = e.target.closest("[data-export-rank]");
    if (expBtn) {
      const rank = Number(expBtn.dataset.exportRank);
      const { blob, disposition } = await apiPost("/api/export/plan.csv", { rank });
      downloadCsvBlob(blob, `hcmut_plan_${rank}.csv`, disposition);
      return;
    }
    const inspectBtn = e.target.closest("[data-inspect-rank]");
    if (inspectBtn) {
      state.selectedRank = Number(inspectBtn.dataset.inspectRank);
      renderClusters();
      renderSelectedPlan();
      switchTab("schedule");
      return;
    }
    const card = e.target.closest("[data-select-rank]");
    if (card) {
      state.selectedRank = Number(card.dataset.selectRank);
      renderClusters();
      renderSelectedPlan();
      syncUrlHash();
    }
  });

  $("btnExportPlanCsv").addEventListener("click", async () => {
    const { blob, disposition } = await apiPost("/api/export/plan.csv", {
      rank: state.selectedRank,
    });
    downloadCsvBlob(blob, `hcmut_plan_${state.selectedRank}.csv`, disposition);
  });

  $("btnExportAllCsv").addEventListener("click", async () => {
    const { blob, disposition } = await apiPost("/api/export/clusters.csv", {});
    downloadCsvBlob(blob, "hcmut_clusters.csv", disposition);
  });

  $("candidateRoleChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cand-role]");
    if (!btn) return;
    state.candidateRoleFilter = btn.dataset.candRole;
    renderAuditTab();
  });

  $("inpCandidateSearch").addEventListener("input", (e) => {
    state.candidateQuery = e.target.value;
    renderAuditTab();
  });

  $("inpExcludedSearch").addEventListener("input", (e) => {
    state.excludedQuery = e.target.value;
    renderAuditTab();
  });

  $("candidatesTableBody").addEventListener("click", (e) => {
    const pinBtn = e.target.closest("[data-toggle-pin]");
    if (pinBtn) {
      const code = pinBtn.dataset.togglePin;
      if (state.pinnedCodes.has(code)) {
        state.pinnedCodes.delete(code);
        showToast(`Đã bỏ ghim ${code}`);
      } else {
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
        showToast(`Đã ghim ${code} vào bài toán CP-SAT`);
      }
      renderPinChips();
      runSolve();
      return;
    }
    const excBtn = e.target.closest("[data-add-exclude]");
    if (excBtn) {
      const code = excBtn.dataset.addExclude;
      state.excludedCodes.add(code);
      state.pinnedCodes.delete(code);
      showToast(`Đã loại ${code} khỏi tập ứng viên`);
      renderPinChips();
      runSolve();
    }
  });

  $("pinChips").addEventListener("click", (e) => {
    const unpin = e.target.closest("[data-unpin]");
    if (unpin) {
      state.pinnedCodes.delete(unpin.dataset.unpin);
      renderPinChips();
      runSolve();
      return;
    }
    const unex = e.target.closest("[data-unexclude]");
    if (unex) {
      state.excludedCodes.delete(unex.dataset.unexclude);
      renderPinChips();
      runSolve();
    }
  });

  // Boot
  refreshState().catch((err) => {
    console.error(err);
  });
})();

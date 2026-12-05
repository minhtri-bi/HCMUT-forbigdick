/* HCMUT DKMH Planner — Calendar-First Student Schedule Builder */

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

  const ROLE_NAMES = {
    d1_keep: "Đợt 1 giữ nguyên",
    d1_swap: "Đợt 1 đổi nhóm",
    focus: "Môn trọng tâm mới (Đ2)",
    retake: "Học cải thiện (Đ2)",
    light: "Môn nhẹ / đại cương (Đ2)",
  };

  const state = {
    hasWorkspace: false,
    hasCache: false,
    workspaceMeta: null,
    filter: null,
    result: null,
    railMode: "plans", // "plans" | "courses"
    stageView: "calendar", // "calendar" | "steps" | "excluded"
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
    solveDebounceTimer: null,
    isSolving: false,
    activeModal: null,
    modalTrigger: null,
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

  function formatYearVi(level) {
    const map = { SV_N1: "SV Năm 1", SV_N2: "SV Năm 2", SV_N3: "SV Năm 3", SV_N4: "SV Năm 4" };
    return map[level] || level || "Sinh viên";
  }

  function friendlyWorkload(w) {
    if (w <= 1) return "Rất nhẹ";
    if (w === 2) return "Nhẹ";
    if (w === 3) return "Vừa sức";
    if (w === 4) return "Khá nặng";
    return "Nặng";
  }

  /* ---- Toast Notifications ---- */
  function showToast(message, type = "info") {
    const region = $("toastRegion");
    if (!region) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type === "error" ? "is-error" : ""}`;
    toast.innerHTML = `<span>${escapeHtml(message)}</span><button type="button" class="toast-close" aria-label="Đóng">×</button>`;
    toast.querySelector(".toast-close")?.addEventListener("click", () => toast.remove());
    region.appendChild(toast);
    if (type !== "error") {
      setTimeout(() => {
        if (toast.isConnected) toast.remove();
      }, 3000);
    }
  }

  /* ---- URL Hash Sync ---- */
  function syncUrlHash() {
    if (!state.hasWorkspace) return;
    const params = new URLSearchParams();
    if (state.stageView !== "calendar") params.set("view", state.stageView);
    if (state.selectedRank > 1) params.set("rank", String(state.selectedRank));
    if (state.creditFilter !== "ALL") params.set("tc", state.creditFilter);
    if (state.clusterQuery.trim()) params.set("q", state.clusterQuery.trim());
    const nextHash = params.toString() ? `#${params.toString()}` : "";
    const curHash = window.location.hash || "";
    if (curHash !== nextHash) {
      history.replaceState(null, "", nextHash || window.location.pathname + window.location.search);
    }
  }

  function applyHashToState() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) return;
    const params = new URLSearchParams(raw);
    const view = params.get("view");
    state.stageView = view && ["calendar", "steps", "excluded"].includes(view) ? view : "calendar";
    const rank = Number(params.get("rank") || "1");
    if (Number.isFinite(rank) && rank >= 1) state.selectedRank = rank;
    state.creditFilter = params.get("tc") || "ALL";
    state.clusterQuery = params.get("q") || "";
    if ($("inpClusterSearch")) $("inpClusterSearch").value = state.clusterQuery;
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

  /* ---- Filter Form <-> State ---- */
  function syncQuickPillsFromState(flt) {
    const togglePill = (id, on) => {
      const el = $(id);
      if (!el) return;
      el.classList.toggle("is-on", Boolean(on));
      el.setAttribute("aria-pressed", String(Boolean(on)));
    };
    togglePill("pillExcludeProjects", flt.exclude_projects);
    togglePill("pillAllowRetake", flt.allow_retake);
    togglePill("pillKeepD1", !flt.allow_d1_edits || flt.max_d1_edits === 0);
    togglePill("pillNoGt2", state.excludedCodes.has("MT1005"));
  }

  function applyFilterToControls(flt) {
    if (!flt) return;
    $("selFocus").value = flt.focus_track || "data";
    $("inpMinTc").value = flt.min_credits ?? 14;
    $("inpMaxTc").value = flt.max_credits ?? 18;
    $("selMaxWorkload").value = String(flt.max_workload ?? 3);
    $("inpPrefixes").value = (flt.allowed_prefixes || ["A"]).join(",");
    $("inpMaxD1Edits").value = flt.max_d1_edits ?? 2;
    $("inpMinGap").value = flt.min_gap_periods ?? 2;

    $("chkAllowD1Edits").checked = Boolean(flt.allow_d1_edits);
    $("chkPreferRetake").checked = Boolean(flt.prefer_retake_over_hard_specialty);
    $("chkExcludeFull").checked = Boolean(flt.exclude_full);
    $("chkAssumePassed").checked = Boolean(flt.assume_current_term_passed);
    $("chkEnforceTctl").checked = Boolean(flt.enforce_tctl_gate);
    $("chkExcludeUnmetKn").checked = Boolean(flt.exclude_unmet_kn_specialty);
    $("chkExcludePolSkip").checked = Boolean(flt.exclude_political_skip);
    $("chkForbidSwitch").checked = Boolean(flt.forbid_same_day_switch);

    state.pinnedCodes = new Set(flt.pinned_codes || []);
    state.excludedCodes = new Set(flt.excluded_codes || []);
    syncQuickPillsFromState(flt);
    renderPinChips();
  }

  function readFilterFromControls() {
    const prefixes = $("inpPrefixes")
      .value.split(",")
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    const excludeProjects = $("pillExcludeProjects").classList.contains("is-on");
    const allowRetake = $("pillAllowRetake").classList.contains("is-on");
    return {
      focus_track: $("selFocus").value,
      min_credits: Number($("inpMinTc").value) || 14,
      max_credits: Number($("inpMaxTc").value) || 18,
      allowed_prefixes: prefixes.length ? prefixes : ["A"],
      max_workload: Number($("selMaxWorkload").value) || 3,
      max_d1_edits: Number($("inpMaxD1Edits").value) || 0,
      min_gap_periods: Number($("inpMinGap").value) || 2,
      exclude_projects: excludeProjects,
      allow_retake: allowRetake,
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
        `<button type="button" class="pill pill-btn pill-emerald" data-unpin="${escapeHtml(code)}">Ghim: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.excludedCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-crimson" data-unexclude="${escapeHtml(code)}">Bỏ: ${escapeHtml(code)} ×</button>`
      );
    }
    box.hidden = items.length === 0;
    wrap.innerHTML = items.join("");
  }

  function scheduleAutoSolve(delayMs = 0) {
    if (state.solveDebounceTimer) clearTimeout(state.solveDebounceTimer);
    if (delayMs <= 0) {
      runSolve();
      return;
    }
    state.solveDebounceTimer = setTimeout(() => {
      runSolve();
    }, delayMs);
  }

  /* ---- D2 Checklist Storage ---- */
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
      // Ignore storage errors.
    }
  }

  /* ---- Master Render ---- */
  function renderApp() {
    $("btnLoadCache").hidden = !state.hasCache;
    $("btnLandingCache").hidden = !state.hasCache;
    const hasClusters = Boolean(state.result && state.result.clusters?.length);
    $("btnExportPlanCsv").disabled = !hasClusters;
    $("btnExportAllCsv").disabled = !hasClusters;

    if (!state.hasWorkspace || !state.result) {
      $("landingView").hidden = false;
      $("workbenchView").hidden = true;
      $("profileAnchor").hidden = true;
      return;
    }

    $("landingView").hidden = true;
    $("workbenchView").hidden = false;
    $("profileAnchor").hidden = false;

    const meta = state.workspaceMeta;
    const res = state.result;
    const st = res.standing;

    if (meta) {
      $("headerProgram").textContent = `${meta.dot_dk_name || meta.term} · ${meta.program_name || "HCMUT"}`;
      $("popProgramMeta").textContent = `${meta.dot_dk_name || meta.term} · ${meta.program_name || "HCMUT"}`;
      const audit = meta.scan_audit;
      if (audit && audit.allowed_requests > 0) {
        $("roBadgeText").textContent = `Chỉ đọc (${audit.allowed_requests} đọc / ${audit.blocked_requests} chặn)`;
      } else {
        $("roBadgeText").textContent = "An toàn Chỉ đọc";
      }
    }

    // Student Profile Pill & Popover
    const yearLabel = formatYearVi(st.year_level);
    $("profileSummary").textContent = `${yearLabel} · ${st.projected_tctl} TC · Đ1: ${res.summary.d1_count} môn`;
    $("metricEarned").textContent = `${st.earned_credits} TC`;
    $("metricActive").textContent = `+${st.active_credits} TC`;
    $("metricProjected").textContent = `${st.projected_tctl} TC`;
    $("metricD1").textContent = `${res.summary.d1_count} môn · ${res.summary.d1_credits} TC`;

    const gatePills = [];
    if (st.gpa_4 != null) gatePills.push(`<span class="pill pill-blue mono">GPA ${st.gpa_4.toFixed(2)}/4</span>`);
    gatePills.push(
      st.unlocks_3xxx
        ? `<span class="pill pill-emerald">Mở môn 3xxx (≥55 TC)</span>`
        : `<span class="pill pill-amber">Chưa mở 3xxx (&lt;55 TC)</span>`
    );
    gatePills.push(
      st.unlocks_4xxx
        ? `<span class="pill pill-emerald">Mở môn 4xxx (≥85 TC)</span>`
        : `<span class="pill pill-neutral">Chưa mở 4xxx (&lt;85 TC)</span>`
    );
    $("standingGates").innerHTML = gatePills.join("");

    if (res.d1_courses && res.d1_courses.length) {
      $("popD1Wrap").hidden = false;
      $("d1CourseList").innerHTML = res.d1_courses
        .map(
          (c) =>
            `<li><span>${escapeHtml(c.name)} <strong class="mono">(${escapeHtml(c.code)})</strong></span><span class="mono">${escapeHtml(c.group)} · ${c.credits}TC</span></li>`
        )
        .join("");
    } else {
      $("popD1Wrap").hidden = true;
    }

    // Rail counts
    $("countClusters").textContent = String(res.clusters.length);
    $("countCandidates").textContent = String(res.candidates.length);

    if (res.clusters.length && !res.clusters.some((c) => c.rank === state.selectedRank)) {
      state.selectedRank = res.clusters[0].rank;
    }

    renderRecoveryBanner(res);
    renderCreditChips();
    renderPlansRail();
    renderCoursePickerRail();
    renderSelectedPlanStage();
    renderExcludedView();

    // Rail & Stage views sync
    $("railTabPlans").classList.toggle("is-active", state.railMode === "plans");
    $("railTabCourses").classList.toggle("is-active", state.railMode === "courses");
    $("railPlansPane").hidden = state.railMode !== "plans";
    $("railCoursesPane").hidden = state.railMode !== "courses";

    document.querySelectorAll(".view-btn").forEach((b) => {
      const on = b.dataset.view === state.stageView;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $("viewCalendar").hidden = state.stageView !== "calendar";
    $("viewSteps").hidden = state.stageView !== "steps";
    $("viewExcluded").hidden = state.stageView !== "excluded";

    syncUrlHash();
  }

  function renderRecoveryBanner(res) {
    const box = $("solveErrorBanner");
    if (res.pin_errors && res.pin_errors.length) {
      box.hidden = false;
      box.innerHTML = `
        <div><strong>Có môn bạn đang ghim chưa xếp được vào lịch:</strong> ${escapeHtml(res.pin_errors.join(" ; "))}</div>
        <div class="recovery-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-recover="clearpins">Bỏ bớt môn ghim &amp; xếp lại</button>
          <button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Đặt lại bộ lọc</button>
        </div>`;
      return;
    }
    if (!res.clusters.length) {
      box.hidden = false;
      box.innerHTML = `
        <div><strong>Chưa tìm được lịch phù hợp với điều kiện lọc hiện tại.</strong> Thử nới nhẹ một điều kiện bên dưới:</div>
        <div class="recovery-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-recover="workload4">Cho phép môn Khá nặng (4/5)</button>
          <button type="button" class="btn btn-secondary btn-sm" data-recover="d1edits3">Cho đổi tối đa 3 lớp Đợt 1</button>
          <button type="button" class="btn btn-secondary btn-sm" data-recover="notctl">Tạm bỏ giới hạn cổng TCTL</button>
          <button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Đặt lại mặc định</button>
        </div>`;
      return;
    }
    box.hidden = true;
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
      if (state.creditFilter !== "ALL" && String(cl.total_credits) !== state.creditFilter) return false;
      if (!q) return true;
      return foldVi(
        cl.added_courses.map((c) => `${c.code} ${c.name} ${c.group}`).join(" ") + " " + cl.specialty
      ).includes(q);
    });
  }

  function renderPlansRail() {
    const listEl = $("clusterList");
    const filtered = getFilteredClusters();
    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">Không có phương án nào khớp từ khóa đang tìm.</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map((cl) => {
        const isSel = cl.rank === state.selectedRank;
        const editBadge = cl.d1_edits_count
          ? `<span class="pill pill-amber">Đổi ${cl.d1_edits_count} Đ1</span>`
          : `<span class="pill pill-emerald">Giữ nguyên Đ1</span>`;
        const retakeBadge = cl.has_retake
          ? `<span class="pill pill-blue">Cải thiện</span>`
          : "";
        const tightBadge = cl.tight_warnings.length
          ? `<span class="pill pill-amber">Sát chỗ</span>`
          : "";

        const itemsHtml = cl.added_courses
          .map(
            (c) => `
              <li>
                <span class="plan-course-name">${escapeHtml(c.name)}</span>
                <span class="plan-course-meta mono">${escapeHtml(c.code)} · ${escapeHtml(c.group)} · ${c.credits}TC</span>
              </li>`
          )
          .join("");

        return `
          <article class="plan-card ${isSel ? "is-selected" : ""}" data-select-rank="${cl.rank}">
            <div class="plan-card-head">
              <div class="plan-card-title">
                <span class="plan-rank mono">#${cl.rank}</span>
                <span class="plan-tc mono">${cl.total_credits} TC</span>
              </div>
              <div class="chip-wrap">${retakeBadge}${editBadge}${tightBadge}</div>
            </div>
            <ul class="plan-courses-ul">${itemsHtml}</ul>
            <div class="plan-card-foot">
              <span>${escapeHtml(cl.specialty)}</span>
              <span class="mono">Chờ ${cl.idle_periods} tiết · Nặng ≤ ${cl.max_workload}/5</span>
            </div>
          </article>`;
      })
      .join("");
  }

  function renderCoursePickerRail() {
    const res = state.result;
    if (!res) return;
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

    const listEl = $("courseCardsList");
    if (!cands.length) {
      listEl.innerHTML = `<div class="empty-state">Không tìm thấy môn phù hợp bộ lọc này.</div>`;
      return;
    }

    listEl.innerHTML = cands
      .map((c) => {
        const isPinned = state.pinnedCodes.has(c.code);
        const roleTag = c.is_retake
          ? `<span class="pill pill-blue">Cải thiện (${escapeHtml(c.retake_grade || "")})</span>`
          : c.focus_score >= 2
          ? `<span class="pill pill-emerald">Nên học</span>`
          : `<span class="pill pill-neutral">${friendlyWorkload(c.workload)}</span>`;
        const openSummary = c.open_sections.map((s) => `${s.group} (${s.seats})`).join(" · ");
        return `
          <div class="pick-card ${isPinned ? "is-pinned" : ""}">
            <div class="pick-top">
              <div>
                <div class="pick-name">${escapeHtml(c.name)}</div>
                <div class="pick-meta mono">${escapeHtml(c.code)} · ${c.credits} TC · ${friendlyWorkload(c.workload)}</div>
              </div>
              ${roleTag}
            </div>
            <div class="pick-reason">${escapeHtml(c.reason)}</div>
            <div class="pick-meta mono">Lớp mở: ${escapeHtml(openSummary)}</div>
            <div class="pick-actions">
              <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" data-toggle-pin="${escapeHtml(c.code)}">
                ${isPinned ? "★ Đã ghim" : "★ Bắt buộc"}
              </button>
              <button type="button" class="btn btn-ghost btn-sm" data-add-exclude="${escapeHtml(c.code)}">✕ Bỏ qua</button>
            </div>
          </div>`;
      })
      .join("");
  }

  function renderSelectedPlanStage() {
    const clusters = state.result?.clusters || [];
    const plan = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!plan) {
      $("planRankLabel").textContent = "0 / 0";
      $("btnPrevPlan").disabled = true;
      $("btnNextPlan").disabled = true;
      $("stagePlanMeta").innerHTML = "";
      $("calendarSummaryStrip").innerHTML = "";
      $("lunchAlerts").innerHTML = "";
      $("timetableGrid").innerHTML = "";
      $("stepsTableBody").innerHTML = "";
      return;
    }

    const idx = clusters.findIndex((c) => c.rank === plan.rank);
    $("planRankLabel").textContent = `#${plan.rank} / ${clusters.length}`;
    $("btnPrevPlan").disabled = idx <= 0;
    $("btnNextPlan").disabled = idx < 0 || idx >= clusters.length - 1;

    $("stagePlanMeta").innerHTML = `
      <span class="pill pill-blue mono">${plan.total_credits} TC</span>
      <span class="pill pill-neutral">${escapeHtml(plan.specialty)}</span>
      <span class="pill ${plan.d1_edits_count ? "pill-amber" : "pill-emerald"}">${plan.d1_edits_count ? `Đổi ${plan.d1_edits_count} Đ1` : "Giữ nguyên Đ1"}</span>
      ${plan.kn_warnings.length ? `<span class="pill pill-amber">${plan.kn_warnings.length} lưu ý KN</span>` : ""}
    `;

    const summaryItems = plan.added_courses
      .map((c) => `<strong>${escapeHtml(c.name)}</strong> (${escapeHtml(c.code)} · ${escapeHtml(c.group)})`)
      .join(" + ");
    $("calendarSummaryStrip").innerHTML = `
      <div>Môn thêm mới kỳ này: ${summaryItems || "Giữ nguyên Đợt 1"}</div>
      <div class="mono">Chờ trống: ${plan.idle_periods} tiết · Chuyển CS: ${plan.campus_switches} lần</div>
    `;

    // Alerts (Lunch + Soft KN)
    const alerts = [];
    for (const tip of plan.lunch_tips || []) {
      alerts.push(`<div class="alert alert-amber"><strong>Lưu ý giờ trưa:</strong> ${escapeHtml(tip)}</div>`);
    }
    if (plan.kn_warnings && plan.kn_warnings.length) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Lưu ý môn học trước (khuyến nghị):</strong> ${escapeHtml(plan.kn_warnings.join(" ; "))}</div>`
      );
    }
    $("lunchAlerts").innerHTML = alerts.join("");

    renderMergedTimetable(plan);
    renderD2StepsChecklist(plan);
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

    const headerCells = days.map((d) => `<th>${d === 8 ? "Chủ nhật" : `Thứ ${d}`}</th>`).join("");
    let rowsHtml = `<thead><tr><th class="col-period">Tiết</th>${headerCells}</tr></thead><tbody>`;

    for (let p = startP; p <= maxEnd; p++) {
      const clock = PERIOD_TIMES[p] ? `${PERIOD_TIMES[p][0]}–${PERIOD_TIMES[p][1]}` : "";
      rowsHtml += `<tr class="${p === 6 ? "is-lunch-after" : ""}"><td class="col-period mono">Tiết ${p}<span class="period-clock">${clock}</span></td>`;

      for (const d of days) {
        if (covered.has(`${d}_${p}`)) continue;
        const starters = byDayStart.get(`${d}_${p}`) || [];
        const allAtP = byDayPeriod.get(`${d}_${p}`) || [];

        if (starters.length === 1 && allAtP.length === 1) {
          const it = starters[0];
          const s = Number(it.start);
          const e = Math.min(maxEnd, Number(it.end));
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
            const pLabel = s === e ? `T${s}` : `T${s}–${e}`;
            const payloadAttr = escapeHtml(JSON.stringify(it));
            rowsHtml += `
              <td rowspan="${span}" class="${span > 1 ? "tt-cell-merged" : ""}">
                <button type="button" class="slot-block slot-${escapeHtml(it.role)}" data-slot="${payloadAttr}" title="${escapeHtml(it.name)} (${formatClock(s, e)})">
                  <div class="slot-top mono">
                    <span>${pLabel}</span>
                    <span>${escapeHtml(it.room || it.campus)}</span>
                  </div>
                  <div class="slot-title">${escapeHtml(it.name)}</div>
                  <div class="slot-sub mono">${escapeHtml(it.code)} · ${escapeHtml(it.group)} · ${escapeHtml(it.campus)}</div>
                </button>
              </td>`;
            continue;
          }
        }

        const cellHtml = allAtP
          .map((it) => {
            const payloadAttr = escapeHtml(JSON.stringify(it));
            return `
              <button type="button" class="slot-block slot-${escapeHtml(it.role)}" data-slot="${payloadAttr}">
                <div class="slot-top mono">
                  <span>T${it.start}–${it.end}</span>
                  <span>${escapeHtml(it.room || it.campus)}</span>
                </div>
                <div class="slot-title">${escapeHtml(it.name)}</div>
                <div class="slot-sub mono">${escapeHtml(it.code)} · ${escapeHtml(it.group)}</div>
              </button>`;
          })
          .join("");
        rowsHtml += `<td>${cellHtml}</td>`;
      }
      rowsHtml += `</tr>`;
    }
    rowsHtml += `</tbody>`;
    $("timetableGrid").innerHTML = rowsHtml;
  }

  function renderD2StepsChecklist(plan) {
    const checksMap = readStepChecks(plan);
    const actionable = plan.steps.filter((s) => String(s.step).startsWith("Bước"));
    const updateBadge = (curMap) => {
      const done = actionable.filter((s, i) => Boolean(curMap[`${s.code}__${i}`])).length;
      if (actionable.length) {
        $("stepProgressBadge").hidden = false;
        $("stepProgressBadge").textContent = `Đã bấm ${done}/${actionable.length}`;
        $("btnResetChecks").hidden = done === 0;
      } else {
        $("stepProgressBadge").hidden = true;
        $("btnResetChecks").hidden = true;
      }
    };
    updateBadge(checksMap);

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
            ? "pill-emerald"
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
            <td><strong>${escapeHtml(st.name)}</strong> <span class="mono muted">(${escapeHtml(st.code)})</span></td>
            <td class="mono">${st.credits}</td>
            <td class="mono">${escapeHtml(transition)}</td>
            <td class="mono">${st.tight ? `<span class="pill pill-amber">${escapeHtml(st.seats)}</span>` : escapeHtml(st.seats)}</td>
            <td class="mono">${escapeHtml(st.schedule)}</td>
            <td>${escapeHtml(st.note)}</td>
          </tr>`;
      })
      .join("");

    $("stepsTableBody").onchange = (e) => {
      const cb = e.target.closest("[data-step-key]");
      if (!cb) return;
      const cur = readStepChecks(plan);
      cur[cb.dataset.stepKey] = cb.checked;
      writeStepChecks(plan, cur);
      cb.closest("tr")?.classList.toggle("is-step-done", cb.checked);
      updateBadge(cur);
    };

    $("btnResetChecks").onclick = () => {
      writeStepChecks(plan, {});
      renderD2StepsChecklist(plan);
      showToast("Đã đặt lại dấu checklist Đợt 2");
    };
  }

  function renderExcludedView() {
    const res = state.result;
    if (!res) return;
    const conflicts = res.pairwise_conflicts || [];
    $("conflictsSection").hidden = conflicts.length === 0;
    const renderCf = (cf) => `
      <div class="conflict-card">
        <div class="conflict-pair">${escapeHtml(cf.name_a)} (${escapeHtml(cf.code_a)}) × ${escapeHtml(cf.name_b)} (${escapeHtml(cf.code_b)})</div>
        <div>${escapeHtml(cf.reason)}</div>
      </div>`;
    $("conflictList").innerHTML = conflicts.slice(0, 8).map(renderCf).join("");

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

  /* ---- Course Block Popover on Calendar ---- */
  function openCoursePopover(slot, anchorEl) {
    const pop = $("coursePopover");
    const clock1 = PERIOD_TIMES[slot.start]?.[0] || "";
    const clock2 = PERIOD_TIMES[slot.end]?.[1] || "";
    const dayStr = slot.day === 8 ? "Chủ nhật" : `Thứ ${slot.day}`;

    $("cpRoleBadge").textContent = ROLE_NAMES[slot.role] || slot.role;
    $("cpTitle").textContent = slot.name;
    $("cpSub").textContent = `${slot.code} · Nhóm ${slot.group} · ${slot.credits} tín chỉ`;
    $("cpMeta").innerHTML = `
      <div><strong>Thời gian:</strong> ${dayStr}, Tiết ${slot.start}–${slot.end} (${clock1}–${clock2})</div>
      <div><strong>Phòng / Cơ sở:</strong> ${escapeHtml(slot.room || "Chưa rõ")} (${escapeHtml(slot.campus)})</div>
      ${slot.weeks ? `<div class="cp-weeks mono"><strong>Tuần:</strong> ${escapeHtml(slot.weeks)}</div>` : ""}
    `;

    const isD1 = slot.role === "d1_keep" || slot.role === "d1_swap";
    if (isD1) {
      $("cpActions").innerHTML = `
        <span class="muted">Môn đã đăng ký ở Đợt 1. Bạn có thể tắt/bật đổi nhóm ở thanh lọc phía trên.</span>
      `;
    } else {
      const isPinned = state.pinnedCodes.has(slot.code);
      $("cpActions").innerHTML = `
        <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" id="cpBtnPin">
          ${isPinned ? "★ Bỏ ghim môn này" : "★ Ghim bắt buộc môn này"}
        </button>
        <button type="button" class="btn btn-ghost btn-sm" id="cpBtnExclude">✕ Bỏ môn này khỏi lịch</button>
      `;
      $("cpBtnPin")?.addEventListener("click", () => {
        if (state.pinnedCodes.has(slot.code)) {
          state.pinnedCodes.delete(slot.code);
          showToast(`Đã bỏ ghim ${slot.code}`);
        } else {
          state.pinnedCodes.add(slot.code);
          state.excludedCodes.delete(slot.code);
          showToast(`Đã ghim ${slot.code} — đang xếp lại lịch`);
        }
        closeCoursePopover();
        renderPinChips();
        syncQuickPillsFromState(readFilterFromControls());
        runSolve();
      });
      $("cpBtnExclude")?.addEventListener("click", () => {
        state.excludedCodes.add(slot.code);
        state.pinnedCodes.delete(slot.code);
        showToast(`Đã bỏ ${slot.code} — đang xếp lại lịch`);
        closeCoursePopover();
        renderPinChips();
        syncQuickPillsFromState(readFilterFromControls());
        runSolve();
      });
    }

    pop.hidden = false;
    const rect = anchorEl.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    let left = Math.min(window.innerWidth - popRect.width - 14, Math.max(14, rect.left));
    let top = rect.bottom + 8;
    if (top + popRect.height > window.innerHeight - 14) {
      top = Math.max(14, rect.top - popRect.height - 8);
    }
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  }

  function closeCoursePopover() {
    $("coursePopover").hidden = true;
  }

  /* ---- API Flows ---- */
  async function refreshState() {
    const data = await apiGet("/api/state");
    state.hasWorkspace = data.has_workspace;
    state.hasCache = data.has_cache;
    state.workspaceMeta = data.workspace_meta;
    state.filter = data.filter;
    state.result = data.result;
    if (data.filter) applyFilterToControls(data.filter);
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
    $("solvingPill").hidden = false;
    $("stageScroll").classList.add("is-busy");
    try {
      const flt = readFilterFromControls();
      const data = await apiPost("/api/solve", flt);
      state.filter = data.filter;
      state.result = data.result;
      state.creditFilter = "ALL";
      applyFilterToControls(data.filter);
      renderApp();
    } catch (err) {
      $("solveErrorBanner").hidden = false;
      $("solveErrorBanner").textContent = `Lỗi xếp lịch: ${err.message}`;
      showToast(`Lỗi xếp lịch: ${err.message}`, "error");
    } finally {
      state.isSolving = false;
      $("solvingPill").hidden = true;
      $("stageScroll").classList.remove("is-busy");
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
      showToast(source === "demo" ? "Đã nạp dữ liệu mẫu" : "Đã nạp bản quét MyBK gần nhất");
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

  /* ---- Accessible Modals & Drawer ---- */
  function getFocusable(container) {
    return Array.from(
      container.querySelectorAll(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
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
    if (modalEl === $("loginModal")) $("inpMybkPass").value = "";
    if (state.activeModal === modalEl) state.activeModal = null;
    if (restoreFocus && state.modalTrigger && typeof state.modalTrigger.focus === "function") {
      state.modalTrigger.focus();
      state.modalTrigger = null;
    }
  }

  function stepSelectedPlan(delta) {
    const clusters = state.result?.clusters || [];
    if (!clusters.length) return;
    const idx = clusters.findIndex((c) => c.rank === state.selectedRank);
    const nextIdx = Math.max(0, Math.min(clusters.length - 1, (idx < 0 ? 0 : idx) + delta));
    state.selectedRank = clusters[nextIdx].rank;
    renderPlansRail();
    renderSelectedPlanStage();
    syncUrlHash();
    document.querySelector(`[data-select-rank="${state.selectedRank}"]`)?.scrollIntoView({ block: "nearest" });
  }

  function resetToDefaultFilter() {
    const pref = state.workspaceMeta?.detected_prefix || "A";
    applyFilterToControls({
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

  /* ---- Global Event Bindings ---- */
  document.addEventListener("click", (e) => {
    if (!$("profilePopover").hidden && !e.target.closest("#profileAnchor")) {
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
    }
    if (!$("coursePopover").hidden && !e.target.closest("#coursePopover") && !e.target.closest("[data-slot]")) {
      closeCoursePopover();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (state.activeModal) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeModal(state.activeModal, true);
        return;
      }
      if (e.key === "Tab") {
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
      return;
    }

    if (e.key === "Escape") {
      if (!$("coursePopover").hidden) closeCoursePopover();
      if (!$("profilePopover").hidden) {
        $("profilePopover").hidden = true;
        $("btnProfile").setAttribute("aria-expanded", "false");
      }
      return;
    }

    const active = document.activeElement;
    if (active && (["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName) || active.isContentEditable)) {
      return;
    }
    if (!state.hasWorkspace || e.ctrlKey || e.metaKey || e.altKey) return;

    if (e.key === "/") {
      e.preventDefault();
      (state.railMode === "courses" ? $("inpCandidateSearch") : $("inpClusterSearch"))?.focus();
    } else if (e.key === "[" || e.key === "ArrowUp") {
      e.preventDefault();
      stepSelectedPlan(-1);
    } else if (e.key === "]" || e.key === "ArrowDown") {
      e.preventDefault();
      stepSelectedPlan(1);
    }
  });

  window.addEventListener("hashchange", () => {
    if (!state.hasWorkspace) return;
    applyHashToState();
    renderApp();
  });

  // Topbar & Popovers
  $("btnProfile").addEventListener("click", () => {
    const open = $("profilePopover").hidden;
    $("profilePopover").hidden = !open;
    $("btnProfile").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseProfile").addEventListener("click", () => {
    $("profilePopover").hidden = true;
    $("btnProfile").setAttribute("aria-expanded", "false");
  });

  $("btnOpenSettings").addEventListener("click", (e) => {
    openModal($("settingsDrawer"), e.currentTarget, $("btnCloseSettings"));
  });
  $("btnCloseSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("btnDoneSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("settingsDrawer").addEventListener("click", (e) => {
    if (e.target === $("settingsDrawer")) closeModal($("settingsDrawer"), true);
  });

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
  $("btnCloseModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("btnCancelModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("loginModal").addEventListener("click", (e) => {
    if (e.target === $("loginModal")) closeModal($("loginModal"), true);
  });

  $("btnTogglePass").addEventListener("click", () => {
    const inp = $("inpMybkPass");
    const isPass = inp.type === "password";
    inp.type = isPass ? "text" : "password";
    $("btnTogglePass").textContent = isPass ? "Ẩn" : "Hiện";
  });

  document.querySelectorAll(".mode-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.loginMode = b.dataset.mode;
      document.querySelectorAll(".mode-btn").forEach((m) => {
        const on = m.dataset.mode === state.loginMode;
        m.classList.toggle("is-active", on);
        m.setAttribute("aria-selected", String(on));
      });
      $("credFields").hidden = state.loginMode !== "credentials";
      $("interactiveNote").hidden = state.loginMode !== "interactive";
    });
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

  // Quick Filter Bar Auto-Solve
  $("selFocus").addEventListener("change", () => scheduleAutoSolve(0));
  $("selMaxWorkload").addEventListener("change", () => scheduleAutoSolve(0));
  $("inpMinTc").addEventListener("input", () => scheduleAutoSolve(300));
  $("inpMaxTc").addEventListener("input", () => scheduleAutoSolve(300));
  $("inpPrefixes").addEventListener("input", () => scheduleAutoSolve(350));

  $("pillExcludeProjects").addEventListener("click", (e) => {
    const on = !e.currentTarget.classList.contains("is-on");
    e.currentTarget.classList.toggle("is-on", on);
    scheduleAutoSolve(0);
  });
  $("pillAllowRetake").addEventListener("click", (e) => {
    const on = !e.currentTarget.classList.contains("is-on");
    e.currentTarget.classList.toggle("is-on", on);
    scheduleAutoSolve(0);
  });
  $("pillKeepD1").addEventListener("click", (e) => {
    const on = !e.currentTarget.classList.contains("is-on");
    e.currentTarget.classList.toggle("is-on", on);
    $("chkAllowD1Edits").checked = !on;
    $("inpMaxD1Edits").value = on ? 0 : 2;
    scheduleAutoSolve(0);
  });
  $("pillNoGt2").addEventListener("click", (e) => {
    const nextOn = !e.currentTarget.classList.contains("is-on");
    if (nextOn) {
      state.excludedCodes.add("MT1005");
      state.pinnedCodes.delete("MT1005");
    } else {
      state.excludedCodes.delete("MT1005");
    }
    e.currentTarget.classList.toggle("is-on", nextOn);
    renderPinChips();
    scheduleAutoSolve(0);
  });

  // Settings Drawer Auto-Solve
  $("advancedForm").addEventListener("change", () => scheduleAutoSolve(0));
  $("inpMaxD1Edits").addEventListener("input", () => {
    $("chkAllowD1Edits").checked = Number($("inpMaxD1Edits").value) > 0;
    scheduleAutoSolve(300);
  });
  $("inpMinGap").addEventListener("input", () => scheduleAutoSolve(300));
  $("btnResetFilters").addEventListener("click", () => {
    resetToDefaultFilter();
    closeModal($("settingsDrawer"), false);
  });

  // Left Rail Switching & Selection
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
    const card = e.target.closest("[data-select-rank]");
    if (!card) return;
    state.selectedRank = Number(card.dataset.selectRank);
    renderPlansRail();
    renderSelectedPlanStage();
    syncUrlHash();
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
    const pinBtn = e.target.closest("[data-toggle-pin]");
    if (pinBtn) {
      const code = pinBtn.dataset.togglePin;
      if (state.pinnedCodes.has(code)) {
        state.pinnedCodes.delete(code);
        showToast(`Đã bỏ ghim ${code}`);
      } else {
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
        showToast(`Đã ghim ${code} — đang cập nhật lịch`);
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
      showToast(`Đã bỏ qua ${code} — đang cập nhật lịch`);
      renderPinChips();
      syncQuickPillsFromState(readFilterFromControls());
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
      syncQuickPillsFromState(readFilterFromControls());
      runSolve();
    }
  });

  $("btnClearPins").addEventListener("click", () => {
    state.pinnedCodes.clear();
    state.excludedCodes.clear();
    renderPinChips();
    syncQuickPillsFromState(readFilterFromControls());
    runSolve();
  });

  // Stage Controls & Calendar Popover
  document.querySelectorAll(".view-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.stageView = b.dataset.view;
      renderApp();
    });
  });

  $("btnPrevPlan").addEventListener("click", () => stepSelectedPlan(-1));
  $("btnNextPlan").addEventListener("click", () => stepSelectedPlan(1));

  $("timetableGrid").addEventListener("click", (e) => {
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    try {
      const slot = JSON.parse(block.dataset.slot);
      openCoursePopover(slot, block);
    } catch {
      // Ignore parse error.
    }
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
    if (action === "workload4") cur.max_workload = 4;
    else if (action === "d1edits3") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = 3;
    } else if (action === "notctl") cur.enforce_tctl_gate = false;
    else if (action === "clearpins") cur.pinned_codes = [];
    applyFilterToControls(cur);
    runSolve();
  });

  $("inpExcludedSearch").addEventListener("input", (e) => {
    state.excludedQuery = e.target.value;
    renderExcludedView();
  });

  async function handleExportPlan() {
    const { blob, disposition } = await apiPost("/api/export/plan.csv", {
      rank: state.selectedRank,
    });
    downloadCsvBlob(blob, `hcmut_plan_${state.selectedRank}.csv`, disposition);
  }

  $("btnExportPlanCsv").addEventListener("click", handleExportPlan);
  $("btnExportPlanCsv2").addEventListener("click", handleExportPlan);
  $("btnExportAllCsv").addEventListener("click", async () => {
    const { blob, disposition } = await apiPost("/api/export/clusters.csv", {});
    downloadCsvBlob(blob, "hcmut_clusters.csv", disposition);
  });

  // Boot
  refreshState().catch((err) => {
    console.error(err);
  });
})();

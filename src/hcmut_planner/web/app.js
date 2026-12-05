/* HCMUT DKMH Planner — Local Interactive Workbench Client */

(() => {
  const CSRF = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

  const state = {
    hasWorkspace: false,
    hasCache: false,
    workspaceMeta: null,
    filter: null,
    result: null,
    activeTab: "clusters",
    creditFilter: "ALL",
    clusterQuery: "",
    candidateQuery: "",
    excludedQuery: "",
    selectedRank: 1,
    pinnedCodes: new Set(),
    excludedCodes: new Set(),
    loginMode: "credentials",
    scanPollTimer: null,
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
  }

  /* ---- Sync Filter Controls <-> State ---- */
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
        `<button type="button" class="pill pill-emerald" data-unpin="${escapeHtml(code)}">Ghim: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.excludedCodes) {
      items.push(
        `<button type="button" class="pill pill-crimson" data-unexclude="${escapeHtml(code)}">Loại: ${escapeHtml(code)} ×</button>`
      );
    }
    box.hidden = items.length === 0;
    wrap.innerHTML = items.join("");
  }

  /* ---- Render Full App State ---- */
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
      $("headerProgram").textContent = `${meta.dot_dk_name || meta.term} • ${meta.program_name || "HCMUT"}`;
      const audit = meta.scan_audit;
      if (audit && audit.allowed_requests > 0) {
        $("roBadgeText").textContent = `Chỉ đọc (${audit.allowed_requests} đọc / ${audit.blocked_requests} chặn)`;
      } else {
        $("roBadgeText").textContent = "100% Chỉ đọc";
      }
    }

    // Standing metrics
    $("standingYearBadge").textContent = st.year_level;
    $("metricEarned").textContent = `${st.earned_credits} TC`;
    $("metricActive").textContent = `+${st.active_credits} TC`;
    $("metricProjected").textContent = `${st.projected_tctl} TC`;
    $("metricD1").textContent = `${res.summary.d1_count} môn • ${res.summary.d1_credits} TC`;

    const gates = [];
    if (st.gpa_4 != null) gates.push(`<span class="pill pill-neutral mono">GPA ${st.gpa_4.toFixed(2)}/4</span>`);
    gates.push(
      st.unlocks_3xxx
        ? `<span class="pill pill-emerald">Mở khóa 3xxx (≥55 TC)</span>`
        : `<span class="pill pill-amber">Khóa 3xxx (&lt;55 TC)</span>`
    );
    gates.push(
      st.unlocks_4xxx
        ? `<span class="pill pill-emerald">Mở khóa 4xxx (≥85 TC)</span>`
        : `<span class="pill pill-neutral">Chưa mở 4xxx (&lt;85 TC)</span>`
    );
    $("standingGates").innerHTML = gates.join("");

    // D1 list
    const d1El = $("d1CourseList");
    if (res.d1_courses && res.d1_courses.length) {
      $("d1Details").hidden = false;
      d1El.innerHTML = res.d1_courses
        .map(
          (c) =>
            `<li><span>${escapeHtml(c.name)} <strong class="mono">(${escapeHtml(c.code)})</strong></span><span class="mono">${escapeHtml(c.group)} • ${c.credits}TC</span></li>`
        )
        .join("");
    } else {
      $("d1Details").hidden = true;
    }

    // Counts & status
    $("countClusters").textContent = String(res.clusters.length);
    $("countCandidates").textContent = String(res.candidates.length);
    $("solveTermTag").textContent = `${res.status} • ${res.summary.dot_dk_name || res.summary.term} • ${res.summary.eligible_count} môn khả thi`;

    // Pin errors / Infeasible alert
    const errBox = $("solveErrorBanner");
    if (res.pin_errors && res.pin_errors.length) {
      errBox.hidden = false;
      errBox.innerHTML = `<strong>Môn ghim không khả thi:</strong> ${escapeHtml(res.pin_errors.join(" ; "))}`;
    } else if (!res.clusters.length) {
      errBox.hidden = false;
      errBox.innerHTML =
        `<strong>Không tìm thấy lịch thỏa mãn với bộ lọc hiện tại.</strong> Hãy thử tăng <strong>Độ nặng tối đa</strong> lên 4–5, mở rộng <strong>Đổi Đ1 tối đa</strong>, hoặc bỏ bớt môn ghim ở thanh trái.`;
    } else {
      errBox.hidden = true;
    }

    // Ensure selectedRank points to an existing cluster
    if (res.clusters.length && !res.clusters.some((c) => c.rank === state.selectedRank)) {
      state.selectedRank = res.clusters[0].rank;
    }

    renderCreditChips();
    renderClusters();
    renderSelectedPlan();
    renderAuditTab();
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

  function renderClusters() {
    const listEl = $("clusterList");
    const clusters = state.result?.clusters || [];
    const q = foldVi(state.clusterQuery);

    const filtered = clusters.filter((cl) => {
      if (state.creditFilter !== "ALL" && String(cl.total_credits) !== state.creditFilter) {
        return false;
      }
      if (!q) return true;
      const hay = foldVi(
        cl.added_courses.map((c) => `${c.code} ${c.name} ${c.group}`).join(" ") + " " + cl.specialty
      );
      return hay.includes(q);
    });

    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">Không có cụm môn nào khớp điều kiện lọc này.</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map((cl) => {
        const isSel = cl.rank === state.selectedRank;
        const knBadge = cl.kn_warnings.length
          ? `<span class="pill pill-amber" title="${escapeHtml(cl.kn_warnings.join("; "))}">${cl.kn_warnings.length} KN mềm</span>`
          : `<span class="pill pill-emerald">0 KN sạch</span>`;
        const retakeBadge = cl.has_retake
          ? `<span class="pill pill-teal">Cải thiện (${escapeHtml(cl.retake_codes.join(", "))})</span>`
          : "";
        const tightBadge = cl.tight_warnings.length
          ? `<span class="pill pill-amber" title="${escapeHtml(cl.tight_warnings.join("; "))}">Sát chỗ</span>`
          : `<span class="pill pill-neutral">Chỗ thoáng</span>`;

        const editsText = cl.d1_edits.length
          ? `Đổi ${cl.d1_edits_count} lớp Đ1: ${cl.d1_edits.map((e) => `${e.name} (${e.code}: ${e.from}→${e.to})`).join("; ")}`
          : "Giữ nguyên 100% Đợt 1 (0 đổi)";

        const courseRows = cl.added_courses
          .map((c) => {
            const roleTag = c.is_retake
              ? `<span class="pill pill-teal">Cải thiện</span>`
              : c.focus_score >= 2
              ? `<span class="pill pill-emerald">Trọng tâm</span>`
              : `<span class="pill pill-neutral">Nhẹ/Hỗ trợ</span>`;
            return `
              <div class="course-line">
                <div class="course-line-main">
                  <span class="course-name">${escapeHtml(c.name)}</span>
                  <span class="course-code-tag mono">(${escapeHtml(c.code)}, ${c.credits}TC, ${escapeHtml(c.group)})</span>
                </div>
                <div class="course-meta-right">
                  ${roleTag}
                  <span class="pill ${c.workload >= 4 ? "pill-amber" : "pill-neutral"} mono">Nặng ${c.workload}/5</span>
                  <span class="pill ${c.tight ? "pill-amber" : "pill-neutral"} mono">${escapeHtml(c.seats)}</span>
                </div>
              </div>`;
          })
          .join("");

        return `
          <article class="cluster-card ${isSel ? "is-selected" : ""}">
            <div class="cluster-top">
              <div class="cluster-badges">
                <span class="pill pill-navy mono">#${cl.rank} • ${cl.total_credits} TC</span>
                <span class="pill pill-cobalt">${escapeHtml(cl.specialty)}</span>
                ${retakeBadge}
                ${knBadge}
                ${tightBadge}
              </div>
              <div class="cluster-actions">
                <button type="button" class="btn btn-secondary btn-sm" data-export-rank="${cl.rank}">CSV</button>
                <button type="button" class="btn btn-primary btn-sm" data-inspect-rank="${cl.rank}">
                  Xem lịch &amp; Thao tác Đ2
                </button>
              </div>
            </div>
            <div class="cluster-courses">${courseRows}</div>
            <div class="cluster-foot">
              <span>${escapeHtml(editsText)}</span>
              <span class="mono">Tiết chờ: ${cl.idle_periods} • Chuyển CS: ${cl.campus_switches} • Nặng max: ${cl.max_workload}/5</span>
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
      return;
    }

    $("selectedPlanHeader").innerHTML = `
      <div>
        <div class="cluster-badges" style="margin-bottom:6px">
          <span class="pill pill-navy mono">Phương án #${plan.rank} • ${plan.total_credits} TC</span>
          <span class="pill pill-cobalt">${escapeHtml(plan.specialty)}</span>
          <span class="pill pill-neutral mono">Đổi Đ1: ${plan.d1_edits_count}</span>
          <span class="pill pill-neutral mono">Tiết chờ: ${plan.idle_periods}</span>
          <span class="pill ${plan.kn_warnings.length ? "pill-amber" : "pill-emerald"}">${plan.kn_warnings.length ? `${plan.kn_warnings.length} KN mềm` : "0 KN sạch"}</span>
        </div>
        <div class="muted">${escapeHtml(plan.added_courses.map((c) => `${c.name} (${c.code}, ${c.credits}TC, ${c.group})`).join(" + "))}</div>
      </div>
      <div class="cluster-actions">
        <button type="button" class="btn btn-secondary btn-sm" id="btnBackClusters">← Chọn cụm khác</button>
      </div>`;

    $("btnBackClusters")?.addEventListener("click", () => switchTab("clusters"));

    // Lunch & KN alerts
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

    // Safe D2 Steps Table
    $("stepsTableBody").innerHTML = plan.steps
      .map((st) => {
        const badgeCls =
          st.action === "ĐỔI NHÓM Đ1"
            ? "pill-amber"
            : st.action === "ĐĂNG KÝ MỚI Đ2"
            ? "pill-emerald"
            : "pill-neutral";
        const transition =
          st.action === "ĐỔI NHÓM Đ1"
            ? `${st.from_group} → ${st.to_group}`
            : st.to_group;
        return `
          <tr>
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

    // Mon-Sat/Sun Timetable Grid
    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"]) days.push(7);
    if (plan.day_schedule["8"]) days.push(8);

    const periodTimes = {
      1: "06:00-06:50", 2: "07:00-07:50", 3: "08:00-08:50", 4: "09:00-09:50",
      5: "10:00-10:50", 6: "11:00-11:50", 7: "12:00-12:50", 8: "13:00-13:50",
      9: "14:00-14:50", 10: "15:00-15:50", 11: "16:00-16:50", 12: "17:00-17:50",
    };

    const gridMap = new Map();
    let hasP1 = false;
    for (const [dStr, items] of Object.entries(plan.day_schedule || {})) {
      const d = Number(dStr);
      for (const it of items) {
        if (it.start === 1) hasP1 = true;
        for (let p = it.start; p <= it.end; p++) {
          const key = `${d}_${p}`;
          if (!gridMap.has(key)) gridMap.set(key, []);
          gridMap.get(key).push(it);
        }
      }
    }

    const headerCells = days
      .map((d) => `<th>${d === 8 ? "Chủ nhật" : `Thứ ${d}`}</th>`)
      .join("");
    let rowsHtml = `<thead><tr><th class="col-period">Tiết</th>${headerCells}</tr></thead><tbody>`;
    const startP = hasP1 ? 1 : 2;
    for (let p = startP; p <= 12; p++) {
      rowsHtml += `<tr><td class="col-period mono">Tiết ${p}<br><span style="font-weight:400;font-size:10.5px">${periodTimes[p] || ""}</span></td>`;
      for (const d of days) {
        const items = gridMap.get(`${d}_${p}`) || [];
        const cellHtml = items
          .map(
            (it) => `
              <div class="slot-cell slot-${escapeHtml(it.role)}">
                <span class="slot-title">${escapeHtml(it.name)}</span>
                <span class="slot-sub mono">${escapeHtml(it.code)} ${escapeHtml(it.group)} • ${escapeHtml(it.room || it.campus)}</span>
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

    // Pairwise conflicts (show top 6 crisp cards; collapse extras if any)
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

    // Candidates table
    const qC = foldVi(state.candidateQuery);
    const cands = (res.candidates || []).filter((c) => {
      if (!qC) return true;
      return foldVi(`${c.code} ${c.name} ${c.reason}`).includes(qC);
    });
    $("candidatesTableBody").innerHTML = cands
      .map((c) => {
        const isPinned = state.pinnedCodes.has(c.code);
        const secsHtml = c.open_sections
          .map(
            (s) =>
              `<div class="mono" style="font-size:12px"><strong>${escapeHtml(s.group)}</strong> (${escapeHtml(s.seats)}): ${escapeHtml(s.slots)}</div>`
          )
          .join("");
        const roleBadges = [];
        if (c.is_retake) roleBadges.push(`<span class="pill pill-teal">Cải thiện (${escapeHtml(c.retake_grade || "")})</span>`);
        if (c.focus_score >= 2) roleBadges.push(`<span class="pill pill-emerald">Trọng tâm</span>`);
        if (c.specialty_groups.length) roleBadges.push(`<span class="pill pill-cobalt">${escapeHtml(c.specialty_groups.join("/"))}</span>`);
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
      .join("");

    // Excluded table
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
  }

  /* ---- API Flows ---- */
  async function refreshState() {
    const data = await apiGet("/api/state");
    state.hasWorkspace = data.has_workspace;
    state.hasCache = data.has_cache;
    state.workspaceMeta = data.workspace_meta;
    state.filter = data.filter;
    state.result = data.result;
    if (data.filter) applyFilterToForm(data.filter);
    renderApp();
    if (data.scan && data.scan.status === "running") {
      showScanBanner(data.scan);
      startScanPolling();
    }
  }

  async function runSolve() {
    const btn = $("btnSolve");
    btn.disabled = true;
    btn.textContent = "Đang giải CP-SAT...";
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
    } finally {
      btn.disabled = false;
      btn.textContent = "Giải lại CP-SAT ngay";
    }
  }

  async function loadWorkspace(source) {
    try {
      const data = await apiPost("/api/workspace/load", { source });
      state.filter = data.filter;
      state.result = data.result;
      state.creditFilter = "ALL";
      await refreshState();
      switchTab("clusters");
    } catch (err) {
      alert(`Không thể nạp dữ liệu: ${err.message}`);
    }
  }

  function showScanBanner(scan) {
    const banner = $("scanBanner");
    banner.hidden = false;
    const isErr = scan.status === "error";
    banner.classList.toggle("is-error", isErr);
    $("scanSpinner").hidden = isErr || scan.status === "done";
    $("scanMessage").textContent = isErr ? `Lỗi quét MyBK: ${scan.error}` : scan.message || "Đang quét MyBK...";
    $("scanAuditMeta").textContent = `Chỉ đọc 100%: ${scan.allowed_requests || 0} yêu cầu .action cho phép • ${scan.blocked_requests || 0} yêu cầu bị chặn`;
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

  /* ---- Login Modal ---- */
  function openLoginModal() {
    $("loginModal").hidden = false;
    $("loginFormError").hidden = true;
    if (state.loginMode === "credentials") {
      $("inpMybkUser").focus();
    }
  }

  function closeLoginModal() {
    $("loginModal").hidden = true;
    $("inpMybkPass").value = "";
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

  /* ---- Event Bindings ---- */
  $("btnOpenLogin").addEventListener("click", openLoginModal);
  $("btnLandingLogin").addEventListener("click", openLoginModal);
  $("btnCloseModal").addEventListener("click", closeLoginModal);
  $("btnCancelModal").addEventListener("click", closeLoginModal);
  $("loginModal").addEventListener("click", (e) => {
    if (e.target === $("loginModal")) closeLoginModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("loginModal").hidden) closeLoginModal();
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
      closeLoginModal();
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

  $("filterForm").addEventListener("submit", (e) => {
    e.preventDefault();
    runSolve();
  });

  $("btnResetFilters").addEventListener("click", () => {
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
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("creditFilterChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tc]");
    if (!btn) return;
    state.creditFilter = btn.dataset.tc;
    renderCreditChips();
    renderClusters();
  });

  $("inpClusterSearch").addEventListener("input", (e) => {
    state.clusterQuery = e.target.value;
    renderClusters();
  });

  $("inpCandidateSearch").addEventListener("input", (e) => {
    state.candidateQuery = e.target.value;
    renderAuditTab();
  });

  $("inpExcludedSearch").addEventListener("input", (e) => {
    state.excludedQuery = e.target.value;
    renderAuditTab();
  });

  $("clusterList").addEventListener("click", async (e) => {
    const inspectBtn = e.target.closest("[data-inspect-rank]");
    if (inspectBtn) {
      state.selectedRank = Number(inspectBtn.dataset.inspectRank);
      renderClusters();
      renderSelectedPlan();
      switchTab("schedule");
      return;
    }
    const expBtn = e.target.closest("[data-export-rank]");
    if (expBtn) {
      const rank = Number(expBtn.dataset.exportRank);
      const { blob, disposition } = await apiPost("/api/export/plan.csv", { rank });
      downloadCsvBlob(blob, `hcmut_plan_${rank}.csv`, disposition);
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

  $("candidatesTableBody").addEventListener("click", (e) => {
    const pinBtn = e.target.closest("[data-toggle-pin]");
    if (pinBtn) {
      const code = pinBtn.dataset.togglePin;
      if (state.pinnedCodes.has(code)) {
        state.pinnedCodes.delete(code);
      } else {
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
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

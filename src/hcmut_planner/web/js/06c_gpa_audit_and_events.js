  function classifyGpaAuditItem(item) {
    const rawStatus = String(item?.gpa_status || "").toLowerCase();
    const letter = String(item?.letter || "").trim().toUpperCase();
    const inCtdt = item?.in_ctdt !== false;
    const counted = Boolean(item?.counted_in_gpa);
    const attempts = Math.max(1, Number(item?.attempts) || 1);
    const retakeTc = Math.max(0, Number(item?.retake_credits) || 0);

    let status = rawStatus;
    if (!status) {
      if (letter === "MT" || letter === "DT") status = "exempt";
      else if (letter === "F" && counted) status = "failed_in_gpa";
      else if (!counted) status = "non_gpa";
      else if (!inCtdt) status = "outside_ctdt";
      else status = "counted";
    }

    const isCounted = counted || status === "counted" || status === "failed_in_gpa";
    const isExemptOrNonGpa = status === "exempt" || status === "non_gpa" || (!counted && status !== "outside_ctdt");
    const isOutside = !inCtdt || status === "outside_ctdt";
    const isFailedOrRetake = letter === "F" || status === "failed_in_gpa" || attempts > 1 || retakeTc > 0;

    return { status, letter, inCtdt, counted, attempts, isCounted, isExemptOrNonGpa, isOutside, isFailedOrRetake };
  }

  function renderGpaAuditTable() {
    const detailsEl = $("gpaAuditDetails");
    const tbody = $("gpaAuditTableBody");
    if (!detailsEl || !tbody) return;
    const summary = getFallbackGpaSummary();
    const graded = Array.isArray(summary.graded_courses) ? summary.graded_courses : [];

    const enriched = graded.map((item) => ({ item, meta: classifyGpaAuditItem(item) }));
    const counts = {
      all: enriched.length,
      counted: enriched.filter((e) => e.meta.isCounted).length,
      exempt_non_gpa: enriched.filter((e) => e.meta.isExemptOrNonGpa).length,
      outside_ctdt: enriched.filter((e) => e.meta.isOutside).length,
      failed_retake: enriched.filter((e) => e.meta.isFailedOrRetake).length,
    };

    if ($("gpaAuditSummaryTitle")) {
      $("gpaAuditSummaryTitle").textContent = `Đối chiếu bảng điểm & tín chỉ (${counts.all} môn)`;
    }
    if ($("gpaAuditSummaryMeta")) {
      const metaParts = [`${counts.counted} tính GPA`];
      if (counts.exempt_non_gpa > 0) metaParts.push(`${counts.exempt_non_gpa} miễn/0 TC`);
      if (counts.outside_ctdt > 0) metaParts.push(`${counts.outside_ctdt} ngoài CTĐT`);
      if (counts.failed_retake > 0) metaParts.push(`${counts.failed_retake} F/học lại`);
      $("gpaAuditSummaryMeta").textContent = counts.all > 0 ? metaParts.join(" · ") : "Chưa có dữ liệu bảng điểm";
    }

    const filterLabels = {
      all: "Tất cả",
      counted: "Tính GPA",
      exempt_non_gpa: "Miễn / Không tính GPA",
      outside_ctdt: "Ngoài CTĐT",
      failed_retake: "Điểm F / Học lại",
    };
    const activeFilter = state.gpa.auditFilter || "all";
    document.querySelectorAll("#gpaAuditFilters [data-gpa-audit-filter]").forEach((btn) => {
      const fk = btn.dataset.gpaAuditFilter;
      const on = fk === activeFilter;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
      btn.textContent = `${filterLabels[fk] || fk} (${counts[fk] ?? 0})`;
    });

    const filtered = enriched.filter(({ meta }) => {
      if (activeFilter === "counted") return meta.isCounted;
      if (activeFilter === "exempt_non_gpa") return meta.isExemptOrNonGpa;
      if (activeFilter === "outside_ctdt") return meta.isOutside;
      if (activeFilter === "failed_retake") return meta.isFailedOrRetake;
      return true;
    });

    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted gpa-audit-empty">Không có môn nào khớp bộ lọc này.</td></tr>`;
      return;
    }

    const statusBadge = (meta) => {
      if (meta.status === "exempt") return `<span class="gpa-audit-tag is-neutral">Miễn (${escapeHtml(meta.letter || "MT")})</span>`;
      if (meta.status === "non_gpa") return `<span class="gpa-audit-tag is-neutral">Không tính GPA</span>`;
      if (meta.status === "failed_in_gpa") return `<span class="gpa-audit-tag is-rose">Chưa đạt · Tính GPA</span>`;
      if (meta.status === "outside_ctdt") {
        return meta.counted
          ? `<span class="gpa-audit-tag is-amber">Ngoài CTĐT · Tính GPA</span>`
          : `<span class="gpa-audit-tag is-amber">Ngoài CTĐT</span>`;
      }
      return `<span class="gpa-audit-tag is-emerald">Tính GPA</span>`;
    };

    tbody.innerHTML = filtered
      .map(({ item, meta }) => {
        const code = String(item.code || "").trim().toUpperCase();
        const name = String(item.name || code || "Môn học").trim();
        const credits = Math.max(0, Number(item.credits) || 0);
        const letter = meta.letter || "--";
        const gpa4Str =
          item.gpa4 != null && Number.isFinite(Number(item.gpa4))
            ? Number(item.gpa4).toFixed(1)
            : "--";
        const scoreStr =
          item.score != null && Number.isFinite(Number(item.score))
            ? Number(item.score).toFixed(1)
            : "";
        const gradeTone =
          letter === "F"
            ? "is-rose"
            : ["A+", "A", "B+"].includes(letter)
              ? "is-emerald"
              : ["D", "D+", "C"].includes(letter)
                ? "is-amber"
                : "is-neutral";
        const blockTxt = String(item.block_label || item.catalog || "").trim();
        const blockHtml = blockTxt
          ? `<span class="gpa-audit-block">${escapeHtml(blockTxt)}</span>`
          : !meta.inCtdt
            ? `<span class="gpa-audit-block is-muted">Ngoài CTĐT</span>`
            : "";
        const extraOutsideBadge =
          !meta.inCtdt && meta.status !== "outside_ctdt"
            ? `<span class="gpa-audit-tag is-amber">Ngoài CTĐT</span>`
            : "";
        const attemptsHtml =
          meta.attempts > 1
            ? `<span class="pill pill-amber num">${meta.attempts} lần</span>`
            : `<span class="num muted">1</span>`;

        return `
          <tr>
            <td class="mono"><strong>${escapeHtml(code)}</strong></td>
            <td class="gpa-audit-name-cell">${escapeHtml(name)}</td>
            <td class="num">${credits}</td>
            <td class="num">
              <span class="gpa-audit-grade ${gradeTone}">${escapeHtml(letter)}</span>
              <span class="muted">${escapeHtml(gpa4Str)}${scoreStr ? ` (${escapeHtml(scoreStr)})` : ""}</span>
            </td>
            <td>
              <div class="gpa-audit-status-cell">
                ${blockHtml}
                ${statusBadge(meta)}
                ${extraOutsideBadge}
              </div>
            </td>
            <td class="num">${attemptsHtml}</td>
          </tr>`;
      })
      .join("");
  }

  function importSelectedPlanCoursesToGpa() {
    const summary = getFallbackGpaSummary();
    const plan = getPlanByRankOrVariant(state.selectedRank);
    const existingCodes = new Set(
      state.gpa.activeCourses.map((c) => String(c.code || "").trim().toUpperCase()).filter(Boolean)
    );
    const gradedByCode = new Map();
    for (const g of summary.graded_courses || []) {
      const c = String(g.code || "").trim().toUpperCase();
      if (c) gradedByCode.set(c, g);
    }
    const retakeByCode = new Map();
    for (const r of summary.retake_candidates || []) {
      const c = String(r.code || "").trim().toUpperCase();
      if (c) retakeByCode.set(c, r);
    }

    const rawList = [];
    let sourceLabel = "phương án Xếp lịch";
    if (plan) {
      sourceLabel = `Phương án #${plan.rank}`;
      const steps = Array.isArray(plan.steps) ? plan.steps : [];
      if (steps.length) {
        for (const st of steps) {
          if (!st || String(st.action || "").trim().toUpperCase() === "HỦY MÔN Đ1") continue;
          rawList.push(st);
        }
      } else if (Array.isArray(plan.added_courses) && plan.added_courses.length) {
        for (const c of plan.added_courses) rawList.push(c);
      }
    }
    if (!rawList.length && Array.isArray(summary.planned_courses)) {
      for (const c of summary.planned_courses) rawList.push(c);
    }

    if (!rawList.length) {
      showToast("Chưa có phương án xếp lịch để nhập môn vào bảng tính GPA.", "warn");
      return;
    }

    let addedCount = 0;
    let skippedNonGpa = 0;
    for (const src of rawList) {
      const code = String(src.code || "").trim().toUpperCase();
      if (!code || existingCodes.has(code)) continue;
      if (isNonGpaCourseClient(src)) {
        skippedNonGpa += 1;
        continue;
      }
      const credits = Number(src.credits);
      if (!Number.isFinite(credits) || credits <= 0) {
        skippedNonGpa += 1;
        continue;
      }
      const gradedMatch = gradedByCode.get(code);
      const retakeMatch = retakeByCode.get(code);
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
        credits,
        catalog: String(src.catalog || ""),
        source: "plan",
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
      existingCodes.add(code);
      addedCount += 1;
    }

    if (addedCount > 0) {
      renderGpaAddCourseSelect();
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      const skipNote = skippedNonGpa > 0 ? ` (bỏ qua ${skippedNonGpa} môn 0 TC/không tính GPA)` : "";
      showToast(`Đã thêm ${addedCount} môn từ ${sourceLabel}${skipNote}`);
    } else {
      showToast(`Tất cả môn tính GPA trong ${sourceLabel} đã có sẵn trong bảng tính.`);
    }
  }

  function renderGpaScaleTable() {
    const tbody = $("gpaScaleTableBody");
    if (!tbody) return;
    const scale = getGpaScale();
    tbody.innerHTML = scale
      .map(
        (row) => `
          <tr>
            <td class="num"><strong>${escapeHtml(row.letter)}</strong></td>
            <td class="num">${Number(row.min_score).toFixed(1)} – ${Number(row.max_score).toFixed(1)}</td>
            <td class="num">${Number(row.gpa4).toFixed(1)}</td>
            <td>${escapeHtml(row.label || "")}</td>
          </tr>`
      )
      .join("");
  }

  function renderGpaFull() {
    if (!$("viewGpa")) return;
    if ($("inpGpaTargetCum") && document.activeElement !== $("inpGpaTargetCum")) {
      $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
    }
    if ($("chkGpaShowB")) {
      $("chkGpaShowB").checked = state.gpa.showBRetakes;
    }
    renderGpaProgramStrip();
    renderGpaAddCourseSelect();
    syncGpaCalcModeUi();
    const projection = computeGpaProjection();
    renderGpaActiveCoursesList(projection);
    renderGpaRetakesList(projection);
    renderGpaAuditTable();
    renderGpaScaleTable();
    updateGpaSummaryInPlace(projection);
  }

  function syncGpaStudioWithWorkspace() {
    if (!$("viewGpa")) return;
    const summary = getFallbackGpaSummary();
    const key = getGpaStorageKey(summary);
    const fp = computeGpaDataFingerprint(summary);
    if (state.gpa.initializedKey !== key) {
      closeGpaProgramPicker();
      initGpaStateForWorkspace(key, summary, false);
      renderGpaFull();
      return;
    }
    if (state.gpa.dataFingerprint !== fp) {
      state.gpa.dataFingerprint = fp;
      renderGpaProgramStrip();
      renderGpaAddCourseSelect();
      renderGpaRetakesList();
      renderGpaAuditTable();
      updateGpaSummaryInPlace();
      return;
    }
    renderGpaProgramStrip();
    renderGpaAddCourseSelect();
    updateGpaSummaryInPlace();
  }

  function autoAssignCourseTargets() {
    const p = computeGpaProjection();
    const gradedByCode = new Map();
    for (const g of p.summary?.graded_courses || []) {
      if (g?.code) gradedByCode.set(String(g.code).trim().toUpperCase(), g);
    }

    const pendingEntries = [];
    for (const course of state.gpa.activeCourses) {
      const tc = Math.max(0, Number(course.credits) || 0);
      if (!course.included || tc <= 0) continue;
      const ev = evaluateGpaCourse(course);
      if (ev.isCompleted) continue;

      let achievable = [...GPA_AUTO_STEPS];
      if (ev.status === "pending" && typeof ev.calcForLetter === "function") {
        const filtered = GPA_AUTO_STEPS.filter((l) => ev.calcForLetter(l).kind !== "impossible");
        if (filtered.length) achievable = filtered;
        else achievable = ["D"];
      }
      const code = String(course.code || "").trim().toUpperCase();
      const gradedRec = code ? gradedByCode.get(code) : null;
      const isPriorCounted =
        (course.is_retake && course.prior_gpa4 != null) ||
        Boolean(gradedRec && gradedRec.counted_in_gpa);
      const rawPrior =
        course.prior_gpa4 != null
          ? Number(course.prior_gpa4)
          : gradedRec?.gpa4 != null
            ? Number(gradedRec.gpa4)
            : 0;
      const floor = isPriorCounted ? Math.max(0, Math.min(4, Number.isFinite(rawPrior) ? rawPrior : 0)) : 0;

      pendingEntries.push({
        course,
        ev,
        credits: tc,
        floor,
        achievable,
        stepIdx: 0,
      });
    }

    if (!pendingEntries.length) {
      showToast("Không có môn đang học chưa có điểm để chia mục tiêu.");
      return;
    }

    const targetPts4 = p.targetCum * p.projGpaCredits;
    const achievedPts = () => {
      let pts = p.fixedPts4;
      for (const e of pendingEntries) {
        const g4 = gradeRow(e.achievable[e.stepIdx]).gpa4;
        pts += e.credits * Math.max(0, g4 - e.floor);
      }
      return pts;
    };
    const nextImprovingIdx = (entry) => {
      for (let i = entry.stepIdx + 1; i < entry.achievable.length; i += 1) {
        const g4 = gradeRow(entry.achievable[i]).gpa4;
        if (g4 > entry.floor + 1e-9) return i;
      }
      return -1;
    };

    // Start at the lowest achievable step and evenly bump the lowest effective-grade course (prefer higher credits)
    let guard = 0;
    while (achievedPts() < targetPts4 - 1e-9 && guard < 200) {
      guard += 1;
      const candidates = pendingEntries.filter((e) => nextImprovingIdx(e) !== -1);
      if (!candidates.length) break;
      candidates.sort((a, b) => {
        const gA = Math.max(a.floor, gradeRow(a.achievable[a.stepIdx]).gpa4);
        const gB = Math.max(b.floor, gradeRow(b.achievable[b.stepIdx]).gpa4);
        if (Math.abs(gA - gB) > 1e-9) return gA - gB;
        return b.credits - a.credits;
      });
      const pick = candidates[0];
      pick.stepIdx = nextImprovingIdx(pick);
    }

    const reached = achievedPts() >= targetPts4 - 1e-9;
    for (const e of pendingEntries) {
      const nextLetter = e.achievable[e.stepIdx];
      e.course.targetLetter = nextLetter;
      const card = document.querySelector(`[data-gpa-course-id="${e.course.id}"]`);
      const sel = card?.querySelector("[data-course-target]");
      if (sel) sel.value = nextLetter;
      updateGpaCourseCardInPlace(e.course.id);
    }

    updateGpaSummaryInPlace();
    saveGpaStateToStorage();

    if (reached) {
      showToast(`Đã tự chia mục tiêu vào ${pendingEntries.length} môn để đạt GPA ${p.targetCum.toFixed(2)}`);
    } else {
      showToast(
        `Đã đặt mục tiêu tối đa khả thi — kết hợp thêm môn cải thiện để đạt ${p.targetCum.toFixed(2)}`
      );
    }
  }

  /* ---- GPA Studio Event Bindings ---- */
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
    const priorGpa4 = isRetake ? gradeRow(priorLetter).gpa4 : null;
    const priorScore = isRetake ? gradeRow(priorLetter).representative_score : null;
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

  function editCourseScore(course, field, raw, component = null) {
    const value = raw.trim() === "" ? null : Number(raw);
    const number = Number.isFinite(value) ? value : null;
    if (field === "manual") {
      course.manualScore = number;
    } else {
      if (field === "weight") component.weight = Math.max(0, number ?? 0);
      else component.score = number;
      course.manualScore = null;
    }
    const grade = evaluateGpaCourse(course);
    if (grade.isCompleted && grade.letter) course.targetLetter = grade.letter;
  }

  function refreshGpaDraft(courseId) {
    updateGpaCourseCardInPlace(courseId);
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  }

  $("gpaActiveList")?.addEventListener("input", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-manual-score]")) {
      editCourseScore(course, "manual", e.target.value);
      refreshGpaDraft(courseId);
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
    } else if (compField === "weight" || compField === "score") {
      editCourseScore(course, compField, e.target.value, comp);
      const manual = card.querySelector("[data-manual-score]");
      if (manual) manual.value = "";
    }
    refreshGpaDraft(courseId);
  });

  $("gpaActiveList")?.addEventListener("change", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-course-include]")) {
      course.included = Boolean(e.target.checked);
      refreshGpaDraft(courseId);
      return;
    }
    if (e.target.matches("[data-course-target]")) {
      course.targetLetter = e.target.value;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
      refreshGpaDraft(courseId);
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
        refreshGpaDraft(courseId);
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
      refreshGpaDraft(courseId);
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

  function editRetakeDraft(draft, code, cand, changes) {
    const previous = draft.retakeSelections[code] || {
      selected: false, targetLetter: defaultRetakeTarget(cand.current_letter),
    };
    draft.retakeSelections[code] = { ...previous, ...changes };
    return draft.retakeSelections[code];
  }

  $("gpaRetakeList")?.addEventListener("change", (e) => {
    const row = e.target.closest("[data-retake-code]");
    const code = row?.dataset.retakeCode;
    if (!code) return;
    const summary = getFallbackGpaSummary();
    const cand = summary.retake_candidates.find((c) => String(c.code).toUpperCase() === code);
    if (!cand) return;
    const change = e.target.matches("[data-retake-toggle]")
      ? { selected: e.target.checked } : { targetLetter: e.target.value };
    const selected = editRetakeDraft(state.gpa, code, cand, change);
    const projection = computeGpaProjection(state.gpa, summary);
    row.classList.toggle("is-selected", selected.selected);
    const info = formatRetakeImpactInfo(cand, selected.targetLetter, projection.baseGpaCredits, projection.curGpa4);
    row.querySelector("[data-retake-impact]").textContent = info.text;
    const help = row.querySelector(".inline-help-btn");
    if (help) {
      const term = state.workspaceMeta?.term || state.workspaceMeta?.dot_dk_name || "kỳ này";
      help.dataset.helpBody = retakeHelp(cand, info, term);
    }
    updateGpaSummaryInPlace(projection);
    saveGpaStateToStorage();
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


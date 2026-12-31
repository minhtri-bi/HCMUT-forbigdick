  function filterMatchesPatch(currentFilter, patch) {
    if (!currentFilter || !patch || typeof patch !== "object") return false;
    const cur = currentFilter;

    if (Array.isArray(patch.allowed_prefixes)) {
      const curPref = (Array.isArray(cur.allowed_prefixes) ? cur.allowed_prefixes : [])
        .map((p) => String(p || "").trim().toUpperCase())
        .filter(Boolean)
        .sort()
        .join(",");
      const patPref = patch.allowed_prefixes
        .map((p) => String(p || "").trim().toUpperCase())
        .filter(Boolean)
        .sort()
        .join(",");
      if (curPref !== patPref) return false;
    }

    if (patch.focus_track !== undefined) {
      const selOpts = $("selFocus")
        ? Array.from($("selFocus").options).map((o) => String(o.value))
        : [];
      const targetTrack =
        !selOpts.length || selOpts.includes(String(patch.focus_track))
          ? String(patch.focus_track)
          : selOpts.includes("all")
            ? "all"
            : selOpts[0];
      if (String(cur.focus_track || "") !== targetTrack) return false;
    }

    if (patch.rank_mode !== undefined && String(cur.rank_mode || "balanced") !== String(patch.rank_mode)) {
      return false;
    }
    if (patch.min_credits !== undefined && Number(cur.min_credits) !== Number(patch.min_credits)) {
      return false;
    }
    if (patch.max_credits !== undefined && Number(cur.max_credits) !== Number(patch.max_credits)) {
      return false;
    }
    if (patch.max_workload !== undefined && Number(cur.max_workload) !== Number(patch.max_workload)) {
      return false;
    }
    if (patch.tier2_mode !== undefined) {
      const curTier2 = resolveEffectiveTier2Mode(cur);
      if (String(curTier2) !== String(patch.tier2_mode)) return false;
    }
    if (patch.allow_retake !== undefined) {
      const curAllowRetake = cur.tier2_mode === "new_only" ? false : Boolean(cur.allow_retake);
      if (curAllowRetake !== Boolean(patch.allow_retake)) return false;
    }
    if (
      patch.retake_min_grade !== undefined &&
      patch.tier2_mode !== "new_only" &&
      patch.allow_retake !== false
    ) {
      if (String(cur.retake_min_grade || "C+") !== String(patch.retake_min_grade)) return false;
    }
    if (patch.max_d1_edits !== undefined) {
      const curMaxD1 = cur.allow_d1_edits === false ? 0 : Number(cur.max_d1_edits ?? 2);
      if (curMaxD1 !== Number(patch.max_d1_edits)) return false;
    }
    return true;
  }

  function applySmartPreset(preset) {
    if (!preset || !preset.filter_patch) return;
    const patch = preset.filter_patch;
    const cur = readFilterFromControls();
    const nextFlt = { ...cur };

    if (Array.isArray(patch.allowed_prefixes)) {
      nextFlt.allowed_prefixes = patch.allowed_prefixes
        .map((p) => String(p || "").trim().toUpperCase())
        .filter(Boolean);
    }
    if (patch.focus_track !== undefined) nextFlt.focus_track = String(patch.focus_track);
    if (patch.rank_mode !== undefined) nextFlt.rank_mode = String(patch.rank_mode);
    if (patch.min_credits !== undefined) nextFlt.min_credits = Number(patch.min_credits);
    if (patch.max_credits !== undefined) nextFlt.max_credits = Number(patch.max_credits);
    if (patch.max_workload !== undefined) nextFlt.max_workload = Number(patch.max_workload);
    if (patch.tier2_mode !== undefined) {
      nextFlt.tier2_mode = String(patch.tier2_mode);
      nextFlt.prefer_retake_over_hard_specialty = nextFlt.tier2_mode === "prefer_retake";
    }
    if (patch.allow_retake !== undefined) {
      nextFlt.allow_retake = Boolean(patch.allow_retake);
      if (
        !nextFlt.allow_retake &&
        (!patch.tier2_mode || patch.tier2_mode === "balanced" || patch.tier2_mode === DEFAULT_TIER2_MODE)
      ) {
        nextFlt.tier2_mode = "new_only";
      }
    } else if (patch.tier2_mode !== undefined) {
      nextFlt.allow_retake = nextFlt.tier2_mode !== "new_only";
    }
    if (patch.retake_min_grade !== undefined) {
      nextFlt.retake_min_grade = String(patch.retake_min_grade);
    }
    if (patch.max_d1_edits !== undefined) {
      const d1Edits = Math.max(0, Math.min(6, Math.round(Number(patch.max_d1_edits))));
      nextFlt.max_d1_edits = d1Edits;
      nextFlt.allow_d1_edits = d1Edits > 0;
    }

    applyFilterToControls(nextFlt);
    renderSmartProfileStrip(state.result?.student_profile || null);
    showToast(`Đã áp dụng bộ ĐKMH: ${preset.title || "Đề xuất"}`);
    scheduleAutoSolve(0);
  }

  const SMART_ALT_SHORT_LABELS = {
    gpa_boost_plan: "Kéo GPA",
    exam_safe_balance: "Chống ngợp Lab",
    d2_safe_keep: "Giữ Đợt 1",
    on_track_recovery: "Gỡ môn chốt",
    balanced_progress: "Cân bằng",
  };

  function formatSemesterProgressSummary(progSum) {
    if (
      !progSum ||
      (progSum.current_semester == null &&
        progSum.effective_semester == null &&
        !progSum.pace_status)
    ) {
      return { text: "", tip: "" };
    }
    const curSem = progSum.current_semester != null ? Number(progSum.current_semester) : null;
    const effSem = progSum.effective_semester != null ? Number(progSum.effective_semester) : null;
    const activeTermTxt = progSum.active_term ? ` (${String(progSum.active_term).trim()})` : "";
    const planTermTxt = progSum.planning_term ? ` (${String(progSum.planning_term).trim()})` : "";
    let semLabel = "";
    let semTip = "";
    if (curSem != null && effSem != null && curSem < effSem) {
      semLabel = `Đang HK ${curSem} → Xếp HK ${effSem}`;
      semTip = `Đang học HK ${curSem}${activeTermTxt} · Đang xếp lịch ĐKMH cho HK ${effSem}${planTermTxt}`;
    } else if (curSem != null && (effSem == null || curSem === effSem)) {
      semLabel = `Đang HK ${curSem}`;
      semTip = `Đang học học kỳ ${curSem}`;
    } else if (effSem != null) {
      semLabel = `Xếp HK ${effSem}`;
      semTip = `Đang xếp lịch ĐKMH cho HK ${effSem}${planTermTxt}`;
    }
    const text = [semLabel, progSum.pace_status ? String(progSum.pace_status) : ""]
      .filter(Boolean)
      .join(" · ");
    return { text, tip: semTip };
  }

  function renderSmartProfileStrip(studentProfile) {
    const sectionEl = $("drawerSmartSection");
    const dotEl = $("filterSuggestDot");
    const stripEl = $("smartProfileStrip");
    if (sectionEl) {
      sectionEl.hidden = !studentProfile;
    }
    if (!studentProfile) {
      if (dotEl) dotEl.hidden = true;
      if (stripEl) {
        stripEl.hidden = true;
        stripEl.innerHTML = "";
      }
      return false;
    }

    const prog = studentProfile.program_detection || {};
    const cls = studentProfile.class_detection || {};
    const progSum = studentProfile.progress_summary || {};
    const rec = studentProfile.recommended_preset || null;
    const alts = Array.isArray(studentProfile.alternative_presets)
      ? studentProfile.alternative_presets.slice(0, 2)
      : [];

    const curFlt = state.filter || readFilterFromControls();
    const isRecApplied = Boolean(rec?.filter_patch && filterMatchesPatch(curFlt, rec.filter_patch));
    if (dotEl) {
      dotEl.hidden = !studentProfile || isRecApplied;
    }

    if (!stripEl) return false;

    const metaParts = [];
    if (cls.prefix) {
      const shortCls = abbreviatePrefixLabel(cls.label) || cls.label || "";
      metaParts.push(`Lớp ${cls.prefix}${shortCls ? ` · ${shortCls}` : ""}`);
    }
    const semInfo = formatSemesterProgressSummary(progSum);
    if (semInfo.text) {
      metaParts.push(semInfo.text);
    }
    if (!metaParts.length && prog.major) {
      metaParts.push(prog.major);
    }
    const metaTip = [
      cls.reason,
      prog.faculty,
      prog.major,
      prog.applicable_label || prog.cohort,
      semInfo.tip,
    ]
      .filter(Boolean)
      .join(" · ");
    const metaHtml = metaParts.length
      ? `<div class="smart-strip-meta num" title="${escapeHtml(metaTip)}">${escapeHtml(metaParts.join(" · "))}</div>`
      : "";

    const shortWhy = String(rec?.rationale_short || "").trim();
    const fullWhy = String(rec?.rationale || "").trim();
    const showWhyToggle = Boolean(fullWhy && fullWhy !== shortWhy);
    const rationaleHtml = rec
      ? `<div class="smart-strip-rationale">
           <strong>${escapeHtml(rec.title || "")}</strong>${shortWhy ? ` · ${escapeHtml(shortWhy)}` : ""}
           ${showWhyToggle ? `<button type="button" class="text-btn smart-why-btn" data-smart-why aria-expanded="false">Vì sao?</button>` : ""}
           ${showWhyToggle ? `<div class="smart-strip-why muted" data-smart-why-body hidden>${escapeHtml(fullWhy)}</div>` : ""}
         </div>`
      : "";

    let recBtnHtml = "";
    if (rec && rec.filter_patch) {
      recBtnHtml = isRecApplied
        ? `<button type="button" class="btn btn-xs smart-apply-btn is-applied" id="btnApplySmartPreset" aria-pressed="true" title="Bộ lọc hiện tại đã khớp đề xuất này">✓ Đang áp dụng</button>`
        : `<button type="button" class="btn btn-primary btn-xs smart-apply-btn" id="btnApplySmartPreset" aria-pressed="false" title="${escapeHtml(rec.rationale || rec.title || "Áp dụng bộ lọc đề xuất")}">Áp dụng đề xuất</button>`;
    }

    const altBtnsHtml = alts
      .map((alt) => {
        const altId = String(alt.id || "");
        const altApplied = alt.filter_patch ? filterMatchesPatch(curFlt, alt.filter_patch) : false;
        const shortLabel = SMART_ALT_SHORT_LABELS[altId] || alt.title || altId;
        const fullTip = [alt.title, alt.rationale].filter(Boolean).join(" — ");
        return `<button type="button" class="btn btn-secondary btn-xs smart-alt-btn${altApplied ? " is-applied" : ""}" data-smart-preset="${escapeHtml(altId)}" title="${escapeHtml(fullTip)}">${escapeHtml(shortLabel)}</button>`;
      })
      .join("");

    stripEl.hidden = false;
    stripEl.innerHTML = `
      ${metaHtml}
      ${rationaleHtml}
      <div class="smart-strip-actions">
        ${recBtnHtml}
        ${altBtnsHtml}
      </div>`;
    return true;
  }

  function renderPlanDock(plan) {
    const dock = $("planDock");
    const vitalsEl = $("planVitals");
    const ctaBtn = $("btnDockOpenSteps");
    if (!dock || !vitalsEl) return;

    if (!plan) {
      vitalsEl.innerHTML = "";
      if (ctaBtn) ctaBtn.hidden = true;
      dock.hidden = true;
      return;
    }

    dock.hidden = false;
    const steps = Array.isArray(plan.steps) ? plan.steps : [];
    const items = [];

    const studyDays = Number(plan.study_days ?? 0);
    const maxDaily = Number(plan.max_daily_periods ?? 0);
    const earlyLate = Number(plan.early_late_count ?? 0);
    const rhythmTip = `Tối đa ${maxDaily} tiết/ngày${earlyLate > 0 ? ` · ${earlyLate} tiết sớm/trễ` : ""}`;
    items.push(`<span class="vital-text" title="${escapeHtml(rhythmTip)}">${studyDays} ngày</span>`);
    if (maxDaily > 0) {
      items.push(`<span class="vital-text">Tối đa ${maxDaily} tiết/ngày</span>`);
    }

    const tightCount = Array.isArray(plan.tight_warnings) ? plan.tight_warnings.length : 0;
    if (tightCount > 0) {
      items.push(`<span class="vital-text is-warn">${tightCount} lớp sát chỗ</span>`);
    }

    vitalsEl.innerHTML = items.join(`<span class="vital-sep" aria-hidden="true">·</span>`);

    const actionSteps = steps.filter((s) => String(s.step).startsWith("Bước")).length;
    if (ctaBtn) {
      ctaBtn.hidden = false;
      ctaBtn.textContent =
        actionSteps > 0 ? `Mở Trợ lý (${actionSteps} bước) →` : "Trợ lý ĐKMH →";
    }
  }

  const MYBK_DKMH_URL = "https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action";

  function parseViDateTime(raw) {
    if (!raw) return null;
    const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?$/.exec(String(raw).trim());
    if (!m) return null;
    const [, dd, mm, yyyy, hh = "0", mi = "0"] = m;
    const dt = new Date(Number(yyyy), Number(mm) - 1, Number(dd), Number(hh), Number(mi), 0);
    return Number.isNaN(dt.getTime()) ? null : dt;
  }

  function formatCountdownVi(diffMs) {
    const totalMin = Math.max(1, Math.floor(diffMs / 60000));
    const days = Math.floor(totalMin / 1440);
    const hours = Math.floor((totalMin % 1440) / 60);
    const mins = totalMin % 60;
    if (days > 0) return `${days} ngày ${hours} giờ`;
    if (hours > 0) return `${hours} giờ ${mins} phút`;
    return `${mins} phút`;
  }

  function formatGcalUtcStamp(dt) {
    const pad = (n) => String(n).padStart(2, "0");
    return (
      `${dt.getUTCFullYear()}${pad(dt.getUTCMonth() + 1)}${pad(dt.getUTCDate())}` +
      `T${pad(dt.getUTCHours())}${pad(dt.getUTCMinutes())}${pad(dt.getUTCSeconds())}Z`
    );
  }

  function getSelectedPlan() {
    const clusters = state.result?.clusters || [];
    if (!clusters.length) return null;
    const base = clusters.find((c) => c.rank === state.selectedRank) || clusters[0] || null;
    if (!base) return null;
    return state.activeVariantByRank?.[base.rank] || base;
  }

  function getSelectedVariantIndex(rankOverride = null) {
    const clusters = state.result?.clusters || [];
    const targetRank =
      rankOverride != null && Number.isFinite(Number(rankOverride))
        ? Number(rankOverride)
        : Number(state.selectedRank || clusters[0]?.rank || 1);
    const activeVar = state.activeVariantByRank?.[targetRank];
    const raw = Number(activeVar?.variant_index || 1);
    return Number.isFinite(raw) ? Math.max(1, Math.min(30, Math.round(raw))) : 1;
  }

  function parseViDateTimeHcm(raw, defaultHour = 8, defaultMinute = 0, defaultSecond = 0) {
    if (!raw) return null;
    const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(
      String(raw).trim()
    );
    if (!m) return null;
    const dd = Number(m[1]);
    const mm = Number(m[2]);
    const yyyy = Number(m[3]);
    const hh = m[4] !== undefined ? Number(m[4]) : defaultHour;
    const mi = m[5] !== undefined ? Number(m[5]) : defaultMinute;
    const ss = m[6] !== undefined ? Number(m[6]) : defaultSecond;
    if (
      mm < 1 ||
      mm > 12 ||
      dd < 1 ||
      dd > 31 ||
      hh < 0 ||
      hh > 23 ||
      mi < 0 ||
      mi > 59 ||
      ss < 0 ||
      ss > 59
    ) {
      return null;
    }
    const utcMs = Date.UTC(yyyy, mm - 1, dd, hh - 7, mi, ss);
    const dt = new Date(utcMs);
    return Number.isNaN(dt.getTime()) ? null : dt;
  }

  function formatViDateTimeHcm(dt) {
    const vn = new Date(dt.getTime() + 7 * 3600 * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(vn.getUTCDate())}/${pad(vn.getUTCMonth() + 1)}/${vn.getUTCFullYear()} ${pad(vn.getUTCHours())}:${pad(vn.getUTCMinutes())}`;
  }

  function buildDkmhGcalUrlForPlan(meta, plan, customStart = "", customEnd = "") {
    const rawStart = String(customStart || meta?.dot_start || "").trim();
    const rawEnd = String(customEnd || meta?.dot_end || "").trim();
    const startDt = parseViDateTimeHcm(rawStart, 8, 0);
    if (!startDt) return "https://calendar.google.com/calendar/render?action=TEMPLATE";
    const parsedEnd = rawEnd ? parseViDateTimeHcm(rawEnd, 17, 0) : null;
    const startVn = new Date(startDt.getTime() + 7 * 3600 * 1000);
    const endVn = parsedEnd ? new Date(parsedEnd.getTime() + 7 * 3600 * 1000) : null;
    const sameVnDay =
      Boolean(endVn) &&
      startVn.getUTCFullYear() === endVn.getUTCFullYear() &&
      startVn.getUTCMonth() === endVn.getUTCMonth() &&
      startVn.getUTCDate() === endVn.getUTCDate();
    const diffMs = parsedEnd ? parsedEnd.getTime() - startDt.getTime() : 0;
    const endDt =
      parsedEnd && sameVnDay && diffMs > 0 && diffMs <= 6 * 3600 * 1000
        ? parsedEnd
        : new Date(startDt.getTime() + 3600 * 1000);

    const roundLabel = String(meta?.dot_dk_name || meta?.term || "HCMUT").trim() || "HCMUT";
    const startLabel = formatViDateTimeHcm(startDt);
    const endLabel =
      parsedEnd && parsedEnd.getTime() > startDt.getTime() ? formatViDateTimeHcm(parsedEnd) : "";

    const descLines = [
      `Đợt đăng ký: ${roundLabel}`,
      endLabel ? `Thời gian mở: ${startLabel} → ${endLabel}` : `Thời gian mở: ${startLabel}`,
      `Cổng ĐKMH: ${MYBK_DKMH_URL}`,
      "Nhắc tự động: Trước 1 ngày · 1 tiếng · 15 phút.",
    ];

    if (plan && Array.isArray(plan.steps) && plan.steps.length) {
      descLines.push("");
      const rankNum = plan.rank != null ? plan.rank : state.selectedRank || 1;
      const varIdx = Number(plan.variant_index || 1);
      const varTotal = Math.max(1, Number(plan.variant_total || plan.variant_count || 1));
      const varPart = plan.repair ? " · Nhóm đã chỉnh" : varIdx > 1 && varTotal > 1 ? ` · Cách ${varIdx}/${varTotal}` : "";
      const tcPart = plan.total_credits != null ? ` (${plan.total_credits} TC)` : "";
      descLines.push(`Phương án đang chọn: Phương án #${rankNum}${varPart}${tcPart}`);
      descLines.push("Danh sách thao tác dự kiến:");
      const shown = plan.steps.slice(0, 12);
      let idx = 0;
      for (const st of shown) {
        if (!st || typeof st !== "object") continue;
        const code = String(st.code || "").trim();
        if (!code) continue;
        idx += 1;
        const grp = String(st.group || st.to_group || "").trim();
        const act = String(st.action_label || st.action || "Đăng ký").trim();
        descLines.push(grp ? `${idx}. ${act}: ${code} (${grp})` : `${idx}. ${act}: ${code}`);
      }
    }

    const params = new URLSearchParams({
      action: "TEMPLATE",
      text: `Mở ĐKMH ${roundLabel} — BK Plan`,
      dates: `${formatGcalUtcStamp(startDt)}/${formatGcalUtcStamp(endDt)}`,
      location: MYBK_DKMH_URL,
      details: descLines.join("\n"),
    });
    return `https://calendar.google.com/calendar/render?${params.toString()}`;
  }

  function buildFallbackDkmhGcalUrl(meta) {
    return buildDkmhGcalUrlForPlan(meta, getSelectedPlan());
  }

  function renderRegistrationWindow(meta) {
    const topBtn = $("headerDotWindow");
    const banner = $("regWindowBanner");
    if (!meta) {
      if (topBtn) topBtn.hidden = true;
      if (banner) banner.hidden = true;
      return;
    }
    const dotName = meta.dot_dk_name || meta.term || "ĐKMH";
    const startStr = (meta.dot_start || "").trim();
    const endStr = (meta.dot_end || "").trim();
    const noteStr = (meta.dot_status_note || "").trim();
    const now = Date.now();
    const startDt = parseViDateTimeHcm(startStr, 0, 0, 0);
    const endDt = parseViDateTimeHcm(endStr, 23, 59, 59);

    let phase = "unknown";
    let statusBadge = "";
    let topLabel = "";
    if (startDt && now < startDt.getTime()) {
      phase = "upcoming";
      statusBadge = `Sắp mở sau ${formatCountdownVi(startDt.getTime() - now)}`;
      topLabel = `Mở ĐK: ${startStr}`;
    } else if (endDt && now > endDt.getTime()) {
      phase = "closed";
      statusBadge = "Đã hết thời gian đăng ký";
      topLabel = `Đã đóng (${endStr})`;
    } else if (startDt || endDt || meta.dot_is_open === true) {
      phase = "open";
      statusBadge = endDt ? `Đang mở · còn ${formatCountdownVi(endDt.getTime() - now)}` : "Đang mở đăng ký";
      topLabel = endStr ? `Đang mở · đến ${endStr}` : "Đang mở ĐKMH";
    } else if (meta.dot_is_open === false) {
      phase = "closed";
      statusBadge = noteStr || "Chưa mở / Đã đóng";
      topLabel = noteStr || `${dotName}`;
    }

    if (topBtn) {
      if (topLabel) {
        topBtn.hidden = false;
        topBtn.textContent = topLabel;
        topBtn.classList.toggle("is-open", phase === "open");
        topBtn.classList.toggle("is-closed", phase === "closed");
      } else {
        topBtn.hidden = true;
      }
    }

    if (!banner) return;
    banner.hidden = false;
    banner.classList.toggle("is-open", phase === "open");
    banner.classList.toggle("is-closed", phase === "closed");
    const pillCls = phase === "open" ? "pill-emerald" : phase === "closed" ? "pill-neutral" : "pill-blue";
    if (startStr || endStr) {
      const rangeTxt =
        startStr && endStr ? `${startStr} → ${endStr}` : startStr || endStr;
      const gcalHref = buildDkmhGcalUrlForPlan(meta, getSelectedPlan());
      const quickActionsHtml =
        startStr && phase === "upcoming"
          ? `<div class="reg-window-actions">
               <a id="btnDkmhGcalQuick" class="btn btn-secondary btn-xs reg-window-btn" href="${escapeHtml(gcalHref)}" target="_blank" rel="noopener noreferrer" title="Thêm sự kiện nhắc giờ mở ĐKMH vào Google Calendar">Nhắc GCal ↗</a>
               <button type="button" class="btn btn-secondary btn-xs reg-window-btn" id="btnDkmhIcsQuick" title="Tải file .ics nhắc giờ mở ĐKMH">.ics</button>
             </div>`
          : "";
      banner.innerHTML = `
        <div class="reg-window-main">
          <span class="pill ${pillCls}">${escapeHtml(statusBadge || dotName)}</span>
          <span>Lịch mở <strong>${escapeHtml(dotName)}</strong>:</span>
          <span class="reg-window-dates num">${escapeHtml(rangeTxt)}</span>
        </div>
        ${noteStr ? `<span class="reg-window-note">${escapeHtml(noteStr)}</span>` : ""}
        ${quickActionsHtml}
      `;
    } else {
      banner.innerHTML = `
        <div class="reg-window-main">
          <span class="pill ${pillCls}">${escapeHtml(statusBadge || dotName)}</span>
          <span>Đợt <strong>${escapeHtml(dotName)}</strong> — chưa có mốc ngày giờ từ MyBK.</span>
        </div>
        <span class="reg-window-note">${escapeHtml(noteStr || "Bấm Sĩ số hoặc Quét MyBK để lấy ngày giờ mở đợt.")}</span>
      `;
    }
  }


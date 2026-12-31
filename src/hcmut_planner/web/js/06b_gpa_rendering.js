  function describeRequiredTermBand(avg) {
    if (avg <= 1.5) return "cỡ D / D+";
    if (avg <= 2.2) return "cỡ C";
    if (avg <= 2.75) return "cỡ C+ / B";
    if (avg <= 3.25) return "cỡ B / B+";
    if (avg <= 3.65) return "cỡ B+ / A";
    return "cỡ A";
  }

  function formatManualBadgeInfo(course, ev) {
    if (ev.status === "manual" || ev.status === "completed") {
      const tone = ev.gpa4 >= 3.5 ? "emerald" : ev.gpa4 >= 3.0 ? "blue" : ev.gpa4 >= 1.0 ? "amber" : "rose";
      return {
        hidden: false,
        tone,
        text: `${ev.final10.toFixed(1)} · ${ev.letter} (${ev.gpa4.toFixed(1)})`,
        title: `Làm tròn 0.5 lên → ${ev.final10.toFixed(1)} (${ev.letter} · ${ev.gpa4.toFixed(1)}/4.0)`,
      };
    }
    if (ev.status === "invalid_manual") {
      return {
        hidden: false,
        tone: "rose",
        text: "0–10",
        title: "Điểm hệ 10 phải từ 0 đến 10",
      };
    }
    return {
      hidden: true,
      tone: "muted",
      text: "",
      title: "",
    };
  }

  function formatCourseResultHtml(course, ev) {
    if (ev.status === "manual" || ev.status === "manual_blank") {
      return { hidden: true, tone: "blue", html: "" };
    }
    if (ev.status === "invalid_manual") {
      return {
        hidden: false,
        tone: "rose",
        html: `Điểm nhập tay: <strong class="num">0 – 10</strong>`,
      };
    }
    if (ev.status === "weight_mismatch") {
      return {
        hidden: false,
        tone: "amber",
        html: `Trọng số <strong class="num">${formatWeightNum(ev.weightSum)}%</strong> (cần 100%)`,
      };
    }
    if (ev.status === "invalid_score") {
      return {
        hidden: false,
        tone: "rose",
        html: `Điểm cột: <strong class="num">0 – 10</strong>`,
      };
    }
    if (ev.status === "completed") {
      const tone = ev.gpa4 >= 3.5 ? "emerald" : ev.gpa4 >= 3.0 ? "blue" : ev.gpa4 >= 1.0 ? "amber" : "rose";
      return {
        hidden: false,
        tone,
        html: `Tổng kết <strong class="num">${ev.final10.toFixed(1)}</strong> · <strong class="num">${escapeHtml(ev.letter)}</strong> (<span class="num">${ev.gpa4.toFixed(1)}</span>)`,
      };
    }
    const tgt = course.targetLetter || "B+";
    const out = ev.targetOutcome;
    if (out.kind === "guaranteed") {
      return {
        hidden: false,
        tone: "emerald",
        html: `Đã chắc <strong class="num">${escapeHtml(tgt)}</strong>`,
      };
    }
    if (out.kind === "impossible") {
      return {
        hidden: false,
        tone: "rose",
        html: `Tối đa <strong class="num">${out.maxFinal10.toFixed(1)} (${escapeHtml(out.maxLetter)})</strong>`,
      };
    }
    if (ev.blankWeight >= 99.99) {
      return {
        hidden: false,
        tone: out.tone,
        html: `Cần ≥ <strong class="num">${out.required.toFixed(1)}</strong> → <strong class="num">${escapeHtml(tgt)}</strong>`,
      };
    }
    if (ev.blankComps.length === 1) {
      const b = ev.blankComps[0];
      return {
        hidden: false,
        tone: out.tone,
        html: `<strong>${escapeHtml(b.name)}</strong> ≥ <strong class="num">${out.required.toFixed(1)}</strong> → <strong class="num">${escapeHtml(tgt)}</strong>`,
      };
    }
    return {
      hidden: false,
      tone: out.tone,
      html: `Còn lại (<span class="num">${formatWeightNum(ev.blankWeight)}%</span>) ≥ <strong class="num">${out.required.toFixed(1)}</strong> → <strong class="num">${escapeHtml(tgt)}</strong>`,
    };
  }

  const GPA_NEXT_LETTER_LADDER = ["F", "D", "D+", "C", "C+", "B", "B+", "A"];

  function computeCourseNextGradeDelta(course, p) {
    const tc = Math.max(0, Number(course?.credits) || 0);
    if (!course || !course.included || tc <= 0) {
      return {
        hidden: true,
        isMaxed: false,
        actionable: false,
        curLetter: "",
        nextLetter: "",
        deltaCum: 0,
        deltaTerm: 0,
        text: "",
        title: "",
      };
    }
    const ev = evaluateGpaCourse(course);
    const rawLetter = String(ev.isCompleted && ev.letter ? ev.letter : course.targetLetter || "B+").toUpperCase();
    const curGpa4 = ev.isCompleted ? ev.gpa4 : gradeRow(rawLetter).gpa4;
    if (rawLetter === "A" || rawLetter === "A+" || curGpa4 >= 4.0 - 1e-9) {
      return {
        hidden: false,
        isMaxed: true,
        actionable: false,
        curLetter: rawLetter,
        nextLetter: "",
        deltaCum: 0,
        deltaTerm: 0,
        text: "Tối đa 4.0",
        title: "Môn này đã đạt mức tối đa 4.0/4.0 theo thang ĐH Bách Khoa",
      };
    }

    const ladderIdx = GPA_NEXT_LETTER_LADDER.indexOf(rawLetter);
    const nextLetter =
      ladderIdx >= 0 && ladderIdx < GPA_NEXT_LETTER_LADDER.length - 1
        ? GPA_NEXT_LETTER_LADDER[ladderIdx + 1]
        : "A";
    const nextGpa4 = gradeRow(nextLetter).gpa4;

    const code = String(course.code || "").trim().toUpperCase();
    const gradedRec = code
      ? (p.summary?.graded_courses || []).find(
          (g) => String(g?.code || "").trim().toUpperCase() === code
        )
      : null;
    const isPriorCounted =
      (course.is_retake && course.prior_gpa4 != null) ||
      Boolean(gradedRec && gradedRec.counted_in_gpa);
    const priorGpa4 =
      course.prior_gpa4 != null
        ? Number(course.prior_gpa4)
        : gradedRec?.gpa4 != null
          ? Number(gradedRec.gpa4)
          : 0;

    const gainPts = isPriorCounted
      ? tc * (Math.max(0, nextGpa4 - priorGpa4) - Math.max(0, curGpa4 - priorGpa4))
      : tc * Math.max(0, nextGpa4 - curGpa4);
    const deltaCum = p.projGpaCredits > 0 ? gainPts / p.projGpaCredits : 0;
    const deltaTerm = p.termCredits > 0 ? (tc * Math.max(0, nextGpa4 - curGpa4)) / p.termCredits : 0;
    const actionable = !ev.isCompleted;
    const deltaStr = `+${deltaCum.toFixed(2)}`;
    const tipParts = [
      `Nâng 1 bậc ${rawLetter} → ${nextLetter}: GPA tích lũy ${deltaStr}`,
      p.termCredits > 0 ? `GPA kỳ này +${deltaTerm.toFixed(2)}` : "",
      isPriorCounted && deltaCum <= 1e-9 ? "(chưa vượt điểm cũ)" : "",
      actionable ? `Bấm để đổi mục tiêu sang ${nextLetter}` : "",
    ].filter(Boolean);

    return {
      hidden: false,
      isMaxed: false,
      actionable,
      curLetter: rawLetter,
      nextLetter,
      deltaCum,
      deltaTerm,
      text: `${rawLetter} → ${nextLetter}: ${deltaStr}`,
      title: tipParts.join(" · "),
    };
  }

  function getGpaExpandTooltip(expanded, isManual = state.gpa.calcMode === "manual") {
    if (expanded) {
      return isManual ? "Thu gọn ô nhập điểm tay" : "Thu gọn cột điểm";
    }
    return isManual ? "Mở rộng nhập điểm tay" : "Mở rộng nhập điểm thành phần";
  }

  function syncGpaNextGradeDeltasInPlace(p) {
    const list = $("gpaActiveList");
    if (!list) return;
    for (const course of state.gpa.activeCourses) {
      const safeId =
        typeof CSS !== "undefined" && typeof CSS.escape === "function"
          ? CSS.escape(String(course.id))
          : String(course.id).replace(/"/g, '\\"');
      const card = list.querySelector(`[data-gpa-course-id="${safeId}"]`);
      if (!card) continue;
      const chip = card.querySelector("[data-course-next-delta]");
      if (!chip) continue;
      const info = computeCourseNextGradeDelta(course, p);
      chip.hidden = Boolean(info.hidden);
      chip.disabled = !info.actionable;
      chip.className = `gpa-next-delta-chip num${info.isMaxed ? " is-maxed" : ""}${info.actionable ? " is-actionable" : ""}`;
      chip.dataset.bumpGrade = info.actionable ? info.nextLetter : "";
      chip.textContent = info.text;
      chip.title = info.title;
      chip.setAttribute("aria-label", info.title || info.text);
    }
  }

  function syncGpaCalcModeUi() {
    const isManual = state.gpa.calcMode === "manual";
    const isCompact = Boolean(state.gpa.compactCards);
    const section = $("gpaActiveSection");
    if (section) {
      section.classList.toggle("is-manual-mode", isManual);
      section.classList.toggle("is-compact-cards", isCompact);
    }
    document.querySelectorAll("#gpaCalcModeSwitch [data-gpa-calc-mode]").forEach((btn) => {
      const on = btn.dataset.gpaCalcMode === state.gpa.calcMode;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
    const compactBtn = $("btnGpaCompactToggle");
    if (compactBtn) {
      compactBtn.classList.toggle("is-active", isCompact);
      compactBtn.setAttribute("aria-pressed", String(isCompact));
      compactBtn.textContent = isCompact ? "Mở rộng" : "Thu gọn";
      compactBtn.title = isCompact
        ? isManual
          ? "Mở rộng toàn bộ thẻ môn để hiển thị ô nhập điểm tay"
          : "Mở rộng toàn bộ thẻ môn để xem đầy đủ bảng cột điểm"
        : isManual
          ? "Thu gọn thẻ môn để quét nhanh GPA và bấm mở rộng từng môn khi cần nhập điểm tay"
          : "Thu gọn thẻ môn để quét nhanh GPA và bấm mở rộng từng môn khi cần nhập cột điểm";
    }
    $("gpaActiveList")
      ?.querySelectorAll("[data-toggle-course-expand]")
      .forEach((btn) => {
        const exp = btn.getAttribute("aria-expanded") === "true";
        btn.title = getGpaExpandTooltip(exp, isManual);
      });
    if ($("gpaActiveHeading")) {
      $("gpaActiveHeading").textContent = "Điểm kỳ này";
    }
  }

  function updateGpaCourseCardInPlace(courseId) {
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    const card = document.querySelector(`[data-gpa-course-id="${courseId}"]`);
    if (!course || !card) return;
    const ev = evaluateGpaCourse(course);

    const pillEl = card.querySelector("[data-weight-pill]");
    const autoBtn = card.querySelector("[data-auto-fill-weight]");
    const resEl = card.querySelector("[data-course-result]");
    const targetSel = card.querySelector("[data-course-target]");
    const manualBar = card.querySelector("[data-manual-bar]");
    const manualArrow = card.querySelector("[data-manual-arrow]");
    const manualBadge = card.querySelector("[data-manual-badge]");
    const clearManualBtn = card.querySelector("[data-clear-manual]");

    if (targetSel && document.activeElement !== targetSel) {
      targetSel.value = ev.isCompleted && ev.letter ? ev.letter : course.targetLetter;
    }
    if (targetSel) {
      targetSel.title = ev.isCompleted ? "Điểm chữ đã quy đổi" : "Mục tiêu điểm chữ";
    }

    const weightOk = Math.abs(ev.weightSum - 100) <= 0.01;
    if (pillEl) {
      pillEl.hidden = weightOk;
      pillEl.textContent = `${formatWeightNum(ev.weightSum)}%`;
      pillEl.classList.remove("pill-emerald", "pill-amber", "pill-crimson");
      pillEl.classList.add(ev.weightSum > 100 ? "pill-crimson" : "pill-amber");
    }
    if (autoBtn) {
      autoBtn.hidden = weightOk;
    }
    if (resEl) {
      const formatted = formatCourseResultHtml(course, ev);
      resEl.hidden = Boolean(formatted.hidden);
      resEl.classList.remove("is-emerald", "is-blue", "is-amber", "is-rose");
      resEl.classList.add(`is-${formatted.tone}`);
      resEl.innerHTML = formatted.html;
    }

    const hasManual =
      course.manualScore !== null && course.manualScore !== undefined && course.manualScore !== "";
    const badge = formatManualBadgeInfo(course, ev);
    if (manualBar) {
      manualBar.classList.toggle("has-value", hasManual);
    }
    if (manualArrow) {
      manualArrow.hidden = Boolean(badge.hidden);
    }
    if (manualBadge) {
      manualBadge.hidden = Boolean(badge.hidden);
      manualBadge.className = `gpa-manual-badge is-${badge.tone} num`;
      manualBadge.textContent = badge.text;
      manualBadge.title = badge.title;
    }
    if (clearManualBtn) {
      clearManualBtn.hidden = !hasManual;
    }

    card.classList.toggle("is-excluded", !course.included);
  }

  function updateGpaScaleTrackInPlace(p) {
    const curPct = Math.max(0, Math.min(100, (p.curGpa4 / 4) * 100));
    const projPct = Math.max(0, Math.min(100, (p.projGpa4 / 4) * 100));
    const targetPct = Math.max(0, Math.min(100, (p.targetCum / 4) * 100));

    const curBar = $("gpaTrackCurBar");
    const projBar = $("gpaTrackProjBar");
    const curDot = $("gpaTrackCurDot");
    const projDot = $("gpaTrackProjDot");
    const projTag = $("gpaTrackProjTag");
    const targetPin = $("gpaTrackTargetPin");
    const targetCap = $("gpaTrackTargetCap");

    if (curBar) {
      const curRight = Math.max(0, 100 - curPct);
      curBar.parentElement.style.setProperty("--gpa-current", curPct.toFixed(2));
      curBar.style.clipPath = `inset(0 ${curRight.toFixed(2)}% 0 0 round 9999px)`;
    }
    if (projBar) {
      const isGain = p.deltaGpa4 > 0.005;
      const isDrop = p.deltaGpa4 < -0.005;
      const leftPct = Math.min(curPct, projPct);
      const rightPct = Math.max(0, 100 - Math.max(curPct, projPct));
      projBar.style.clipPath = `var(--gpa-entry-clip, inset(0 ${rightPct.toFixed(2)}% 0 ${leftPct.toFixed(2)}% round 9999px))`;
      projBar.classList.toggle("is-gain", isGain);
      projBar.classList.toggle("is-drop", isDrop);
    }
    if (curDot) {
      curDot.title = `GPA hiện tại: ${p.curGpa4.toFixed(2)} / 4.0`;
    }
    if (projDot) {
      const isGain = p.deltaGpa4 > 0.005;
      const isDrop = p.deltaGpa4 < -0.005;
      projDot.style.setProperty("--gpa-projected-position", `${projPct.toFixed(2)}cqi`);
      projDot.title = `GPA dự kiến: ${p.projGpa4.toFixed(2)} / 4.0`;
      projDot.classList.toggle("is-gain", isGain);
      projDot.classList.toggle("is-drop", isDrop);
      projDot.classList.toggle("is-align-right", projPct >= 88);
      projDot.classList.toggle("is-align-left", projPct <= 12);
    }
    if (projTag) {
      projTag.textContent = p.projGpa4.toFixed(2);
    }
    if (targetPin) {
      targetPin.style.left = `${targetPct.toFixed(2)}%`;
      targetPin.classList.toggle("is-reached", p.projGpa4 >= p.targetCum - 1e-9);
      targetPin.classList.toggle("is-align-right", targetPct >= 84);
      targetPin.classList.toggle("is-align-left", targetPct <= 16);
    }
    if (targetCap) {
      targetCap.textContent = p.targetCum.toFixed(2);
    }
    document.querySelectorAll("#gpaScaleTrackBand [data-track-target]").forEach((btn) => {
      const val = Number(btn.dataset.trackTarget);
      btn.classList.toggle("is-active", Math.abs(val - p.targetCum) < 0.005);
    });
  }

  function updateGpaSummaryInPlace(p = computeGpaProjection()) {
    if (!$("viewGpa")) return;
    const cur = p.cur;
    const curClassLabel = cur.classification || p.curClass.label;

    // Ledger Col 1: Current GPA
    if ($("gpaCur4")) $("gpaCur4").textContent = p.curGpa4.toFixed(2);
    if ($("gpaCurMybk")) {
      const hasMybk = cur.mybk_gpa_4 != null && Number.isFinite(Number(cur.mybk_gpa_4));
      const mybkDisp = hasMybk ? Number(cur.mybk_gpa_4).toFixed(1) : "";
      const differsFrom1Dec = hasMybk && p.curGpa4.toFixed(1) !== mybkDisp;
      if (differsFrom1Dec) {
        $("gpaCurMybk").hidden = false;
        $("gpaCurMybk").textContent = `MyBK ${mybkDisp}`;
      } else {
        $("gpaCurMybk").hidden = true;
      }
    }
    if ($("gpaCur10")) {
      $("gpaCur10").textContent =
        p.curGpa10 != null && Number.isFinite(p.curGpa10) ? `Hệ 10: ${p.curGpa10.toFixed(2)}` : "Hệ 10: --";
    }
    if ($("gpaCurCredits")) {
      $("gpaCurCredits").textContent = `${p.baseGpaCredits} TC GPA`;
    }
    if ($("gpaCurClassPill")) {
      $("gpaCurClassPill").textContent = curClassLabel;
      $("gpaCurClassPill").className = `pill ${gpaClassPillTone(curClassLabel)}`;
    }
    if ($("gpaCurGap")) {
      const nextLabel = cur.next_tier_label ?? p.curClass.nextLabel;
      const nextG4 = cur.next_tier_gpa4 ?? p.curClass.nextThreshold;
      if (nextLabel && nextG4 != null) {
        const gap = Math.max(0, Number(nextG4) - p.curGpa4);
        $("gpaCurGap").hidden = false;
        $("gpaCurGap").textContent = `+${gap.toFixed(2)} → ${nextLabel}`;
      } else {
        $("gpaCurGap").hidden = true;
        $("gpaCurGap").textContent = "";
      }
    }

    // Ledger Col 1b: Current Semester GPA (GPA kỳ này)
    const hasTermGpa = p.termGpa4 != null && Number.isFinite(p.termGpa4) && p.termCredits > 0;
    if ($("gpaTerm4")) {
      $("gpaTerm4").textContent = hasTermGpa ? p.termGpa4.toFixed(2) : "--";
    }
    if ($("gpaTerm10")) {
      $("gpaTerm10").textContent =
        hasTermGpa && p.termGpa10 != null && Number.isFinite(p.termGpa10)
          ? `Hệ 10: ${p.termGpa10.toFixed(2)}`
          : "Hệ 10: --";
    }
    if ($("gpaTermCredits")) {
      $("gpaTermCredits").textContent = `${p.activeIncludedCount} môn · ${p.termCredits} TC kỳ này`;
    }
    if ($("gpaTermClassPill")) {
      if (hasTermGpa && p.termClass) {
        $("gpaTermClassPill").textContent = p.termClass.label;
        $("gpaTermClassPill").className = `pill ${gpaClassPillTone(p.termClass.label)}`;
      } else {
        $("gpaTermClassPill").textContent = "--";
        $("gpaTermClassPill").className = "pill pill-neutral";
      }
    }
    if ($("gpaTermNote")) {
      if (!hasTermGpa) {
        $("gpaTermNote").textContent = "Chọn hoặc thêm môn để tính";
      } else if (p.termCompletedCount >= p.activeIncludedCount) {
        $("gpaTermNote").textContent = `Đã chốt ${p.termCompletedCount}/${p.activeIncludedCount} môn`;
      } else if (p.termCompletedCount > 0) {
        $("gpaTermNote").textContent = `Đã nhập ${p.termCompletedCount}/${p.activeIncludedCount} môn · còn lại theo mục tiêu`;
      } else {
        $("gpaTermNote").textContent = "Tính theo mục tiêu điểm chữ";
      }
    }
    if ($("gpaActiveTermPill")) {
      $("gpaActiveTermPill").hidden = !hasTermGpa;
      if (hasTermGpa) {
        const s10 = p.termGpa10 != null && Number.isFinite(p.termGpa10) ? ` · Hệ 10: ${p.termGpa10.toFixed(2)}` : "";
        $("gpaActiveTermPill").textContent = `GPA kỳ này: ${p.termGpa4.toFixed(2)}${s10}`;
      }
    }

    // Ledger Col 2: Projected GPA
    if ($("gpaProj4")) $("gpaProj4").textContent = p.projGpa4.toFixed(2);
    if ($("gpaProjDeltaPill")) {
      const sign = p.deltaGpa4 >= 0 ? "+" : "";
      $("gpaProjDeltaPill").textContent = `${sign}${p.deltaGpa4.toFixed(2)}`;
      $("gpaProjDeltaPill").className = `pill num ${
        p.deltaGpa4 > 0.005 ? "pill-emerald" : p.deltaGpa4 < -0.005 ? "pill-crimson" : "pill-neutral"
      }`;
    }
    if ($("gpaRankUpPill")) {
      if (p.rankUp) {
        $("gpaRankUpPill").hidden = false;
        $("gpaRankUpPill").textContent = p.rankUp;
      } else {
        $("gpaRankUpPill").hidden = true;
      }
    }
    if ($("gpaProj10")) {
      $("gpaProj10").textContent =
        p.projGpa10 != null && Number.isFinite(p.projGpa10) ? `Hệ 10: ${p.projGpa10.toFixed(2)}` : "Hệ 10: --";
    }
    if ($("gpaProjCredits")) {
      $("gpaProjCredits").textContent = `${p.projGpaCredits} TC GPA`;
    }

    // Ledger Col 3: 2-Horizon Target Cumulative GPA Reverse-Solver Verdict
    document.querySelectorAll("#gpaTargetPresets [data-gpa-target]").forEach((btn) => {
      const val = Number(btn.dataset.gpaTarget);
      btn.classList.toggle("is-active", Math.abs(val - p.targetCum) < 0.005);
    });

    const verdictEl = $("gpaTargetVerdict");
    const gradSubEl = $("gpaTargetGradSub");
    let gradSubText = "";
    if (verdictEl) {
      verdictEl.classList.remove("is-emerald", "is-blue", "is-amber", "is-rose");
      if (p.pendingTotalCredits <= 0) {
        if (p.projGpa4 >= p.targetCum - 1e-9) {
          verdictEl.classList.add("is-emerald");
          verdictEl.textContent = `Đạt mục tiêu ${p.targetCum.toFixed(2)}`;
          if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradAfterActiveRequired != null) {
            const maint = Math.max(0, p.gradAfterActiveRequired);
            gradSubText =
              maint <= 1e-9
                ? `Đã chắc mốc ${p.targetCum.toFixed(2)} qua ${p.gradFutureCredits} TC còn lại`
                : `Giữ đến TN (${p.gradFutureCredits} TC còn lại): TB ≥ ${Math.min(4, maint).toFixed(2)}`;
          }
        } else if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradAfterActiveRequired != null) {
          if (p.gradAfterActiveRequired <= 4.0 + 1e-9) {
            const need = Math.max(0, p.gradAfterActiveRequired);
            const tone = need <= 3.0 ? "is-emerald" : need <= 3.6 ? "is-blue" : "is-amber";
            verdictEl.classList.add(tone);
            verdictEl.textContent = `Cần TB ${need.toFixed(2)} (${describeRequiredTermBand(need)}) cho ${p.gradFutureCredits} TC còn lại`;
          } else {
            verdictEl.classList.add("is-rose");
            verdictEl.textContent = `Tối đa đến TN: ${p.gradAfterActiveMax.toFixed(2)} (${p.gradFutureCredits} TC) · cần cải thiện`;
          }
        } else {
          verdictEl.classList.add("is-amber");
          verdictEl.textContent = `Dự kiến ${p.projGpa4.toFixed(2)} · cần cải thiện`;
        }
      } else if (p.requiredTermAvg <= 1e-9) {
        verdictEl.classList.add("is-emerald");
        verdictEl.textContent = `Đạt mục tiêu ${p.targetCum.toFixed(2)}`;
        if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradRev?.required != null) {
          const maint = Math.max(0, p.gradRev.required);
          if (maint > 1e-9 && maint <= 4.0 + 1e-9) {
            gradSubText = `Đến TN (${p.gradAllRemainingCredits} TC còn lại): TB ≥ ${maint.toFixed(2)}`;
          }
        }
      } else if (p.requiredTermAvg <= 4.0 + 1e-9) {
        const tone = p.requiredTermAvg <= 3.0 ? "is-emerald" : p.requiredTermAvg <= 3.6 ? "is-blue" : "is-amber";
        verdictEl.classList.add(tone);
        const band = describeRequiredTermBand(p.requiredTermAvg);
        verdictEl.textContent = `Cần TB ${p.requiredTermAvg.toFixed(2)} (${band}) · ${p.pendingTotalCredits} TC`;
        if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradRev) {
          if (p.gradRev.required != null && p.gradRev.required <= 4.0 + 1e-9) {
            gradSubText = `Đến TN (${p.gradAllRemainingCredits} TC còn lại): cần TB ${Math.max(0, p.gradRev.required).toFixed(2)}`;
          } else {
            gradSubText = `Tối đa đến TN (${p.gradAllRemainingCredits} TC): ${p.gradRev.maxAchievable.toFixed(2)}`;
          }
        }
      } else if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradRev) {
        if (p.gradRev.required != null && p.gradRev.required <= 4.0 + 1e-9) {
          const needGrad = Math.max(0, p.gradRev.required);
          verdictEl.classList.add(needGrad <= 3.3 ? "is-blue" : "is-amber");
          verdictEl.textContent = `Kỳ này tối đa ${p.maxPossibleGpa4.toFixed(2)} · Cần TB ${needGrad.toFixed(2)} cho ${p.gradAllRemainingCredits} TC còn lại`;
        } else {
          verdictEl.classList.add("is-rose");
          verdictEl.textContent = `Kỳ này tối đa ${p.maxPossibleGpa4.toFixed(2)} · Tối đa đến TN: ${p.gradRev.maxAchievable.toFixed(2)} (cần cải thiện)`;
        }
      } else {
        verdictEl.classList.add("is-rose");
        verdictEl.textContent = `Tối đa ${p.maxPossibleGpa4.toFixed(2)} · cần cải thiện`;
      }
    }
    if (gradSubEl) {
      gradSubEl.hidden = !gradSubText;
      gradSubEl.textContent = gradSubText;
    }

    if ($("btnAutoAssignTargets")) {
      $("btnAutoAssignTargets").disabled = p.pendingTotalCredits <= 0;
    }

    if ($("gpaActiveSubtitle")) {
      $("gpaActiveSubtitle").textContent = `${p.activeIncludedCount} môn · ${p.activeIncludedCredits} TC`;
    }

    if ($("gpaRetakeSummaryPill")) {
      const sign = p.retakeOnlyDelta4 >= 0 ? "+" : "";
      $("gpaRetakeSummaryPill").hidden = p.selectedRetakeCount === 0;
      $("gpaRetakeSummaryPill").textContent = `${p.selectedRetakeCount} môn · ${sign}${p.retakeOnlyDelta4.toFixed(2)}`;
    }
    if ($("btnClearGpaRetakes")) {
      $("btnClearGpaRetakes").hidden = p.selectedRetakeCount === 0;
    }

    updateGpaScaleTrackInPlace(p);
    syncGpaNextGradeDeltasInPlace(p);
    syncGpaRetakeRowsInPlace(p.activeCodeSet);
  }

  function syncGpaRetakeRowsInPlace(activeCodeSet) {
    const list = $("gpaRetakeList");
    if (!list) return;
    list.querySelectorAll("[data-retake-code]").forEach((row) => {
      const code = row.dataset.retakeCode;
      const dupEl = row.querySelector("[data-retake-dup]");
      if (dupEl) dupEl.hidden = !activeCodeSet.has(code);
      const pinBtn = row.querySelector("[data-pin-retake]");
      if (pinBtn) {
        const pinned = state.pinnedCodes.has(code);
        pinBtn.textContent = pinned ? "★ Đã ghim" : "Ghim học lại";
        pinBtn.classList.toggle("is-pinned", pinned);
        pinBtn.classList.toggle("btn-primary", pinned);
        pinBtn.classList.toggle("btn-ghost", !pinned);
      }
    });
  }

  function renderGpaAddCourseSelect() {
    const sel = $("selAddGpaCourse");
    if (!sel) return;
    const summary = getFallbackGpaSummary();
    const existingCodes = new Set(
      state.gpa.activeCourses.map((c) => String(c.code || "").toUpperCase()).filter(Boolean)
    );

    const d1Opts = [];
    const seen = new Set(existingCodes);
    for (const c of summary.d1_extra_courses || []) {
      const code = String(c.code || "").toUpperCase();
      if (!code || seen.has(code) || isNonGpaCourseClient(c)) continue;
      seen.add(code);
      d1Opts.push(
        `<option value="${escapeHtml(code)}">${escapeHtml(c.name)} (${escapeHtml(code)} · ${c.credits} TC)</option>`
      );
    }

    const plannedOpts = [];
    for (const c of summary.planned_courses || []) {
      const code = String(c.code || "").toUpperCase();
      if (!code || seen.has(code) || isNonGpaCourseClient(c)) continue;
      seen.add(code);
      plannedOpts.push(
        `<option value="${escapeHtml(code)}">${escapeHtml(c.name)} (${escapeHtml(code)} · ${c.credits} TC)</option>`
      );
    }

    const otherOpts = [];
    for (const c of [...(state.result?.candidates || []), ...(summary.retake_candidates || [])]) {
      const code = String(c.code || "").toUpperCase();
      if (!code || seen.has(code) || isNonGpaCourseClient(c)) continue;
      seen.add(code);
      otherOpts.push(
        `<option value="${escapeHtml(code)}">${escapeHtml(c.name)} (${escapeHtml(code)} · ${c.credits} TC)</option>`
      );
    }

    const parts = [`<option value="">Thêm môn...</option>`];
    if (d1Opts.length) {
      parts.push(`<optgroup label="Môn đã ĐK Đợt 1">${d1Opts.join("")}</optgroup>`);
    }
    if (plannedOpts.length) {
      parts.push(`<optgroup label="Môn trong phương án Xếp lịch">${plannedOpts.join("")}</optgroup>`);
    }
    if (otherOpts.length) {
      parts.push(`<optgroup label="Môn mở trong kỳ / Cải thiện">${otherOpts.join("")}</optgroup>`);
    }
    sel.innerHTML = parts.join("");
  }

  function renderGpaActiveCoursesList(p = computeGpaProjection()) {
    const container = $("gpaActiveList");
    if (!container) return;
    const courses = state.gpa.activeCourses;

    if (!courses.length) {
      container.innerHTML = `<div class="empty-state">Chưa có môn đang học. Chọn môn ở trên hoặc bấm <strong>+ Tùy chỉnh</strong>.</div>`;
      return;
    }

    const expandedIds = state.gpa.expandedCardIds instanceof Set ? state.gpa.expandedCardIds : new Set();

    container.innerHTML = courses
      .map((course) => {
        const ev = evaluateGpaCourse(course);
        const weightOk = Math.abs(ev.weightSum - 100) <= 0.01;
        const weightPillCls = ev.weightSum > 100 ? "pill-crimson" : "pill-amber";
        const formattedRes = formatCourseResultHtml(course, ev);
        const nextDelta = computeCourseNextGradeDelta(course, p);
        const isCardExpanded = expandedIds.has(course.id);
        const manualBadge = formatManualBadgeInfo(course, ev);
        const hasManual =
          course.manualScore !== null && course.manualScore !== undefined && course.manualScore !== "";
        const manualValStr = hasManual ? String(course.manualScore) : "";
        const effTarget = ev.isCompleted && ev.letter ? ev.letter : course.targetLetter || "B+";

        const targetOpts = GPA_TARGET_LETTERS.map(
          (l) => `<option value="${escapeHtml(l)}" ${effTarget === l ? "selected" : ""}>${escapeHtml(l)}</option>`
        ).join("");

        const metaParts = [];
        if (course.code) metaParts.push(`<span class="mono">${escapeHtml(course.code)}</span>`);
        metaParts.push(`<span class="num">${course.credits} TC</span>`);
        if (course.is_retake) metaParts.push(`<span class="gpa-inline-flag is-amber">Cải thiện</span>`);

        const titleHtml = course.is_custom
          ? `<div class="gpa-custom-fields">
               <input type="text" class="gpa-custom-name-inp" data-custom-field="name" value="${escapeHtml(course.name)}" placeholder="Tên môn tùy chỉnh" aria-label="Tên môn tùy chỉnh">
               <label class="gpa-custom-tc-wrap">
                 <input type="number" class="gpa-custom-tc-inp mono" data-custom-field="credits" min="1" max="10" step="1" value="${course.credits}" aria-label="Số tín chỉ">
                 <span>TC</span>
               </label>
             </div>`
          : `<div class="gpa-course-name">${escapeHtml(course.name)}</div>
             <div class="gpa-course-meta">${metaParts.join('<span class="gpa-meta-sep" aria-hidden="true">·</span>')}</div>`;

        const compRowsHtml = course.components
          .map((cm, idx) => {
            const scoreVal = cm.score === null || cm.score === undefined ? "" : String(cm.score);
            const disRemove = course.components.length <= 1 ? "disabled" : "";
            return `
              <div class="gpa-comp-row" data-comp-id="${escapeHtml(cm.id)}">
                <input type="text" class="gpa-comp-name-inp" data-comp-field="name" value="${escapeHtml(cm.name)}" placeholder="Cột ${idx + 1}" aria-label="Tên thành phần điểm">
                <input type="number" class="gpa-comp-weight-inp mono" data-comp-field="weight" min="0" max="100" step="1" value="${formatWeightNum(cm.weight)}" placeholder="%" aria-label="Trọng số phần trăm">
                <input type="number" class="gpa-comp-score-inp mono" data-comp-field="score" min="0" max="10" step="0.1" value="${escapeHtml(scoreVal)}" placeholder="--" aria-label="Điểm thang 10">
                <button type="button" class="gpa-comp-remove" data-remove-comp="${escapeHtml(cm.id)}" ${disRemove} aria-label="Xóa thành phần">×</button>
              </div>`;
          })
          .join("");

        const canDeleteCourse = course.is_custom || course.is_user_added;
        const canAddComp = course.components.length < 10;

        return `
          <article class="gpa-course-sheet gpa-course-card ${course.included ? "" : "is-excluded"}${isCardExpanded ? " is-card-expanded" : ""}" data-gpa-course-id="${escapeHtml(course.id)}">
            <div class="gpa-course-head">
              <div class="gpa-course-title-wrap">
                <input type="checkbox" class="gpa-course-include" data-course-include ${course.included ? "checked" : ""} aria-label="Tính môn ${escapeHtml(course.name)} vào GPA dự kiến">
                <div class="gpa-course-info">${titleHtml}</div>
              </div>
              <div class="gpa-course-head-right">
                <select class="gpa-target-select num" data-course-target title="${ev.isCompleted ? "Điểm chữ đã quy đổi" : "Mục tiêu điểm chữ"}" aria-label="Điểm chữ môn ${escapeHtml(course.name)}">${targetOpts}</select>
                <button type="button" class="gpa-card-expand-btn" data-toggle-course-expand="${escapeHtml(course.id)}" aria-expanded="${String(isCardExpanded)}" aria-label="${isCardExpanded ? "Thu gọn" : "Mở rộng"} chi tiết điểm môn ${escapeHtml(course.name)}" title="${escapeHtml(getGpaExpandTooltip(isCardExpanded))}">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"></polyline></svg>
                </button>
                ${
                  canDeleteCourse
                    ? `<button type="button" class="icon-btn" data-remove-course="${escapeHtml(course.id)}" aria-label="Xóa môn khỏi bảng tính" title="Xóa môn">×</button>`
                    : ""
                }
              </div>
            </div>

            <div class="gpa-weight-bar">
              <div class="gpa-weight-presets">
                <button type="button" class="gpa-weight-preset num" data-weight-preset="20/30/50">20/30/50</button>
                <button type="button" class="gpa-weight-preset num" data-weight-preset="10/20/20/50">10/20/20/50</button>
                <button type="button" class="gpa-weight-preset num" data-weight-preset="30/70">30/70</button>
              </div>
              <div class="gpa-weight-status">
                <span class="pill ${weightPillCls} num" data-weight-pill ${weightOk ? "hidden" : ""}>${formatWeightNum(ev.weightSum)}%</span>
                <button type="button" class="btn btn-secondary btn-xs" data-auto-fill-weight ${weightOk ? "hidden" : ""}>Bù 100%</button>
              </div>
            </div>

            <div class="gpa-comp-table">
              <div class="gpa-comp-head">
                <span>Cột điểm</span>
                <span>%</span>
                <span>Điểm</span>
                <span></span>
              </div>
              ${compRowsHtml}
            </div>

            <div class="gpa-course-foot">
              <div class="gpa-course-foot-top">
                <button type="button" class="btn btn-ghost btn-xs" data-add-comp ${canAddComp ? "" : "disabled"}>+ Thêm</button>
                ${course.components.length >= 8 ? `<span class="muted num">${course.components.length}/10</span>` : ""}
              </div>
              <div class="gpa-card-delta-row">
                <div class="gpa-course-result is-${formattedRes.tone}" data-course-result ${formattedRes.hidden ? "hidden" : ""}>${formattedRes.html}</div>
                <button type="button" class="gpa-next-delta-chip num${nextDelta.isMaxed ? " is-maxed" : ""}${nextDelta.actionable ? " is-actionable" : ""}" data-course-next-delta data-bump-grade="${escapeHtml(nextDelta.actionable ? nextDelta.nextLetter : "")}" ${nextDelta.hidden ? "hidden" : ""} ${nextDelta.actionable ? "" : "disabled"} title="${escapeHtml(nextDelta.title)}" aria-label="${escapeHtml(nextDelta.title || nextDelta.text)}">${escapeHtml(nextDelta.text)}</button>
              </div>
              <div class="gpa-manual-bar ${hasManual ? "has-value" : ""}" data-manual-bar>
                <label class="gpa-manual-label" for="inpManual_${escapeHtml(course.id)}">Điểm tay</label>
                <input type="number" id="inpManual_${escapeHtml(course.id)}" class="gpa-manual-score-inp mono" data-manual-score min="0" max="10" step="0.1" value="${escapeHtml(manualValStr)}" placeholder="0–10" aria-label="Nhập điểm hệ 10 môn ${escapeHtml(course.name)}">
                <span class="gpa-manual-arrow" data-manual-arrow ${manualBadge.hidden ? "hidden" : ""} aria-hidden="true">→</span>
                <span class="gpa-manual-badge is-${manualBadge.tone} num" data-manual-badge ${manualBadge.hidden ? "hidden" : ""} title="${escapeHtml(manualBadge.title)}">${escapeHtml(manualBadge.text)}</span>
                <button type="button" class="gpa-manual-clear" data-clear-manual ${hasManual ? "" : "hidden"} aria-label="Xóa điểm nhập tay" title="Xóa điểm nhập tay">×</button>
              </div>
            </div>
          </article>`;
      })
      .join("");
    pruneDisconnectedFastTooltip();
  }

  function formatRetakeImpactInfo(cand, targetLetter, baseGpaCredits, curGpa4) {
    const proj = cand.projections?.[targetLetter];
    if (proj && proj.delta_gpa4 != null && proj.projected_gpa4 != null) {
      const d = Number(proj.delta_gpa4);
      const p4 = Number(proj.projected_gpa4);
      return {
        text: `+${d.toFixed(2)}`,
        title: `GPA tích lũy tăng +${d.toFixed(2)} lên ${p4.toFixed(2)} / 4.0`,
      };
    }
    const tc = Math.max(0, Number(cand.credits) || 0);
    const tgt4 = gradeRow(targetLetter).gpa4;
    const cur4 = Number(cand.current_gpa4 ?? 0);
    const d = baseGpaCredits > 0 ? (tc * Math.max(0, tgt4 - cur4)) / baseGpaCredits : 0;
    const nextGpa = curGpa4 + d;
    return {
      text: `+${d.toFixed(2)}`,
      title: `GPA tích lũy tăng +${d.toFixed(2)} lên ${nextGpa.toFixed(2)} / 4.0`,
    };
  }

  function retakeHelp(cand, info, termTag) {
    return [
      cand.priority_label || "",
      cand.catalog ? `Khối ${cand.catalog}` : "",
      cand.workload != null ? `Độ nặng ${cand.workload}/5` : "",
      cand.open_in_term ? `Đang mở lớp ${termTag}` : "",
      info.title || "",
    ].filter(Boolean).join(" · ");
  }

  function renderGpaRetakesList(p = computeGpaProjection()) {
    const container = $("gpaRetakeList");
    if (!container) return;
    const cands = p.summary.retake_candidates || [];
    const termTag = state.workspaceMeta?.term || state.workspaceMeta?.dot_dk_name || "kỳ này";

    const filtered = cands.filter((c) => {
      const letter = String(c.current_letter || "").toUpperCase();
      if (letter === "B" && !state.gpa.showBRetakes) return false;
      return true;
    });

    if (!filtered.length) {
      container.innerHTML = `<div class="empty-state">Không có môn dưới ngưỡng cải thiện${state.gpa.showBRetakes ? "" : " (thử bật Gồm điểm B)"}.</div>`;
      return;
    }

    container.innerHTML = filtered
      .map((cand) => {
        const code = String(cand.code || "").toUpperCase();
        const sel = state.gpa.retakeSelections[code] || {
          selected: false,
          targetLetter: defaultRetakeTarget(cand.current_letter),
        };
        const allowed = allowedRetakeTargets(cand.current_letter);
        const targetOpts = allowed
          .map((l) => `<option value="${escapeHtml(l)}" ${sel.targetLetter === l ? "selected" : ""}>→ ${escapeHtml(l)}</option>`)
          .join("");
        const impact = formatRetakeImpactInfo(cand, sel.targetLetter, p.baseGpaCredits, p.curGpa4);
        const curScoreStr =
          cand.current_score != null && Number.isFinite(Number(cand.current_score))
            ? Number(cand.current_score).toFixed(1)
            : "--";
        const isMandatoryF = String(cand.current_letter || "").toUpperCase() === "F";
        const gradeCls = isMandatoryF
          ? "is-rose"
          : ["D", "D+", "C"].includes(cand.current_letter)
            ? "is-amber"
            : "is-neutral";
        const isDup = p.activeCodeSet.has(code);
        const isPinned = state.pinnedCodes.has(code);
        const detailTip = retakeHelp(cand, impact, termTag);

        return `
          <div class="gpa-retake-row ${sel.selected ? "is-selected" : ""}" data-retake-code="${escapeHtml(code)}">
            <div class="gpa-retake-top">
              <input type="checkbox" class="gpa-retake-check" data-retake-toggle="${escapeHtml(code)}" ${sel.selected ? "checked" : ""} aria-label="Chọn cải thiện môn ${escapeHtml(cand.name)}">
              <div class="gpa-retake-info">
                <div class="gpa-retake-name-line">
                  <span class="gpa-retake-name">${escapeHtml(cand.name)}</span>
                  ${isMandatoryF ? `<span class="gpa-retake-mandatory-pill">Bắt buộc</span>` : ""}
                  <span class="gpa-retake-grade ${gradeCls} num">${escapeHtml(cand.current_letter)} · ${curScoreStr}</span>
                  ${detailTip ? `<button type="button" class="inline-help-btn" data-help-title="${escapeHtml(`${cand.name} (${code})`)}" data-help-body="${escapeHtml(detailTip)}" data-help-anchor="gpa" aria-label="Xem chi tiết học cải thiện ${escapeHtml(code)}">?</button>` : ""}
                </div>
                <div class="gpa-retake-meta">
                  <span class="mono">${escapeHtml(code)}</span>
                  <span class="gpa-meta-sep" aria-hidden="true">·</span>
                  <span class="num">${cand.credits} TC</span>
                  ${cand.open_in_term ? `<span class="gpa-meta-sep" aria-hidden="true">·</span><span class="gpa-open-dot">Mở ${escapeHtml(termTag)}</span>` : ""}
                  <span class="gpa-retake-dup" data-retake-dup ${isDup ? "" : "hidden"}>· Đã ở kỳ này</span>
                </div>
              </div>
            </div>
            <div class="gpa-retake-actions">
              <div class="gpa-retake-calc">
                <select class="gpa-retake-target-sel num" data-retake-target="${escapeHtml(code)}" aria-label="Mục tiêu cải thiện môn ${escapeHtml(cand.name)}">${targetOpts}</select>
                <span class="gpa-retake-impact num" data-retake-impact>${impact.text}</span>
              </div>
              ${
                cand.open_in_term
                  ? `<button type="button" class="btn ${isPinned ? "btn-primary is-pinned" : "btn-ghost"} btn-xs gpa-retake-pin-btn" data-pin-retake="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "Ghim học lại"}</button>`
                  : ""
              }
            </div>
          </div>`;
      })
      .join("");
  }

  function renderGpaProgramStrip() {
    const strip = $("gpaProgramStrip");
    if (!strip) return;
    const summary = getFallbackGpaSummary();
    const progCtx = resolveGpaProgramContext(summary);
    const recon = resolveGpaCreditReconciliation(summary, progCtx);

    const titleEl = $("gpaProgramTitle");
    const metaEl = $("gpaProgramMeta");
    const srcPill = $("gpaProgramSourcePill");
    const resetBtn = $("btnGpaResetProgram");

    const majorName = progCtx.major || "Chưa xác định CTĐT";
    const cohortTxt =
      progCtx.applicable_label ||
      progCtx.cohort ||
      (progCtx.cohort_year ? formatCohortLabel(progCtx.cohort_year) : "");
    const metaParts = [progCtx.faculty, cohortTxt, progCtx.program_code ? `Mã ${progCtx.program_code}` : ""]
      .filter(Boolean);

    if (titleEl) titleEl.textContent = majorName;
    if (metaEl) metaEl.textContent = metaParts.length ? metaParts.join(" · ") : "Đối chiếu mặc định HCMUT";

    if (srcPill) {
      let label = "Chưa khớp CTĐT";
      let cls = "pill pill-neutral";
      if (progCtx.is_manual_override) {
        label = "Chọn thủ công";
        cls = "pill pill-amber";
      } else if (progCtx.program_id || progCtx.major) {
        label = "Tự nhận diện";
        cls = "pill pill-emerald";
      }
      srcPill.textContent = label;
      srcPill.className = cls;
      const tipParts = [];
      if (progCtx.confidence_pct != null && Number.isFinite(progCtx.confidence_pct)) {
        tipParts.push(`Độ tin cậy ${Math.round(progCtx.confidence_pct)}%`);
      }
      if (progCtx.match_source) {
        const matchMap = {
          manual: "Chọn thủ công",
          catalog: "Khớp danh mục CTĐT",
          mybk: "Đọc từ MyBK",
          fallback: "Mặc định HCMUT",
        };
        tipParts.push(matchMap[progCtx.match_source] || progCtx.match_source);
      }
      if (progCtx.total_credits_source) {
        const srcMap = { catalog: "CTĐT chính thức", mybk: "MyBK", fallback: "Mặc định" };
        tipParts.push(`Tổng TC: ${srcMap[progCtx.total_credits_source] || progCtx.total_credits_source}`);
      }
      srcPill.title = tipParts.join(" · ");
    }

    if (resetBtn) {
      resetBtn.hidden = !progCtx.is_manual_override;
    }

    // Credit Reconciliation Progress Bar
    const progWrap = $("gpaReconProgress");
    const totalReq = Number(recon.total_required || 0);
    const earned = Number(recon.earned_tctl || 0);
    const activeNew = Number(recon.active_new_credits || 0);
    const activeRetake = Number(recon.active_retake_credits || 0);
    const remAfter = Number(recon.remaining_after_active || 0);

    if (progWrap) {
      if (totalReq > 0) {
        progWrap.hidden = false;
        const pct = Math.min(100, Math.round((earned / totalReq) * 100));
        const earnedPct = Math.max(0, Math.min(100, (earned / totalReq) * 100));
        const activePct = Math.max(0, Math.min(100 - earnedPct, (activeNew / totalReq) * 100));
        if ($("gpaReconTctlVal")) {
          $("gpaReconTctlVal").textContent = `TCTL: ${earned} / ${totalReq} TC (${pct}%)`;
        }
        if ($("gpaReconRemainingVal")) {
          $("gpaReconRemainingVal").textContent = `Còn lại: ${remAfter} TC`;
        }
        const earnedEl = $("gpaReconBarEarned");
        const activeEl = $("gpaReconBarActive");
        const trackEl = earnedEl?.parentElement || activeEl?.parentElement || null;
        const hasEarned = earnedPct > 0;
        const hasActive = activePct > 0;
        if (trackEl) {
          trackEl.style.setProperty("--gpa-earned", `${earnedPct.toFixed(2)}%`);
          trackEl.style.setProperty("--gpa-active", `${activePct.toFixed(2)}%`);
          trackEl.classList.toggle("has-earned", hasEarned);
          trackEl.classList.toggle("has-active", hasActive);
        }
        if (earnedEl) {
          earnedEl.style.removeProperty("width");
          earnedEl.classList.toggle("is-empty", !hasEarned);
        }
        if (activeEl) {
          activeEl.style.removeProperty("width");
          activeEl.classList.toggle("is-empty", !hasActive);
        }
      } else {
        progWrap.hidden = true;
      }
    }

    // Scannable Reconciliation Metric Pills
    const pillsEl = $("gpaReconPills");
    if (pillsEl) {
      const pills = [];
      if (totalReq <= 0) {
        pills.push(`<span class="gpa-recon-pill">TCTL: <strong>${earned} TC</strong></span>`);
      }
      pills.push(`<span class="gpa-recon-pill">TC tính GPA: <strong>${recon.gpa_credits}</strong></span>`);
      const exemptNonGpa = Number(recon.exempt_credits || 0) + Number(recon.non_gpa_excluded_credits || 0);
      if (exemptNonGpa > 0) {
        const subTip = [
          recon.exempt_credits > 0 ? `Miễn MT/DT: ${recon.exempt_credits} TC` : "",
          recon.non_gpa_excluded_credits > 0 ? `Không tính GPA: ${recon.non_gpa_excluded_credits} TC` : "",
        ]
          .filter(Boolean)
          .join(" · ");
        pills.push(
          `<span class="gpa-recon-pill" title="${escapeHtml(subTip)}">Miễn / Không tính GPA: <strong>${exemptNonGpa}</strong></span>`
        );
      }
      if (Number(recon.outside_ctdt_credits || 0) > 0) {
        pills.push(
          `<span class="gpa-recon-pill is-muted" title="Các môn có trong bảng điểm nhưng ngoài khung CTĐT đang đối chiếu">Ngoài CTĐT: <strong>${recon.outside_ctdt_credits}</strong></span>`
        );
      }
      if (activeNew > 0 || activeRetake > 0) {
        const activeTxt =
          activeRetake > 0 ? `${activeNew} TC mới (+${activeRetake} TC học lại)` : `${activeNew} TC mới`;
        pills.push(
          `<span class="gpa-recon-pill rm-pill-active rm-legend-pill"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>Đang học: <strong>${escapeHtml(activeTxt)}</strong></span>`
        );
      }
      if (totalReq > 0) {
        pills.push(`<span class="gpa-recon-pill">Còn lại: <strong>${remAfter} TC</strong></span>`);
      }
      if (recon.retake_exceeds_5pct) {
        const ratioTxt =
          recon.retake_ratio_pct != null && Number.isFinite(recon.retake_ratio_pct)
            ? `${recon.retake_total_credits} TC học lại (${recon.retake_ratio_pct.toFixed(1)}% CTĐT > 5%) — theo quy chế có thể bị hạ 1 bậc bằng tốt nghiệp Khá/Giỏi/Xuất sắc.`
            : "Tổng tín chỉ học lại vượt 5% CTĐT — lưu ý quy chế hạ bậc bằng tốt nghiệp.";
        pills.push(
          `<span class="pill pill-amber num gpa-recon-warn" title="${escapeHtml(ratioTxt)}">Học lại &gt;5% TC · lưu ý hạ bậc TN</span>`
        );
      }
      pillsEl.innerHTML = pills.join("");
    }

    // Update Import from Plan button tooltip with active plan rank
    const importBtn = $("btnGpaImportPlan");
    if (importBtn) {
      const plan = getPlanByRankOrVariant(state.selectedRank);
      importBtn.title = plan
        ? `Nhập các môn từ Phương án #${plan.rank} (${plan.total_credits} TC) ở tab Xếp lịch`
        : "Nhập các môn từ phương án đang chọn ở tab Xếp lịch";
    }
  }

  function getFilteredGpaProgramEntries() {
    const all = getCatalogEntries();
    const facFilter = state.gpa.programPickerFacultyId || "ALL";
    const q = foldVi(state.gpa.programPickerQuery).trim();
    return all.filter((entry) => {
      if (facFilter !== "ALL" && entry.facultyId !== facFilter) return false;
      if (!q) return true;
      const hay = foldVi(
        `${entry.facultyName} ${entry.majorName} ${entry.majorId} ${entry.cohorts
          .map(
            (c) =>
              `${c.cohort || ""} ${c.cohort_year || ""} ${c.applicable_label || ""} ${c.k_range || ""} ${c.program_id || ""} ${c.program_code || ""}`
          )
          .join(" ")}`
      );
      return hay.includes(q);
    });
  }

  function renderGpaProgramPickerCohorts() {
    const majSel = $("selGpaProgMajor");
    const cohSel = $("selGpaProgCohort");
    const applyBtn = $("btnGpaApplyProgram");
    if (!cohSel) return;

    const entries = getCatalogEntries();
    const chosenKey = majSel?.value || state.gpa.programPickerMajorKey;
    const chosen = entries.find((e) => e.majorKey === chosenKey);
    if (!chosen || !chosen.cohorts.length) {
      cohSel.innerHTML = `<option value="">Chọn ngành trước</option>`;
      cohSel.disabled = true;
      if (applyBtn) applyBtn.disabled = true;
      return;
    }

    const activeProgId = resolveGpaProgramContext(getFallbackGpaSummary()).program_id;
    const prevVal = cohSel.value;
    cohSel.disabled = false;
    cohSel.innerHTML = chosen.cohorts
      .map((c) => {
        const lbl =
          String(c.applicable_label || "").trim() ||
          String(c.cohort || "").trim() ||
          formatCohortLabel(c.cohort_year || c.program_id);
        const tcPart = c.total_credits != null ? ` · ${c.total_credits} TC` : "";
        return `<option value="${escapeHtml(String(c.program_id))}">${escapeHtml(lbl)}${escapeHtml(tcPart)}</option>`;
      })
      .join("");

    const validIds = new Set(chosen.cohorts.map((c) => String(c.program_id)));
    if (prevVal && validIds.has(prevVal)) {
      cohSel.value = prevVal;
    } else if (activeProgId && validIds.has(activeProgId)) {
      cohSel.value = activeProgId;
    } else {
      const defCohort = pickDefaultCatalogCohort(chosen.cohorts);
      cohSel.value = String((defCohort || chosen.cohorts[0]).program_id);
    }
    if (applyBtn) applyBtn.disabled = !cohSel.value || state.gpa.programPickerSaving;
  }

  function renderGpaProgramPickerOptions() {
    const facSel = $("selGpaProgFaculty");
    const majSel = $("selGpaProgMajor");
    if (!facSel || !majSel) return;

    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const facOpts = [`<option value="ALL">Tất cả ${faculties.length || 13} Khoa</option>`];
    for (const f of faculties) {
      facOpts.push(`<option value="${escapeHtml(String(f.id ?? ""))}">${escapeHtml(String(f.name ?? ""))}</option>`);
    }
    facSel.innerHTML = facOpts.join("");
    facSel.value = state.gpa.programPickerFacultyId || "ALL";

    const filtered = getFilteredGpaProgramEntries();
    if (!filtered.length) {
      state.gpa.programPickerMajorKey = null;
      majSel.innerHTML = `<option value="">Không có ngành khớp</option>`;
      majSel.disabled = true;
      renderGpaProgramPickerCohorts();
      return;
    }

    if (!filtered.some((e) => e.majorKey === state.gpa.programPickerMajorKey)) {
      state.gpa.programPickerMajorKey = null;
    }
    majSel.disabled = false;
    majSel.innerHTML = `<option value="">Chọn ngành</option>` + filtered
      .map(
        (e) =>
          `<option value="${escapeHtml(e.majorKey)}">${escapeHtml(e.majorName)}${
            state.gpa.programPickerFacultyId === "ALL" && e.facultyName ? ` — ${escapeHtml(e.facultyName)}` : ""
          }</option>`
      )
      .join("");
    majSel.value = state.gpa.programPickerMajorKey || "";
    renderGpaProgramPickerCohorts();
  }

  function closeGpaProgramPicker() {
    state.gpa.programPickerOpen = false;
    const panel = $("gpaProgramPicker");
    const btn = $("btnGpaChangeProgram");
    if (panel) panel.hidden = true;
    if (btn) btn.setAttribute("aria-expanded", "false");
    if ($("gpaProgramPickerErr")) $("gpaProgramPickerErr").hidden = true;
  }

  async function openGpaProgramPicker() {
    const panel = $("gpaProgramPicker");
    const btn = $("btnGpaChangeProgram");
    const errEl = $("gpaProgramPickerErr");
    if (!panel) return;
    if (errEl) errEl.hidden = true;

    state.gpa.programPickerOpen = true;
    panel.hidden = false;
    if (btn) btn.setAttribute("aria-expanded", "true");

    if (!state.catalogPrograms) {
      if ($("selGpaProgMajor")) {
        $("selGpaProgMajor").innerHTML = `<option value="">Đang tải 68 ngành...</option>`;
        $("selGpaProgMajor").disabled = true;
      }
      if ($("selGpaProgCohort")) {
        $("selGpaProgCohort").innerHTML = `<option value="">Đang tải...</option>`;
        $("selGpaProgCohort").disabled = true;
      }
      if ($("btnGpaApplyProgram")) $("btnGpaApplyProgram").disabled = true;
      try {
        const data = await apiGet("/api/catalog/programs");
        if (!data || !Array.isArray(data.faculties)) {
          throw new Error("Danh mục CTĐT không hợp lệ.");
        }
        state.catalogPrograms = data;
      } catch (err) {
        if (errEl) {
          errEl.hidden = false;
          errEl.textContent = `Không tải được danh mục ngành: ${err.message}`;
        }
        return;
      }
    }

    // Pre-select currently matched program
    const activeProgId = resolveGpaProgramContext(getFallbackGpaSummary()).program_id;
    state.gpa.programPickerQuery = "";
    state.gpa.programPickerFacultyId = "ALL";
    state.gpa.programPickerMajorKey = null;
    if ($("selGpaProgCohort")) $("selGpaProgCohort").value = "";
    if ($("inpGpaProgSearch")) $("inpGpaProgSearch").value = "";
    if (activeProgId) {
      const match = getCatalogEntries().find((e) =>
        e.cohorts.some((c) => String(c.program_id) === activeProgId)
      );
      if (match) {
        state.gpa.programPickerMajorKey = match.majorKey;
      }
    }
    renderGpaProgramPickerOptions();
    $("inpGpaProgSearch")?.focus();
  }

  async function applyGpaProgramOverride(programId) {
    if (state.gpa.programPickerSaving) return;
    const errEl = $("gpaProgramPickerErr");
    const applyBtn = $("btnGpaApplyProgram");
    const resetBtn = $("btnGpaResetProgram");
    if (errEl) errEl.hidden = true;

    state.gpa.programPickerSaving = true;
    if (applyBtn) {
      applyBtn.disabled = true;
      applyBtn.textContent = "Đang đối chiếu...";
    }
    if (resetBtn) resetBtn.disabled = true;

    try {
      const data = await apiPost("/api/workspace/program", { program_id: programId || "" });
      if (!data || data.ok === false) {
        throw new Error(data?.message || data?.error || "Không thể cập nhật CTĐT đối chiếu.");
      }
      closeGpaProgramPicker();
      state.gpa.initializedKey = null;
      state.gpa.dataFingerprint = null;
      if (data.workspace_meta !== undefined || data.result !== undefined) {
        applyStatePayload({ ...data, has_workspace: true }, { applyHash: false });
      } else {
        await refreshState();
      }
      const nextCtx = resolveGpaProgramContext(getFallbackGpaSummary());
      showToast(
        programId
          ? `Đã đối chiếu CTĐT: ${nextCtx.major || programId}`
          : `Đã khôi phục tự nhận diện CTĐT (${nextCtx.major || "HCMUT"})`
      );
    } catch (err) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = err.message || "Không thể đổi CTĐT đối chiếu.";
      }
      showToast(`Không thể đổi CTĐT: ${err.message}`, "error");
    } finally {
      state.gpa.programPickerSaving = false;
      if (applyBtn) {
        applyBtn.textContent = "Áp dụng CTĐT";
        applyBtn.disabled = !$("selGpaProgCohort")?.value;
      }
      if (resetBtn) resetBtn.disabled = false;
    }
  }


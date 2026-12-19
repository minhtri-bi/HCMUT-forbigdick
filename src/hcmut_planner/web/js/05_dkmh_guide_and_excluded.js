  function getOrderedPlanSteps(plan) {
    if (!plan || !Array.isArray(plan.steps)) return [];
    let origActionIdx = 0;
    let seenBarrier = false;
    const decorated = plan.steps.map((st, idx) => {
      const isActionable = String(st.step).startsWith("Bước");
      const actionKey = isActionable ? `${st.code}__${origActionIdx++}` : null;
      const mappedAction = mapStepToTampermonkeyAction(st.action);
      if (mappedAction === "drop_d1" || mappedAction === "swap_d1") {
        seenBarrier = true;
      }
      const depTier = Number.isInteger(st.dep_tier)
        ? Number(st.dep_tier)
        : !isActionable
          ? 4
          : mappedAction === "drop_d1"
            ? 1
            : mappedAction === "swap_d1"
              ? 2
              : seenBarrier
                ? 3
                : 0;
      const hotness =
        isActionable && mappedAction !== "drop_d1"
          ? computeStepHotness(st, state.result)
          : null;
      const coreqDeps = Array.isArray(st.coreq_deps)
        ? st.coreq_deps.map((c) => String(c || "").trim().toUpperCase()).filter(Boolean)
        : [];
      return { st, idx, isActionable, actionKey, mappedAction, depTier, coreqDeps, hotness };
    });

    if (state.stepsSortMode === "hot") {
      // Preserve backend dependency tiers strictly:
      // 0 = before_add -> 1 = drop_d1 -> 2 = swap_d1 (keep swap topo order) -> 3 = after_add -> 4 = keep_d1.
      // Only reorder by hotness WITHIN tier 0 and tier 3, while respecting SH coreq_deps.
      const byTier = new Map();
      for (const item of decorated) {
        if (!byTier.has(item.depTier)) byTier.set(item.depTier, []);
        byTier.get(item.depTier).push(item);
      }
      const topoSortByHotness = (bucket) => {
        if (bucket.length <= 1) return bucket;
        const remaining = [...bucket];
        const codeSet = new Set(remaining.map((x) => String(x.st.code || "").trim().toUpperCase()));
        const emitted = new Set();
        const out = [];
        while (remaining.length) {
          let bestIdx = -1;
          for (let i = 0; i < remaining.length; i += 1) {
            const cand = remaining[i];
            const blocked = cand.coreqDeps.some((dep) => codeSet.has(dep) && !emitted.has(dep));
            if (blocked) continue;
            if (bestIdx === -1) {
              bestIdx = i;
              continue;
            }
            const curBest = remaining[bestIdx];
            const sCand = cand.hotness?.score ?? 0;
            const sBest = curBest.hotness?.score ?? 0;
            if (sCand > sBest || (sCand === sBest && cand.idx < curBest.idx)) {
              bestIdx = i;
            }
          }
          if (bestIdx === -1) {
            out.push(...remaining.sort((a, b) => a.idx - b.idx));
            break;
          }
          const picked = remaining.splice(bestIdx, 1)[0];
          emitted.add(String(picked.st.code || "").trim().toUpperCase());
          out.push(picked);
        }
        return out;
      };

      const orderedOut = [];
      for (const tier of [0, 1, 2, 3, 4]) {
        const bucket = byTier.get(tier) || [];
        if (tier === 0 || tier === 3) {
          orderedOut.push(...topoSortByHotness(bucket));
        } else {
          orderedOut.push(...bucket.sort((a, b) => a.idx - b.idx));
        }
      }
      return orderedOut;
    }
    return decorated;
  }

  function collectPlanSlotsByCode(plan) {
    const byCode = new Map();
    for (const [dayStr, items] of Object.entries(plan?.day_schedule || {})) {
      const day = Number(dayStr);
      if (!Number.isInteger(day) || day < 2 || day > 8) continue;
      for (const it of items || []) {
        const code = String(it?.code || "").trim().toUpperCase();
        const start = Number(it?.start);
        const end = Number(it?.end);
        if (!code || !Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end > 16 || start > end) {
          continue;
        }
        const rawWeeks = Array.isArray(it.week_list)
          ? it.week_list
          : Array.isArray(it.weeks)
            ? it.weeks
            : [];
        const weeks = Array.from(
          new Set(rawWeeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53))
        ).sort((a, b) => a - b);
        if (!byCode.has(code)) byCode.set(code, []);
        byCode.get(code).push({ day, start, end, weeks });
      }
    }
    return byCode;
  }

  function buildTampermonkeyPayload(plan) {
    if (!plan || !Array.isArray(plan.steps)) return null;
    const rankNum = Number(plan.rank || state.selectedRank || 1);
    const varTotal = Number(plan.variant_total || plan.variant_count || 1);
    const varIdx = Number(plan.variant_index || 1);
    const varSuffix = plan.repair ? " (Nhóm đã chỉnh)" : varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
    const tcSuffix = Number.isFinite(Number(plan.total_credits)) ? ` · ${plan.total_credits} TC` : "";
    const planLabel = `Phương án #${rankNum}${varSuffix}${tcSuffix}`;

    const slotsByCode = collectPlanSlotsByCode(plan);
    const ordered = getOrderedPlanSteps(plan);
    let stepNum = 0;
    const targets = ordered.map(({ st, isActionable, mappedAction, hotness }) => {
      const displayStep = isActionable ? `Bước ${++stepNum}` : String(st.step || "").trim();
      const codeUp = String(st.code || "").trim().toUpperCase();
      return {
        step: displayStep,
        action: mappedAction,
        code: codeUp,
        name: String(st.name || "").trim(),
        from_group: String(st.from_group || "").trim().toUpperCase(),
        to_group: String(st.to_group || "").trim().toUpperCase(),
        tight: Boolean(st.tight || hotness?.level === "hot" || hotness?.level === "tight"),
        schedule: String(st.schedule || "").trim(),
        slots: mappedAction === "drop_d1" ? [] : slotsByCode.get(codeUp) || [],
      };
    });

    const rawDot =
      state.workspaceMeta?.dot_dk_name ||
      (Array.isArray(state.workspaceMeta?.available_dots)
        ? state.workspaceMeta.available_dots[0]
        : "") ||
      "";
    const dotCode = String(rawDot).trim().toUpperCase();
    const dotLabel = String(rawDot || state.workspaceMeta?.term || "").trim();

    return {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      plan_label: planLabel,
      dot_code: dotCode,
      dot_label: dotLabel,
      updated_at: Date.now(),
      targets,
    };
  }

  function buildTampermonkeyPayloadFromShare(decoded, selectedCodes = null) {
    if (!decoded || !Array.isArray(decoded.courses) || !decoded.courses.length) return null;
    const useSelection = selectedCodes instanceof Set;
    const eligible = [];
    let totalCredits = 0;
    for (const c of decoded.courses) {
      const code = String(c?.code || "").trim().toUpperCase();
      const codeOk =
        typeof isValidCourseCode === "function"
          ? isValidCourseCode(code)
          : /^[A-Z]{2}\d{3}[0-9A-Z]$/.test(code);
      if (!codeOk) continue;
      if (useSelection && !selectedCodes.has(code)) continue;
      eligible.push({ ...c, code });
      totalCredits += Number(c.credits || 0);
    }
    if (!eligible.length) return null;

    const dotCode = String(decoded.dotCode || "").trim().toUpperCase();
    const baseLabel = String(decoded.label || "Lịch chia sẻ").trim() || "Lịch chia sẻ";
    const tcSuffix = totalCredits > 0 ? ` · ${totalCredits} TC` : "";
    const planLabel = `${baseLabel} (Mã chia sẻ${tcSuffix})`;

    const targets = eligible.map((c, idx) => {
      const scheduleStr = (c.slots || [])
        .map((s) => `${Number(s.day) === 8 ? "CN" : `T${s.day}`} (${s.start}–${s.end})`)
        .join(", ");
      const structSlots = (c.slots || [])
        .map((s) => ({
          day: Number(s.day),
          start: Number(s.start),
          end: Number(s.end),
          weeks: Array.isArray(s.weeks)
            ? s.weeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
            : [],
        }))
        .filter(
          (s) =>
            Number.isInteger(s.day) &&
            s.day >= 2 &&
            s.day <= 8 &&
            Number.isInteger(s.start) &&
            Number.isInteger(s.end) &&
            s.start >= 1 &&
            s.end <= 16 &&
            s.start <= s.end
        );
      return {
        step: `Bước ${idx + 1}`,
        action: "new",
        code: c.code,
        name: String(c.name || "").trim(),
        from_group: "",
        to_group: String(c.group || "").trim().toUpperCase(),
        tight: false,
        schedule: scheduleStr,
        slots: structSlots,
      };
    });

    return {
      app: "bk-plan-dkmh-highlighter",
      version: 1,
      source: "share",
      plan_label: planLabel,
      dot_code: dotCode,
      dot_label: dotCode,
      updated_at: Date.now(),
      targets,
    };
  }

  function syncTampermonkeyHelper(plan) {
    const copyBtn = $("btnCopyTampermonkey");
    const launchBtn = $("btnLaunchMybkHighlight");
    const localBtn = $("btnOpenLocalCachedDkmh");
    syncTampermonkeyInstallBadge();
    const payload = buildTampermonkeyPayload(plan);
    const enabled = Boolean(payload && payload.targets.length);
    if (copyBtn) copyBtn.disabled = !enabled;
    if (launchBtn) launchBtn.disabled = !enabled;
    if (localBtn) localBtn.disabled = !enabled;
  }

  async function copyTextToClipboard(text) {
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        // Fallback to hidden textarea selection below.
      }
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      ta.style.pointerEvents = "none";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return Boolean(ok);
    } catch {
      return false;
    }
  }

  function splitStepNoteAndDetail(st) {
    const rawNote = String(st?.note || "").trim();
    const explicitDetail = String(st?.note_detail || "").trim();
    if (explicitDetail) {
      return { shortNote: rawNote, detailNote: explicitDetail };
    }
    if (rawNote.length > 48) {
      const splitIdx = rawNote.indexOf(". ");
      if (splitIdx > 0 && splitIdx < rawNote.length - 3) {
        return {
          shortNote: rawNote.slice(0, splitIdx).trim(),
          detailNote: rawNote.slice(splitIdx + 2).trim(),
        };
      }
    }
    return { shortNote: rawNote, detailNote: "" };
  }

  function renderD2StepsChecklist(plan) {
    syncTampermonkeyHelper(plan);
    document.querySelectorAll("#stepsSortSwitch [data-steps-sort]").forEach((btn) => {
      const on = btn.dataset.stepsSort === state.stepsSortMode;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    if ($("stepsSubtitle")) {
      $("stepsSubtitle").textContent =
        state.stepsSortMode === "hot"
          ? "Ưu tiên môn sát chỗ & đổi nhóm Đợt 1 trước."
          : "Thêm môn mới trước, đổi nhóm Đợt 1 sau để giữ chỗ.";
    }

    const checksMap = readStepChecks(plan);
    const ordered = getOrderedPlanSteps(plan);
    const actionableItems = ordered.filter((x) => x.isActionable);
    const keepItems = ordered.filter((x) => !x.isActionable);
    if ($("tabStepsCount")) {
      $("tabStepsCount").hidden = actionableItems.length === 0;
      $("tabStepsCount").textContent = String(actionableItems.length);
    }
    const updateBadge = (curMap) => {
      const done = actionableItems.filter((x) => Boolean(curMap[x.actionKey])).length;
      if (actionableItems.length) {
        $("stepProgressBadge").hidden = false;
        $("stepProgressBadge").textContent = `${done}/${actionableItems.length} bước`;
        $("btnResetChecks").hidden = done === 0;
      } else {
        $("stepProgressBadge").hidden = true;
        $("btnResetChecks").hidden = true;
      }
    };
    const updateNextHighlight = (curMap) => {
      const firstKey = actionableItems.map((x) => x.actionKey).find((k) => !curMap[k]);
      $("stepsTableBody")
        .querySelectorAll("tr[data-row-step-key]")
        .forEach((tr) => {
          tr.classList.toggle("is-step-next", Boolean(firstKey && tr.dataset.rowStepKey === firstKey));
        });
    };
    updateBadge(checksMap);

    let stepDisplayIdx = 0;
    const firstPendingKey = actionableItems.map((x) => x.actionKey).find((k) => !checksMap[k]);

    const renderStepRow = ({ st, isActionable, actionKey, hotness }, isKeepRow = false) => {
      const stepKey = actionKey;
      const displayStep = isActionable ? `Bước ${++stepDisplayIdx}` : st.step;
      const isDone = Boolean(stepKey && checksMap[stepKey]);
      const isNext = Boolean(stepKey && firstPendingKey && stepKey === firstPendingKey);
      const isDropD1 = st.action === "HỦY MÔN Đ1";
      const badgeCls =
        isDropD1
          ? "pill-crimson"
          : st.action === "ĐỔI NHÓM Đ1"
          ? "pill-amber"
          : st.action === "ĐĂNG KÝ MỚI Đ2"
          ? "pill-emerald"
          : "pill-neutral";
      const transition =
        isDropD1
          ? (st.from_group ? `Hủy ${st.from_group}` : "Hủy Đ1")
          : st.action === "ĐỔI NHÓM Đ1"
          ? `${st.from_group} → ${st.to_group}`
          : st.to_group;
      const targetGroup = String(st.to_group || st.from_group || "").trim();
      const seatLossBtn =
        isActionable && !isDropD1 && targetGroup
          ? `<button type="button" class="btn btn-secondary btn-xs step-btn-seatloss" data-seatloss-code="${escapeHtml(st.code)}" title="Xem các nhóm thay thế cho ${escapeHtml(targetGroup)}">Hết chỗ</button>`
          : "";
      const quickCell = isActionable
        ? `<div class="step-quick-actions">
             <button type="button" class="btn btn-secondary btn-xs" data-copy-code="${escapeHtml(st.code)}" title="Copy mã môn để dán vào ô tìm kiếm trên MyBK ĐKMH">Copy mã</button>
             ${seatLossBtn}
           </div>`
        : `<span class="muted">—</span>`;
      let seatsCellHtml = st.tight
        ? `<span class="pill pill-amber">${escapeHtml(st.seats)}</span>`
        : escapeHtml(st.seats);
      if (hotness && isActionable && !isDropD1) {
        const singleTag = hotness.singleGroup ? `<span class="hot-sub-tag">1 nhóm mở</span>` : "";
        seatsCellHtml = `
          <div class="step-seat-stack">
            <span class="hot-pill is-${hotness.level}">${escapeHtml(hotness.label)}</span>
            ${singleTag}
          </div>`;
      }
      const { shortNote, detailNote } = splitStepNoteAndDetail(st);
      const noteCellHtml = `
        <div class="step-note-wrap">
          <span class="step-note-tag">${escapeHtml(shortNote || "—")}</span>
          ${
            detailNote
              ? `<button type="button" class="inline-help-btn" data-help-title="${escapeHtml(`${st.name || st.code} (${st.code})`)}" data-help-body="${escapeHtml(detailNote)}" data-help-anchor="dkmh-steps" aria-label="Xem lý do gợi ý ${escapeHtml(st.code)}" title="Xem chi tiết">?</button>`
              : ""
          }
        </div>`;
      const rowCls = [
        isDone ? "is-step-done" : "",
        isNext ? "is-step-next" : "",
        isKeepRow ? "steps-keep-row" : "",
      ]
        .filter(Boolean)
        .join(" ");
      const hiddenAttr = isKeepRow && !$("stepsKeepDetails") && !state.stepsKeepExpanded ? " hidden" : "";
      return `
        <tr class="${rowCls}"${stepKey ? ` data-row-step-key="${escapeHtml(stepKey)}"` : ""}${hiddenAttr}>
          <td class="col-check" data-label="Xong">
            ${
              stepKey
                ? `<input type="checkbox" class="step-check" data-step-key="${escapeHtml(stepKey)}" ${isDone ? "checked" : ""} aria-label="Đánh dấu ${escapeHtml(displayStep)}">`
                : `<span class="muted">—</span>`
            }
          </td>
          <td class="num" data-label="Bước"><strong>${escapeHtml(displayStep)}</strong></td>
          <td data-label="Thao tác"><span class="pill ${badgeCls}">${escapeHtml(st.action)}</span></td>
          <td data-label="Môn học"><strong>${escapeHtml(st.name)}</strong> <span class="mono muted">(${escapeHtml(st.code)})</span></td>
          <td class="num" data-label="Tín chỉ">${st.credits}</td>
          <td class="mono" data-label="Nhóm">${escapeHtml(transition)}</td>
          <td class="num" data-label="Sĩ số">${seatsCellHtml}</td>
          <td class="num" data-label="Lịch học">${escapeHtml(st.schedule)}</td>
          <td data-label="Ghi chú">${noteCellHtml}</td>
          <td data-label="Hỗ trợ">${quickCell}</td>
        </tr>`;
    };

    const keepDetails = $("stepsKeepDetails");
    const keepBody = $("stepsKeepTableBody");
    const keepSummary = $("stepsKeepSummaryText");

    if (keepDetails && keepBody) {
      $("stepsTableBody").innerHTML = actionableItems.length
        ? actionableItems.map((item) => renderStepRow(item, false)).join("")
        : `<tr><td colspan="10" class="steps-all-kept-cell"><span class="steps-all-kept-pill">✓ Đã khớp Đợt 1</span> Không có thao tác ĐKMH cần bấm cho phương án này — tất cả môn Đợt 1 đều giữ nguyên.</td></tr>`;
      if (keepItems.length) {
        keepDetails.hidden = false;
        keepDetails.open = actionableItems.length === 0;
        if (keepSummary) {
          keepSummary.textContent = `${keepItems.length} môn Đợt 1 giữ nguyên — không cần thao tác`;
        }
        keepBody.innerHTML = keepItems.map((item) => renderStepRow(item, true)).join("");
      } else {
        keepDetails.hidden = true;
        keepBody.innerHTML = "";
      }
    } else {
      const keepToggleRowHtml = keepItems.length
        ? `<tr class="steps-keep-toggle-row">
             <td colspan="10">
               <button type="button" class="steps-keep-toggle-btn" data-toggle-steps-keep aria-expanded="${String(state.stepsKeepExpanded)}">
                 ${state.stepsKeepExpanded ? "▾" : "▸"} ${keepItems.length} môn giữ nguyên Đợt 1 (không cần thao tác)
               </button>
             </td>
           </tr>`
        : "";
      $("stepsTableBody").innerHTML = [
        ...actionableItems.map((item) => renderStepRow(item, false)),
        keepToggleRowHtml,
        ...keepItems.map((item) => renderStepRow(item, true)),
      ].join("");
    }
    // Keep the actionable checklist and progress content ahead of helper/tooling details.
    const stepsTable = $("stepsTableBody");
    const stepsCard = typeof stepsTable?.closest === "function"
      ? stepsTable.closest(".steps-studio-card")
      : null;
    const statusStrip = typeof stepsCard?.querySelector === "function"
      ? stepsCard.querySelector(".steps-status-strip")
      : null;
    if (stepsCard && statusStrip) stepsCard.append(statusStrip);


    $("stepsTableBody").onchange = (e) => {
      const cb = e.target.closest("[data-step-key]");
      if (!cb) return;
      const cur = readStepChecks(plan);
      cur[cb.dataset.stepKey] = cb.checked;
      writeStepChecks(plan, cur);
      cb.closest("tr")?.classList.toggle("is-step-done", cb.checked);
      updateBadge(cur);
      updateNextHighlight(cur);
      syncPlanRepair(plan);
    };

    $("stepsTableBody").onclick = (e) => {
      const toggleKeepBtn = e.target.closest("[data-toggle-steps-keep]");
      if (toggleKeepBtn) {
        state.stepsKeepExpanded = !state.stepsKeepExpanded;
        toggleKeepBtn.setAttribute("aria-expanded", String(state.stepsKeepExpanded));
        toggleKeepBtn.textContent = `${state.stepsKeepExpanded ? "▾" : "▸"} ${keepItems.length} môn giữ nguyên Đợt 1 (không cần thao tác)`;
        $("stepsTableBody")
          .querySelectorAll("tr.steps-keep-row")
          .forEach((tr) => {
            tr.hidden = !state.stepsKeepExpanded;
          });
        sfx()?.playToggle(state.stepsKeepExpanded);
        return;
      }
      const seatLossBtn = e.target.closest("[data-seatloss-code]");
      if (seatLossBtn) {
        previewSeatLoss(seatLossBtn.dataset.seatlossCode, seatLossBtn);
        return;
      }
      const btn = e.target.closest("[data-copy-code]");
      if (!btn) return;
      const code = btn.dataset.copyCode;
      if (!code) return;
      if (navigator.clipboard?.writeText) {
        navigator.clipboard
          .writeText(code)
          .then(() => {
            sfx()?.playPop("in");
            showToast(`Đã copy mã ${code} — dán vào ô tìm kiếm trên MyBK ĐKMH`);
          })
          .catch(() => showToast(`Mã môn: ${code}`));
      } else {
        sfx()?.playPop("in");
        showToast(`Mã môn: ${code}`);
      }
    };

    $("btnResetChecks").onclick = () => {
      writeStepChecks(plan, {});
      renderD2StepsChecklist(plan);
      syncPlanRepair(plan);
      showToast("Đã đặt lại dấu checklist");
    };

    if ($("btnCopyAllCodes")) {
      $("btnCopyAllCodes").onclick = () => {
        const lines = actionableItems.map(({ st }, idx) => {
          const grp =
            st.action === "HỦY MÔN Đ1"
              ? st.from_group
                ? `Hủy ${st.from_group}`
                : "Hủy Đ1"
              : st.action === "ĐỔI NHÓM Đ1"
                ? `${st.from_group} -> ${st.to_group}`
                : st.to_group;
          return `Bước ${idx + 1}: ${st.code} (${grp}) - ${st.name}`;
        });
        const text = lines.length
          ? lines.join("\n")
          : (plan.steps || []).map((s) => `${s.code} (${s.to_group || s.from_group || ""})`).join("\n");
        if (navigator.clipboard?.writeText) {
          navigator.clipboard
            .writeText(text)
            .then(() => {
              sfx()?.playPop("in");
              showToast(`Đã copy danh sách ${lines.length || (plan.steps || []).length} môn để đối chiếu nhanh`);
            })
            .catch(() => showToast("Không thể truy cập clipboard", "error"));
        } else {
          showToast("Trình duyệt không hỗ trợ copy tự động", "error");
        }
      };
    }

    if ($("btnQuickSeatCheck")) {
      $("btnQuickSeatCheck").onclick = async (e) => {
        const codes = Array.from(
          new Set(
            plan.steps
              .map((s) => String(s.code || "").trim().toUpperCase())
              .filter((c) => isValidCourseCode(c))
          )
        );
        if (!codes.length) {
          showToast("Không có mã môn nào trong phương án này để kiểm tra.", "error");
          return;
        }
        state.quickRefreshCodes = codes;
        if (state.hasMybkSession && !state.publicDemo) {
          await submitMybkScan({
            mode: "session",
            username: "",
            password: "",
            headless: true,
            targetDotHint: state.workspaceMeta?.dot_dk_name || "",
            onlyCodes: codes,
            submitBtnEl: e.currentTarget,
            closeLoginModal: false,
          });
          return;
        }
        const bannerEl = $("quickRefreshBanner");
        if (bannerEl) {
          bannerEl.hidden = false;
          bannerEl.textContent = `Quét lại sĩ số cho ${codes.length} môn (PA #${plan.rank}).`;
        }
        state.loginContext = "local_cache_quick";
        if ($("inpDotHint") && state.workspaceMeta?.dot_dk_name) {
          $("inpDotHint").value = state.workspaceMeta.dot_dk_name;
        }
        $("loginFormError").hidden = true;
        applyDeploymentModeUi();
        openModal(
          $("loginModal"),
          e.currentTarget,
          state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
        );
      };
    }
  }

  function renderExcludedView() {
    const res = state.result;
    if (!res) return;

    // 1. Compact Collapsible Pairwise Conflicts Section
    const conflicts = Array.isArray(res.pairwise_conflicts) ? res.pairwise_conflicts : [];
    const conflictsSection = $("conflictsSection");
    if (conflictsSection) {
      conflictsSection.hidden = conflicts.length === 0;
    }
    if ($("conflictCountBadge")) {
      $("conflictCountBadge").textContent = `${conflicts.length} cặp`;
    }
    const conflictNoteEl = conflictsSection?.querySelector(".conflicts-shared-note");
    if (conflictNoteEl) {
      if (state.conflictsCollapsed && conflicts.length) {
        const reasonCounts = new Map();
        for (const cf of conflicts) {
          const r = String(cf.detail || "Trùng lịch / đổi Đ1").trim();
          reasonCounts.set(r, (reasonCounts.get(r) || 0) + 1);
        }
        let topReason = "";
        let topCnt = 0;
        for (const [r, c] of reasonCounts.entries()) {
          if (c > topCnt) {
            topReason = r;
            topCnt = c;
          }
        }
        conflictNoteEl.textContent = topReason
          ? `Chủ yếu: ${topReason} (${topCnt}/${conflicts.length}) — bấm để xem chi tiết`
          : "Bấm để xem chi tiết các cặp môn không thể học cùng lúc";
      } else {
        conflictNoteEl.textContent = "Không thể học cùng lúc trong phương án hiện tại";
      }
    }
    const toggleBtn = $("btnToggleConflicts");
    const expandBtn = $("btnExpandAllConflicts");
    const conflictList = $("conflictList");
    if (toggleBtn) {
      toggleBtn.setAttribute("aria-expanded", String(!state.conflictsCollapsed));
    }
    if (expandBtn) {
      const showExpand = !state.conflictsCollapsed && conflicts.length > 6;
      expandBtn.hidden = !showExpand;
      if (showExpand) {
        expandBtn.textContent = state.conflictsExpandedAll
          ? "Thu gọn (6)"
          : `Xem tất cả (${conflicts.length})`;
      }
    }
    if (conflictList) {
      conflictList.hidden = state.conflictsCollapsed;
      if (!state.conflictsCollapsed) {
        const visibleConflicts = state.conflictsExpandedAll ? conflicts : conflicts.slice(0, 6);
        conflictList.innerHTML = visibleConflicts
          .map((cf) => {
            const detailText = String(cf.detail || "Trùng lịch / đổi Đ1").trim();
            const kindClass =
              cf.kind === "d1_limit"
                ? "is-d1_limit"
                : cf.kind === "campus_gap"
                  ? "is-campus_gap"
                  : "";
            const fullTip = `${cf.name_a} (${cf.code_a}) × ${cf.name_b} (${cf.code_b}) — ${cf.reason || detailText}`;
            return `
              <div class="conflict-chip" title="${escapeHtml(fullTip)}">
                <div class="conflict-chip-pair">
                  <span class="conflict-chip-side">
                    <span class="conflict-chip-code mono">${escapeHtml(cf.code_a)}</span>
                    <span class="conflict-chip-name">${escapeHtml(cf.name_a)}</span>
                  </span>
                  <span class="conflict-chip-x" aria-hidden="true">×</span>
                  <span class="conflict-chip-side">
                    <span class="conflict-chip-code mono">${escapeHtml(cf.code_b)}</span>
                    <span class="conflict-chip-name">${escapeHtml(cf.name_b)}</span>
                  </span>
                </div>
                <span class="conflict-chip-detail ${kindClass}">${escapeHtml(detailText)}</span>
              </div>`;
          })
          .join("");
        applyStaggerCascade(conflictList, ".conflict-chip", 8);
      }
    }

    // 2. Categorized Excluded Courses + Smart Vietnamese Search
    const rawExcl = Array.isArray(res.excluded) ? res.excluded : [];
    const qRaw = String(state.excludedQuery || "").trim();
    if ($("btnClearExcludedSearch")) {
      $("btnClearExcludedSearch").hidden = !qRaw;
    }

    const enriched = rawExcl.map((item) => ({
      item,
      cat: inferExcludedCategory(item),
      score: qRaw ? matchesCourseSearch(qRaw, item) : 1,
    }));

    const searchMatched = qRaw ? enriched.filter((e) => e.score > 0) : enriched;
    const catCounts = {};
    for (const entry of searchMatched) {
      catCounts[entry.cat] = (catCounts[entry.cat] || 0) + 1;
    }

    // Reset active category if it now has 0 items when no search query is set
    if (
      state.excludedCategory !== "all" &&
      !qRaw &&
      !catCounts[state.excludedCategory]
    ) {
      state.excludedCategory = "all";
    }

    const chipsEl = $("excludedCategoryChips");
    if (chipsEl) {
      const chipKeys = ["all", ...EXCLUDED_CATEGORY_ORDER.filter((k) => (catCounts[k] || 0) > 0)];
      if (state.excludedCategory !== "all" && !chipKeys.includes(state.excludedCategory)) {
        chipKeys.push(state.excludedCategory);
      }
      chipsEl.innerHTML = chipKeys
        .map((key) => {
          const cnt = key === "all" ? searchMatched.length : catCounts[key] || 0;
          const active = state.excludedCategory === key;
          return `
            <button type="button" class="excluded-cat-chip ${active ? "is-active" : ""}" data-excl-cat="${escapeHtml(key)}" role="tab" aria-selected="${String(active)}">
              <span>${escapeHtml(EXCLUDED_CATEGORY_LABELS[key] || key)}</span>
              <span class="excluded-cat-chip-cnt num">${cnt}</span>
            </button>`;
        })
        .join("");
    }

    const visibleEntries = searchMatched.filter(
      (e) => state.excludedCategory === "all" || e.cat === state.excludedCategory
    );
    if (qRaw) {
      visibleEntries.sort((a, b) => b.score - a.score);
    } else if (state.excludedCategory === "all") {
      const catRank = (cat) => {
        const i = EXCLUDED_CATEGORY_ORDER.indexOf(cat);
        return i >= 0 ? i : 99;
      };
      visibleEntries.sort((a, b) => catRank(a.cat) - catRank(b.cat));
    }

    if ($("excludedCountBadge")) {
      $("excludedCountBadge").textContent =
        visibleEntries.length === rawExcl.length
          ? `${rawExcl.length} môn`
          : `${visibleEntries.length} / ${rawExcl.length} môn`;
    }

    // 3. Smart Cross-Search Callout (Eligible Candidates + D1 Courses)
    const crossBanner = $("excludedCrossMatchBanner");
    const crossTitle = $("excludedCrossMatchTitle");
    const crossList = $("excludedCrossMatchList");
    let crossTotal = 0;
    if (crossBanner && crossTitle && crossList) {
      if (qRaw) {
        const candHits = (res.candidates || [])
          .map((c) => ({ item: c, score: matchesCourseSearch(qRaw, c) }))
          .filter((x) => x.score > 0)
          .sort((a, b) => b.score - a.score)
          .slice(0, 6);
        const d1Hits = (res.d1_courses || [])
          .map((c) => ({ item: c, score: matchesCourseSearch(qRaw, c) }))
          .filter((x) => x.score > 0)
          .sort((a, b) => b.score - a.score)
          .slice(0, 6);
        crossTotal = candHits.length + d1Hits.length;
        if (crossTotal > 0) {
          crossBanner.hidden = false;
          crossTitle.textContent = `Không bị loại — tìm thấy ${crossTotal} môn đang mở / đã đăng ký:`;
          const candHtml = candHits
            .map(
              ({ item: c }) => `
                <button type="button" class="cross-match-chip is-candidate" data-jump-candidate="${escapeHtml(c.code)}">
                  <span class="mono cross-match-code">${escapeHtml(c.code)}</span>
                  <span>${escapeHtml(c.name)} (${Number(c.credits) || 0} TC)</span>
                  <span class="cross-match-tag">Mở ở Chọn môn →</span>
                </button>`
            )
            .join("");
          const d1Html = d1Hits
            .map(
              ({ item: c }) => `
                <span class="cross-match-chip is-d1">
                  <span class="mono cross-match-code">${escapeHtml(c.code)}</span>
                  <span>${escapeHtml(c.name)} (${Number(c.credits) || 0} TC)</span>
                  <span class="cross-match-tag">Đã ĐK Đợt 1</span>
                </span>`
            )
            .join("");
          crossList.innerHTML = candHtml + d1Html;
        } else {
          crossBanner.hidden = true;
          crossList.innerHTML = "";
        }
      } else {
        crossBanner.hidden = true;
        crossList.innerHTML = "";
      }
    }

    // 4. Table Rows + Empty State
    const tableWrap = $("excludedTableWrap");
    const emptyState = $("excludedEmptyState");
    const emptyTitle = $("excludedEmptyTitle");
    const emptySub = $("excludedEmptySub");
    const tbody = $("excludedTableBody");

    if (!visibleEntries.length) {
      if (tableWrap) tableWrap.hidden = true;
      if (tbody) tbody.innerHTML = "";
      if (emptyState) emptyState.hidden = false;
      if (emptyTitle) {
        emptyTitle.textContent = qRaw
          ? `Không có môn bị loại nào khớp "${qRaw}".`
          : "Không có môn bị loại nào trong nhóm này.";
      }
      if (emptySub) {
        if (crossTotal > 0) {
          emptySub.hidden = false;
          emptySub.textContent = `Môn bạn tìm đang mở hoặc đã ĐK Đợt 1 — xem thẻ gợi ý ngay phía trên.`;
        } else {
          emptySub.hidden = true;
          emptySub.textContent = "";
        }
      }
      return;
    }

    if (tableWrap) tableWrap.hidden = false;
    if (emptyState) emptyState.hidden = true;
    if (tbody) {
      const droppedD1Set = getDroppedD1CodeSet();
      tbody.innerHTML = visibleEntries
        .map(({ item: e, cat }) => {
          const codeUp = String(e.code || "").trim().toUpperCase();
          const isUserHidden =
            cat === "user_hidden" || state.excludedCodes.has(codeUp) || state.excludedCodes.has(e.code);
          const isDroppedD1 =
            droppedD1Set.has(codeUp) ||
            (isUserHidden && isKnownD1CourseCode(codeUp));
          const unhideBtn = isUserHidden
            ? `<button type="button" class="excluded-unhide-btn${isDroppedD1 ? " is-restore-d1" : ""}" data-unhide-code="${escapeHtml(codeUp)}">${isDroppedD1 ? "Khôi phục Đ1" : "Bỏ ẩn"}</button>`
            : "";
          const canForceInclude =
            !isUserHidden &&
            FORCE_INCLUDABLE_EXCLUDED_CATS.has(cat) &&
            e.has_sections !== false;
          const isAlreadyForced = state.forceIncludeCodes.has(codeUp);
          const forceIncludeBtn = canForceInclude
            ? isAlreadyForced
              ? `<button type="button" class="excluded-force-btn is-active" data-unforce-include-code="${escapeHtml(codeUp)}" title="Bỏ ép môn ${escapeHtml(codeUp)} khỏi danh sách nghiệm">Đang ép vào nghiệm ×</button>`
              : `<button type="button" class="excluded-force-btn" data-force-include-code="${escapeHtml(codeUp)}" title="Đưa môn ${escapeHtml(codeUp)} vào tập ứng viên xếp lịch">+ Đưa vào nghiệm</button>`
            : "";
          const fullReason = String(e.reason || "").trim();
          const shortTag = String(e.reason_tag || fullReason).trim();
          const showReasonHelp = Boolean(fullReason && shortTag && fullReason !== shortTag);
          return `
            <tr>
              <td class="mono"><strong>${escapeHtml(e.code)}</strong></td>
              <td>${escapeHtml(e.name)}</td>
              <td class="num"><span class="excluded-tc-pill">${Number(e.credits) || 0}</span></td>
              <td>
                <div class="excluded-reason-cell">
                  <span class="excluded-reason-pill is-${escapeHtml(cat)}" title="${escapeHtml(fullReason)}">${escapeHtml(shortTag)}</span>
                  ${
                    showReasonHelp
                      ? `<button type="button" class="inline-help-btn" data-help-title="${escapeHtml(`${e.name} (${e.code})`)}" data-help-body="${escapeHtml(fullReason)}" data-help-anchor="excluded" aria-label="Xem chi tiết lý do loại ${escapeHtml(e.code)}" title="Xem chi tiết lý do">?</button>`
                      : ""
                  }
                  ${unhideBtn}
                  ${forceIncludeBtn}
                </div>
              </td>
            </tr>`;
        })
        .join("");
    }
  }

  // DKMH Guide Step Sort Switch Binding
  $("stepsSortSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-steps-sort]");
    if (!btn) return;
    const next = btn.dataset.stepsSort === "default" ? "default" : "hot";
    if (state.stepsSortMode === next) return;
    state.stepsSortMode = next;
    sfx()?.playTap();
    const plan = getSelectedPlan();
    if (plan) renderD2StepsChecklist(plan);
  });


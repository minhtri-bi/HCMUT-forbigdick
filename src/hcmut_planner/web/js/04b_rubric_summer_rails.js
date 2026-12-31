  const RUBRIC_PILLAR_META = [
    { id: "progress", shortLabel: "1. Tiến độ & ĐK TN" },
    { id: "capstone", shortLabel: "2. Đường băng Đồ án & CTĐT" },
    { id: "schedule", shortLabel: "3. Quỹ trống tuần & Nhịp học" },
    { id: "safety", shortLabel: "4. Học thuật & An toàn ĐKMH" },
  ];

  const RUBRIC_KEY_TO_PILLAR = {
    credits_progress: "progress",
    roadmap_timing: "progress",
    zero_credit_compliance: "progress",
    capstone_runway: "capstone",
    curriculum_unlock: "capstone",
    block_quota_fit: "capstone",
    weekly_rhythm: "schedule",
    schedule_quality: "schedule",
    workload_balance: "schedule",
    academic_fit: "safety",
    d1_stability: "safety",
    seat_safety: "safety",
  };

  function formatRubricPoints(val) {
    const num = Number(val ?? 0);
    if (!Number.isFinite(num)) return "0";
    return Number.isInteger(num) ? String(num) : num.toFixed(1).replace(/\.0$/, "");
  }

  function groupRubricItemsByPillar(items) {
    const byId = new Map();
    for (const p of RUBRIC_PILLAR_META) {
      byId.set(p.id, { id: p.id, label: p.shortLabel, items: [] });
    }
    for (const item of items || []) {
      const pid = String(item?.pillar || RUBRIC_KEY_TO_PILLAR[item?.key] || "progress");
      if (!byId.has(pid)) {
        byId.set(pid, { id: pid, label: String(item?.pillar_label || pid), items: [] });
      }
      byId.get(pid).items.push(item);
    }
    return Array.from(byId.values()).filter((g) => g.items.length > 0);
  }

  function renderRubricPopover(res) {
    const criteria = res.workload_rubric || [];
    const scale = res.workload_scale || [];
    const ranking = res.plan_ranking_rubric || [];
    if ($("rubricCriteriaList")) {
      $("rubricCriteriaList").innerHTML = criteria
        .map(
          (item) => `
            <div class="rubric-item" title="${escapeHtml(item.detail || "")}">
              <div class="rubric-item-head">
                <span>${escapeHtml(item.criterion)}</span>
                <span class="pill pill-neutral num">${escapeHtml(item.range)}</span>
              </div>
            </div>`
        )
        .join("");
    }
    if ($("rubricScaleList")) {
      $("rubricScaleList").innerHTML = scale
        .map(
          (sc) => `
            <div class="scale-box" title="${escapeHtml(sc.example ? `${sc.label} (${sc.score}): ${sc.example}` : `${sc.label} (${sc.score})`)}">
              <strong class="num">${escapeHtml(sc.level)}</strong>
              <div>${escapeHtml(sc.label)}</div>
              <div class="muted num">${escapeHtml(sc.score)}</div>
            </div>`
        )
        .join("");
    }
    if ($("rubricRankingList")) {
      const groups = groupRubricItemsByPillar(ranking);
      $("rubricRankingList").innerHTML = groups.length
        ? groups
            .map((grp) => {
              const pillarMax = grp.items.reduce(
                (acc, it) => acc + (it.active === false ? 0 : Number(it.max_score ?? 0)),
                0
              );
              const rowsHtml = grp.items
                .map((item) => {
                  const maxVal = Number(item.max_score ?? 0);
                  const isInactive = item.active === false;
                  const badgeHtml = isInactive
                    ? `<span class="pill pill-neutral" title="Chưa áp dụng — trọng số tự phân bổ vào các tiêu chí hoạt động">Tự phân bổ</span>`
                    : `<span class="pill pill-blue num">${escapeHtml(formatRubricPoints(maxVal))}đ</span>`;
                  return `
                    <div class="rubric-item${isInactive ? " is-inactive" : ""}" title="${escapeHtml(item.detail || "")}">
                      <div class="rubric-item-head">
                        <span>${escapeHtml(item.label || item.key || "")}</span>
                        ${badgeHtml}
                      </div>
                    </div>`;
                })
                .join("");
              return `
                <div class="rubric-pillar-group" data-pillar="${escapeHtml(grp.id)}">
                  <div class="rubric-pillar-head">
                    <span>${escapeHtml(grp.label)}</span>
                    <span class="rubric-pillar-sub num">${escapeHtml(formatRubricPoints(pillarMax))}đ</span>
                  </div>
                  ${rowsHtml}
                </div>`;
            })
            .join("")
        : `<div class="empty-state">Chưa có dữ liệu rubric xếp lịch.</div>`;
    }
  }

  const dongFormat = new Intl.NumberFormat("vi-VN");
  function dong(amount) {
    return `${dongFormat.format(amount)} đ`;
  }

  function feeBoundsLabel(lo, hi) {
    if (!Number.isFinite(hi)) return Number.isFinite(lo) && lo > 0 ? `Từ ${dong(lo)}` : "Chưa rõ";
    if (lo === hi) return dong(hi);
    return Number.isFinite(lo) ? `${dongFormat.format(lo)}–${dong(hi)}` : `Đến ${dong(hi)}`;
  }

  function tuitionLabel(fee) {
    if (!fee || fee.status === "unknown") return "Chưa đủ dữ liệu";
    return feeBoundsLabel(fee.lower_bound, fee.upper_bound);
  }

  function currentDemandPlan() {
    return state.result?.planning_state === "demand" ? state.result.demand_plans[state.demandIndex] : null;
  }

  function invalidateSummerPrices() {
    document.body.dataset.feesPending = "";
    if ($("tuitionDialog").open) $("tuitionDialog").close();
  }

  function showTuitionBreakdown() {
    const summer = plannerTermPolicy().kind === "summer";
    if (summer && document.body.hasAttribute("data-fees-pending")) return;
    const plan = getSelectedPlan() || currentDemandPlan();
    if (!plan) return;
    const fee = plan.tuition;
    const total = $("tuitionTotal");
    total.textContent = summer ? `Dự kiến: ${tuitionLabel(fee)}` : $("stageTuitionHint").title;
    if (summer && fee?.status === "unknown" && fee.items?.some((item) => Number.isFinite(item.upper_bound) && item.lower_bound === item.upper_bound)) {
      total.textContent += ` · Các môn đã có mức phí: ${dong(fee.known_amount)}`;
    }
    const budget = summer ? state.filter?.budget_vnd : null;
    const balance = $("tuitionBalance");
    balance.hidden = budget == null;
    balance.textContent = budget == null ? "" : `Ngân sách ${dong(budget)} · ${budgetBalanceLabel(fee, budget)}`;
    $("tuitionItems").innerHTML = (fee?.items || []).map((item) => `
      <li data-fee-code="${escapeHtml(item.code)}">
        <div><strong>${escapeHtml([item.code, item.group].filter(Boolean).join(" · "))}</strong>
          <span class="num">${escapeHtml(feeBoundsLabel(item.lower_bound, item.upper_bound))}</span></div>
        <small>${escapeHtml([item.billable_credits == null ? null : `${item.billable_credits} TC tính phí`,
          item.reason].filter(Boolean).join(" · "))}</small>
      </li>`).join("");
    const missing = $("tuitionMissing");
    missing.hidden = !fee?.missing_codes?.length;
    missing.textContent = missing.hidden ? "" : `Chưa tính đủ: ${fee.missing_codes.join(", ")}`;
    const source = $("tuitionSource");
    source.hidden = !/^https:\/\//i.test(fee?.source_url || "");
    if (source.hidden) source.removeAttribute("href");
    else {
      source.href = fee.source_url;
      source.textContent = `Biểu phí HCMUT · ${state.result.summary.term} ↗`;
    }
    $("tuitionDialog").showModal();
  }

  function budgetBalanceLabel(fee, budget) {
    if (budget == null) return "";
    const { lower_bound: lo, upper_bound: hi } = fee || {};
    if (Number.isFinite(lo) && lo > budget) return Number.isFinite(hi)
      ? `Vượt ngân sách ${feeBoundsLabel(lo - budget, hi - budget)}`
      : `Vượt ngân sách ít nhất ${dong(lo - budget)}`;
    if (!Number.isFinite(hi)) return "Chưa xác định phần ngân sách còn lại";
    if (hi > budget) return `Có thể vượt ${dong(hi - budget)}`;
    return `Ngân sách còn ${feeBoundsLabel(budget - hi, Number.isFinite(lo) ? budget - lo : null)}`;
  }

  function renderSummerStage(plan) {
    const res = state.result;
    const demand = currentDemandPlan();
    const choice = plan || demand;
    const feeBtn = $("stageTuitionHint");
    feeBtn.hidden = !choice;
    feeBtn.textContent = `Học phí dự kiến · ${tuitionLabel(choice?.tuition)}`;
    feeBtn.title = "Xem học phí dự kiến theo môn và nguồn tính";
    const progress = [];
    if (choice?.term_new_credits != null) progress.push(`${choice.term_new_credits} TC tích lũy mới nếu đạt`);
    const unlocked = choice?.unlocked_codes || [];
    if (choice?.unlocks_total != null) {
      const examples = unlocked.slice(0, 3).join(", ");
      progress.push(`Mở ${choice.unlocks_total} môn${examples ? `: ${examples}` : ""}${unlocked.length > 3 ? "…" : ""}`);
    }
    $("summerProgress").title = unlocked.join(", ");
    if (plan?.peak_weekly_periods != null) progress.push(`Tuần cao nhất: ${plan.peak_weekly_periods} tiết`);
    $("summerProgress").textContent = progress.join(" · ");
    const balance = budgetBalanceLabel(choice?.tuition, state.filter?.budget_vnd);
    $("summerBudgetBalance").hidden = !balance;
    $("summerBudgetBalance").textContent = balance;
    $("summerPlanMeta").hidden = !choice;
    const detail = $("demandPlanDetail");
    detail.hidden = !demand;
    detail.innerHTML = demand ? `<h3>Tổ hợp nhu cầu ${state.demandIndex + 1}</h3><ul>${demand.courses.map((c) =>
      `<li><strong>${escapeHtml(c.name)}</strong><span>${escapeHtml([c.code, `${c.credits} TC`, c.reason].filter(Boolean).join(" · "))}</span></li>`
    ).join("")}</ul>` : "";
    const notice = $("summerNotice");
    const headlines = {
      partial: "Lịch chỉ gồm các nhóm đã có giờ học.",
      demand: "Đang khảo sát nhu cầu · chưa có nhóm lớp để xếp lịch.",
      unavailable: "Chưa có dữ liệu lớp để xếp lịch học kỳ hè.",
    };
    const failed = state.workspaceMeta?.scan_audit?.failed_codes || [];
    const stale = failed.filter((code) => res.offering_states?.[code] && res.offering_states[code] !== "failed");
    const notes = [headlines[res.planning_state], summerBudgetIssue(res),
      stale.length ? `Quét lỗi, đang dùng dữ liệu cũ: ${stale.join(", ")}. Hãy quét lại.` : "",
      ...(!plan && ["demand", "unavailable"].includes(res.planning_state) ? res.pin_errors || [] : [])].filter(Boolean);
    notice.hidden = !notes.length;
    notice.innerHTML = notes.map((n) => `<div>${escapeHtml(n)}</div>`).join("");
    if (res.budget_issue) {
      notice.insertAdjacentHTML("beforeend", `<button type="button" class="text-btn" data-edit-budget>Chỉnh ngân sách</button>`);
    }
    if (notes.length && res.planning_state !== "scheduled") {
      const groups = { demand: [], tba: [], empty: [], failed: [] };
      const labels = { demand: "Đang khảo sát", tba: "Chưa có giờ học", empty: "Chưa mở lớp", failed: "Chưa đọc được" };
      for (const [code, status] of Object.entries(res.offering_states || {})) groups[status]?.push(code);
      const rows = Object.entries(groups).filter(([, codes]) => codes.length);
      if (rows.length) notice.insertAdjacentHTML("beforeend", `<details><summary>Môn chưa có lịch (${rows.reduce((n, [, cs]) => n + cs.length, 0)})</summary>
        ${rows.map(([k, codes]) => `<div>${labels[k]}: ${escapeHtml(codes.join(", "))}</div>`).join("")}</details>`);
    }
  }

  function renderDemandRail(list) {
    const plans = state.result.demand_plans || [];
    const q = foldVi(state.clusterQuery);
    list.innerHTML = plans.map((p, i) => {
      if (q && !p.courses.some((c) => foldVi(`${c.code} ${c.name}`).includes(q))) return "";
      return `<button type="button" class="plan-card demand-card ${i === state.demandIndex ? "is-selected" : ""}"
        data-demand-index="${i}" aria-pressed="${i === state.demandIndex}">
        <strong>Tổ hợp ${i + 1} · ${escapeHtml(p.total_credits)} TC</strong>
        <span>${escapeHtml(p.courses.map((c) => c.name).join(" · "))}</span>
        <span class="plan-tuition num">HP dự kiến · ${escapeHtml(tuitionLabel(p.tuition))}</span>
      </button>`;
    }).join("") || `<div class="empty-state">${plans.length ? "Không có tổ hợp khớp từ khóa." : "Chưa có tổ hợp nhu cầu phù hợp."}</div>`;
  }

  function renderRecoveryBanner(res) {
    const box = $("solveErrorBanner");
    if (res.term_policy?.kind === "summer" && (["demand", "unavailable"].includes(res.planning_state) || res.budget_issue)) {
      box.hidden = true;
      return;
    }
    if (res.pin_errors && res.pin_errors.length) {
      box.hidden = false;
      box.innerHTML = `
        <div><strong>Môn đang ghim không xếp được:</strong> ${escapeHtml(res.pin_errors.join(" ; "))}</div>
        <div class="recovery-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-recover="clearpins">Bỏ môn ghim</button>
          <button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Đặt lại</button>
        </div>`;
      return;
    }
    if (!res.clusters.length) {
      box.hidden = false;
      const curMaxW = Number($("selMaxWorkload")?.value || DEFAULT_MAX_WORKLOAD);
      const hasD1 = Array.isArray(res.d1_courses) && res.d1_courses.length > 0;
      const fltState = typeof state !== "undefined" ? state.filter : null;
      const d1Credits = Number(res.summary?.d1_credits || 0);
      const cap = res.term_policy?.credit_cap ?? 30;
      const curMaxTc = Number($("inpMaxTc")?.value ?? fltState?.max_credits ?? res.term_policy?.default_max_credits ?? 18);
      const curD1Edits = Number($("inpMaxD1Edits")?.value ?? 0);
      const rawMinGap = $("inpMinGap")?.value ?? fltState?.min_gap_periods;
      const curMinGap = rawMinGap != null ? Number(rawMinGap) : 0;
      const d1ExceedsMax =
        hasD1 && Number.isFinite(d1Credits) && Number.isFinite(curMaxTc) && d1Credits > curMaxTc;
      const actions = [];
      if (d1ExceedsMax && curMaxTc < cap && d1Credits <= cap) {
        const targetMax = d1Credits;
        actions.push(
          `<button type="button" class="btn btn-primary btn-sm" data-recover="raise_max_credits" data-target-max="${targetMax}">Nới trần ${targetMax} TC</button>`
        );
      }
      if (curMaxW < 4) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="workload4">Nới độ nặng ≤ 4</button>`
        );
      } else if (curMaxW === 4) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="workload5">Độ nặng mọi mức</button>`
        );
      }
      if ($("chkForbidSwitch")?.checked) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="allow_switch">Bỏ cấm chuyển CS</button>`
        );
      } else if (Number.isFinite(curMinGap) && curMinGap > 0) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="gap0">Giảm trống CS (0 tiết)</button>`
        );
      }
      if (hasD1 && ($("chkKeepD1")?.checked || !Number.isFinite(curD1Edits) || curD1Edits < 3)) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="d1edits3">Cho đổi 3 lớp Đợt 1</button>`
        );
      }
      if ($("chkStrictRules")?.checked) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="notctl">Tắt cổng TCTL</button>`
        );
      }
      if ($("chkExcludeFull")?.checked && !d1ExceedsMax) {
        actions.push(
          `<button type="button" class="btn btn-secondary btn-sm" data-recover="include_full">Hiện cả lớp full</button>`
        );
      }
      actions.push(`<button type="button" class="btn btn-ghost btn-sm" data-recover="reset">Mặc định</button>`);
      const headline = d1ExceedsMax
        ? `<strong>Đã ĐK ${d1Credits} TC vượt trần bộ lọc (${curMaxTc} TC).</strong> Nới trần tín chỉ hoặc điều chỉnh môn Đ1:`
        : `<strong>Chưa tìm được lịch phù hợp.</strong> Thử nới nhẹ một điều kiện:`;
      box.innerHTML = `
        <div>${headline}</div>
        <div class="recovery-actions">${actions.join("")}</div>`;
      return;
    }
    box.hidden = true;
  }

  function renderCreditChips() {
    const clusters = state.result?.clusters || [];
    const counts = state.result?.summary?.credit_counts || {};
    const ordered = Object.entries(counts).sort((a, b) => Number(b[0]) - Number(a[0]));
    const tctdCount = clusters.filter((cl) => Number(cl.tctd_count || 0) > 0).length;
    if (state.creditFilter === "TCTD" && tctdCount === 0) {
      state.creditFilter = "ALL";
    }
    const container = $("creditFilterChips");
    if (!container) return;
    if (ordered.length <= 1 && tctdCount === 0 && state.creditFilter === "ALL") {
      container.hidden = true;
      container.innerHTML = "";
      return;
    }
    container.hidden = false;
    const chips = [
      `<button type="button" class="credit-chip ${state.creditFilter === "ALL" ? "is-active" : ""}" data-tc="ALL">Tất cả</button>`,
    ];
    if (tctdCount > 0) {
      chips.push(
        `<button type="button" class="credit-chip ${state.creditFilter === "TCTD" ? "is-active" : ""}" data-tc="TCTD" title="Lọc các phương án có môn Tự chọn tự do (TCTD)">Có TCTD (${tctdCount})</button>`
      );
    }
    for (const [tc, cnt] of ordered) {
      chips.push(
        `<button type="button" class="credit-chip ${state.creditFilter === tc ? "is-active" : ""}" data-tc="${tc}">${tc} TC</button>`
      );
    }
    container.innerHTML = chips.join("");
  }

  function getFilteredClusters() {
    const clusters = state.result?.clusters || [];
    const q = foldVi(state.clusterQuery);
    return clusters.filter((cl) => {
      if (state.creditFilter === "TCTD") {
        if (Number(cl.tctd_count || 0) <= 0) return false;
      } else if (state.creditFilter !== "ALL" && String(cl.total_credits) !== state.creditFilter) {
        return false;
      }
      if (!q) return true;
      return foldVi(
        cl.added_courses.map((c) => `${c.code} ${c.name} ${c.group}`).join(" ") +
          " " +
          cl.specialty +
          (Number(cl.tctd_count || 0) > 0 ? " tctd tu chon tu do" : "")
      ).includes(q);
    });
  }

  function renderPlansRail() {
    const listEl = $("clusterList");
    if (state.result?.planning_state === "demand") {
      renderDemandRail(listEl);
      return;
    }
    const filtered = getFilteredClusters();
    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">${state.result?.term_policy?.kind === "summer" && !state.result.clusters.length
        ? "Chưa có phương án xếp lịch." : "Không có lịch khớp từ khóa."}</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map((cl) => {
        const isSel = cl.rank === state.selectedRank;
        const editBadge = cl.d1_edits_count
          ? `<span class="pill pill-amber" title="Cần đổi nhóm lớp của môn đã đăng ký Đợt 1">Đổi ${cl.d1_edits_count} Đ1</span>`
          : `<span class="pill pill-neutral" title="Giữ nguyên toàn bộ lớp đã đăng ký ở Đợt 1">Giữ Đ1</span>`;

        const itemsHtml = cl.added_courses
          .map((c) => {
            const dotCls = c.is_retake ? "is-retake" : c.focus_score >= 2 ? "is-focus" : "is-light";
            return `
              <li title="${escapeHtml(`${c.name} (${c.code} · ${c.group} · ${c.credits} TC)`)}">
                <span class="c-dot ${dotCls}" aria-hidden="true"></span>
                <span class="plan-course-name">${escapeHtml(c.name)}</span>
              </li>`;
          })
          .join("");

        let scorePillHtml = "";
        if (cl.rubric_score != null && Number.isFinite(Number(cl.rubric_score))) {
          const sc = Number(cl.rubric_score);
          const scCls = sc >= 85 ? "is-great" : sc >= 74 ? "is-good" : "is-fair";
          const scTip = cl.rubric_grade
            ? `Điểm Rubric: ${sc.toFixed(1)}/100 (${cl.rubric_grade})`
            : `Điểm Rubric: ${sc.toFixed(1)}/100`;
          scorePillHtml = `<span class="plan-score-pill ${scCls} num" title="${escapeHtml(scTip)}">${Math.round(sc)}đ</span>`;
        }

        const termLoad = cl.term_avg_workload ?? cl.avg_workload;
        const footParts = [];
        if (state.result.term_policy?.kind === "summer") {
          const shown = state.activeVariantByRank[cl.rank] || cl;
          footParts.push(`<span class="plan-tuition num">HP dự kiến · ${escapeHtml(tuitionLabel(shown.tuition))}</span>`);
        }
        if (Number(cl.tctd_count || 0) > 0) {
          footParts.push(
            `<span class="pill pill-blue plan-tctd-pill num" title="Phương án gồm ${Number(cl.tctd_count)} môn Tự chọn tự do (${Number(cl.tctd_credits || 0)} TC)">TCTD · ${Number(cl.tctd_count)} môn</span>`
          );
        }
        if (termLoad != null) {
          footParts.push(
            `<span class="plan-load-chip num" title="Độ nặng trung bình toàn học kỳ">Tải ${escapeHtml(termLoad)}/5</span>`
          );
        }
        if (cl.tight_warnings?.length) {
          footParts.push(
            `<span class="plan-tight-note" title="Có ${cl.tight_warnings.length} lớp sát chỗ">· Sát chỗ</span>`
          );
        }
        if (Number(cl.variant_count || 1) > 1) {
          footParts.push(
            `<span class="plan-variants-chip num" title="Phương án này có ${Number(cl.variant_count)} cách xếp nhóm lớp khác nhau">· ${Number(cl.variant_count)} cách xếp</span>`
          );
        }
        if (cl.friend_match && Number(cl.friend_match.total_targets || 0) > 0) {
          const fm = cl.friend_match;
          footParts.push(
            `<span class="plan-friend-pill num" title="Khớp lịch bạn bè: ${Number(fm.matched_courses || 0)}/${Number(fm.total_targets || 0)} môn · ${Number(fm.matched_exact_groups || 0)} chung nhóm">👥 ${Number(fm.matched_courses || 0)}/${Number(fm.total_targets || 0)} · ${Number(fm.matched_exact_groups || 0)} chung nhóm</span>`
          );
        }
        if (
          state.result?.anchor_mode === "edit" &&
          (state.blockedSections || []).length === 0 &&
          cl.anchor_diff &&
          Number(cl.anchor_diff.anchor_total || 0) > 0
        ) {
          const ad = cl.anchor_diff;
          const anchorTotal = Number(ad.anchor_total || 0);
          const keptExact = Number(ad.kept_exact_groups ?? ad.anchor_matched ?? 0);
          const secDiff = Number(
            ad.section_diff_count ?? (Array.isArray(ad.swapped_groups) ? ad.swapped_groups.length : 0)
          );
          const dropCnt = Array.isArray(ad.dropped_courses) ? ad.dropped_courses.length : 0;
          const totalChanges = secDiff + dropCnt;
          const stabLabel =
            totalChanges === 0
              ? `Giữ ${keptExact}/${anchorTotal}`
              : `Giữ ${keptExact}/${anchorTotal} · Đổi ${totalChanges}`;
          footParts.push(
            `<span class="plan-stability-pill ${totalChanges > 0 ? "is-shifted" : ""} num" title="Độ ổn định so với lịch đang xem trước khi chỉnh môn">${escapeHtml(stabLabel)}</span>`
          );
        }
        if ((state.result?.clusters || []).length >= 2 && cl.rank !== state.selectedRank) {
          footParts.push(
            `<button type="button" class="plan-compare-btn" data-compare-rank="${cl.rank}" title="So sánh phương án #${cl.rank} với phương án đang chọn">So sánh</button>`
          );
        }
        const footHtml = footParts.length
          ? `<div class="plan-card-foot">${footParts.join("")}</div>`
          : "";

        return `
          <article class="plan-card ${isSel ? "is-selected" : ""}" data-select-rank="${cl.rank}">
            <div class="plan-card-head">
              <div class="plan-card-title">
                <span class="plan-rank num">#${cl.rank}</span>
                <span class="plan-tc num">${cl.total_credits} TC</span>
                ${scorePillHtml}
              </div>
              ${state.result.term_policy?.kind === "summer" && !state.result.summary.d1_count ? "" : editBadge}
            </div>
            <ul class="plan-courses-ul">${itemsHtml}</ul>
            ${footHtml}
          </article>`;
      })
      .join("");
  }

  function updateTctdRailTrigger() {
    const pillEl = $("tctdRemainingPill");
    if (!pillEl) return;
    const fe = state.result?.free_elective_summary || null;
    const rem = Number(fe?.remaining || 0);
    const quota = Number(fe?.quota || 0);
    const done = Number(fe?.done || 0);
    if (quota > 0 && rem > 0) {
      pillEl.hidden = false;
      pillEl.classList.remove("is-complete");
      pillEl.textContent = `thiếu ${rem}/${quota} TC`;
      pillEl.title = `Định mức TCTD: ${done}/${quota} TC (còn thiếu ${rem} TC)`;
    } else if (quota > 0 && rem <= 0) {
      pillEl.hidden = false;
      pillEl.classList.add("is-complete");
      pillEl.textContent = `đủ ${done}/${quota} TC ✓`;
      pillEl.title = `Đã đủ định mức TCTD (${done}/${quota} TC)`;
    } else {
      pillEl.hidden = true;
      pillEl.classList.remove("is-complete");
      pillEl.textContent = "";
      pillEl.title = "";
    }
  }

  function renderCoursePickerRail() {
    const res = state.result;
    if (!res) return;
    updateTctdRailTrigger();
    document.querySelectorAll("[data-cand-role]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.candRole === state.candidateRoleFilter);
    });

    const qRaw = String(state.candidateQuery || "").trim();
    const matchedCands = [];
    for (const c of res.candidates || []) {
      const isZeroCreditCand = Number(c.credits || 0) === 0 || Boolean(c.zero_credit_bucket);
      if (state.candidateRoleFilter === "tier1" && c.tier !== 1) continue;
      if (
        state.candidateRoleFilter === "elective" &&
        (c.tier !== 2 || c.is_retake || isZeroCreditCand)
      ) {
        continue;
      }
      if (state.candidateRoleFilter === "retake" && !c.is_retake) continue;
      if (state.candidateRoleFilter === "zero_credit" && !isZeroCreditCand) {
        continue;
      }
      if (state.candidateRoleFilter === "pinned" && !state.pinnedCodes.has(c.code)) continue;
      const score = qRaw ? matchesCourseSearch(qRaw, c) : 1;
      if (score > 0) matchedCands.push({ item: c, score });
    }
    if (qRaw) {
      matchedCands.sort((a, b) => b.score - a.score);
    }
    const cands = matchedCands.map((entry) => entry.item);

    const listEl = $("courseCardsList");
    if (!cands.length) {
      listEl.innerHTML = `<div class="empty-state">Không có môn phù hợp.</div>`;
      return;
    }

    listEl.innerHTML = cands
      .map((c) => {
        const isPinned = state.pinnedCodes.has(c.code);
        const isForced = state.forceIncludeCodes.has(c.code);
        const isOutsideCtdt = Boolean(c.outside_ctdt);
        const tctdWarn = c.tctd_warning && typeof c.tctd_warning === "object" ? c.tctd_warning : null;
        const tctdWarnMsg = String(tctdWarn?.message || "").trim();
        const tctdWarnSev = tctdWarn?.severity === "warning" ? "warning" : "info";
        const tierBadge = c.is_failed_retake
          ? `<span class="pill pill-amber">Học lại</span>`
          : c.tier === 1
          ? `<span class="pill pill-amber">Bắt buộc</span>`
          : c.is_retake
          ? `<span class="pill pill-blue">Cải thiện</span>`
          : `<span class="pill pill-emerald">Tự chọn</span>`;
        const isTctdRec = Boolean(c.tctd_recommended);
        const outsideRowHtml = isOutsideCtdt
          ? `<div class="pick-outside-row">
              <div class="pick-outside-badges">
                <span class="pill pill-blue pick-outside-badge" title="${escapeHtml(tctdWarnMsg || "Môn Tự chọn tự do (TCTD) ngoài chương trình đào tạo chính")}">TCTD ngoài ngành</span>
                ${
                  isTctdRec
                    ? `<span class="pill pill-emerald pick-outside-badge" title="Môn TCTD ưu tiên cao và có nhóm lớp khớp giờ — đã tự đẩy ưu tiên khi xếp lịch">★ Gợi ý xếp lịch</span>`
                    : ""
                }
              </div>
              ${
                tctdWarnSev === "warning" && tctdWarnMsg
                  ? `<div class="pick-tctd-note is-warning" title="${escapeHtml(tctdWarnMsg)}">⚠ ${escapeHtml(tctdWarnMsg)}</div>`
                  : ""
              }
            </div>`
          : "";
        const forcedChipHtml = isForced
          ? `<button type="button" class="pill pill-btn pill-amber pick-force-pill" data-unforce-include-code="${escapeHtml(c.code)}" title="Bỏ ép môn ${escapeHtml(c.code)} khỏi danh sách nghiệm">Đang ép vào nghiệm ×</button>`
          : "";
        const factorsTip = (c.workload_factors || []).join(" · ");
        const catMeta = c.catalog ? ` · ${escapeHtml(c.catalog)}` : "";
        const unlocksList = Array.isArray(c.unlocks_codes) ? c.unlocks_codes : [];
        const transUnlocks = Array.isArray(c.transitive_unlocks_tq_codes)
          ? c.transitive_unlocks_tq_codes
          : [];
        const transCount = Number(c.transitive_unlocks_tq_count ?? transUnlocks.length ?? 0);
        const unlocksTip = transUnlocks.length
          ? ` | Mở khóa chuỗi tiên quyết (${transCount} môn): ${transUnlocks.join(", ")}`
          : unlocksList.length
            ? ` | Mở khóa kỳ sau: ${unlocksList.join(", ")}`
            : "";
        const tctdTip = tctdWarnMsg ? ` | TCTD: ${tctdWarnMsg}` : "";
        const unlockBadgeHtml =
          transCount >= 2
            ? `<span class="pick-unlock-pill num" title="${escapeHtml(`Khóa ${transCount} môn sau: ${transUnlocks.join(", ")}`)}">🔗 ${transCount}</span>`
            : "";
        const unlocksMeta =
          !unlockBadgeHtml && unlocksList.length ? ` · Mở ${unlocksList.length} môn sau` : "";
        const zcBadgeText = String(c.zero_credit_badge || "").trim();
        const zcRowHtml = zcBadgeText
          ? `<div class="pick-zc-row"><span class="pill ${c.zero_credit_mandatory ? "pill-blue" : "pill-neutral"} pick-zc-badge" title="${escapeHtml(`Học phần 0 TC · ${zcBadgeText}`)}">${escapeHtml(zcBadgeText)}</span></div>`
          : "";
        return `
          <div class="pick-card ${isPinned ? "is-pinned" : ""}" title="${escapeHtml(`${c.catalog_full ? `[${c.catalog_full}] ` : ""}${c.reason}${factorsTip ? ` | Rubric: ${factorsTip}` : ""}${unlocksTip}${tctdTip}`)}">
            <div class="pick-top">
              <div>
                <div class="pick-name">${escapeHtml(c.name)}</div>
                <div class="pick-meta num"><span class="mono">${escapeHtml(c.code)}</span> · ${c.credits} TC${catMeta} · ${c.workload}/5 ${friendlyWorkload(c.workload)}${unlocksMeta}</div>
              </div>
              <div style="display:inline-flex;align-items:center;gap:4px;flex-shrink:0">${unlockBadgeHtml}${tierBadge}</div>
            </div>
            ${zcRowHtml}
            ${outsideRowHtml}
            <div class="pick-actions">
              <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" data-toggle-pin="${escapeHtml(c.code)}">
                ${isPinned ? "★ Đã ghim" : "★ Ghim"}
              </button>
              <button type="button" class="btn btn-danger-ghost btn-sm" data-add-exclude="${escapeHtml(c.code)}">✕ Bỏ</button>
              ${forcedChipHtml}
            </div>
          </div>`;
      })
      .join("");
  }


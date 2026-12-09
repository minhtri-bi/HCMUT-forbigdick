  /* ========================================================================
     17. BK Seat Radar & Smart Rubric-Upgrade Watcher (100% Read-Only)
     ======================================================================== */
  const radarState = {
    tab: "smart",
    data: null,
    unreadAlerts: 0,
    es: null,
    reconnectTimer: null,
    reconnectAttempts: 0,
    discoverLoading: false,
    previewMap: new Map(),
  };

  function renderRadarBadge() {
    const badge = $("radarUnreadBadge");
    if (!badge) return;
    const watched = Number(radarState.data?.watched_courses_count || 0);
    const unread = radarState.unreadAlerts;
    if (unread > 0) {
      badge.hidden = false;
      badge.textContent = String(unread);
      badge.classList.add("is-alert");
    } else if (watched > 0) {
      badge.hidden = false;
      badge.textContent = String(watched);
      badge.classList.remove("is-alert");
    } else {
      badge.hidden = true;
      badge.textContent = "0";
      badge.classList.remove("is-alert");
    }
  }

  function renderRadarUi() {
    const data = radarState.data;
    if (!data) return;

    const feedBadge = $("radarFeedBadge");
    if (feedBadge) {
      const mode = String(data.feed?.mode || "crowd_only");
      feedBadge.classList.remove("pill-emerald", "pill-amber", "pill-neutral");
      if (mode === "hybrid_active") {
        feedBadge.textContent = "Hybrid Live";
        feedBadge.classList.add("pill-emerald");
      } else if (mode === "observer_paused") {
        feedBadge.textContent = "Crowd · Tạm dừng Obs";
        feedBadge.classList.add("pill-amber");
      } else {
        feedBadge.textContent = "Crowd Non-PII";
        feedBadge.classList.add("pill-neutral");
      }
    }

    const smart = data.smart_config || {};
    if ($("chkRadarSmartEnabled")) $("chkRadarSmartEnabled").checked = Boolean(smart.enabled);
    if ($("selRadarMinGain") && smart.min_score_gain != null) {
      const targetVal = Number(smart.min_score_gain);
      const matchedOpt = Array.from($("selRadarMinGain").options).find(
        (o) => Number(o.value) === targetVal
      );
      if (matchedOpt) {
        $("selRadarMinGain").value = matchedOpt.value;
      }
    }
    if ($("selRadarFocusPillar") && smart.focus_pillar) {
      $("selRadarFocusPillar").value = String(smart.focus_pillar);
    }

    const rules = Array.isArray(data.explicit_rules) ? data.explicit_rules : [];
    const maxRules = Number(data.max_explicit_rules || 12);
    const opps = Array.isArray(data.opportunities) ? data.opportunities : [];
    const alerts = Array.isArray(data.alerts) ? data.alerts : [];

    if ($("radarWatchCount")) $("radarWatchCount").textContent = String(rules.length);
    if ($("radarWatchQuota")) $("radarWatchQuota").textContent = `${rules.length} / ${maxRules} quy tắc`;
    if ($("radarAlertCount")) $("radarAlertCount").textContent = String(alerts.length);
    if ($("radarDiscoverMeta")) {
      $("radarDiscoverMeta").textContent = opps.length
        ? `${opps.length} cơ hội nâng điểm`
        : "Chưa thấy cơ hội từ lớp đầy";
    }

    radarState.previewMap.clear();

    // Render Opportunities
    const oppList = $("radarOpportunityList");
    if (oppList) {
      if (!opps.length) {
        oppList.innerHTML = `<div class="empty-state">Bấm <strong>Quét cơ hội từ lớp đầy</strong> để xem các nhóm đang đầy có thể nâng điểm Rubric v2.</div>`;
      } else {
        oppList.innerHTML = opps
          .map((opp, idx) => {
            const pid = `opp_${idx}`;
            radarState.previewMap.set(pid, opp);
            const deltaStr = `+${Number(opp.score_delta || 0).toFixed(1)}đ`;
            const seatStr = opp.is_currently_full
              ? `${opp.registered}/${opp.capacity} · Đang đầy`
              : `${opp.registered}/${opp.capacity} · Còn ${opp.remaining}`;
            const shapeLbl =
              opp.shape === "swap_section"
                ? "Đổi nhóm"
                : opp.shape === "add_course"
                  ? "Thêm môn"
                  : `Thay ${opp.replaced_code}`;
            return `
              <div class="radar-item">
                <div class="radar-item-head">
                  <div class="radar-item-title">
                    <strong class="mono">${escapeHtml(opp.target_code)} ${escapeHtml(opp.target_group)}</strong>
                    <span class="pill pill-neutral">${escapeHtml(shapeLbl)}</span>
                  </div>
                  <span class="pill pill-emerald num">${escapeHtml(deltaStr)}</span>
                </div>
                <div class="radar-item-meta num">
                  <span>${Number(opp.base_score || 0).toFixed(1)}đ → <strong>${Number(opp.new_score || 0).toFixed(1)}đ</strong></span>
                  <span>${escapeHtml(seatStr)}</span>
                </div>
                <div class="radar-item-desc">${escapeHtml(opp.summary_vi || opp.target_name || "")}</div>
                <div class="radar-item-actions">
                  <button type="button" class="btn btn-secondary btn-xs" data-radar-preview="${escapeHtml(pid)}">Xem so sánh &amp; bước ĐKMH</button>
                  <button type="button" class="btn btn-ghost btn-xs" data-radar-quick-watch="${escapeHtml(opp.target_code)}" data-radar-quick-group="${escapeHtml(opp.target_group)}">+ Theo dõi nhóm này</button>
                </div>
              </div>`;
          })
          .join("");
      }
    }

    // Render Explicit Watchlist
    const watchList = $("radarWatchList");
    if (watchList) {
      if (!rules.length) {
        watchList.innerHTML = `<div class="empty-state">Chưa có môn nào trong danh sách theo dõi.</div>`;
      } else {
        watchList.innerHTML = rules
          .map((r) => {
            const grpTag = r.target_group ? `Nhóm ${r.target_group}` : "Mọi nhóm đúng hệ";
            const flags = [
              `≥ ${r.min_seats} suất`,
              r.campus_pref && r.campus_pref !== "ANY" ? r.campus_pref : "",
              r.fit_current_schedule ? "Khớp lịch tuần" : "",
              r.protect_free_weekdays ? "Giữ ngày trống" : "",
            ]
              .filter(Boolean)
              .join(" · ");
            return `
              <div class="radar-item">
                <div class="radar-item-head">
                  <div class="radar-item-title">
                    <strong class="mono">${escapeHtml(r.course_code)}</strong>
                    <span class="pill pill-blue">${escapeHtml(grpTag)}</span>
                  </div>
                  <button type="button" class="btn btn-ghost btn-xs" data-radar-remove-rule="${escapeHtml(r.rule_id)}">Xóa</button>
                </div>
                <div class="radar-item-meta num">${escapeHtml(flags)}</div>
              </div>`;
          })
          .join("");
      }
    }

    // Render Alerts
    const alertList = $("radarAlertList");
    if (alertList) {
      if (!alerts.length) {
        alertList.innerHTML = `<div class="empty-state">Chưa có cảnh báo mở chỗ nào trong phiên này.</div>`;
      } else {
        alertList.innerHTML = alerts
          .map((al, idx) => {
            const pid = `al_${idx}`;
            radarState.previewMap.set(pid, al);
            const isUpgrade = al.kind === "rubric_upgrade";
            const pillHtml =
              isUpgrade && al.score_delta != null
                ? `<span class="pill pill-emerald num">+${Number(al.score_delta).toFixed(1)}đ</span>`
                : `<span class="pill pill-blue num">Còn ${Number(al.remaining || 0)}</span>`;
            const hasClusterPreview = Boolean(
              al.preview_cluster && Object.keys(al.preview_cluster).length
            );
            const hasStepsPreview = Array.isArray(al.safe_steps) && al.safe_steps.length > 0;
            const previewBtn = hasClusterPreview
              ? `<button type="button" class="btn btn-secondary btn-xs" data-radar-preview="${escapeHtml(pid)}">Xem so sánh &amp; bước ĐKMH</button>`
              : hasStepsPreview
                ? `<button type="button" class="btn btn-secondary btn-xs" data-radar-preview="${escapeHtml(pid)}">Xem bước ĐKMH</button>`
                : "";
            return `
              <div class="radar-item">
                <div class="radar-item-head">
                  <strong>${escapeHtml(al.title_vi || `${al.course_code} ${al.group}`)}</strong>
                  ${pillHtml}
                </div>
                <div class="radar-item-desc">${escapeHtml(al.detail_vi || "")}</div>
                <div class="radar-item-actions">
                  ${previewBtn}
                  <span class="muted num">${escapeHtml(String(al.triggered_at || "").slice(11, 19))}</span>
                </div>
              </div>`;
          })
          .join("");
      }
    }

    // Discord Webhook state
    const wh = data.webhook || {};
    const isDemo = Boolean(data.public_demo);
    if ($("radarWebhookBadge")) {
      $("radarWebhookBadge").textContent = wh.configured ? "Đang bật" : "Tắt";
      $("radarWebhookBadge").className = wh.configured ? "pill pill-emerald" : "pill pill-neutral";
    }
    if ($("radarWebhookForm")) $("radarWebhookForm").hidden = Boolean(wh.configured) || isDemo;
    if ($("radarWebhookActive")) $("radarWebhookActive").hidden = !wh.configured;
    if ($("radarWebhookMasked") && wh.masked) $("radarWebhookMasked").textContent = wh.masked;
    if ($("btnRadarRefreshPersonal")) {
      $("btnRadarRefreshPersonal").disabled = isDemo || !data.has_live_session;
    }

    renderRadarBadge();
    syncRadarEventStream();
  }

  function clearRadarReconnectTimer() {
    if (radarState.reconnectTimer) {
      clearTimeout(radarState.reconnectTimer);
      radarState.reconnectTimer = null;
    }
  }

  function syncRadarEventStream() {
    const needStream =
      Boolean(state.hasWorkspace) &&
      Boolean(
        radarState.data &&
          (Number(radarState.data.watched_courses_count || 0) > 0 ||
            Boolean(radarState.data.smart_config?.enabled))
      );
    if (!needStream) {
      clearRadarReconnectTimer();
      radarState.reconnectAttempts = 0;
      if (radarState.es) {
        try {
          radarState.es.close();
        } catch {
          // Ignore close errors.
        }
        radarState.es = null;
      }
      return;
    }
    if (radarState.es || typeof EventSource === "undefined") return;
    clearRadarReconnectTimer();
    try {
      const es = new EventSource("/api/radar/events");
      es.addEventListener("snapshot", (ev) => {
        radarState.reconnectAttempts = 0;
        try {
          const msg = JSON.parse(ev.data || "{}");
          if (msg.radar) {
            radarState.data = msg.radar;
            renderRadarUi();
          }
        } catch {
          // Ignore malformed SSE payload.
        }
      });
      es.addEventListener("seat_alert", (ev) => {
        radarState.reconnectAttempts = 0;
        try {
          const alertObj = JSON.parse(ev.data || "{}");
          if (!alertObj.alert_id) return;
          if (radarState.data) {
            const cur = Array.isArray(radarState.data.alerts) ? radarState.data.alerts : [];
            if (!cur.some((a) => a.alert_id === alertObj.alert_id)) {
              radarState.data.alerts = [alertObj, ...cur].slice(0, 50);
            }
          }
          const drawerOpen = $("radarDrawer") && !$("radarDrawer").hidden;
          if (!drawerOpen) radarState.unreadAlerts += 1;
          renderRadarUi();
          sfx()?.playSuccess();
          showToast(alertObj.title_vi || `Mở chỗ: ${alertObj.course_code} ${alertObj.group}`);
        } catch {
          // Ignore malformed alert payload.
        }
      });
      es.onerror = () => {
        try {
          es.close();
        } catch {
          // Ignore close errors.
        }
        if (radarState.es === es) radarState.es = null;
        if (
          state.hasWorkspace &&
          (Number(radarState.data?.watched_courses_count || 0) > 0 ||
            Boolean(radarState.data?.smart_config?.enabled))
        ) {
          const baseDelay = document.hidden ? 10000 : 2000;
          const delayMs = Math.min(30000, baseDelay * 2 ** Math.min(4, radarState.reconnectAttempts));
          radarState.reconnectAttempts += 1;
          clearRadarReconnectTimer();
          radarState.reconnectTimer = setTimeout(() => {
            radarState.reconnectTimer = null;
            syncRadarEventStream();
          }, delayMs);
        }
      };
      radarState.es = es;
    } catch {
      // Fail-silent if EventSource is unavailable.
    }
  }

  async function refreshRadarState() {
    try {
      const res = await apiGet("/api/radar/state");
      if (res && res.radar) {
        radarState.data = res.radar;
        renderRadarUi();
      }
    } catch {
      // Non-blocking.
    }
  }

  function setRadarTab(tabId) {
    radarState.tab = tabId;
    document.querySelectorAll(".radar-tab").forEach((btn) => {
      const active = btn.dataset.radarTab === tabId;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
    if ($("radarPaneSmart")) $("radarPaneSmart").hidden = tabId !== "smart";
    if ($("radarPaneWatch")) $("radarPaneWatch").hidden = tabId !== "watch";
    if ($("radarPaneAlerts")) $("radarPaneAlerts").hidden = tabId !== "alerts";
  }

  function openRadarDrawer() {
    const drawer = $("radarDrawer");
    if (!drawer) return;
    drawer.hidden = false;
    radarState.unreadAlerts = 0;
    renderRadarBadge();
    refreshRadarState();
    sfx()?.playPop("in");
  }

  function closeRadarDrawer() {
    const drawer = $("radarDrawer");
    if (!drawer || drawer.hidden) return;
    drawer.hidden = true;
    sfx()?.playPop("out");
  }

  function openRadarPreviewModal(item) {
    const modal = $("radarPreviewModal");
    const body = $("radarPreviewBody");
    if (!modal || !body || !item) return;

    const basePlan = getSelectedPlan();
    const cand = item.preview_cluster || {};
    const baseScore = item.base_score ?? basePlan?.rubric_score;
    const newScore = item.new_score ?? cand.rubric_score;
    const delta =
      item.score_delta ??
      (baseScore != null && newScore != null ? Number(newScore) - Number(baseScore) : null);

    if ($("radarPreviewTitle")) {
      $("radarPreviewTitle").textContent = `${item.target_code || item.course_code || ""} ${item.target_group || item.group || ""}`;
    }
    if ($("radarPreviewSub")) {
      $("radarPreviewSub").textContent = item.summary_vi || item.detail_vi || "Xem trước nâng cấp Rubric v2";
    }

    const rawSteps = Array.isArray(item.safe_steps) ? item.safe_steps : [];
    const actionableSteps = rawSteps.filter((st) => String(st.action || "") !== "GIỮ NGUYÊN Đ1");
    const steps = actionableSteps.length ? actionableSteps : rawSteps;
    const stepsHtml = steps.length
      ? `<div class="radar-preview-steps">
          <h4>Các bước thao tác thủ công trên MyBK ĐKMH</h4>
          <ol class="radar-steps-ol">
            ${steps
              .map((st) => {
                const actBadge = st.action
                  ? `<span class="pill pill-neutral">${escapeHtml(st.action)}</span> `
                  : "";
                const targetTxt = st.to_group
                  ? ` → <span class="mono">${escapeHtml(st.to_group)}</span>`
                  : st.from_group
                    ? ` (<span class="mono">${escapeHtml(st.from_group)}</span>)`
                    : "";
                const noteTxt = st.note ? ` · <span class="muted">${escapeHtml(st.note)}</span>` : "";
                return `<li>${actBadge}<strong class="mono">${escapeHtml(st.code || "")}</strong>${targetTxt}${noteTxt}</li>`;
              })
              .join("")}
          </ol>
        </div>`
      : "";

    const scoreHtml =
      baseScore != null && newScore != null
        ? `<div class="radar-preview-scores num">
            <div class="radar-score-box">
              <span class="muted">Hiện tại</span>
              <strong>${Number(baseScore).toFixed(1)}đ</strong>
            </div>
            <div class="radar-score-arrow" aria-hidden="true">→</div>
            <div class="radar-score-box is-new">
              <span class="muted">Sau nâng cấp</span>
              <strong>${Number(newScore).toFixed(1)}đ</strong>
              ${delta != null ? `<span class="pill pill-emerald">+${Number(delta).toFixed(1)}đ</span>` : ""}
            </div>
          </div>`
        : "";

    const metricsHtml =
      cand.total_credits != null
        ? `<div class="radar-preview-metrics num">
          <span class="pill pill-neutral">${cand.total_credits} TC</span>
          <span class="pill pill-neutral">Trống ${cand.free_weekdays ?? 0} ngày · ${cand.free_half_days ?? 0} buổi</span>
          <span class="pill pill-neutral">Chuyển CS: ${cand.campus_switches ?? 0}</span>
          ${cand.week_packed_pairs ? `<span class="pill pill-emerald">Ghép lệch tuần ${cand.week_packed_pairs} cặp</span>` : ""}
        </div>`
        : "";

    body.innerHTML = `${scoreHtml}${metricsHtml}${stepsHtml}`;
    modal.hidden = false;
    sfx()?.playPop("in");
  }

  function closeRadarPreviewModal() {
    if ($("radarPreviewModal")) $("radarPreviewModal").hidden = true;
  }

  function resetRadarClientState() {
    clearRadarReconnectTimer();
    radarState.reconnectAttempts = 0;
    if (radarState.es) {
      try {
        radarState.es.close();
      } catch {
        // Ignore close errors.
      }
      radarState.es = null;
    }
    radarState.data = null;
    radarState.unreadAlerts = 0;
    radarState.previewMap.clear();
    renderRadarBadge();
    if ($("radarDrawer")) $("radarDrawer").hidden = true;
    if ($("radarPreviewModal")) $("radarPreviewModal").hidden = true;
  }

  $("btnOpenRadar")?.addEventListener("click", openRadarDrawer);
  $("btnOpenRadarMobile")?.addEventListener("click", openRadarDrawer);
  $("btnCloseRadar")?.addEventListener("click", closeRadarDrawer);
  $("radarDrawer")?.addEventListener("click", (e) => {
    if (e.target === $("radarDrawer")) closeRadarDrawer();
  });
  $("btnCloseRadarPreview")?.addEventListener("click", closeRadarPreviewModal);
  $("btnDoneRadarPreview")?.addEventListener("click", closeRadarPreviewModal);
  $("radarPreviewModal")?.addEventListener("click", (e) => {
    if (e.target === $("radarPreviewModal")) closeRadarPreviewModal();
  });

  document.querySelectorAll(".radar-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      setRadarTab(btn.dataset.radarTab || "smart");
      sfx()?.playTap();
    });
  });

  $("btnRadarDiscover")?.addEventListener("click", async () => {
    if (radarState.discoverLoading) return;
    radarState.discoverLoading = true;
    const btn = $("btnRadarDiscover");
    if (btn) btn.disabled = true;
    try {
      const res = await apiPost("/api/radar/discover", {
        baseline_rank: Number(state.selectedRank || 1),
        min_score_gain: Number($("selRadarMinGain")?.value || 2),
        focus_pillar: String($("selRadarFocusPillar")?.value || "any"),
        max_opportunities: 10,
      });
      if (res?.radar) {
        radarState.data = res.radar;
        renderRadarUi();
      }
      sfx()?.playSuccess();
    } catch (err) {
      showToast(err.message || "Không thể quét cơ hội nâng điểm.", "error");
    } finally {
      radarState.discoverLoading = false;
      if (btn) btn.disabled = false;
    }
  });

  async function saveSmartRadarConfig() {
    try {
      const res = await apiPost("/api/radar/smart", {
        enabled: Boolean($("chkRadarSmartEnabled")?.checked),
        min_score_gain: Number($("selRadarMinGain")?.value || 2),
        focus_pillar: String($("selRadarFocusPillar")?.value || "any"),
        baseline_rank: Number(state.selectedRank || 1),
        cooldown_seconds: 180,
        max_alerts_per_hour: 12,
      });
      if (res?.radar) {
        radarState.data = res.radar;
        renderRadarUi();
      }
      sfx()?.playToggle(Boolean($("chkRadarSmartEnabled")?.checked));
    } catch (err) {
      showToast(err.message || "Không thể cập nhật cấu hình Radar.", "error");
    }
  }

  $("chkRadarSmartEnabled")?.addEventListener("change", saveSmartRadarConfig);
  $("selRadarMinGain")?.addEventListener("change", saveSmartRadarConfig);
  $("selRadarFocusPillar")?.addEventListener("change", saveSmartRadarConfig);

  $("btnRadarAddRule")?.addEventListener("click", async () => {
    const code = String($("inpRadarCode")?.value || "").trim().toUpperCase();
    const group = String($("inpRadarGroup")?.value || "").trim().toUpperCase();
    if (!code) {
      showToast("Nhập mã môn 6 ký tự (VD: CO2039).", "error");
      return;
    }
    try {
      const res = await apiPost("/api/radar/watch/add", {
        course_code: code,
        target_group: group,
        min_seats: Number($("selRadarMinSeats")?.value || 1),
        campus_pref: String($("selRadarCampus")?.value || "ANY"),
        fit_current_schedule: Boolean($("chkRadarFitSchedule")?.checked),
        protect_free_weekdays: Boolean($("chkRadarProtectFree")?.checked),
      });
      if (res?.radar) {
        radarState.data = res.radar;
        if ($("inpRadarCode")) $("inpRadarCode").value = "";
        if ($("inpRadarGroup")) $("inpRadarGroup").value = "";
        renderRadarUi();
        sfx()?.playSuccess();
        showToast(`Đã theo dõi ${code}${group ? ` (${group})` : ""}.`);
      }
    } catch (err) {
      showToast(err.message || "Không thể thêm quy tắc theo dõi.", "error");
    }
  });

  $("radarDrawer")?.addEventListener("click", async (e) => {
    const prevBtn = e.target.closest("[data-radar-preview]");
    if (prevBtn) {
      const item = radarState.previewMap.get(prevBtn.dataset.radarPreview);
      if (item) openRadarPreviewModal(item);
      return;
    }
    const qwBtn = e.target.closest("[data-radar-quick-watch]");
    if (qwBtn) {
      const code = qwBtn.dataset.radarQuickWatch || "";
      const grp = qwBtn.dataset.radarQuickGroup || "";
      try {
        const res = await apiPost("/api/radar/watch/add", {
          course_code: code,
          target_group: grp,
          min_seats: 1,
          campus_pref: "ANY",
          fit_current_schedule: true,
          protect_free_weekdays: false,
        });
        if (res?.radar) {
          radarState.data = res.radar;
          renderRadarUi();
          sfx()?.playSuccess();
          showToast(`Đã theo dõi ${code} ${grp}.`);
        }
      } catch (err) {
        showToast(err.message || "Không thể thêm theo dõi.", "error");
      }
      return;
    }
    const remBtn = e.target.closest("[data-radar-remove-rule]");
    if (remBtn) {
      try {
        const res = await apiPost("/api/radar/watch/remove", {
          rule_id: remBtn.dataset.radarRemoveRule,
        });
        if (res?.radar) {
          radarState.data = res.radar;
          renderRadarUi();
          sfx()?.playTap();
        }
      } catch (err) {
        showToast(err.message || "Không thể xóa quy tắc.", "error");
      }
    }
  });

  $("btnSaveRadarWebhook")?.addEventListener("click", async () => {
    const url = String($("inpRadarWebhookUrl")?.value || "").trim();
    if (!url) {
      showToast("Nhập link Discord Webhook hợp lệ.", "error");
      return;
    }
    try {
      const res = await apiPost("/api/radar/webhook", { webhook_url: url, send_test: true });
      if (res?.radar) {
        radarState.data = res.radar;
        if ($("inpRadarWebhookUrl")) $("inpRadarWebhookUrl").value = "";
        renderRadarUi();
        sfx()?.playSuccess();
        showToast(res.test_sent ? "Đã bật & gửi tin thử tới Discord!" : "Đã lưu Discord Webhook.");
      }
    } catch (err) {
      showToast(err.message || "Không thể lưu Discord Webhook.", "error");
    }
  });

  $("btnRemoveRadarWebhook")?.addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/radar/webhook/remove", {});
      if (res?.radar) {
        radarState.data = res.radar;
        renderRadarUi();
        sfx()?.playTap();
        showToast("Đã tắt Discord Webhook cho Radar Slot.");
      }
    } catch (err) {
      showToast(err.message || "Không thể tắt webhook.", "error");
    }
  });

  $("btnRadarClearAlerts")?.addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/radar/alerts/clear", {});
      if (res?.radar) {
        radarState.data = res.radar;
        renderRadarUi();
        sfx()?.playTap();
      }
    } catch (err) {
      showToast(err.message || "Không thể xóa lịch sử.", "error");
    }
  });

  $("btnRadarRefreshPersonal")?.addEventListener("click", async () => {
    const btn = $("btnRadarRefreshPersonal");
    if (btn) btn.disabled = true;
    try {
      const res = await apiPost("/api/radar/refresh", {});
      if (res?.radar) {
        radarState.data = res.radar;
        renderRadarUi();
        sfx()?.playSuccess();
        showToast(`Đã kiểm tra ${(res.refreshed_codes || []).length} môn trên phiên MyBK của bạn.`);
      } else if (res?.error) {
        showToast(res.error, "error");
      }
    } catch (err) {
      showToast(err.message || "Không thể kiểm tra sĩ số lúc này.", "error");
    } finally {
      if (btn) {
        btn.disabled = Boolean(radarState.data?.public_demo) || !Boolean(radarState.data?.has_live_session);
      }
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.hasWorkspace) {
      radarState.reconnectAttempts = 0;
      clearRadarReconnectTimer();
      syncRadarEventStream();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if ($("radarPreviewModal") && !$("radarPreviewModal").hidden) {
        closeRadarPreviewModal();
      } else if ($("radarDrawer") && !$("radarDrawer").hidden) {
        closeRadarDrawer();
      }
    }
  });

  window.addEventListener("beforeunload", () => {
    clearRadarReconnectTimer();
    if (radarState.es) {
      try {
        radarState.es.close();
      } catch {
        // Ignore.
      }
    }
  });

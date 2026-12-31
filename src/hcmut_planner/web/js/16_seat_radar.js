  /* ========================================================================
     16. BK Seat Radar — Minimalist Single Popup & Continuous Live Ticker
     ======================================================================== */
  const RADAR_PREFS_KEY = "bkplan_radar_prefs_v1";

  const radarState = {
    data: null,
    syncedAtMs: 0,
    unreadAlerts: 0,
    es: null,
    esReconnectTimer: null,
    tickerTimer: null,
    nextPollAtMs: 0,
    pollInFlight: false,
    stopWatchInFlight: false,
    discoverLoading: false,
    lastDiscoverSig: "",
    expandedKeys: new Set(),
    prevRenderedRem: new Map(),
    searchTimer: null,
    searchSeq: 0,
    searchItems: [],
    searchActiveIdx: -1,
    suggestOpen: false,
    selectedCourse: null,
    groupsLoading: false,
  };

  function loadRadarPrefs() {
    try {
      const raw = localStorage.getItem(RADAR_PREFS_KEY);
      if (!raw) return { maxDuration: 30, interval: 35 };
      const p = JSON.parse(raw);
      return {
        maxDuration: [15, 30, 60, 120, 240].includes(Number(p.maxDuration)) ? Number(p.maxDuration) : 30,
        interval: [30, 35, 45, 60].includes(Number(p.interval)) ? Number(p.interval) : 35,
      };
    } catch {
      return { maxDuration: 30, interval: 35 };
    }
  }

  function saveRadarPrefs(maxDuration, interval) {
    try {
      localStorage.setItem(
        RADAR_PREFS_KEY,
        JSON.stringify({ maxDuration: Number(maxDuration), interval: Number(interval) })
      );
    } catch {
      // Ignore storage quota errors.
    }
  }

  function formatDurationCompact(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    const remS = s % 60;
    if (m < 60) return remS > 0 ? `${m}p ${remS}s` : `${m}p`;
    const h = Math.floor(m / 60);
    const remM = m % 60;
    return remM > 0 ? `${h}g ${remM}p` : `${h}g`;
  }

  function formatSourceLabel(src) {
    if (src === "personal") return "Phiên của bạn";
    if (src === "observer") return "Quan sát viên";
    if (src === "crowd") return "Crowd";
    return "Lần quét gần nhất";
  }

  function getLiveRemainingWatchSec() {
    const sw = radarState.data?.session_watch;
    if (!sw || !sw.active) return 0;
    const baseRem = Number(sw.remaining_seconds || 0);
    const elapsed = radarState.syncedAtMs ? (Date.now() - radarState.syncedAtMs) / 1000 : 0;
    return Math.max(0, Math.round(baseRem - elapsed));
  }

  function getLiveLastAgeSec() {
    const sum = radarState.data?.live_summary;
    if (!sum || sum.last_age_seconds == null) return null;
    const elapsed = radarState.syncedAtMs ? (Date.now() - radarState.syncedAtMs) / 1000 : 0;
    return Math.max(0, Math.round(Number(sum.last_age_seconds) + elapsed));
  }

  function renderRadarTopBadge() {
    const badge = $("radarUnreadBadge");
    const dot = $("radarBtnDot");
    const mobileBtn = $("btnOpenRadarMobile");
    const sw = radarState.data?.session_watch || {};
    const sum = radarState.data?.live_summary || {};
    const isWatching = Boolean(sw.active) && getLiveRemainingWatchSec() > 0;
    const openCnt = Number(sum.open_sections_count || 0);
    const watched = Number(radarState.data?.watched_courses_count || 0);
    const unread = radarState.unreadAlerts;

    if (dot) dot.hidden = !isWatching;
    if (mobileBtn) {
      mobileBtn.textContent = isWatching ? `● Radar (${openCnt})` : "Radar Slot";
    }
    if (!badge) return;
    if (unread > 0) {
      badge.hidden = false;
      badge.textContent = String(unread);
      badge.classList.add("is-alert");
    } else if (isWatching && openCnt > 0) {
      badge.hidden = false;
      badge.textContent = `${openCnt} mở`;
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

  function updateRadarLiveTicker() {
    const data = radarState.data;
    if (!data) return;

    const sw = data.session_watch || {};
    const sum = data.live_summary || {};
    const hasLive = Boolean(data.has_live_session);
    const isDemo = Boolean(data.public_demo);
    const remWatchSec = getLiveRemainingWatchSec();
    const isWatching = Boolean(sw.active) && hasLive && remWatchSec > 0;
    const intervalSec = Math.max(30, Number(sw.interval_seconds || 35));
    const lastAge = getLiveLastAgeSec();
    const watchedCnt = Number(sum.watched_courses || data.watched_courses_count || 0);

    const dot = $("radarLiveDot");
    const textEl = $("radarLiveText");
    const fillEl = $("radarLiveFill");
    const toggleBtn = $("btnRadarToggleWatch");
    const refreshBtn = $("btnRadarRefreshPersonal");

    if (dot) {
      dot.classList.toggle("is-live", isWatching || data.feed?.mode === "hybrid_active");
      dot.classList.toggle("is-warn", !isWatching && Boolean(sw.paused_reason));
    }

    if (radarState.pollInFlight) {
      if (textEl) textEl.textContent = "Đang kiểm tra sĩ số trực tiếp từ MyBK…";
      if (fillEl) {
        fillEl.className = "radar-live-fill is-loading";
        fillEl.style.width = "100%";
      }
    } else if (isWatching) {
      const nextIn = Math.max(0, Math.ceil((radarState.nextPollAtMs - Date.now()) / 1000));
      const agePart = lastAge != null ? `Cập nhật ${formatDurationCompact(lastAge)} trước` : "Đang chờ đợt quét đầu";
      const nextPart = watchedCnt > 0 ? `làm mới sau ${nextIn}s` : "thêm môn để quét";
      if (textEl) {
        textEl.textContent = `${agePart} · ${nextPart} · còn ${formatDurationCompact(remWatchSec)}`;
      }
      if (fillEl) {
        const pct =
          watchedCnt > 0
            ? Math.max(4, Math.min(100, ((intervalSec - nextIn) / intervalSec) * 100))
            : 100;
        fillEl.className = "radar-live-fill is-active";
        fillEl.style.width = `${pct.toFixed(1)}%`;
      }
    } else if (lastAge != null) {
      if (textEl) {
        textEl.textContent = `Cập nhật ${formatDurationCompact(lastAge)} trước · ${watchedCnt} môn đang theo dõi`;
      }
      if (fillEl) {
        fillEl.className = "radar-live-fill";
        fillEl.style.width = "100%";
      }
    } else {
      if (textEl) {
        textEl.textContent = hasLive
          ? "Sẵn sàng quét trực tiếp bằng tài khoản MyBK của bạn"
          : "Chế độ chỉ đọc — hiển thị sĩ số công khai & lần quét gần nhất";
      }
      if (fillEl) {
        fillEl.className = "radar-live-fill";
        fillEl.style.width = "0%";
      }
    }

    if (toggleBtn) {
      toggleBtn.disabled = isDemo || !hasLive;
      if (isWatching) {
        toggleBtn.textContent = `Dừng (${formatDurationCompact(remWatchSec)})`;
        toggleBtn.className = "btn btn-secondary btn-xs is-watching";
      } else {
        toggleBtn.textContent = "Bắt đầu tự quét";
        toggleBtn.className = "btn btn-primary btn-xs";
      }
    }

    if (refreshBtn) {
      refreshBtn.disabled = radarState.pollInFlight || isDemo || !hasLive || watchedCnt === 0;
    }

    renderRadarTopBadge();
  }

  function renderInlineStepsHtml(item) {
    const steps = Array.isArray(item.safe_steps) ? item.safe_steps : [];
    const cand = item.preview_cluster || {};
    const metricsHtml =
      cand.total_credits != null
        ? `<div class="radar-inline-metrics num">
            <span class="pill pill-neutral">${Number(cand.total_credits)} TC</span>
            <span class="pill pill-neutral">Trống ${Number(cand.free_weekdays ?? 0)} ngày · ${Number(cand.free_half_days ?? 0)} buổi</span>
            <span class="pill pill-neutral">Chuyển CS: ${Number(cand.campus_switches ?? 0)}</span>
            ${cand.week_packed_pairs ? `<span class="pill pill-emerald">Ghép lệch tuần ${Number(cand.week_packed_pairs)}</span>` : ""}
          </div>`
        : "";
    const stepsHtml = steps.length
      ? `<ol class="radar-steps-ol">
          ${steps
            .map((st) => {
              const actUp = String(st.action || "").toUpperCase();
              const isDrop = actUp.includes("HỦY") || actUp === "DROP_D1";
              const isSwap = actUp.includes("ĐỔI") || actUp === "SWAP_D1";
              const desc = isDrop
                ? `Hủy ${st.code || ""}${st.from_group ? ` (${st.from_group})` : ""}`
                : isSwap && st.from_group
                  ? `${st.code || ""}: ${st.from_group} → ${st.to_group || ""}`
                  : `${st.code || ""} → ${st.to_group || ""}`;
              return `<li><strong class="mono">${escapeHtml(st.step || "Thao tác")}</strong>: <span class="mono">${escapeHtml(desc)}</span>${st.note ? ` · ${escapeHtml(st.note)}` : ""}</li>`;
            })
            .join("")}
        </ol>`
      : `<div class="muted">Mở MyBK ĐKMH để tự thao tác đăng ký nhóm lớp này.</div>`;
    return `
      <div class="radar-inline-detail">
        ${metricsHtml}
        ${stepsHtml}
        <div>
          <a href="https://mybk.hcmut.edu.vn/dkmh/dangKyMonHocForm.action" target="_blank" rel="noopener noreferrer" class="inline-help-more">Mở MyBK ĐKMH để đăng ký thủ công ↗</a>
        </div>
      </div>`;
  }

  function renderLiveSectionRows(courseCode, liveInfo, targetGroup) {
    const allSecs = Array.isArray(liveInfo?.sections) ? liveInfo.sections : [];
    const tgKey = normalizeGroupKey(targetGroup || "");
    const filtered = tgKey
      ? allSecs.filter((s) => sectionMatchesGroup(s, tgKey))
      : allSecs.slice(0, 4);
    const rowsToShow = filtered.length ? filtered : allSecs.slice(0, 3);
    if (!rowsToShow.length) {
      if (liveInfo?.not_open_in_term) {
        return `<div class="radar-gs-note is-err">Môn này hiện không có lớp mở trong đợt ĐKMH này trên MyBK.</div>`;
      }
      return `<div class="radar-item-desc">Chưa có dữ liệu sĩ số — bấm <strong>Làm mới</strong> hoặc <strong>Bắt đầu tự quét</strong> để lấy trực tiếp từ MyBK.</div>`;
    }
    return `<div class="radar-sec-rows">
      ${rowsToShow
        .map((s) => {
          const reg = Number(s.registered || 0);
          const cap = Number(s.capacity || 0);
          const rem = Number(s.remaining || 0);
          const delta = Number(s.delta || 0);
          const key = `${courseCode}|${s.group}`;
          const prevRender = radarState.prevRenderedRem.get(key);
          const flashed = prevRender != null && rem > prevRender;
          radarState.prevRenderedRem.set(key, rem);

          const pct = cap > 0 ? Math.max(0, Math.min(100, (reg / cap) * 100)) : 0;
          const barCls = s.is_full ? "is-full" : s.is_tight ? "is-tight" : "";
          const badgeHtml = s.is_full
            ? `<span class="pill pill-rose num">Đầy</span>`
            : s.is_tight
              ? `<span class="pill pill-amber num">Còn ${rem}</span>`
              : `<span class="pill pill-emerald num">Còn ${rem}</span>`;
          const deltaHtml =
            delta > 0
              ? `<span class="pill pill-emerald num">+${delta}</span>`
              : delta < 0
                ? `<span class="pill pill-neutral num">${delta}</span>`
                : "";
          const fitTag = s.fits_schedule
            ? `<span class="pill pill-neutral">Khớp lịch</span>`
            : `<span class="pill pill-amber">Trùng lịch</span>`;
          const slotTxt = [s.slots_label, s.campus].filter(Boolean).join(" · ");
          return `
            <div class="radar-sec-row${rem > 0 ? " is-open" : ""}${flashed ? " is-seat-flash" : ""}">
              <div class="radar-sec-info">
                <span class="radar-sec-grp mono">${escapeHtml(s.group)}</span>
                ${slotTxt ? `<span class="radar-sec-slot num">${escapeHtml(slotTxt)}</span>` : ""}
                ${fitTag}
              </div>
              <div class="radar-seat-meter">
                <div class="radar-seat-frac num">${reg}/${cap || "?"}</div>
                <div class="radar-seat-bar" aria-hidden="true">
                  <div class="radar-seat-bar-fill ${barCls}" style="width: ${pct.toFixed(0)}%"></div>
                </div>
              </div>
              <div class="radar-sec-status">
                ${deltaHtml}
                ${badgeHtml}
              </div>
            </div>`;
        })
        .join("")}
    </div>`;
  }

  function renderRadarUi() {
    const data = radarState.data;
    if (!data) return;

    const sw = data.session_watch || {};
    const sum = data.live_summary || {};
    const hasLive = Boolean(data.has_live_session);
    const isDemo = Boolean(data.public_demo);
    const isWatching = Boolean(sw.active) && hasLive && getLiveRemainingWatchSec() > 0;

    // Feed badge
    const feedBadge = $("radarFeedBadge");
    if (feedBadge) {
      feedBadge.classList.remove("pill-emerald", "pill-amber", "pill-neutral");
      if (isWatching) {
        feedBadge.textContent = "Phiên của bạn · Live";
        feedBadge.classList.add("pill-emerald");
      } else if (data.feed?.mode === "hybrid_active") {
        feedBadge.textContent = "Hybrid Live";
        feedBadge.classList.add("pill-emerald");
      } else if (hasLive) {
        feedBadge.textContent = "Phiên MyBK";
        feedBadge.classList.add("pill-neutral");
      } else {
        feedBadge.textContent = "Crowd";
        feedBadge.classList.add("pill-neutral");
      }
    }

    // Live summary counters
    const countersEl = $("radarLiveCounters");
    if (countersEl) {
      const openC = Number(sum.open_sections_count || 0);
      const fullC = Number(sum.full_sections_count || 0);
      const seatsLeft = Number(sum.total_seats_left || 0);
      countersEl.innerHTML =
        openC > 0 || fullC > 0
          ? `<span class="pill ${openC > 0 ? "pill-emerald" : "pill-neutral"}">${openC} mở (${seatsLeft} suất)</span><span class="pill pill-neutral">${fullC} đầy</span>`
          : `<span class="pill pill-neutral">0 môn</span>`;
    }

    // Session watch controls vs login prompt
    if ($("radarSessionControls")) $("radarSessionControls").hidden = !hasLive || isDemo;
    if ($("radarLoginPrompt")) $("radarLoginPrompt").hidden = hasLive || isDemo;
    const pausedEl = $("radarPausedNote");
    if (pausedEl) {
      const reason = String(sw.paused_reason || "").trim();
      pausedEl.hidden = !reason || isWatching;
      if (reason) pausedEl.textContent = reason;
    }

    // Sync duration & interval dropdowns with saved prefs / server state
    const prefs = loadRadarPrefs();
    const durSel = $("selRadarMaxDuration");
    const intSel = $("selRadarInterval");
    const effDur = sw.active ? Number(sw.max_duration_minutes || prefs.maxDuration) : prefs.maxDuration;
    const effInt = sw.active ? Number(sw.interval_seconds || prefs.interval) : prefs.interval;
    if (durSel && Array.from(durSel.options).some((o) => Number(o.value) === effDur)) {
      durSel.value = String(effDur);
    }
    if (intSel && Array.from(intSel.options).some((o) => Number(o.value) === effInt)) {
      intSel.value = String(effInt);
    }

    // Quick-pick chips from student's own workspace
    const qpEl = $("radarQuickPicks");
    const qps = Array.isArray(data.quick_pick_courses) ? data.quick_pick_courses : [];
    if (qpEl) {
      if (!qps.length) {
        qpEl.hidden = true;
        qpEl.innerHTML = "";
      } else {
        qpEl.hidden = false;
        qpEl.innerHTML =
          `<span class="radar-qp-label">Chọn nhanh:</span>` +
          qps
            .map((q) => {
              const badge =
                q.full_count > 0
                  ? `${q.full_count} đầy`
                  : `${q.open_count} mở`;
              return `<button type="button" class="radar-qp-chip${q.full_count > 0 ? " is-full" : ""}" data-radar-quick-watch="${escapeHtml(q.code)}" data-radar-quick-group="" title="${escapeHtml(q.name || q.code)}">+ <span class="mono">${escapeHtml(q.code)}</span> <span class="muted num">${escapeHtml(badge)}</span></button>`;
            })
            .join("");
      }
    }

    // Alerts inline strip
    const alerts = Array.isArray(data.alerts) ? data.alerts : [];
    if ($("radarAlertStrip")) $("radarAlertStrip").hidden = alerts.length === 0;
    if ($("radarAlertCount")) $("radarAlertCount").textContent = String(alerts.length);
    const alertList = $("radarAlertList");
    if (alertList && alerts.length) {
      alertList.innerHTML = alerts
        .slice(0, 6)
        .map((al) => {
          const expKey = `al_${al.alert_id}`;
          const isOpen = radarState.expandedKeys.has(expKey);
          const isUpgrade = al.kind === "rubric_upgrade";
          const pillHtml =
            isUpgrade && al.score_delta != null
              ? `<span class="pill pill-emerald num">+${Number(al.score_delta).toFixed(1)}đ</span>`
              : `<span class="pill pill-emerald num">Còn ${Number(al.remaining || 0)}</span>`;
          return `
            <div class="radar-item is-alert-item">
              <div class="radar-item-head">
                <div class="radar-item-title">
                  <strong>${escapeHtml(al.title_vi || `${al.course_code} ${al.group}`)}</strong>
                </div>
                ${pillHtml}
              </div>
              <div class="radar-item-desc">${escapeHtml(al.detail_vi || "")}</div>
              <div class="radar-item-actions">
                <button type="button" class="btn btn-secondary btn-xs" data-radar-expand="${escapeHtml(expKey)}">${isOpen ? "Ẩn bước ▴" : "Xem bước ĐKMH ▾"}</button>
                <span class="muted num">${escapeHtml(String(al.triggered_at || "").slice(11, 19))}</span>
              </div>
              ${isOpen ? renderInlineStepsHtml(al) : ""}
            </div>`;
        })
        .join("");
    }

    // Live Watched Courses List
    const rules = Array.isArray(data.explicit_rules) ? data.explicit_rules : [];
    const maxRules = Number(data.max_explicit_rules || 12);
    const liveMap = data.live_seats && typeof data.live_seats === "object" ? data.live_seats : {};
    if ($("radarWatchQuota")) $("radarWatchQuota").textContent = `${rules.length} / ${maxRules}`;
    const watchList = $("radarWatchList");
    if (watchList) {
      if (!rules.length) {
        watchList.innerHTML = `<div class="empty-state">Nhập mã môn hoặc chọn nhanh bên trên để theo dõi sĩ số thực tế từng nhóm lớp.</div>`;
      } else {
        watchList.innerHTML = rules
          .map((r) => {
            const liveInfo = liveMap[String(r.course_code || "").toUpperCase()] || null;
            const grpTag = r.target_group ? `Nhóm ${r.target_group}` : "Mọi nhóm đúng hệ";
            const srcMeta = liveInfo
              ? [
                  formatSourceLabel(liveInfo.source),
                  liveInfo.age_seconds != null ? `${formatDurationCompact(liveInfo.age_seconds)} trước` : "",
                ]
                  .filter(Boolean)
                  .join(" · ")
              : "";
            const ruleFlags = [
              `≥ ${r.min_seats} suất`,
              r.campus_pref && r.campus_pref !== "ANY" ? r.campus_pref : "",
              r.fit_current_schedule ? "Khớp tuần" : "",
              r.protect_free_weekdays ? "Giữ ngày trống" : "",
            ]
              .filter(Boolean)
              .join(" · ");
            return `
              <div class="radar-item">
                <div class="radar-item-head">
                  <div class="radar-item-title">
                    <strong class="mono">${escapeHtml(r.course_code)}</strong>
                    ${liveInfo?.course_name && liveInfo.course_name !== r.course_code ? `<span class="radar-course-sub" title="${escapeHtml(liveInfo.course_name)}">${escapeHtml(liveInfo.course_name)}</span>` : ""}
                    <span class="pill pill-blue">${escapeHtml(grpTag)}</span>
                  </div>
                  <button type="button" class="btn btn-ghost btn-xs" data-radar-remove-rule="${escapeHtml(r.rule_id)}">Xóa</button>
                </div>
                <div class="radar-item-meta num">
                  <span>${escapeHtml(ruleFlags)}</span>
                  ${srcMeta ? `<span>${escapeHtml(srcMeta)}</span>` : ""}
                </div>
                ${renderLiveSectionRows(r.course_code, liveInfo, r.target_group)}
              </div>`;
          })
          .join("");
      }
    }

    // Smart +Δ Rubric Section
    const smart = data.smart_config || {};
    if ($("chkRadarSmartEnabled")) $("chkRadarSmartEnabled").checked = Boolean(smart.enabled);
    if ($("selRadarMinGain") && smart.min_score_gain != null) {
      const targetVal = Number(smart.min_score_gain);
      const opts = Array.from($("selRadarMinGain").options);
      const match =
        opts.find((o) => Math.abs(Number(o.value) - targetVal) < 0.01) ||
        opts.find((o) => Number(o.value) === Math.round(targetVal));
      if (match) $("selRadarMinGain").value = match.value;
    }
    if ($("selRadarFocusPillar") && smart.focus_pillar) {
      $("selRadarFocusPillar").value = String(smart.focus_pillar);
    }

    const opps = Array.isArray(data.opportunities) ? data.opportunities : [];
    const oppList = $("radarOpportunityList");
    if (oppList) {
      if (!opps.length) {
        oppList.innerHTML = `<div class="empty-state">${radarState.discoverLoading ? "Đang quét cơ hội nâng điểm từ các lớp đang đầy…" : "Hiện chưa có lớp đầy nào giúp tăng điểm Rubric vượt ngưỡng đang chọn."}</div>`;
      } else {
        oppList.innerHTML = opps
          .map((opp, idx) => {
            const expKey = `opp_${opp.target_code}_${opp.target_group}_${idx}`;
            const isOpen = radarState.expandedKeys.has(expKey);
            const liveCourse = liveMap[String(opp.target_code || "").toUpperCase()];
            const liveSec = (liveCourse?.sections || []).find(
              (s) => String(s.group || "").toUpperCase() === String(opp.target_group || "").toUpperCase()
            );
            const reg = liveSec ? liveSec.registered : opp.registered;
            const cap = liveSec ? liveSec.capacity : opp.capacity;
            const rem = liveSec ? liveSec.remaining : opp.remaining;
            const seatBadge =
              rem > 0
                ? `<span class="pill pill-emerald num">${reg}/${cap} · Còn ${rem}!</span>`
                : `<span class="pill pill-rose num">${reg}/${cap} · Đầy</span>`;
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
                    ${seatBadge}
                  </div>
                  <span class="pill pill-emerald num">+${Number(opp.score_delta || 0).toFixed(1)}đ</span>
                </div>
                <div class="radar-item-meta num">
                  <span>${Number(opp.base_score || 0).toFixed(1)}đ → <strong>${Number(opp.new_score || 0).toFixed(1)}đ</strong></span>
                  <span>${escapeHtml(opp.summary_vi || opp.target_name || "")}</span>
                </div>
                <div class="radar-item-actions">
                  <button type="button" class="btn btn-secondary btn-xs" data-radar-expand="${escapeHtml(expKey)}">${isOpen ? "Ẩn bước ▴" : "Bước ĐKMH ▾"}</button>
                  <button type="button" class="btn btn-ghost btn-xs" data-radar-quick-watch="${escapeHtml(opp.target_code)}" data-radar-quick-group="${escapeHtml(opp.target_group)}">+ Theo dõi</button>
                </div>
                ${isOpen ? renderInlineStepsHtml(opp) : ""}
              </div>`;
          })
          .join("");
      }
    }

    // Discord Webhook state
    const wh = data.webhook || {};
    if ($("radarWebhookBadge")) {
      $("radarWebhookBadge").textContent = wh.configured ? "Đang bật" : "Tắt";
      $("radarWebhookBadge").className = wh.configured ? "pill pill-emerald" : "pill pill-neutral";
    }
    if ($("btnRadarToggleDiscord")) $("btnRadarToggleDiscord").hidden = isDemo;
    if ($("radarWebhookForm")) $("radarWebhookForm").hidden = Boolean(wh.configured) || isDemo;
    if ($("radarWebhookActive")) $("radarWebhookActive").hidden = !wh.configured;
    if ($("radarWebhookMasked") && wh.masked) $("radarWebhookMasked").textContent = wh.masked;

    updateRadarLiveTicker();
    syncRadarTimersAndSse();
  }

  function applyRadarPayload(radarObj) {
    if (!radarObj) return;
    radarState.data = radarObj;
    radarState.workspaceEpoch = state.workspaceEpoch;
    radarState.syncedAtMs = Date.now();
    const sw = radarObj.session_watch || {};
    const intervalMs = Math.max(30, Number(sw.interval_seconds || 35)) * 1000;
    if (sw.active) {
      const cdMs = Number(sw.cooldown_remaining_s || 0) * 1000;
      if (radarState.nextPollAtMs <= Date.now()) {
        radarState.nextPollAtMs = Date.now() + Math.max(cdMs, intervalMs);
      }
    } else {
      radarState.nextPollAtMs = 0;
    }
    renderRadarUi();
    planRepair.sync(state.hasWorkspace ? getSelectedPlan() : null);
  }

  async function runPersonalRadarPoll(explicitCodes = [], { silent = false } = {}) {
    if (radarState.pollInFlight) return;
    const data = radarState.data;
    if (!data || data.public_demo || !data.has_live_session) return;
    const watchedCnt = Number(data.watched_courses_count || 0);
    if (!explicitCodes.length && watchedCnt === 0) return;

    radarState.pollInFlight = true;
    updateRadarLiveTicker();
    try {
      const res = await apiPost("/api/radar/refresh", { codes: explicitCodes });
      if (res?.radar) {
        const sw = res.radar.session_watch || {};
        const intervalMs = Math.max(30, Number(sw.interval_seconds || 35)) * 1000;
        radarState.nextPollAtMs = sw.active ? Date.now() + intervalMs : 0;
        applyRadarPayload(res.radar);
      }
      if (res?.expired) {
        if (!silent) showToast(res.error || "Đã hết thời gian theo dõi tối đa.", "info");
      } else if (res?.session_expired || res?.needs_login) {
        showToast(res.error || "Phiên MyBK đã hết hạn — tự động dừng quét.", "error");
      } else if (res?.ok && !silent) {
        const notOpen = Array.isArray(res.not_open_codes) ? res.not_open_codes : [];
        const failed = res.failed_codes || [];
        const cnt = (res.refreshed_codes || []).length + (res.crowd_reused_codes || []).length + (res.cached_codes || []).length;
        if (failed.length) {
          const empty = notOpen.length ? ` Không có lớp mở: ${notOpen.join(", ")}.` : "";
          showToast(`Chưa xác nhận được sĩ số: ${failed.join(", ")}.${empty}`, "error");
        } else if (notOpen.length) {
          showToast(
            `Môn ${notOpen.join(", ")} không có lớp mở trong đợt ĐKMH hiện tại trên MyBK.`,
            "error"
          );
        } else {
          sfx()?.playSuccess();
          showToast(`Đã kiểm tra sĩ số ${cnt} môn.`);
        }
      } else if (res?.error && !silent) {
        showToast(res.error, "error");
      }
    } catch (err) {
      if (!silent) showToast(err.message || "Không thể kiểm tra sĩ số lúc này.", "error");
      const sw = radarState.data?.session_watch || {};
      const intervalMs = Math.max(30, Number(sw.interval_seconds || 35)) * 1000;
      if (sw.active) radarState.nextPollAtMs = Date.now() + intervalMs;
    } finally {
      radarState.pollInFlight = false;
      updateRadarLiveTicker();
    }
  }

  function ensureRadarTicker() {
    const sw = radarState.data?.session_watch || {};
    const modalOpen = Boolean($("radarModal") && !$("radarModal").hidden);
    const needTicker = modalOpen || (Boolean(sw.active) && getLiveRemainingWatchSec() > 0);
    if (!needTicker) {
      if (radarState.tickerTimer) {
        clearInterval(radarState.tickerTimer);
        radarState.tickerTimer = null;
      }
      return;
    }
    if (radarState.tickerTimer) return;
    radarState.tickerTimer = setInterval(() => {
      if (!radarState.data) return;
      const curSw = radarState.data.session_watch || {};
      const remSec = getLiveRemainingWatchSec();
      const watching = Boolean(curSw.active) && Boolean(radarState.data.has_live_session);

      if (watching && remSec <= 0) {
        // Max duration reached -> finalize cleanly on server (guarded against 1s retry storms)
        if (!radarState.stopWatchInFlight) {
          radarState.stopWatchInFlight = true;
          apiPost("/api/radar/session-watch", {
            active: false,
            max_duration_minutes: Number(curSw.max_duration_minutes || 30),
            interval_seconds: Number(curSw.interval_seconds || 35),
          })
            .then((res) => {
              if (res?.radar) applyRadarPayload(res.radar);
              showToast("Đã hết thời gian theo dõi tối đa — tự động dừng quét.");
            })
            .catch(() => {
              if (radarState.data?.session_watch) {
                radarState.data.session_watch.active = false;
              }
              updateRadarLiveTicker();
            })
            .finally(() => {
              radarState.stopWatchInFlight = false;
            });
        }
        return;
      }

      if (
        watching &&
        !document.hidden &&
        !radarState.pollInFlight &&
        Number(radarState.data.watched_courses_count || 0) > 0 &&
        radarState.nextPollAtMs > 0 &&
        Date.now() >= radarState.nextPollAtMs
      ) {
        runPersonalRadarPoll([], { silent: true });
      }
      updateRadarLiveTicker();
    }, 1000);
  }

  function syncRadarTimersAndSse() {
    ensureRadarTicker();
    const modalOpen = Boolean($("radarModal") && !$("radarModal").hidden);
    const needStream =
      Boolean(state.hasWorkspace) &&
      (modalOpen ||
        Boolean(
          radarState.data &&
            (Number(radarState.data.watched_courses_count || 0) > 0 ||
              Boolean(radarState.data.smart_config?.enabled) ||
              Boolean(radarState.data.session_watch?.active))
        ));
    if (!needStream) {
      if (radarState.esReconnectTimer) {
        clearTimeout(radarState.esReconnectTimer);
        radarState.esReconnectTimer = null;
      }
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
    try {
      const es = new EventSource("/api/radar/events");
      es.addEventListener("snapshot", (ev) => {
        try {
          const msg = JSON.parse(ev.data || "{}");
          if (msg.radar) applyRadarPayload(msg.radar);
        } catch {
          // Ignore malformed SSE payload.
        }
      });
      es.addEventListener("seat_alert", (ev) => {
        try {
          const alertObj = JSON.parse(ev.data || "{}");
          if (!alertObj.alert_id) return;
          if (radarState.data) {
            const cur = Array.isArray(radarState.data.alerts) ? radarState.data.alerts : [];
            if (!cur.some((a) => a.alert_id === alertObj.alert_id)) {
              radarState.data.alerts = [alertObj, ...cur].slice(0, 50);
            }
          }
          const isOpen = $("radarModal") && !$("radarModal").hidden;
          if (!isOpen) radarState.unreadAlerts += 1;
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
        if (!radarState.esReconnectTimer && !document.hidden) {
          radarState.esReconnectTimer = setTimeout(() => {
            radarState.esReconnectTimer = null;
            if (!document.hidden && state.hasWorkspace) {
              refreshRadarState();
            }
          }, 4000);
        }
      };
      radarState.es = es;
    } catch {
      // Fail-silent if EventSource unavailable.
    }
  }

  function getPlanSeatSnapshot() {
    return radarState.workspaceEpoch === state.workspaceEpoch ? radarState.data : null;
  }

  async function refreshRadarState() {
    const epoch = state.workspaceEpoch;
    try {
      const res = await apiGet("/api/radar/state");
      if (res?.radar && epoch === state.workspaceEpoch) applyRadarPayload(res.radar);
    } catch {
      // Non-blocking.
    }
  }

  async function runRadarDiscover({ silent = false } = {}) {
    if (radarState.discoverLoading || !state.hasWorkspace) return;
    radarState.discoverLoading = true;
    const btn = $("btnRadarDiscover");
    if (btn) btn.disabled = true;
    renderRadarUi();
    try {
      const res = await apiPost("/api/radar/discover", {
        baseline_rank: Number(state.selectedRank || 1),
        min_score_gain: Number($("selRadarMinGain")?.value || 2),
        focus_pillar: String($("selRadarFocusPillar")?.value || "any"),
        max_opportunities: 10,
      });
      if (res?.radar) applyRadarPayload(res.radar);
      if (!silent) sfx()?.playSuccess();
    } catch (err) {
      if (!silent) showToast(err.message || "Không thể quét cơ hội nâng điểm.", "error");
    } finally {
      radarState.discoverLoading = false;
      if (btn) btn.disabled = false;
      renderRadarUi();
    }
  }

  async function openRadarModal(triggerEl = null) {
    const modal = $("radarModal");
    if (!modal) return;
    const resolvedTrigger =
      triggerEl && typeof triggerEl.focus === "function"
        ? triggerEl
        : document.activeElement;
    if (typeof openModal === "function") {
      radarState.skipNextFocusSuggest = true;
      openModal(modal, resolvedTrigger, $("inpRadarCode"));
      radarState.skipNextFocusSuggest = false;
    } else {
      modal.hidden = false;
    }
    radarState.unreadAlerts = 0;
    renderRadarTopBadge();
    sfx()?.playPop("in");
    await refreshRadarState();
    const discoverSig = [
      state.workspaceEpoch,
      state.workspaceMeta?.term || "",
      state.selectedRank || 1,
      state.result?.clusters?.[0]?.rubric_score ?? "",
    ].join("|");
    if (
      state.hasWorkspace &&
      state.result?.clusters?.length &&
      radarState.lastDiscoverSig !== discoverSig
    ) {
      radarState.lastDiscoverSig = discoverSig;
      runRadarDiscover({ silent: true });
    }
  }

  function closeRadarModal(restoreFocus = true) {
    const modal = $("radarModal");
    if (!modal || modal.hidden) return;
    const shouldRestore = restoreFocus !== false;
    if (typeof closeModal === "function") {
      closeModal(modal, shouldRestore);
    } else {
      modal.hidden = true;
      closeRadarSuggest();
      syncRadarTimersAndSse();
    }
    sfx()?.playPop("out");
  }

  function resetRadarClientState() {
    if (radarState.esReconnectTimer) {
      clearTimeout(radarState.esReconnectTimer);
      radarState.esReconnectTimer = null;
    }
    if (radarState.searchTimer) {
      clearTimeout(radarState.searchTimer);
      radarState.searchTimer = null;
    }
    if (radarState.tickerTimer) {
      clearInterval(radarState.tickerTimer);
      radarState.tickerTimer = null;
    }
    if (radarState.es) {
      try {
        radarState.es.close();
      } catch {
        // Ignore close errors.
      }
      radarState.es = null;
    }
    radarState.data = null;
    radarState.syncedAtMs = 0;
    radarState.nextPollAtMs = 0;
    radarState.unreadAlerts = 0;
    radarState.lastDiscoverSig = "";
    radarState.expandedKeys.clear();
    radarState.prevRenderedRem.clear();
    radarState.searchItems = [];
    radarState.searchActiveIdx = -1;
    radarState.selectedCourse = null;
    radarState.groupsLoading = false;
    closeRadarSuggest();
    clearRadarAddError();
    if ($("radarGroupSpread")) {
      $("radarGroupSpread").hidden = true;
      $("radarGroupSpread").innerHTML = "";
    }
    renderRadarTopBadge();
    const modal = $("radarModal");
    if (modal && !modal.hidden) {
      if (typeof closeModal === "function") {
        closeModal(modal, false);
      } else {
        modal.hidden = true;
      }
    }
  }

  async function toggleSessionWatch(nextActive) {
    const maxDur = Number($("selRadarMaxDuration")?.value || 30);
    const intervalSec = Number($("selRadarInterval")?.value || 35);
    saveRadarPrefs(maxDur, intervalSec);
    try {
      const res = await apiPost("/api/radar/session-watch", {
        active: Boolean(nextActive),
        max_duration_minutes: maxDur,
        interval_seconds: intervalSec,
      });
      if (res?.radar) {
        if (nextActive && res.ok) {
          const cd = Number(res.radar.session_watch?.cooldown_remaining_s || 0);
          radarState.nextPollAtMs = Date.now() + Math.max(cd, intervalSec) * 1000;
        } else {
          radarState.nextPollAtMs = 0;
        }
        applyRadarPayload(res.radar);
      }
      if (res?.needs_login) {
        showToast(res.error || "Cần đăng nhập MyBK trước.", "error");
        return;
      }
      if (nextActive && res?.ok) {
        sfx()?.playToggle(true);
        showToast(`Đã bật tự quét bằng phiên MyBK (tối đa ${formatDurationCompact(maxDur * 60)}).`);
        // Trigger immediate live check if watched courses exist and cooldown is ready
        if (
          Number(res.radar?.watched_courses_count || 0) > 0 &&
          Number(res.radar?.session_watch?.cooldown_remaining_s || 0) === 0
        ) {
          runPersonalRadarPoll([], { silent: true });
        }
      } else if (!nextActive) {
        sfx()?.playToggle(false);
        showToast("Đã dừng tự quét sĩ số.");
      }
    } catch (err) {
      showToast(err.message || "Không thể thay đổi chế độ tự quét.", "error");
    }
  }

  async function addWatchRuleAndLiveCheck(code, group, opts = {}) {
    const res = await apiPost("/api/radar/watch/add", {
      course_code: code,
      target_group: group,
      min_seats: Number(opts.min_seats ?? $("selRadarMinSeats")?.value ?? 1),
      campus_pref: String(opts.campus_pref ?? $("selRadarCampus")?.value ?? "ANY"),
      fit_current_schedule: Boolean(opts.fit_current_schedule ?? $("chkRadarFitSchedule")?.checked ?? true),
      protect_free_weekdays: Boolean(opts.protect_free_weekdays ?? $("chkRadarProtectFree")?.checked ?? false),
    });
    if (res?.radar) {
      applyRadarPayload(res.radar);
      sfx()?.playSuccess();
      showToast(`Đã theo dõi ${code}${group ? ` (${group})` : ""}.`);
      // If user has an active MyBK session and cooldown is clear, fetch live seats right away!
      if (
        res.radar.has_live_session &&
        !res.radar.public_demo &&
        Number(res.radar.session_watch?.cooldown_remaining_s || 0) === 0
      ) {
        runPersonalRadarPoll([code], { silent: true });
      }
    }
  }

  $("btnOpenRadar")?.addEventListener("click", (e) => openRadarModal(e.currentTarget));
  $("btnOpenRadarMobile")?.addEventListener("click", (e) => openRadarModal(e.currentTarget));
  $("btnCloseRadar")?.addEventListener("click", () => closeRadarModal(true));
  $("radarModal")?.addEventListener("click", (e) => {
    if (e.target === $("radarModal")) closeRadarModal(true);
  });

  $("btnRadarToggleWatch")?.addEventListener("click", () => {
    const active = Boolean(radarState.data?.session_watch?.active) && getLiveRemainingWatchSec() > 0;
    toggleSessionWatch(!active);
  });

  $("selRadarMaxDuration")?.addEventListener("change", () => {
    const dur = Number($("selRadarMaxDuration")?.value || 30);
    const intervalSec = Number($("selRadarInterval")?.value || 35);
    saveRadarPrefs(dur, intervalSec);
    if (radarState.data?.session_watch?.active) {
      toggleSessionWatch(true);
    }
  });

  $("selRadarInterval")?.addEventListener("change", () => {
    const dur = Number($("selRadarMaxDuration")?.value || 30);
    const intervalSec = Number($("selRadarInterval")?.value || 35);
    saveRadarPrefs(dur, intervalSec);
    if (radarState.data?.session_watch?.active) {
      toggleSessionWatch(true);
    }
  });

  $("btnRadarOpenLogin")?.addEventListener("click", () => {
    closeRadarModal(false);
    const loginBtn = $("btnOpenLogin");
    if (loginBtn) {
      loginBtn.click();
      return;
    }
    const modal = $("loginModal");
    if (!modal) return;
    resetLoginModalTransientState();
    applyDeploymentModeUi();
    if (typeof openModal === "function") {
      openModal(modal, $("btnRadarOpenLogin"));
    }
  });

  $("btnRadarToggleOpts")?.addEventListener("click", () => {
    const box = $("radarFilterOptions");
    const btn = $("btnRadarToggleOpts");
    if (!box || !btn) return;
    box.hidden = !box.hidden;
    btn.classList.toggle("is-active", !box.hidden);
    btn.setAttribute("aria-expanded", String(!box.hidden));
  });

  $("btnRadarToggleDiscord")?.addEventListener("click", () => {
    const panel = $("radarDiscordPanel");
    const btn = $("btnRadarToggleDiscord");
    if (!panel || !btn) return;
    panel.hidden = !panel.hidden;
    btn.setAttribute("aria-expanded", String(!panel.hidden));
  });

  $("btnRadarDiscover")?.addEventListener("click", () => runRadarDiscover({ silent: false }));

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
      if (res?.radar) applyRadarPayload(res.radar);
      sfx()?.playToggle(Boolean($("chkRadarSmartEnabled")?.checked));
    } catch (err) {
      showToast(err.message || "Không thể cập nhật cấu hình Radar.", "error");
    }
  }

  $("chkRadarSmartEnabled")?.addEventListener("change", saveSmartRadarConfig);
  $("selRadarMinGain")?.addEventListener("change", saveSmartRadarConfig);
  $("selRadarFocusPillar")?.addEventListener("change", saveSmartRadarConfig);

  function setRadarAddError(message, invalidField = "") {
    const errEl = $("radarAddError");
    const codeInp = $("inpRadarCode");
    const grpInp = $("inpRadarGroup");
    if (codeInp) codeInp.classList.toggle("is-invalid", invalidField === "code" || invalidField === "both");
    if (grpInp) grpInp.classList.toggle("is-invalid", invalidField === "group" || invalidField === "both");
    if (errEl) {
      const clean = String(message || "").trim();
      errEl.hidden = !clean;
      errEl.textContent = clean;
    }
  }

  function clearRadarAddError() {
    setRadarAddError("", "");
  }

  function closeRadarSuggest() {
    radarState.suggestOpen = false;
    radarState.searchActiveIdx = -1;
    const menu = $("radarCourseSuggest");
    const inp = $("inpRadarCode");
    if (menu) menu.hidden = true;
    if (inp) inp.setAttribute("aria-expanded", "false");
  }

  function renderRadarSuggest(query, items) {
    const menu = $("radarCourseSuggest");
    const inp = $("inpRadarCode");
    if (!menu) return;
    radarState.searchItems = Array.isArray(items) ? items : [];
    const qClean = String(query || "").trim();
    if (!radarState.searchItems.length) {
      if (qClean.length >= 2) {
        radarState.suggestOpen = true;
        radarState.searchActiveIdx = -1;
        menu.hidden = false;
        if (inp) inp.setAttribute("aria-expanded", "true");
        menu.innerHTML = `<div class="radar-suggest-empty">Không tìm thấy môn học phù hợp với «${escapeHtml(qClean)}» trong đợt ĐKMH hiện tại hoặc danh mục HCMUT.</div>`;
      } else {
        closeRadarSuggest();
      }
      return;
    }

    if (radarState.searchActiveIdx >= radarState.searchItems.length) {
      radarState.searchActiveIdx = 0;
    }
    radarState.suggestOpen = true;
    menu.hidden = false;
    if (inp) inp.setAttribute("aria-expanded", "true");
    menu.innerHTML = radarState.searchItems
      .map((it, idx) => {
        const isAct = idx === radarState.searchActiveIdx;
        let badgeHtml = `<span class="pill pill-neutral">Danh mục</span>`;
        if (it.not_open_in_term) {
          badgeHtml = `<span class="pill pill-rose">Không mở</span>`;
        } else if (it.has_live_groups) {
          if (Number(it.open_groups_count || 0) > 0) {
            badgeHtml = `<span class="pill pill-emerald num">${it.groups_count} nhóm · ${it.open_groups_count} mở</span>`;
          } else {
            badgeHtml = `<span class="pill pill-rose num">${it.groups_count} nhóm · Đầy</span>`;
          }
        }
        const credTxt = Number(it.credits || 0) > 0 ? `<span class="muted num">${it.credits} TC</span>` : "";
        return `
          <button
            type="button"
            class="radar-suggest-item${isAct ? " is-active" : ""}"
            role="option"
            aria-selected="${isAct ? "true" : "false"}"
            data-radar-suggest-idx="${idx}"
          >
            <span class="radar-suggest-main">
              <span class="radar-suggest-code mono">${escapeHtml(it.code)}</span>
              <span class="radar-suggest-name" title="${escapeHtml(it.name || it.code)}">${escapeHtml(it.name || it.code)}</span>
            </span>
            <span class="radar-suggest-meta">
              ${credTxt}
              ${badgeHtml}
            </span>
          </button>`;
      })
      .join("");
  }

  function renderRadarGroupSpread() {
    const box = $("radarGroupSpread");
    if (!box) return;
    const course = radarState.selectedCourse;
    if (!course || !course.code) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }
    if (!course.exists) {
      box.hidden = true;
      box.innerHTML = "";
      return;
    }

    const allGroups = Array.isArray(course.groups) ? course.groups : [];
    const curGrpInput = String($("inpRadarGroup")?.value || "").trim().toUpperCase();
    const filteredGroups = curGrpInput
      ? allGroups.filter((g) => String(g.group || "").toUpperCase().includes(curGrpInput))
      : allGroups;

    let bodyHtml = "";
    if (radarState.groupsLoading) {
      bodyHtml = `<div class="radar-gs-note">Đang tải danh sách nhóm lớp mở thực tế từ MyBK cho <strong class="mono">${escapeHtml(course.code)}</strong>…</div>`;
    } else if (course.not_open_in_term) {
      bodyHtml = `<div class="radar-gs-note is-err">Môn <strong class="mono">${escapeHtml(course.code)}</strong> hiện không có lớp mở trong đợt ĐKMH này trên MyBK.</div>`;
    } else if (allGroups.length > 0) {
      const chips = [
        `<button type="button" class="radar-grp-chip${curGrpInput === "" ? " is-selected" : ""}" data-radar-pick-group="" title="Theo dõi tất cả nhóm lớp đúng hệ của môn ${escapeHtml(course.code)}">Tất cả nhóm <span class="radar-grp-chip-sub num">(${allGroups.length})</span></button>`,
      ];
      const listToRender = filteredGroups.length ? filteredGroups : allGroups;
      for (const g of listToRender) {
        const gLbl = String(g.group || "").toUpperCase();
        const isSel = curGrpInput !== "" && curGrpInput === gLbl;
        const reg = Number(g.registered || 0);
        const cap = Number(g.capacity || 0);
        const rem = Number(g.remaining || 0);
        const dotCls = g.is_full ? "is-full" : rem > 0 ? "is-open" : "";
        const seatTxt = cap > 0 ? `${reg}/${cap}` : "";
        const tipParts = [
          `${course.code} ${g.group}`,
          cap > 0 ? (rem > 0 ? `${reg}/${cap} (còn ${rem} suất)` : `${reg}/${cap} (Đầy)`) : "",
          g.slots_label || "",
          g.campus || "",
          g.fits_schedule ? "Khớp lịch tuần" : "Trùng lịch hiện tại",
          g.restriction_note ? `Lưu ý: ${g.restriction_note}` : "",
        ].filter(Boolean);
        chips.push(
          `<button type="button" class="radar-grp-chip${isSel ? " is-selected" : ""}${g.matches_prefix === false ? " is-other-prefix" : ""}" data-radar-pick-group="${escapeHtml(g.group)}" title="${escapeHtml(tipParts.join(" · "))}">` +
            `<span class="radar-grp-dot ${dotCls}" aria-hidden="true"></span>` +
            `<span class="mono">${escapeHtml(g.group)}</span>` +
            (seatTxt ? `<span class="radar-grp-chip-sub num">${escapeHtml(seatTxt)}</span>` : "") +
            (g.slots_label ? `<span class="radar-grp-chip-sub num">${escapeHtml(g.slots_label)}</span>` : "") +
            `</button>`
        );
      }
      if (curGrpInput && !filteredGroups.length) {
        bodyHtml =
          `<div class="radar-gs-note is-err">Không tìm thấy nhóm «${escapeHtml(curGrpInput)}» ở môn ${escapeHtml(course.code)}. Chọn 1 trong các nhóm hiện có bên dưới:</div>` +
          `<div class="radar-gs-chips">${chips.join("")}</div>`;
      } else {
        bodyHtml = `<div class="radar-gs-chips">${chips.join("")}</div>`;
      }
    } else if (course.can_fetch_live) {
      bodyHtml = `<div class="radar-gs-note">Chưa có danh sách nhóm lớp trong đợt quét gần nhất. <button type="button" class="btn btn-secondary btn-xs" id="btnRadarFetchGroups">Tải lớp từ MyBK</button></div>`;
    } else {
      bodyHtml = `<div class="radar-gs-note">Môn thuộc danh mục HCMUT — đăng nhập MyBK để trải danh sách nhóm lớp mở thực tế hoặc bấm <strong>+ Theo dõi</strong> để nhận qua Crowd Cache.</div>`;
    }

    const countSummary =
      allGroups.length > 0
        ? `<span class="muted num">${allGroups.length} nhóm · ${Number(course.open_groups_count || 0)} mở</span>`
        : Number(course.credits || 0) > 0
          ? `<span class="muted num">${course.credits} TC</span>`
          : "";

    box.hidden = false;
    box.innerHTML = `
      <div class="radar-gs-head">
        <div class="radar-gs-title">
          <strong class="mono">${escapeHtml(course.code)}</strong>
          <span class="radar-gs-name" title="${escapeHtml(course.name || course.code)}">${escapeHtml(course.name || course.code)}</span>
        </div>
        ${countSummary}
      </div>
      ${bodyHtml}`;
  }

  async function loadLiveGroupsForSelectedCourse(courseCode) {
    const codeUp = String(courseCode || "").trim().toUpperCase();
    if (!codeUp || radarState.groupsLoading) return;
    radarState.groupsLoading = true;
    renderRadarGroupSpread();
    try {
      const res = await apiPost("/api/radar/course-groups", { course_code: codeUp });
      if (radarState.selectedCourse && radarState.selectedCourse.code === codeUp) {
        if (res?.course) {
          radarState.selectedCourse = res.course;
        }
        if (res?.not_open_in_term || res?.not_found) {
          setRadarAddError(res.error || `Môn ${codeUp} không có lớp mở trong đợt ĐKMH hiện tại.`, "code");
        } else if (res?.error && !res?.ok) {
          setRadarAddError(res.error, "code");
        } else {
          clearRadarAddError();
        }
      }
    } catch (err) {
      if (radarState.selectedCourse && radarState.selectedCourse.code === codeUp) {
        setRadarAddError(err.message || `Không tải được danh sách nhóm lớp của ${codeUp}.`, "code");
      }
    } finally {
      radarState.groupsLoading = false;
      renderRadarGroupSpread();
    }
  }

  function selectRadarCourseItem(item, { focusGroup = false } = {}) {
    if (!item || !item.code) return;
    if ($("inpRadarCode")) $("inpRadarCode").value = item.code;
    if ($("inpRadarGroup")) $("inpRadarGroup").value = "";
    clearRadarAddError();
    closeRadarSuggest();
    radarState.selectedCourse = item;
    renderRadarGroupSpread();
    if (item.not_open_in_term) {
      setRadarAddError(
        `Môn ${item.code} (${item.name || item.code}) hiện không có lớp mở trong đợt ĐKMH này trên MyBK.`,
        "code"
      );
    } else if (!item.has_live_groups && item.can_fetch_live) {
      loadLiveGroupsForSelectedCourse(item.code);
    }
    if (focusGroup && $("inpRadarGroup")) {
      $("inpRadarGroup").focus();
    }
  }

  async function queryRadarCatalog(rawQuery, { openMenu = true } = {}) {
    const q = String(rawQuery || "").trim();
    const mySeq = ++radarState.searchSeq;
    try {
      const params = new URLSearchParams();
      if (q) params.set("q", q);
      params.set("limit", "14");
      const res = await apiGet(`/api/radar/catalog-search?${params.toString()}`);
      if (mySeq !== radarState.searchSeq) return null;
      const items = Array.isArray(res?.items) ? res.items : [];
      const exact = res?.exact_course || null;

      if (exact && exact.exists) {
        const prevCode = radarState.selectedCourse?.code || "";
        radarState.selectedCourse = exact;
        if (prevCode && prevCode !== exact.code && $("inpRadarGroup")) {
          $("inpRadarGroup").value = "";
        }
        renderRadarGroupSpread();
        if (exact.not_open_in_term) {
          setRadarAddError(
            `Môn ${exact.code} (${exact.name || exact.code}) hiện không có lớp mở trong đợt ĐKMH này trên MyBK.`,
            "code"
          );
        }
      } else if (radarState.selectedCourse && q.toUpperCase() !== radarState.selectedCourse.code) {
        radarState.selectedCourse = null;
        renderRadarGroupSpread();
      }

      if (openMenu) {
        renderRadarSuggest(q, items);
      }
      return res;
    } catch {
      return null;
    }
  }

  function scheduleRadarSearch(rawQuery, { immediate = false } = {}) {
    if (radarState.searchTimer) {
      clearTimeout(radarState.searchTimer);
      radarState.searchTimer = null;
    }
    if (immediate) {
      queryRadarCatalog(rawQuery, { openMenu: true });
      return;
    }
    radarState.searchTimer = setTimeout(() => {
      radarState.searchTimer = null;
      queryRadarCatalog(rawQuery, { openMenu: true });
    }, 130);
  }

  async function handleQuickAddSubmit() {
    clearRadarAddError();
    const rawCode = String($("inpRadarCode")?.value || "").trim();
    const group = String($("inpRadarGroup")?.value || "").trim().toUpperCase();
    if (!rawCode) {
      setRadarAddError("Nhập mã môn hoặc tìm tên môn trước khi bấm Theo dõi.", "code");
      return;
    }

    let resolvedCode = rawCode.toUpperCase();
    // If user typed a Vietnamese course name or partial query instead of a valid course code, resolve cleanly.
    if (!/^[A-Z0-9]{4,10}$/.test(resolvedCode)) {
      const searchRes = await queryRadarCatalog(rawCode, { openMenu: true });
      const items = Array.isArray(searchRes?.items) ? searchRes.items : [];
      if (!items.length) {
        const msg = `Không tìm thấy môn học «${rawCode}» trong đợt ĐKMH hiện tại hoặc danh mục HCMUT.`;
        setRadarAddError(msg, "code");
        showToast(msg, "error");
        return;
      }
      if (items.length === 1) {
        selectRadarCourseItem(items[0], { focusGroup: false });
        resolvedCode = items[0].code;
      } else {
        setRadarAddError(
          `Tìm thấy ${items.length} môn phù hợp với «${rawCode}» — hãy chọn đúng môn trong danh sách gợi ý.`,
          "code"
        );
        return;
      }
    }

    try {
      await addWatchRuleAndLiveCheck(resolvedCode, group);
      if ($("inpRadarCode")) $("inpRadarCode").value = "";
      if ($("inpRadarGroup")) $("inpRadarGroup").value = "";
      radarState.selectedCourse = null;
      closeRadarSuggest();
      clearRadarAddError();
      renderRadarGroupSpread();
    } catch (err) {
      const msg = err.message || "Không thể thêm quy tắc theo dõi.";
      const isGrpErr = /nhóm lớp|nhóm hiện có/i.test(msg);
      setRadarAddError(msg, isGrpErr ? "group" : "code");
      showToast(msg, "error");
    }
  }

  $("btnRadarAddRule")?.addEventListener("click", handleQuickAddSubmit);
  $("inpRadarCode")?.addEventListener("focus", () => {
    if (radarState.skipNextFocusSuggest) {
      radarState.skipNextFocusSuggest = false;
      return;
    }
    const val = String($("inpRadarCode")?.value || "").trim();
    scheduleRadarSearch(val, { immediate: true });
  });
  $("inpRadarCode")?.addEventListener("input", () => {
    clearRadarAddError();
    radarState.searchActiveIdx = -1;
    const val = String($("inpRadarCode")?.value || "").trim();
    if (!val) {
      radarState.selectedCourse = null;
      if ($("inpRadarGroup")) $("inpRadarGroup").value = "";
      renderRadarGroupSpread();
    }
    scheduleRadarSearch(val, { immediate: false });
  });
  $("inpRadarCode")?.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" && radarState.suggestOpen && radarState.searchItems.length) {
      e.preventDefault();
      radarState.searchActiveIdx = (radarState.searchActiveIdx + 1) % radarState.searchItems.length;
      renderRadarSuggest($("inpRadarCode")?.value || "", radarState.searchItems);
      return;
    }
    if (e.key === "ArrowUp" && radarState.suggestOpen && radarState.searchItems.length) {
      e.preventDefault();
      radarState.searchActiveIdx =
        (radarState.searchActiveIdx - 1 + radarState.searchItems.length) % radarState.searchItems.length;
      renderRadarSuggest($("inpRadarCode")?.value || "", radarState.searchItems);
      return;
    }
    if (
      e.key === "Escape" &&
      radarState.suggestOpen &&
      $("radarCourseSuggest") &&
      !$("radarCourseSuggest").hidden
    ) {
      e.preventDefault();
      e.stopPropagation();
      closeRadarSuggest();
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (
        radarState.suggestOpen &&
        radarState.searchActiveIdx >= 0 &&
        radarState.searchItems[radarState.searchActiveIdx]
      ) {
        selectRadarCourseItem(radarState.searchItems[radarState.searchActiveIdx], { focusGroup: true });
        sfx()?.playTap();
        return;
      }
      handleQuickAddSubmit();
    }
  });
  $("inpRadarGroup")?.addEventListener("input", () => {
    clearRadarAddError();
    if (radarState.selectedCourse) renderRadarGroupSpread();
  });
  $("inpRadarGroup")?.addEventListener("focus", () => {
    closeRadarSuggest();
    const codeVal = String($("inpRadarCode")?.value || "").trim().toUpperCase();
    if (codeVal && /^[A-Z0-9]{4,10}$/.test(codeVal) && radarState.selectedCourse?.code !== codeVal) {
      queryRadarCatalog(codeVal, { openMenu: false });
    }
  });
  $("inpRadarGroup")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      handleQuickAddSubmit();
    }
  });

  $("radarModal")?.addEventListener("click", async (e) => {
    const sugBtn = e.target.closest("[data-radar-suggest-idx]");
    if (sugBtn) {
      const idx = Number(sugBtn.dataset.radarSuggestIdx);
      const item = radarState.searchItems[idx];
      if (item) {
        selectRadarCourseItem(item, { focusGroup: false });
        sfx()?.playTap();
      }
      return;
    }
    if (radarState.suggestOpen && !e.target.closest("#radarQuickBar")) {
      closeRadarSuggest();
    }
    const pickGrpBtn = e.target.closest("[data-radar-pick-group]");
    if (pickGrpBtn) {
      const grp = String(pickGrpBtn.dataset.radarPickGroup || "").trim();
      if ($("inpRadarGroup")) $("inpRadarGroup").value = grp;
      clearRadarAddError();
      renderRadarGroupSpread();
      sfx()?.playTap();
      return;
    }
    if (e.target.closest("#btnRadarFetchGroups")) {
      if (radarState.selectedCourse?.code) {
        loadLiveGroupsForSelectedCourse(radarState.selectedCourse.code);
      }
      return;
    }
    const expBtn = e.target.closest("[data-radar-expand]");
    if (expBtn) {
      const key = expBtn.dataset.radarExpand;
      if (radarState.expandedKeys.has(key)) radarState.expandedKeys.delete(key);
      else radarState.expandedKeys.add(key);
      renderRadarUi();
      sfx()?.playTap();
      return;
    }
    const qwBtn = e.target.closest("[data-radar-quick-watch]");
    if (qwBtn) {
      const code = qwBtn.dataset.radarQuickWatch || "";
      const grp = qwBtn.dataset.radarQuickGroup || "";
      clearRadarAddError();
      try {
        await addWatchRuleAndLiveCheck(code, grp, {
          min_seats: 1,
          campus_pref: "ANY",
          fit_current_schedule: true,
          protect_free_weekdays: false,
        });
      } catch (err) {
        const msg = err.message || "Không thể thêm theo dõi.";
        setRadarAddError(msg, "code");
        showToast(msg, "error");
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
          applyRadarPayload(res.radar);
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
        applyRadarPayload(res.radar);
        if ($("inpRadarWebhookUrl")) $("inpRadarWebhookUrl").value = "";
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
        applyRadarPayload(res.radar);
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
        applyRadarPayload(res.radar);
        sfx()?.playTap();
      }
    } catch (err) {
      showToast(err.message || "Không thể xóa lịch sử.", "error");
    }
  });

  $("btnRadarRefreshPersonal")?.addEventListener("click", () =>
    runPersonalRadarPoll([], { silent: false })
  );

  function refreshRadarAfterSolveIfActive() {
    if (
      radarState.data?.smart_config?.enabled ||
      (radarState.data?.opportunities && radarState.data.opportunities.length > 0) ||
      ($("radarModal") && !$("radarModal").hidden)
    ) {
      refreshRadarState();
    }
  }

  function resumeRadarOnVisibility() {
    if (!state.hasWorkspace) return;
    if (radarState.esReconnectTimer) {
      clearTimeout(radarState.esReconnectTimer);
      radarState.esReconnectTimer = null;
    }
    refreshRadarState();
  }

  function teardownRadarOnUnload() {
    if (radarState.esReconnectTimer) clearTimeout(radarState.esReconnectTimer);
    if (radarState.tickerTimer) clearInterval(radarState.tickerTimer);
    if (radarState.es) {
      try {
        radarState.es.close();
      } catch {
        // Ignore.
      }
    }
  }

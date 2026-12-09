  /* ==========================================================================
     Integrated Server-Side MyBK Live Health Monitor (SSE + Fallback)
     ========================================================================== */

  const MONITOR_ALERT_STORAGE_KEY = "bkplan_monitor_alert_v1";
  const MONITOR_WEBHOOK_DEFAULT_MSG =
    "Ping ngay khi Xanh · chống spam 5p · tự cập nhật tin · lưu 12h.";
  const DISCORD_WEBHOOK_CLIENT_RE =
    /^https:\/\/(?:ptb\.|canary\.)?discord(?:app)?\.com\/api\/webhooks\/\d+\/[A-Za-z0-9_-]+(?:\?.*)?$/;
  const monitorState = {
    snapshot: null,
    prevStatus: "",
    eventSource: null,
    pollTimer: null,
    pollInFlight: false,
    cooldownTimer: null,
    cooldownUntil: 0,
    alertEnabled: false,
    webhook: {
      loaded: false,
      loading: false,
      busy: false,
      configured: false,
      masked: "",
      notify_on: "green",
      expires_at: null,
      last_sent_at: null,
      send_count: 0,
    },
  };

  function loadMonitorAlertPref() {
    try {
      return localStorage.getItem(MONITOR_ALERT_STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  }

  function saveMonitorAlertPref(enabled) {
    try {
      localStorage.setItem(MONITOR_ALERT_STORAGE_KEY, enabled ? "1" : "0");
    } catch {
      // Ignore storage errors.
    }
  }

  function formatMonitorLatency(ms) {
    const num = Number(ms);
    if (!Number.isFinite(num) || num <= 0) return "--";
    if (num >= 1000) return `${(num / 1000).toFixed(1)}s`;
    return `${Math.round(num)}ms`;
  }

  function formatMonitorClock(isoStr) {
    if (!isoStr) return "--:--:--";
    try {
      const d = new Date(isoStr);
      if (Number.isNaN(d.getTime())) return String(isoStr).slice(11, 19) || "--:--:--";
      return d.toLocaleTimeString("vi-VN", { hour12: false });
    } catch {
      return String(isoStr).slice(11, 19) || "--:--:--";
    }
  }

  function formatPeakStartShort(isoStr) {
    if (!isoStr) return "09:00 08/12";
    const m = String(isoStr).match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})/);
    if (m) return `${m[4]} ${m[3]}/${m[2]}`;
    return "09:00 08/12";
  }

  function getMonitorStatusMeta(status, latencyMs) {
    const st = String(status || "").toUpperCase();
    const msStr = formatMonitorLatency(latencyMs);
    if (st === "UP") {
      return {
        tone: "is-up",
        pillText: msStr !== "--" ? `MyBK Ổn định · ${msStr}` : "MyBK Ổn định",
        shortText: msStr !== "--" ? msStr : "OK",
        badgeText: "Ổn định",
      };
    }
    if (st === "SLOW") {
      return {
        tone: "is-slow",
        pillText: msStr !== "--" ? `MyBK Chậm · ${msStr}` : "MyBK Chậm",
        shortText: msStr !== "--" ? msStr : "Chậm",
        badgeText: "Đang chậm",
      };
    }
    if (st === "DKMH_OK_SSO_DOWN") {
      return {
        tone: "is-partial",
        pillText: "ĐKMH OK · SSO lỗi",
        shortText: "SSO lỗi",
        badgeText: "ĐKMH OK · SSO lỗi",
      };
    }
    if (st === "DOWN") {
      return {
        tone: "is-down",
        pillText: "MyBK Quá tải",
        shortText: "Quá tải",
        badgeText: "Quá tải / Lỗi",
      };
    }
    if (st === "CHALLENGE") {
      return {
        tone: "is-challenge",
        pillText: "MyBK Giới hạn",
        shortText: "Giới hạn",
        badgeText: "Đang giới hạn",
      };
    }
    return {
      tone: "is-pending",
      pillText: "MyBK · Đang đo...",
      shortText: "...",
      badgeText: "Đang đo...",
    };
  }

  function playMonitorRecoveryChime() {
    const engine = sfx();
    if (engine) {
      if (engine.isMuted()) return;
      if (typeof engine.playSuccess === "function") {
        engine.playSuccess();
        return;
      }
    }
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const now = ctx.currentTime;
      [587.33, 880, 1174.66].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now + idx * 0.09);
        gain.gain.setValueAtTime(0.001, now + idx * 0.09);
        gain.gain.exponentialRampToValueAtTime(0.11, now + idx * 0.09 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.09 + 0.24);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.09);
        osc.stop(now + idx * 0.09 + 0.26);
      });
      setTimeout(() => {
        ctx.close().catch(() => {});
      }, 650);
    } catch {
      // Ignore Web Audio autoplay restrictions.
    }
  }

  function renderMonitorSparkline(history) {
    const wrap = $("monitorSparkline");
    if (!wrap) return;
    const samples = Array.isArray(history) ? history.slice(-20) : [];
    if (!samples.length) {
      wrap.innerHTML = `<span class="muted" style="font-size:var(--fs-xs)">Chưa có dữ liệu độ trễ</span>`;
      return;
    }
    const W = 320;
    const H = 36;
    const maxLat = Math.max(
      1000,
      ...samples.map((s) => Math.max(0, Number(s?.latency_ms || 0)))
    );
    const barGap = 3;
    const barW = Math.max(6, Math.floor((W - barGap * (samples.length - 1)) / Math.max(samples.length, 1)));
    const totalW = samples.length * barW + Math.max(0, samples.length - 1) * barGap;
    const startX = Math.max(0, Math.floor((W - totalW) / 2));

    const colorFor = (st) => {
      const up = String(st || "").toUpperCase();
      if (up === "UP") return "#10b981";
      if (up === "SLOW" || up === "DKMH_OK_SSO_DOWN") return "#f59e0b";
      if (up === "DOWN" || up === "CHALLENGE") return "#f43f5e";
      return "#94a3b8";
    };

    const rects = samples
      .map((s, idx) => {
        const lat = Math.max(0, Number(s?.latency_ms || 0));
        const ratio = Math.max(0.14, Math.min(1, lat > 0 ? lat / maxLat : 0.2));
        const bh = Math.round(ratio * (H - 4));
        const x = startX + idx * (barW + barGap);
        const y = H - bh;
        const fill = colorFor(s?.status);
        const title = `${formatMonitorClock(s?.at || s?.checked_at || s?.timestamp)} · ${String(s?.status || "--")} · ${formatMonitorLatency(lat)}`;
        return `<rect x="${x}" y="${y}" width="${barW}" height="${bh}" rx="2.5" fill="${fill}"><title>${escapeHtml(title)}</title></rect>`;
      })
      .join("");

    wrap.innerHTML = `<svg class="monitor-sparkline-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Biểu đồ độ trễ ${samples.length} lần kiểm tra gần nhất">${rects}</svg>`;
  }

  function syncMonitorCheckButtonUi() {
    const btn = $("btnMonitorCheckNow");
    if (!btn) return;
    const snap = monitorState.snapshot;
    const remMs = Math.max(0, monitorState.cooldownUntil - Date.now());
    const remS = Math.ceil(remMs / 1000);
    if (snap?.probe_in_flight) {
      btn.disabled = true;
      btn.textContent = "Đang đo...";
    } else if (remS > 0) {
      btn.disabled = true;
      btn.textContent = `Đợi ${remS}s`;
    } else {
      btn.disabled = false;
      btn.textContent = "Kiểm tra";
    }
  }

  function startMonitorCooldownTicker(seconds) {
    const secs = Math.max(0, Number(seconds || 0));
    if (secs <= 0) {
      monitorState.cooldownUntil = 0;
      if (monitorState.cooldownTimer) {
        clearInterval(monitorState.cooldownTimer);
        monitorState.cooldownTimer = null;
      }
      syncMonitorCheckButtonUi();
      return;
    }
    const targetUntil = Date.now() + secs * 1000;
    if (targetUntil > monitorState.cooldownUntil) {
      monitorState.cooldownUntil = targetUntil;
    }
    syncMonitorCheckButtonUi();
    if (!monitorState.cooldownTimer) {
      monitorState.cooldownTimer = setInterval(() => {
        if (Date.now() >= monitorState.cooldownUntil) {
          clearInterval(monitorState.cooldownTimer);
          monitorState.cooldownTimer = null;
          monitorState.cooldownUntil = 0;
        }
        syncMonitorCheckButtonUi();
      }, 500);
    }
  }

  function applyMonitorSnapshot(snap) {
    if (!snap || typeof snap !== "object") return;
    const prevStatus = monitorState.prevStatus;
    const nextStatus = String(snap.status || "").toUpperCase();
    monitorState.snapshot = snap;

    // Trigger recovery alert if toggled ON and recovered from degraded state
    const wasBad = ["DOWN", "SLOW", "CHALLENGE"].includes(prevStatus);
    const nowUsable = nextStatus === "UP" || nextStatus === "DKMH_OK_SSO_DOWN";
    if (monitorState.alertEnabled && wasBad && nowUsable) {
      playMonitorRecoveryChime();
      const recMsg =
        nextStatus === "UP"
          ? `MyBK đã hồi phục (${formatMonitorLatency(snap.latency_ms)}) — vào ĐKMH ngay!`
          : "Cổng ĐKMH đã hồi phục (tab đã đăng nhập sẵn có thể F5 ngay)!";
      showToast(recMsg, "info");
      try {
        if (typeof Notification === "function" && Notification.permission === "granted") {
          new Notification("BK Plan — MyBK đã hồi phục!", { body: recMsg });
        }
      } catch {
        // Ignore browser notification errors.
      }
    }
    if (nextStatus && nextStatus !== "UNKNOWN" && nextStatus !== "STARTING") {
      if (
        prevStatus &&
        prevStatus !== "UP" &&
        nextStatus === "UP" &&
        monitorState.webhook.configured &&
        $("mybkMonitorPopover") &&
        !$("mybkMonitorPopover").hidden
      ) {
        setTimeout(() => {
          loadMonitorWebhookStatus({ silent: true, preserveMessage: false });
        }, 800);
      }
      monitorState.prevStatus = nextStatus;
    }

    const meta = getMonitorStatusMeta(nextStatus, snap.latency_ms);
    const pill = $("btnMybkHealthPill");
    if (pill) {
      pill.className = `mybk-health-pill ${meta.tone} num`;
      pill.title = snap.summary || "Trạng thái trực tiếp cổng MyBK ĐKMH & SSO";
    }
    if ($("mybkHealthText")) $("mybkHealthText").textContent = meta.pillText;
    if ($("mybkHealthShort")) $("mybkHealthShort").textContent = meta.shortText;

    const statusPill = $("monitorStatusPill");
    if (statusPill) {
      statusPill.className = `monitor-status-pill ${meta.tone}`;
      statusPill.textContent = meta.badgeText;
    }

    const cadencePill = $("monitorCadencePill");
    if (cadencePill) {
      cadencePill.textContent =
        snap.mode === "peak"
          ? "Cao điểm 15–25s"
          : `Tự tăng tốc ${formatPeakStartShort(snap.peak_start)}`;
    }

    const updatePortal = (prefix, p) => {
      const badgeEl = $(`${prefix}Status`);
      const msEl = $(`${prefix}Ms`);
      const codeEl = $(`${prefix}Code`);
      if (!p || typeof p !== "object") return;
      const isOk = Boolean(p.ok);
      if (badgeEl) {
        badgeEl.className = `mp-badge ${p.http_status == null && !p.detail ? "is-pending" : isOk ? "is-ok" : "is-bad"}`;
        badgeEl.textContent = p.http_status == null && !p.detail ? "--" : isOk ? "OK" : "Lỗi";
      }
      if (msEl) msEl.textContent = formatMonitorLatency(p.latency_ms);
      if (codeEl) {
        const fullCode = p.http_status
          ? `HTTP ${p.http_status}`
          : String(p.detail || "--");
        codeEl.textContent = p.http_status
          ? fullCode
          : fullCode.slice(0, 18);
        codeEl.title = fullCode;
      }
    };
    updatePortal("monitorDkmh", snap.dkmh);
    updatePortal("monitorSso", snap.sso);

    const adviceEl = $("monitorAdviceBox");
    if (adviceEl) {
      adviceEl.className = `monitor-advice-box ${meta.tone === "is-pending" ? "is-info" : meta.tone}`;
      adviceEl.textContent =
        String(snap.advice || snap.summary || "Đang theo dõi trạng thái cổng MyBK ĐKMH và SSO.");
    }

    if ($("monitorCheckedMeta")) {
      $("monitorCheckedMeta").textContent = snap.checked_at
        ? `Cập nhật ${formatMonitorClock(snap.checked_at)}`
        : "Đang chờ mẫu đầu tiên";
    }
    if ($("monitorNextMeta")) {
      const nextS = Number(snap.next_check_in_s);
      $("monitorNextMeta").textContent =
        Number.isFinite(nextS) && nextS > 0 ? `Đo lại ~${Math.round(nextS)}s` : "";
    }

    renderMonitorSparkline(snap.history);

    const transEl = $("monitorTransitions");
    if (transEl) {
      const list = Array.isArray(snap.transitions) ? snap.transitions.slice(-4).reverse() : [];
      if (!list.length) {
        transEl.innerHTML = `<li class="muted">Chưa ghi nhận chuyển trạng thái.</li>`;
      } else {
        transEl.innerHTML = list
          .map((t) => {
            const fromLbl = String(t?.from_status || t?.from || "").trim();
            const toLbl = String(t?.to_status || t?.to || t?.status || "").trim();
            const label = fromLbl && toLbl ? `${fromLbl} → ${toLbl}` : toLbl || "--";
            const ts = formatMonitorClock(t?.at || t?.checked_at || t?.timestamp);
            return `<li><span>${escapeHtml(label)}</span><span class="mono">${escapeHtml(ts)}</span></li>`;
          })
          .join("");
      }
    }

    startMonitorCooldownTicker(Number(snap.cooldown_remaining_s || 0));
  }

  function stopMybkMonitorStream() {
    if (monitorState.eventSource) {
      try {
        monitorState.eventSource.close();
      } catch {
        // Ignore close errors.
      }
      monitorState.eventSource = null;
    }
    if (monitorState.pollTimer) {
      clearTimeout(monitorState.pollTimer);
      monitorState.pollTimer = null;
    }
    monitorState.pollInFlight = false;
  }

  function scheduleMonitorFallbackPoll(delayMs = 20000) {
    if (monitorState.eventSource) return;
    if (monitorState.pollTimer) clearTimeout(monitorState.pollTimer);
    monitorState.pollTimer = setTimeout(async () => {
      monitorState.pollTimer = null;
      if (monitorState.eventSource || monitorState.pollInFlight) return;
      monitorState.pollInFlight = true;
      try {
        const data = await apiGet("/api/monitor/status");
        if (data?.monitor) applyMonitorSnapshot(data.monitor);
      } catch {
        // Silently retry on next fallback cycle.
      } finally {
        monitorState.pollInFlight = false;
        if (!monitorState.eventSource) {
          scheduleMonitorFallbackPoll(20000);
        }
      }
    }, Math.max(0, Number(delayMs) || 0));
  }

  function startMybkMonitorStream() {
    stopMybkMonitorStream();
    if (typeof EventSource === "function") {
      try {
        const es = new EventSource("/api/monitor/events");
        monitorState.eventSource = es;
        const onEvent = (evt) => {
          try {
            const parsed = JSON.parse(evt.data);
            const snap = parsed?.monitor && typeof parsed.monitor === "object" ? parsed.monitor : parsed;
            applyMonitorSnapshot(snap);
          } catch {
            // Ignore malformed SSE frames.
          }
        };
        es.addEventListener("monitor", onEvent);
        es.addEventListener("message", onEvent);
        es.onerror = () => {
          if (monitorState.eventSource === es) {
            try {
              es.close();
            } catch {
              // Ignore close errors.
            }
            monitorState.eventSource = null;
          }
          scheduleMonitorFallbackPoll(2000);
        };
        return;
      } catch {
        monitorState.eventSource = null;
      }
    }
    scheduleMonitorFallbackPoll(0);
  }

  // Discord Webhook Recovery Alert Controls (inside #mybkMonitorPopover)
  function setMonitorWebhookFeedback(text, tone = "") {
    const el = $("monitorWebhookMsg");
    if (!el) return;
    el.textContent = text || MONITOR_WEBHOOK_DEFAULT_MSG;
    el.className = `mwh-feedback${tone === "ok" ? " is-ok" : tone === "err" ? " is-err" : ""}`;
  }

  function applyMonitorWebhookData(wh) {
    if (!wh || typeof wh !== "object") return;
    monitorState.webhook.loaded = true;
    monitorState.webhook.configured = Boolean(wh.configured);
    monitorState.webhook.masked = String(wh.masked || "");
    monitorState.webhook.notify_on = String(wh.notify_on || "green");
    monitorState.webhook.expires_at = wh.expires_at ? String(wh.expires_at) : null;
    monitorState.webhook.last_sent_at = wh.last_sent_at ? String(wh.last_sent_at) : null;
    monitorState.webhook.send_count = Math.max(0, Number(wh.send_count || 0));
  }

  function buildMonitorWebhookIdleMsg() {
    const wh = monitorState.webhook;
    if (!wh.configured) return MONITOR_WEBHOOK_DEFAULT_MSG;
    if (wh.send_count > 0 && wh.last_sent_at) {
      return `Đang bật · Đã gửi ${wh.send_count} lần (gần nhất ${formatMonitorClock(wh.last_sent_at)}).`;
    }
    if (wh.expires_at) {
      const hm = formatMonitorClock(wh.expires_at).slice(0, 5);
      return `Đang bật · Ping khi Xanh (chống spam 5p) · Lưu tới ${hm}.`;
    }
    return "Đang bật · Ping khi Xanh · tự cập nhật tin (chống spam 5p).";
  }

  function renderMonitorWebhookUi({ preserveMessage = false } = {}) {
    const wh = monitorState.webhook;
    const box = $("monitorWebhookBox");
    const badge = $("monitorWebhookBadge");
    const form = $("monitorWebhookForm");
    const active = $("monitorWebhookActive");
    const maskedEl = $("monitorWebhookMasked");
    const inp = $("inpMonitorWebhookUrl");
    const btnSave = $("btnSaveMonitorWebhook");
    const btnTest = $("btnTestMonitorWebhook");
    const btnRemove = $("btnRemoveMonitorWebhook");

    if (box) box.classList.toggle("is-configured", wh.configured);
    if (badge) {
      badge.textContent = wh.configured ? "Đã bật" : "Tắt";
      badge.className = `mwh-status ${wh.configured ? "is-on" : "is-off"}`;
    }
    if (form) form.hidden = wh.configured;
    if (active) active.hidden = !wh.configured;
    if (maskedEl) {
      const label = wh.masked || "discord/...";
      maskedEl.textContent = label;
      maskedEl.title = label;
    }
    if (inp) inp.disabled = wh.busy;
    if (btnSave) btnSave.disabled = wh.busy;
    if (btnTest) btnTest.disabled = wh.busy;
    if (btnRemove) btnRemove.disabled = wh.busy;

    if (!preserveMessage) {
      setMonitorWebhookFeedback(buildMonitorWebhookIdleMsg(), "");
    }
  }

  function setMonitorWebhookExpanded(expanded) {
    const body = $("monitorWebhookBody");
    const btn = $("btnToggleMonitorWebhook");
    const box = $("monitorWebhookBox");
    if (!body || !btn) return;
    body.hidden = !expanded;
    btn.setAttribute("aria-expanded", String(expanded));
    if (box) box.classList.toggle("is-open", expanded);
    if (expanded && !monitorState.webhook.configured && $("inpMonitorWebhookUrl")) {
      $("inpMonitorWebhookUrl").focus();
    }
  }

  async function loadMonitorWebhookStatus({ silent = true, preserveMessage = false } = {}) {
    if (monitorState.webhook.loading) return;
    monitorState.webhook.loading = true;
    try {
      const data = await apiGet("/api/monitor/webhook");
      if (data?.webhook) {
        applyMonitorWebhookData(data.webhook);
        renderMonitorWebhookUi({ preserveMessage: preserveMessage || monitorState.webhook.busy });
      }
    } catch (err) {
      if (!silent) {
        setMonitorWebhookFeedback(
          err?.message || "Không tải được trạng thái Discord Webhook.",
          "err"
        );
      }
    } finally {
      monitorState.webhook.loading = false;
    }
  }

  async function submitMonitorWebhook() {
    if (monitorState.webhook.busy) return;
    const inp = $("inpMonitorWebhookUrl");
    const btnSave = $("btnSaveMonitorWebhook");
    const rawUrl = String(inp?.value || "").trim();
    if (!rawUrl) {
      setMonitorWebhookFeedback("Dán link Discord Webhook vào ô trên trước khi bật.", "err");
      inp?.focus();
      return;
    }
    if (rawUrl.length > 300 || !DISCORD_WEBHOOK_CLIENT_RE.test(rawUrl)) {
      setMonitorWebhookFeedback(
        "Chỉ hỗ trợ link Discord Webhook hợp lệ (https://discord.com/api/webhooks/...).",
        "err"
      );
      inp?.focus();
      return;
    }

    monitorState.webhook.busy = true;
    if (btnSave) btnSave.textContent = "Đang gửi...";
    renderMonitorWebhookUi({ preserveMessage: true });
    setMonitorWebhookFeedback("Đang lưu và gửi tin thử tới Discord...", "");

    try {
      const res = await apiPost("/api/monitor/webhook", {
        webhook_url: rawUrl,
        notify_on: "green",
        send_test: true,
      });
      if (inp) inp.value = "";
      if (res?.webhook) applyMonitorWebhookData(res.webhook);
      if (res?.test_sent === false) {
        setMonitorWebhookFeedback(
          res?.message || "Đã lưu webhook nhưng gửi thử tới Discord thất bại — hãy kiểm tra lại link.",
          "err"
        );
      } else {
        sfx()?.playSuccess();
        setMonitorWebhookFeedback(
          res?.message || "Đã bật & gửi tin thử tới Discord!",
          "ok"
        );
      }
    } catch (err) {
      const waitS = Number(err?.retryAfter || err?.data?.retry_after_s || 0);
      const msg =
        err?.message ||
        (err?.status === 429 && waitS > 0
          ? `Vui lòng đợi ${Math.ceil(waitS)}s rồi thử lại.`
          : "Không thể bật báo Discord lúc này.");
      setMonitorWebhookFeedback(msg, "err");
    } finally {
      monitorState.webhook.busy = false;
      if (btnSave) btnSave.textContent = "Bật";
      renderMonitorWebhookUi({ preserveMessage: true });
    }
  }

  async function testMonitorWebhook() {
    if (monitorState.webhook.busy) return;
    const btnTest = $("btnTestMonitorWebhook");
    monitorState.webhook.busy = true;
    if (btnTest) btnTest.textContent = "Đang gửi...";
    renderMonitorWebhookUi({ preserveMessage: true });

    try {
      const res = await apiPost("/api/monitor/webhook/test", {});
      if (res?.webhook) applyMonitorWebhookData(res.webhook);
      if (res?.sent) {
        sfx()?.playSuccess();
        setMonitorWebhookFeedback(res?.message || "Đã gửi tin thử tới Discord!", "ok");
      } else {
        setMonitorWebhookFeedback(
          res?.message || "Gửi thử tới Discord thất bại — hãy kiểm tra lại link.",
          "err"
        );
      }
    } catch (err) {
      if (err?.data?.webhook) {
        applyMonitorWebhookData(err.data.webhook);
      } else if (err?.status === 400) {
        loadMonitorWebhookStatus({ silent: true, preserveMessage: true });
      }
      const waitS = Number(err?.retryAfter || err?.data?.retry_after_s || 0);
      const msg =
        err?.message ||
        (err?.status === 429 && waitS > 0
          ? `Vui lòng đợi ${Math.ceil(waitS)}s trước khi gửi thử lại.`
          : "Không thể gửi tin thử lúc này.");
      setMonitorWebhookFeedback(msg, "err");
    } finally {
      monitorState.webhook.busy = false;
      if (btnTest) btnTest.textContent = "Thử";
      renderMonitorWebhookUi({ preserveMessage: true });
    }
  }

  async function removeMonitorWebhook() {
    if (monitorState.webhook.busy) return;
    const btnRemove = $("btnRemoveMonitorWebhook");
    const inp = $("inpMonitorWebhookUrl");
    monitorState.webhook.busy = true;
    if (btnRemove) btnRemove.textContent = "Đang tắt...";
    renderMonitorWebhookUi({ preserveMessage: true });

    try {
      const res = await apiPost("/api/monitor/webhook/remove", {});
      applyMonitorWebhookData(
        res?.webhook || {
          configured: false,
          masked: "",
          notify_on: "green",
          expires_at: null,
          last_sent_at: null,
          send_count: 0,
        }
      );
      if (inp) inp.value = "";
      sfx()?.playTap();
      setMonitorWebhookFeedback(res?.message || "Đã tắt báo Discord.", "");
    } catch (err) {
      setMonitorWebhookFeedback(err?.message || "Không thể tắt webhook lúc này.", "err");
    } finally {
      monitorState.webhook.busy = false;
      if (btnRemove) btnRemove.textContent = "Tắt";
      renderMonitorWebhookUi({ preserveMessage: true });
    }
  }

  $("btnToggleMonitorWebhook")?.addEventListener("click", () => {
    const body = $("monitorWebhookBody");
    if (!body) return;
    const willExpand = body.hidden;
    setMonitorWebhookExpanded(willExpand);
    sfx()?.playTap();
    if (willExpand && !monitorState.webhook.loaded) {
      loadMonitorWebhookStatus({ silent: true });
    }
  });

  $("btnSaveMonitorWebhook")?.addEventListener("click", () => {
    submitMonitorWebhook();
  });

  $("inpMonitorWebhookUrl")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submitMonitorWebhook();
    }
  });

  $("btnTestMonitorWebhook")?.addEventListener("click", () => {
    testMonitorWebhook();
  });

  $("btnRemoveMonitorWebhook")?.addEventListener("click", () => {
    removeMonitorWebhook();
  });

  // Wire Monitor Popover & Controls
  monitorState.alertEnabled = loadMonitorAlertPref();
  if ($("monitorAlertToggle")) {
    $("monitorAlertToggle").checked = monitorState.alertEnabled;
    $("monitorAlertToggle").addEventListener("change", (e) => {
      const on = Boolean(e.currentTarget.checked);
      monitorState.alertEnabled = on;
      saveMonitorAlertPref(on);
      if (on && typeof Notification === "function" && Notification.permission === "default") {
        Notification.requestPermission().catch(() => {});
      }
      showToast(
        on ? "Đã bật báo chuông khi cổng MyBK hồi phục" : "Đã tắt báo chuông theo dõi MyBK"
      );
    });
  }

  $("btnMybkHealthPill")?.addEventListener("click", () => {
    const pop = $("mybkMonitorPopover");
    if (!pop) return;
    const willOpen = pop.hidden;
    if (willOpen) {
      closeThemePopover(false);
      closeUpdatesPopover();
      closeInlineHelpPopover();
    }
    pop.hidden = !willOpen;
    $("btnMybkHealthPill")?.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) {
      sfx()?.playTap();
      syncMonitorCheckButtonUi();
      loadMonitorWebhookStatus({ silent: true });
    }
  });

  $("btnCloseMonitorPop")?.addEventListener("click", () => {
    if ($("mybkMonitorPopover")) $("mybkMonitorPopover").hidden = true;
    $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
  });

  $("btnMonitorCheckNow")?.addEventListener("click", async () => {
    const btn = $("btnMonitorCheckNow");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Đang đo...";
    }
    try {
      const res = await apiPost("/api/monitor/check-now", {});
      if (res?.monitor) applyMonitorSnapshot(res.monitor);
      if (res && res.accepted === false && Number(res.retry_after_s) > 0) {
        startMonitorCooldownTicker(Number(res.retry_after_s));
        showToast(`Vui lòng đợi ${Math.ceil(Number(res.retry_after_s))}s trước khi kiểm tra lại`, "info");
      } else {
        sfx()?.playTap();
      }
    } catch (err) {
      showToast(`Không thể kiểm tra ngay: ${err?.message || "Lỗi kết nối"}`, "error");
      syncMonitorCheckButtonUi();
    }
  });

  function runPostBootTasks() {
    if (state.hasWorkspace && getCustomBusySlotsPayload().length > 0) {
      runSolve();
    }
    if (errRecovery.initialShareCode && !errRecovery.initialShareHandled) {
      errRecovery.initialShareHandled = true;
      openShareModal("import", {
        prefillCode: errRecovery.initialShareCode,
        autoDecode: true,
        fromHash: true,
      });
    }
  }

  function wireErrorRecoveryControls() {
    $("btnConnectionRetry")?.addEventListener("click", () => {
      if (errRecovery.connState === "session_stale") {
        window.location.reload();
        return;
      }
      if (errRecovery.connState === "storage_corrupt") {
        openCorruptStorageDialog();
        return;
      }
      probeServerHealth({ manual: true });
    });

    $("btnConnectionDismiss")?.addEventListener("click", () => {
      hideConnectionBar();
    });

    $("btnAppErrorRetry")?.addEventListener("click", () => {
      probeServerHealth({ manual: true });
    });

    $("btnAppErrorReload")?.addEventListener("click", () => {
      window.location.reload();
    });

    $("btnAppErrorResetStorage")?.addEventListener("click", () => {
      openStorageResetConfirm();
    });

    $("btnAppErrorResetKeep")?.addEventListener("click", () => {
      hideStorageResetConfirm(true);
    });

    $("btnAppErrorResetConfirm")?.addEventListener("click", () => {
      executeScopedStorageReset();
    });

    $("btnAppErrorDismiss")?.addEventListener("click", () => {
      if (errRecovery.overlayDismissible) {
        hideAppErrorOverlay(true);
      }
    });

    window.addEventListener("offline", () => {
      stopHealthReconnectLoop();
      reportConnectionLost({ reason: "offline" });
    });

    window.addEventListener("online", () => {
      if (errRecovery.connectionLost || errRecovery.bootFailed) {
        probeServerHealth({ manual: true });
      }
    });

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        if (errRecovery.healthReconnectTimer) {
          clearTimeout(errRecovery.healthReconnectTimer);
          errRecovery.healthReconnectTimer = null;
        }
        return;
      }
      if ((errRecovery.connectionLost || errRecovery.bootFailed) && navigator.onLine !== false) {
        probeServerHealth({ manual: false });
      }
    });

    window.addEventListener("beforeunload", () => {
      stopHealthReconnectLoop();
      if (errRecovery.recoveredHideTimer) {
        clearTimeout(errRecovery.recoveredHideTimer);
        errRecovery.recoveredHideTimer = null;
      }
    });

    window.addEventListener("error", (ev) => {
      if (isBenignGlobalError(ev?.message, ev?.filename, ev?.error)) return;
      const detail = String(ev?.error?.message || ev?.message || "").trim();
      showRuntimeCrashOverlay(
        "Giao diện BK Plan vừa gặp lỗi đột ngột",
        "Một thao tác trên trình duyệt bị gián đoạn ngoài dự kiến. Dữ liệu thời khóa biểu đã lưu vẫn an toàn — bạn có thể đóng thông báo này hoặc tải lại trang.",
        detail
      );
    });

    window.addEventListener("unhandledrejection", (ev) => {
      const reason = ev?.reason;
      const msg = typeof reason === "string" ? reason : String(reason?.message || "");
      if (isBenignGlobalError(msg, "", reason)) return;
      if (reason?.isNetworkError) {
        reportConnectionLost({ reason: navigator.onLine === false ? "offline" : "disconnected" });
        return;
      }
      if (reason?.isSessionStale || reason?.code === "CSRF_INVALID") {
        reportSessionStale(CSRF_RELOAD_MESSAGE);
        return;
      }
      if (reason?.status === 503 && reason?.code !== "QUEUE_FULL") {
        reportConnectionLost({ reason: "maintenance", retryAfter: reason?.retryAfter ?? null });
        return;
      }
      showRuntimeCrashOverlay(
        "Một tác vụ nền của BK Plan vừa gặp sự cố",
        "Yêu cầu đang xử lý bị gián đoạn ngoài dự kiến. Dữ liệu cục bộ vẫn được giữ nguyên — bạn có thể đóng thông báo hoặc tải lại trang.",
        msg
      );
    });
  }

  wireErrorRecoveryControls();
  window.__BKPLAN_APP_READY__ = true;

  // Read-only storage integrity check at boot (never auto-deletes user data)
  const initialCorruptKeys = inspectCorruptStorageKeys();
  errRecovery.corruptStorageKeys = initialCorruptKeys;


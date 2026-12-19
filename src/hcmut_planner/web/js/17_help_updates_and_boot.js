  /* ========================================================================
     Tier-2 Reusable Inline Help Popover (#inlineHelpPopover)
     ======================================================================== */

  let activeInlineHelpTrigger = null;

  function resolveInlineHelpSpec(triggerEl) {
    const key = String(triggerEl?.dataset?.helpKey || "").trim();
    if (key === "gpa_credits" || key === "gpaCredits") {
      const p = computeGpaProjection();
      const cur = p.cur || {};
      const recon = p.recon || {};
      const earned = recon.earned_tctl ?? cur.earned_credits ?? p.baseGpaCredits;
      const reqTotal = Number(recon.total_required || 0);
      const exempt = Number(recon.exempt_credits ?? cur.exempt_credits ?? 0);
      const nonGpa = Number(recon.non_gpa_excluded_credits || 0);
      const outside = Number(recon.outside_ctdt_credits || 0);
      const lines = [
        `TC GPA (${p.baseGpaCredits} TC) có thể khác TCTL (${earned}${reqTotal > 0 ? `/${reqTotal}` : ""} TC)${exempt + nonGpa > 0 ? ` do ${exempt + nonGpa} TC miễn (MT/DT) hoặc không tính GPA (GDTC/GDQP/0 TC)` : " vì môn miễn, môn 0 TC và nhóm K (GDTC/GDQP) không tính vào điểm trung bình"}.`,
      ];
      if (outside > 0) {
        lines.push(`Có ${outside} TC ngoài CTĐT hiện đối chiếu — kiểm tra trong mục Đối chiếu bảng điểm hoặc bấm Đổi CTĐT nếu chọn nhầm khóa.`);
      }
      if (cur.mybk_gpa_4 != null && Number.isFinite(Number(cur.mybk_gpa_4))) {
        lines.push(
          `MyBK làm tròn GPA 1 chữ số thập phân (${Number(cur.mybk_gpa_4).toFixed(1)}), còn BK Plan giữ 2 chữ số (${p.curGpa4.toFixed(2)}) để mô phỏng chính xác.`
        );
      }
      return {
        title: "Đối chiếu CTĐT, TC GPA & Làm tròn MyBK",
        lines,
        anchor: "gpa",
      };
    }

    const STATIC_HELP = {
      tctd_advisor: {
        title: "Kiểm toán & Gợi ý Tự chọn tự do (TCTD)",
        lines: [
          "Tự động cộng cả môn TCTD ngoài CTĐT đã đạt trong bảng điểm lẫn tín chỉ học vượt Tự chọn chuyên ngành (tràn sang TCTD).",
          "Xếp hạng gợi ý theo QĐ 2928 + cập nhật HK251 (đặc cách IM1021, GE1013; loại EN1003, IM3051), bậc TCTL (3xxx/4xxx) và cặp trùng nội dung.",
          "Nhãn độ nhẹ/hình thức thi là tham khảo cộng đồng — luôn kiểm tra danh sách loại trừ BKeL và hỏi CVHT trước khi đăng ký.",
        ],
        anchor: "planner-modes",
      },
      calendar_custom_block: {
        title: "Thêm khối & Chèn môn nhanh",
        lines: [
          "Chuột phải, kéo chọn hoặc nhấn giữ ô trống trên lưới tuần để thêm khối tự tạo, đánh dấu giờ bận, hoặc xem môn ĐKMH học đúng giờ đó.",
        ],
        anchor: "bkalendar",
      },
      roadmap_critical: {
        title: "Môn tiên quyết trọng yếu",
        lines: [
          "Các học phần mở khóa nhiều môn kỳ sau nhất theo chuỗi tiên quyết (TQ/HT). Ưu tiên học sớm để tránh trễ tiến độ ra trường.",
        ],
        anchor: "rubric",
      },
      zero_credit_filter: {
        title: "Chế độ xếp môn 0 TC bắt buộc",
        lines: [
          "Tự động: ưu tiên môn 0 TC bắt buộc chưa đủ định mức (GDTC, GDQP, CNTN D.3, Tiếng Nhật, KN bổ trợ K25+, KN OISP K≤24) với giới hạn an toàn từng nhóm và tự ẩn nhóm đã xong.",
          "Ưu tiên gom: kéo thêm nhóm 0 TC chưa đủ vào lịch nếu còn khung giờ trống; Chỉ khi ghim / Ẩn 0 TC giúp giữ lịch gọn chỉ gồm môn tính TC.",
          "Môn 0 TC và Anh văn cơ bản (LA0017/LA0019) không tính vào GPA và không tính vào sàn tối thiểu 11 TC/học kỳ chính.",
        ],
        anchor: "planner-modes",
      },
      roadmap_zero_credit: {
        title: "Môn 0 TC & Chuẩn theo hệ đào tạo",
        lines: [
          "Theo dõi nhóm môn 0 TC theo đúng hệ (CQ/CNTN/CTTA/CTTT/ĐHNB/CTQT/PFIEV) và khóa (K≤24 vs K25+): GDTC (CC/L), GDQP, CNTN D.3, 34 mã Tiếng Nhật + SP1043, SK1001–SK4003 và SP1041 + 1/9 KNXH.",
          "Nhãn '✓ MyBK' là trạng thái đọc trực tiếp từ bảng điểm/CTĐT; nhãn 'Tự tick' lưu cục bộ trên trình duyệt để bạn tự theo dõi mốc ngoài bảng điểm (CTXH, CNTTCB, MOS Excel, chuẩn ngoại ngữ, LMS An toàn PTN).",
        ],
        anchor: "rubric",
      },
      max_d1_edits: {
        title: "Số lớp Đợt 1 được đổi tối đa",
        lines: [
          "Giới hạn số môn bạn đã đăng ký ở Đợt 1 mà bộ xếp lịch được phép đề xuất đổi nhóm để né trùng giờ hoặc tối ưu lịch.",
        ],
        anchor: "planner-modes",
      },
      min_gap: {
        title: "Tiết nghỉ khi chuyển cơ sở",
        lines: [
          "Số tiết trống tối thiểu giữa hai buổi học ở CS1 (Lý Thường Kiệt) và CS2 (Dĩ An) trong cùng một ngày để kịp di chuyển.",
        ],
        anchor: "planner-modes",
      },
      assume_passed: {
        title: "Tính đậu môn đang học kỳ này",
        lines: [
          "Cộng trước tín chỉ các môn đang học kỳ hiện tại để ước lượng TCTL và mở khóa sớm môn năm 3/4 cùng môn tiên quyết.",
        ],
        anchor: "planner-modes",
      },
      strict_rules: {
        title: "Chuẩn quy chế Bách Khoa",
        lines: [
          "Kiểm tra cổng TCTL (năm 3/4, ĐATN), thứ tự môn Chính trị, học trước/song hành và đúng nhóm Tiếng Nhật ĐHNB (KHMT: A01–A02; ngành khác: A03–A04).",
        ],
        anchor: "planner-modes",
      },
      bkal_color: {
        title: "Phạm vi chế độ màu lịch",
        lines: [
          "Bảy sắc / Tối giản áp dụng khi đẩy trực tiếp vào Google Calendar. File .ics dùng màu mặc định của ứng dụng lịch khi bạn nhập vào.",
        ],
        anchor: "bkalendar",
      },
    };

    if (key && STATIC_HELP[key]) {
      return STATIC_HELP[key];
    }

    const title = String(triggerEl?.dataset?.helpTitle || "Giải thích").trim();
    const rawBody = String(triggerEl?.dataset?.helpBody || "").trim();
    const anchor = String(triggerEl?.dataset?.helpAnchor || "").trim();
    const lines = rawBody
      ? rawBody
          .split(/\n+/)
          .map((s) => s.trim())
          .filter(Boolean)
      : [];
    return { title, lines, anchor };
  }

  function closeInlineHelpPopover(restoreFocus = false) {
    const pop = $("inlineHelpPopover");
    if (pop) pop.hidden = true;
    const prev = activeInlineHelpTrigger;
    activeInlineHelpTrigger = null;
    if (prev) {
      prev.setAttribute("aria-expanded", "false");
      if (restoreFocus && typeof prev.focus === "function") {
        prev.focus();
      }
    }
  }

  function positionInlineHelpPopover(pop, triggerEl) {
    if (!pop || !triggerEl) return;
    const rect = triggerEl.getBoundingClientRect();
    const vw = window.innerWidth || document.documentElement.clientWidth || 1024;
    const vh = window.innerHeight || document.documentElement.clientHeight || 768;
    const margin = 12;
    const gap = 8;

    pop.style.position = "fixed";
    pop.style.left = `${margin}px`;
    pop.style.top = `${margin}px`;
    const estAbove = rect.bottom + gap + 140 > vh - margin && rect.top - gap - 140 >= margin;
    pop.dataset.placement = estAbove ? "top" : "bottom";
    pop.hidden = false;

    const popW = pop.offsetWidth || 280;
    const popH = pop.offsetHeight || 120;

    let left = rect.left + rect.width / 2 - popW / 2;
    left = Math.max(margin, Math.min(vw - popW - margin, left));

    let placedAbove = false;
    let top = rect.bottom + gap;
    if (top + popH > vh - margin && rect.top - gap - popH >= margin) {
      top = rect.top - gap - popH;
      placedAbove = true;
    } else {
      top = Math.max(margin, Math.min(vh - popH - margin, top));
    }

    const triggerCenterX = rect.left + rect.width / 2;
    const originX = Math.max(12, Math.min(popW - 12, Math.round(triggerCenterX - left)));
    pop.style.setProperty("--transform-origin", `${originX}px ${placedAbove ? "100%" : "0%"}`);
    pop.dataset.placement = placedAbove ? "top" : "bottom";
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  let inlineHelpOpenedAt = 0;
  let inlineHelpScrollOrigin = { winY: 0, stageTop: 0, drawerTop: 0 };

  function snapshotInlineHelpScroll() {
    const stage = $("stageScroll");
    const drawerBody = document.querySelector("#settingsDrawer .drawer-body");
    return {
      winY: window.scrollY || window.pageYOffset || 0,
      stageTop: stage ? stage.scrollTop : 0,
      drawerTop: drawerBody ? drawerBody.scrollTop : 0,
    };
  }

  function handleInlineHelpScroll() {
    const pop = $("inlineHelpPopover");
    if (!pop || pop.hidden) return;
    const now = typeof performance !== "undefined" ? performance.now() : Date.now();
    if (now - inlineHelpOpenedAt < 180) {
      if (activeInlineHelpTrigger && document.body.contains(activeInlineHelpTrigger)) {
        positionInlineHelpPopover(pop, activeInlineHelpTrigger);
      }
      return;
    }
    const cur = snapshotInlineHelpScroll();
    const maxDelta = Math.max(
      Math.abs(cur.winY - inlineHelpScrollOrigin.winY),
      Math.abs(cur.stageTop - inlineHelpScrollOrigin.stageTop),
      Math.abs(cur.drawerTop - inlineHelpScrollOrigin.drawerTop)
    );
    if (maxDelta <= 12) {
      if (activeInlineHelpTrigger && document.body.contains(activeInlineHelpTrigger)) {
        positionInlineHelpPopover(pop, activeInlineHelpTrigger);
      }
      return;
    }
    closeInlineHelpPopover();
  }

  function toggleInlineHelpForTrigger(triggerEl) {
    const pop = $("inlineHelpPopover");
    if (!pop || !triggerEl) return;
    if (!pop.hidden && activeInlineHelpTrigger === triggerEl) {
      closeInlineHelpPopover();
      return;
    }
    if (activeInlineHelpTrigger && activeInlineHelpTrigger !== triggerEl) {
      activeInlineHelpTrigger.setAttribute("aria-expanded", "false");
    }

    const spec = resolveInlineHelpSpec(triggerEl);
    if ($("inlineHelpTitle")) {
      $("inlineHelpTitle").textContent = spec.title || "Giải thích";
    }
    if ($("inlineHelpBody")) {
      $("inlineHelpBody").innerHTML = (spec.lines || [])
        .map((line) => `<p>${escapeHtml(line)}</p>`)
        .join("");
    }
    if ($("inlineHelpMore")) {
      const anchor = spec.anchor ? `#${spec.anchor.replace(/^#/, "")}` : "";
      $("inlineHelpMore").href = `/docs${anchor}`;
      $("inlineHelpMore").hidden = false;
    }

    activeInlineHelpTrigger = triggerEl;
    inlineHelpOpenedAt = typeof performance !== "undefined" ? performance.now() : Date.now();
    inlineHelpScrollOrigin = snapshotInlineHelpScroll();
    triggerEl.setAttribute("aria-expanded", "true");
    positionInlineHelpPopover(pop, triggerEl);
    sfx()?.playPop("in");
  }

  $("btnCloseInlineHelp")?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeInlineHelpPopover(true);
  });

  window.addEventListener(
    "resize",
    () => {
      if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
        if (activeInlineHelpTrigger && document.body.contains(activeInlineHelpTrigger)) {
          positionInlineHelpPopover($("inlineHelpPopover"), activeInlineHelpTrigger);
        } else {
          closeInlineHelpPopover();
        }
      }
    },
    { passive: true }
  );

  window.addEventListener("scroll", handleInlineHelpScroll, { passive: true });
  $("stageScroll")?.addEventListener("scroll", handleInlineHelpScroll, { passive: true });
  document.querySelector("#settingsDrawer .drawer-body")?.addEventListener(
    "scroll",
    handleInlineHelpScroll,
    { passive: true }
  );

  /* ========================================================================
     P2: 24h Deploy Update Banners (Landing + Workspace) & Topbar Popover
     ======================================================================== */

  const UPDATES_DISMISSED_KEY = "bkplan_dismissed_updates_v1";

  function readDismissedUpdateIds() {
    try {
      const raw = localStorage.getItem(UPDATES_DISMISSED_KEY);
      if (!raw) return new Set();
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed)
        ? new Set(parsed.map((x) => String(x || "").trim()).filter(Boolean))
        : new Set();
    } catch {
      return new Set();
    }
  }

  function addDismissedUpdateIds(ids) {
    const next = readDismissedUpdateIds();
    for (const id of ids || []) {
      const s = String(id || "").trim();
      if (s) next.add(s);
    }
    try {
      const capped = Array.from(next).slice(-60);
      localStorage.setItem(UPDATES_DISMISSED_KEY, JSON.stringify(capped));
    } catch {
      // Ignore storage errors.
    }
  }

  function formatRelativeUpdateTimeVi(isoStr, serverTimeIso = "") {
    const ts = Date.parse(String(isoStr || ""));
    if (!Number.isFinite(ts)) return "Mới";
    const refParsed = Date.parse(String(serverTimeIso || ""));
    const nowMs = Number.isFinite(refParsed) ? refParsed : Date.now();
    const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
    if (diffSec < 90) return "Vừa xong";
    if (diffSec < 3600) return `${Math.max(1, Math.floor(diffSec / 60))}p trước`;
    if (diffSec < 86400) return `${Math.max(1, Math.floor(diffSec / 3600))}g trước`;
    return `${Math.max(1, Math.floor(diffSec / 86400))} ngày trước`;
  }

  function closeUpdatesPopover(restoreFocus = false) {
    if ($("updatesPopover")) $("updatesPopover").hidden = true;
    $("btnUpdatesPopover")?.setAttribute("aria-expanded", "false");
    if (restoreFocus === true && $("btnUpdatesPopover")) {
      $("btnUpdatesPopover").focus();
    }
  }

  function renderUpdatesUi() {
    const data = state.updatesData;
    const recent = Array.isArray(data?.recent) ? data.recent : [];
    const serverTime = String(data?.serverTime || "");
    const dismissed = readDismissedUpdateIds();
    const undismissed = recent.filter((item) => item && item.id && !dismissed.has(String(item.id)));

    // 1. Landing Stack (latest row + expandable extras)
    const landingBar = $("landingUpdatesBar");
    if (landingBar) {
      if (!undismissed.length) {
        landingBar.hidden = true;
        landingBar.innerHTML = "";
      } else {
        const buildRow = (entry, compact = false) => {
          const rel = formatRelativeUpdateTimeVi(entry.deployed_at, serverTime);
          const tmBtn = entry.updates_tm_script
            ? `<a class="update-tm-btn" href="/static/bkplan-dkmh-highlighter.user.js" target="_blank" rel="noopener noreferrer">Cập nhật trợ lý</a>`
            : "";
          return `
            <div class="update-banner-row${compact ? " is-compact" : ""}" data-update-id="${escapeHtml(entry.id)}">
              <span class="update-time-pill num">${escapeHtml(rel)}</span>
              <span class="update-banner-text">${escapeHtml(entry.title || "Cập nhật mới")}</span>
              <div class="update-banner-actions">
                ${tmBtn}
                <a class="update-detail-link" href="/docs#changelog" target="_blank" rel="noopener noreferrer">Chi tiết ↗</a>
                <button type="button" class="update-dismiss-btn" data-dismiss-update="${escapeHtml(entry.id)}" aria-label="Ẩn thông báo cập nhật" title="Ẩn thông báo">×</button>
              </div>
            </div>`;
        };
        const latest = undismissed[0];
        const extra = undismissed.slice(1);
        const extraHtml = extra.length
          ? `<div class="updates-stack-extra" id="landingUpdatesExtra" hidden>${extra.map((entry) => buildRow(entry)).join("")}</div>
             <button type="button" class="updates-more-btn" id="btnLandingUpdatesMore" aria-expanded="false">+${extra.length} lần cập nhật khác hôm nay ▾</button>`
          : "";
        landingBar.innerHTML = `${buildRow(latest, true)}${extraHtml}`;
        landingBar.hidden = false;
      }
    }


    // 2. Workspace Topbar Pill + Popover (stays accessible for full 24h window)
    const anchor = $("updatesAnchor");
    const btnUpdates = $("btnUpdatesPopover");
    const lblUpdates = $("updatesBtnLabel");
    const popList = $("updatesPopList");
    if (anchor) {
      if (!recent.length) {
        anchor.hidden = true;
        closeUpdatesPopover();
      } else {
        anchor.hidden = false;
        if (lblUpdates) lblUpdates.textContent = `✨ ${recent.length} mới`;
        btnUpdates?.classList.toggle("has-unread", undismissed.length > 0);
        if (popList) {
          popList.innerHTML = recent
            .map((entry) => {
              const rel = formatRelativeUpdateTimeVi(entry.deployed_at, serverTime);
              const bullets = Array.isArray(entry.bullets) ? entry.bullets.filter(Boolean) : [];
              const bulletsHtml = bullets.length
                ? `<ul class="updates-pop-bullets">${bullets.map((b) => `<li>${escapeHtml(b)}</li>`).join("")}</ul>`
                : "";
              const tmHtml = entry.updates_tm_script
                ? `<div class="updates-pop-item-foot"><a class="update-tm-btn" href="/static/bkplan-dkmh-highlighter.user.js" target="_blank" rel="noopener noreferrer">Cập nhật trợ lý</a></div>`
                : "";
              return `
                <article class="updates-pop-item">
                  <div class="updates-pop-item-head">
                    <span class="update-time-pill num">${escapeHtml(rel)}</span>
                    <strong class="updates-pop-item-title">${escapeHtml(entry.title || "Cập nhật mới")}</strong>
                  </div>
                  ${bulletsHtml}
                  ${tmHtml}
                </article>`;
            })
            .join("");
        }
      }
    }

    // 3. Workspace Single Dismissible Mini-Banner
    const wsBar = $("wsUpdatesBar");
    if (wsBar) {
      if (!undismissed.length) {
        wsBar.hidden = true;
        wsBar.innerHTML = "";
      } else if (undismissed.length === 1) {
        const entry = undismissed[0];
        const rel = formatRelativeUpdateTimeVi(entry.deployed_at, serverTime);
        const tmBtn = entry.updates_tm_script
          ? `<a class="update-tm-btn" href="/static/bkplan-dkmh-highlighter.user.js" target="_blank" rel="noopener noreferrer">Cập nhật trợ lý</a>`
          : "";
        wsBar.innerHTML = `
          <span class="update-time-pill num">${escapeHtml(rel)}</span>
          <span class="update-banner-text">${escapeHtml(entry.title || "Cập nhật mới")}</span>
          <div class="update-banner-actions">
            ${tmBtn}
            <a class="update-detail-link" href="/docs#changelog" target="_blank" rel="noopener noreferrer">Chi tiết ↗</a>
            <button type="button" class="update-dismiss-btn" data-dismiss-ws-updates aria-label="Ẩn thông báo cập nhật" title="Ẩn thông báo">×</button>
          </div>`;
        wsBar.hidden = false;
      } else {
        const latest = undismissed[0];
        const hasTm = undismissed.some((u) => Boolean(u.updates_tm_script));
        const tmBtn = hasTm
          ? `<a class="update-tm-btn" href="/static/bkplan-dkmh-highlighter.user.js" target="_blank" rel="noopener noreferrer">Cập nhật trợ lý</a>`
          : "";
        wsBar.innerHTML = `
          <span class="update-time-pill num">24h</span>
          <span class="update-banner-text">Có ${undismissed.length} cập nhật trong 24h qua — Mới nhất: ${escapeHtml(latest.title || "")}</span>
          <div class="update-banner-actions">
            ${tmBtn}
            <button type="button" class="update-detail-link" data-open-updates-pop>Xem ▾</button>
            <button type="button" class="update-dismiss-btn" data-dismiss-ws-updates aria-label="Ẩn thông báo cập nhật" title="Ẩn thông báo">×</button>
          </div>`;
        wsBar.hidden = false;
      }
    }
  }

  async function loadRecentUpdates() {
    try {
      const resp = await fetch("/api/updates", { credentials: "same-origin" });
      if (!resp.ok) return;
      const data = await resp.json();
      if (!data || typeof data !== "object") return;
      state.updatesData = {
        serverTime: String(data.server_time || ""),
        recent: Array.isArray(data.recent) ? data.recent : [],
        all: Array.isArray(data.all) ? data.all : [],
      };
      renderUpdatesUi();
    } catch {
      // Non-blocking & fail-silent when offline or endpoint unavailable.
    }
  }

  $("landingUpdatesBar")?.addEventListener("click", (e) => {
    const dismissBtn = e.target.closest("[data-dismiss-update]");
    if (dismissBtn) {
      const id = dismissBtn.dataset.dismissUpdate;
      if (id) {
        addDismissedUpdateIds([id]);
        renderUpdatesUi();
        sfx()?.playTap();
      }
      return;
    }
    const moreBtn = e.target.closest("#btnLandingUpdatesMore");
    if (moreBtn) {
      const extraEl = $("landingUpdatesExtra");
      if (!extraEl) return;
      const willOpen = extraEl.hidden;
      extraEl.hidden = !willOpen;
      moreBtn.setAttribute("aria-expanded", String(willOpen));
      const count = extraEl.querySelectorAll(".update-banner-row").length;
      moreBtn.textContent = willOpen
        ? "Thu gọn cập nhật ▴"
        : `+${count} lần cập nhật khác hôm nay ▾`;
      sfx()?.playToggle(willOpen);
    }
  });

  $("wsUpdatesBar")?.addEventListener("click", (e) => {
    if (e.target.closest("[data-dismiss-ws-updates]")) {
      const recent = Array.isArray(state.updatesData?.recent) ? state.updatesData.recent : [];
      addDismissedUpdateIds(recent.map((u) => u?.id).filter(Boolean));
      renderUpdatesUi();
      sfx()?.playTap();
      return;
    }
    if (e.target.closest("[data-open-updates-pop]")) {
      const pop = $("updatesPopover");
      if (pop) {
        const willOpen = pop.hidden;
        if (willOpen) {
          closeThemePopover(false);
          closeInlineHelpPopover();
          if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
            $("mybkMonitorPopover").hidden = true;
            $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
          }
        }
        pop.hidden = !willOpen;
        $("btnUpdatesPopover")?.setAttribute("aria-expanded", String(willOpen));
        sfx()?.playPop(willOpen ? "in" : "out");
      }
    }
  });

  $("btnUpdatesPopover")?.addEventListener("click", () => {
    const pop = $("updatesPopover");
    if (!pop) return;
    const willOpen = pop.hidden;
    if (willOpen) {
      closeThemePopover(false);
      closeInlineHelpPopover();
      if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
        $("mybkMonitorPopover").hidden = true;
        $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
      }
    }
    pop.hidden = !willOpen;
    $("btnUpdatesPopover").setAttribute("aria-expanded", String(willOpen));
    sfx()?.playPop(willOpen ? "in" : "out");
  });

  $("btnCloseUpdates")?.addEventListener("click", () => {
    closeUpdatesPopover();
    $("btnUpdatesPopover")?.focus();
  });

  /* ---- BK Hôm nay: the reader owns article identity, layout and movement. ---- */
  function createCampusReader(modal) {
    const feed = $("campusFeed");
    const list = $("campusIndex");
    const progress = $("campusProgress");
    const latest = $("campusLatest");
    const prev = $("campusPrev");
    const next = $("campusNext");
    const status = $("campusStatus");
    const date = new Intl.DateTimeFormat("vi-VN", {
      day: "2-digit", month: "2-digit", year: "numeric", timeZone: "Asia/Ho_Chi_Minh",
    });
    const clock = new Intl.DateTimeFormat("vi-VN", {
      hour: "2-digit", minute: "2-digit", timeZone: "Asia/Ho_Chi_Minh",
    });
    let items = [];
    let index = -1;
    let checkedAt;

    function indexMarkup(item, i) {
      return `<button type="button" data-story="${i}" tabindex="-1">
        <span>${date.format(item.published_at)} · ${escapeHtml(item.unit)}</span>
        <strong>${escapeHtml(item.title)}</strong>
      </button>`;
    }

    function cardMarkup(item) {
      const [day, month, year] = date.format(item.published_at).split("/");
      return `<article>
        <div class="campus-cover">
          <time datetime="${year}-${month}-${day}"><b>${day}</b><span>Tháng ${month}<br>${year}</span></time>
          <svg viewBox="0 0 360 160" aria-hidden="true"><use href="#campusSkyline"/></svg>
        </div>
        <div class="campus-byline">${escapeHtml(item.unit)}</div>
        <h3>${escapeHtml(item.title)}</h3>
        <p>${escapeHtml(item.summary || "Mở bài gốc để xem nội dung thông báo.")}</p>
      </article>`;
    }

    function select(i) {
      if (i === index || !items[i]) return;
      const previous = list.children[index];
      if (previous) {
        previous.removeAttribute("aria-current");
        previous.tabIndex = -1;
      }
      const active = list.children[i];
      active.setAttribute("aria-current", "true");
      active.tabIndex = 0;
      if (list.contains(document.activeElement)) active.focus({ preventScroll: true });
      if (list.clientHeight) active.scrollIntoView({ block: "nearest", behavior: "instant" });
      progress.style.transform = `scaleX(${(i + 1) / items.length})`;
      index = i;
      if ((i === 0 && document.activeElement === prev) ||
          (i === items.length - 1 && document.activeElement === next)) {
        feed.focus({ preventScroll: true });
      }
      prev.disabled = i === 0;
      next.disabled = i === items.length - 1;
      $("campusCount").textContent = `${i + 1} / ${items.length}`;
      $("campusSource").href = items[i].url;
      if (i === 0) latest.hidden = true;
    }

    function go(i) {
      const card = feed.children[i];
      if (!card) return;
      const smooth = Math.abs(i - index) === 1 && !prefersReducedMotion();
      feed.scrollTo({ top: card.offsetTop, behavior: smooth ? "smooth" : "instant" });
    }

    function render({ checked_at: stamp, partial, items: rows }) {
      const updated = stamp ? `${clock.format(stamp)} · ${date.format(stamp)}` : "";
      status.textContent = partial ? `Một số nguồn chưa cập nhật${updated ? " · " + updated : ""}`
        : updated ? `Cập nhật ${updated}` : "";
      if (!rows.length) {
        $("campusMessage").textContent = partial ? "Chưa tải được tin từ trường."
          : stamp ? "Chưa có thông báo công khai." : "Đang tải thông báo…";
      }
      // A withdrawal can shorten the feed between two server refreshes.
      if (stamp === checkedAt && rows.length === items.length) return;
      checkedAt = stamp;
      replaceArticles(rows);
    }

    function replaceArticles(rows) {
      if (!rows.length) latest.hidden = true;
      else if (items.length && !items.some(n => n.id === rows[0].id)) latest.hidden = false;
      const reading = items[index];
      const offset = reading ? feed.scrollTop - feed.children[index].offsetTop : 0;
      items = rows;
      feed.hidden = list.hidden = $("campusActions").hidden = !items.length;
      $("campusEmpty").hidden = Boolean(items.length);
      const hadListFocus = list.contains(document.activeElement);
      list.innerHTML = items.map(indexMarkup).join("");
      feed.innerHTML = items.map(cardMarkup).join("");
      index = -1;
      if (!items.length) return;
      const keep = reading ? items.findIndex(item => item.id === reading.id) : -1;
      select(Math.max(0, keep));
      if (hadListFocus) list.children[index].focus({ preventScroll: true });
      feed.scrollTop = keep < 0 ? 0 : feed.children[keep].offsetTop + offset;
    }

    function showConnectionError() {
      status.textContent = "Chưa cập nhật được tin";
      $("campusMessage").textContent = "Không kết nối được với BK Plan.";
    }

    list.addEventListener("click", e => {
      const button = e.target.closest("button[data-story]");
      if (button) go(Number(button.dataset.story));
    });
    // Only the sheet header dismisses; a downward swipe in the feed means previous.
    feed.addEventListener("pointerdown", e => e.stopPropagation());
    feed.addEventListener("scroll", () => {
      if (index < 0 || !feed.clientHeight) return;
      const middle = feed.scrollTop + feed.clientHeight / 2;
      let i = index;
      while (i > 0 && feed.children[i].offsetTop > middle) i--;
      while (i + 1 < items.length && feed.children[i + 1].offsetTop <= middle) i++;
      select(i);
    }, { passive: true });
    prev.addEventListener("click", () => go(index - 1));
    next.addEventListener("click", () => go(index + 1));
    latest.addEventListener("click", () => {
      feed.focus();
      go(0);
    });
    modal.addEventListener("keydown", e => {
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        go(index + (e.key === "ArrowDown" ? 1 : -1));
      }
    });
    return { render, showConnectionError };
  }

  function initCampusNews() {
    const modal = $("campusModal");
    const trigger = $("btnCampusNews");
    const reader = createCampusReader(modal);
    let stopPolling;

    function syncVisibility() {
      if (modal.hidden || document.hidden) {
        stopPolling?.();
        stopPolling = null;
      } else if (!stopPolling) {
        stopPolling = pollCampusNews(reader.render, reader.showConnectionError);
      }
    }

    trigger.addEventListener("click", () => {
      reader.render({ checked_at: 0, partial: false, items: [] });
      openModal(modal, trigger, $("btnCloseCampus"));
    });
    $("btnCloseCampus").addEventListener("click", () => closeModal(modal));
    modal.addEventListener("click", e => {
      if (e.target === modal) closeModal(modal);
    });
    // Escape, swipe dismissal and opening a different modal all toggle hidden.
    new MutationObserver(syncVisibility).observe(modal, { attributeFilter: ["hidden"] });
    document.addEventListener("visibilitychange", syncVisibility);
  }

  /* ========================================================================
     Group B UX Managers:
     1) Roadmap TCTL Tick <-> Pill Bidirectional Hover/Focus Linking
     2) Shared Fast Skip-Delay Tooltip (350ms initial, 0ms within 400ms)
     3) Direct-Manipulation Pointer Events Swipe-to-Dismiss for Mobile Sheets
     ======================================================================== */

  let fastTooltipPruneFn = null;

  function pruneDisconnectedFastTooltip() {
    if (typeof fastTooltipPruneFn === "function") {
      fastTooltipPruneFn();
    }
  }

  function initRoadmapTctlGateLinking() {
    const gatesRoot = $("roadmapTctlGates");
    if (!gatesRoot || gatesRoot.dataset.tctlLinked === "1") return;
    gatesRoot.dataset.tctlLinked = "1";

    const getPinnedIdx = () => {
      const raw = gatesRoot.dataset.pinnedGateIdx;
      return raw != null && raw !== "" ? String(raw) : null;
    };

    const setPinnedIdx = (idxStr) => {
      gatesRoot.dataset.pinnedGateIdx = idxStr != null && idxStr !== "" ? String(idxStr) : "";
    };

    const setLinkedIdx = (idxStr) => {
      const ticksWrap = gatesRoot.querySelector(".rm-overall-ticks");
      const active = idxStr != null && idxStr !== "" ? String(idxStr) : null;
      const pinned = getPinnedIdx();
      if (ticksWrap) ticksWrap.classList.toggle("has-linked-gate", active !== null);
      gatesRoot.querySelectorAll("[data-tctl-gate-idx]").forEach((el) => {
        const matchActive = active !== null && el.dataset.tctlGateIdx === active;
        const matchPinned = pinned !== null && el.dataset.tctlGateIdx === pinned;
        el.classList.toggle("is-gate-linked", matchActive);
        if (el.hasAttribute("aria-pressed")) {
          el.setAttribute("aria-pressed", String(matchPinned));
        }
      });
    };

    const togglePinForHit = (hit) => {
      if (!hit) return;
      const idx = hit.dataset.tctlGateIdx;
      const next = getPinnedIdx() === idx ? null : idx;
      setPinnedIdx(next);
      setLinkedIdx(next);
      sfx()?.playTap();
    };

    gatesRoot.addEventListener("pointerover", (e) => {
      if (e.pointerType === "touch") return;
      const hit = e.target?.closest?.("[data-tctl-gate-idx]");
      if (hit) setLinkedIdx(hit.dataset.tctlGateIdx);
    });
    gatesRoot.addEventListener("pointerout", (e) => {
      if (e.pointerType === "touch") return;
      const from = e.target?.closest?.("[data-tctl-gate-idx]");
      if (!from) return;
      const to = e.relatedTarget?.closest?.("[data-tctl-gate-idx]");
      if (!to || !gatesRoot.contains(to)) {
        setLinkedIdx(getPinnedIdx());
      }
    });
    gatesRoot.addEventListener("focusin", (e) => {
      const hit = e.target?.closest?.("[data-tctl-gate-idx]");
      if (hit) setLinkedIdx(hit.dataset.tctlGateIdx);
    });
    gatesRoot.addEventListener("focusout", (e) => {
      const to = e.relatedTarget?.closest?.("[data-tctl-gate-idx]");
      if (!to || !gatesRoot.contains(to)) {
        setPinnedIdx(null);
        setLinkedIdx(null);
      }
    });
    gatesRoot.addEventListener("click", (e) => {
      const hit = e.target?.closest?.("[data-tctl-gate-idx]");
      if (!hit) return;
      togglePinForHit(hit);
    });
    gatesRoot.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const hit = e.target?.closest?.(".roadmap-gate-pill[data-tctl-gate-idx]");
      if (!hit) return;
      e.preventDefault();
      togglePinForHit(hit);
    });
  }

  function initFastTooltipManager() {
    const tipEl = $("bkFastTooltip");
    if (!tipEl || tipEl.dataset.wired === "1") return;
    tipEl.dataset.wired = "1";

    const OPEN_DELAY_MS = 350;
    const SKIP_WINDOW_MS = 400;

    let activeTarget = null;
    let openTimer = null;
    let warmUntil = 0;
    let isVisible = false;

    const stashNativeTitle = (el) => {
      if (!el || !el.hasAttribute) return "";
      const liveTitle = el.getAttribute("title");
      if (liveTitle != null && liveTitle.trim()) {
        el.dataset.bkTitle = liveTitle;
        el.removeAttribute("title");
        return liveTitle.trim();
      }
      if (el.dataset?.bkTitle) return el.dataset.bkTitle.trim();
      if (el.dataset?.tooltip) return el.dataset.tooltip.trim();
      return "";
    };

    const restoreNativeTitle = (el) => {
      if (!el || !el.dataset || el.dataset.bkTitle === undefined) return;
      if (!el.hasAttribute("title")) {
        el.setAttribute("title", el.dataset.bkTitle);
      }
      delete el.dataset.bkTitle;
    };

    const attachDescribedBy = (el) => {
      if (!el || !el.getAttribute) return;
      const cur = (el.getAttribute("aria-describedby") || "").trim();
      const parts = cur ? cur.split(/\s+/).filter(Boolean) : [];
      if (!parts.includes("bkFastTooltip")) {
        parts.push("bkFastTooltip");
        el.setAttribute("aria-describedby", parts.join(" "));
        el.dataset.bkTipDescribed = "1";
      }
    };

    const detachDescribedBy = (el) => {
      if (!el || !el.dataset || el.dataset.bkTipDescribed !== "1") return;
      const cur = (el.getAttribute("aria-describedby") || "").trim();
      const next = cur
        .split(/\s+/)
        .filter((tok) => tok && tok !== "bkFastTooltip")
        .join(" ");
      if (next) el.setAttribute("aria-describedby", next);
      else el.removeAttribute("aria-describedby");
      delete el.dataset.bkTipDescribed;
    };

    const findTarget = (node) => {
      if (!node || typeof node.closest !== "function") return null;
      if (node.closest("#bkFastTooltip")) return null;
      const el = node.closest("[data-tooltip], [data-bk-title], [title]");
      if (!el || el.hasAttribute("data-no-fast-tooltip")) return null;
      const tag = (el.tagName || "").toLowerCase();
      if (tag === "svg" || tag === "title" || tag === "html" || tag === "body") return null;
      const txt = (
        el.getAttribute("title") ||
        el.dataset?.bkTitle ||
        el.dataset?.tooltip ||
        ""
      ).trim();
      return txt ? el : null;
    };

    const positionTooltip = (el) => {
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) return false;
      const vw = window.innerWidth || document.documentElement.clientWidth || 1024;
      const vh = window.innerHeight || document.documentElement.clientHeight || 768;
      const margin = 10;
      const gap = 8;

      const estPlacement = rect.top - gap - 32 < margin && rect.bottom + gap + 32 <= vh - margin ? "bottom" : "top";
      tipEl.dataset.placement = estPlacement;
      tipEl.style.left = `${margin}px`;
      tipEl.style.top = `${margin}px`;
      tipEl.hidden = false;

      const tipW = tipEl.offsetWidth || 160;
      const tipH = tipEl.offsetHeight || 28;
      let left = rect.left + rect.width / 2 - tipW / 2;
      left = Math.max(margin, Math.min(vw - tipW - margin, left));

      let placement = "top";
      let top = rect.top - gap - tipH;
      if (top < margin && rect.bottom + gap + tipH <= vh - margin) {
        top = rect.bottom + gap;
        placement = "bottom";
      } else {
        top = Math.max(margin, Math.min(vh - tipH - margin, top));
      }

      const centerX = rect.left + rect.width / 2;
      const originX = Math.max(10, Math.min(tipW - 10, Math.round(centerX - left)));
      tipEl.style.setProperty("--transform-origin", `${originX}px ${placement === "top" ? "100%" : "0%"}`);
      tipEl.dataset.placement = placement;
      tipEl.style.left = `${Math.round(left)}px`;
      tipEl.style.top = `${Math.round(top)}px`;
      return true;
    };

    const showTooltip = (el, instant) => {
      if (!el || !el.isConnected) {
        hideTooltip(false);
        return;
      }
      const text = stashNativeTitle(el);
      if (!text) {
        hideTooltip(false);
        return;
      }
      tipEl.textContent = text;
      if (instant) {
        tipEl.dataset.instant = "true";
      } else {
        delete tipEl.dataset.instant;
      }
      if (!positionTooltip(el)) {
        tipEl.hidden = true;
        return;
      }
      attachDescribedBy(el);
      isVisible = true;
    };

    const hideTooltip = (keepWarm = true) => {
      if (openTimer) {
        clearTimeout(openTimer);
        openTimer = null;
      }
      if (isVisible) {
        if (keepWarm) warmUntil = performance.now() + SKIP_WINDOW_MS;
        else warmUntil = 0;
        delete tipEl.dataset.instant;
        tipEl.hidden = true;
        isVisible = false;
      }
      if (activeTarget) {
        detachDescribedBy(activeTarget);
        restoreNativeTitle(activeTarget);
        activeTarget = null;
      }
    };

    fastTooltipPruneFn = () => {
      if (activeTarget && !activeTarget.isConnected) {
        hideTooltip(false);
      }
    };

    const enterTarget = (el) => {
      if (!el) return;
      if (el === activeTarget) {
        if (isVisible) {
          const text = stashNativeTitle(el);
          if (text && tipEl.textContent !== text) {
            tipEl.textContent = text;
            positionTooltip(el);
          }
          return;
        }
        if (openTimer !== null) {
          // Moving across child nodes (<svg>, <span>) inside the same trigger must not reset the 350ms timer.
          stashNativeTitle(el);
          return;
        }
      }
      if (openTimer) {
        clearTimeout(openTimer);
        openTimer = null;
      }
      const wasVisible = isVisible;
      if (activeTarget && activeTarget !== el) {
        detachDescribedBy(activeTarget);
        restoreNativeTitle(activeTarget);
      }
      activeTarget = el;
      stashNativeTitle(el);

      const isInstant = wasVisible || performance.now() <= warmUntil;
      if (isInstant) {
        showTooltip(el, true);
      } else {
        openTimer = setTimeout(() => {
          openTimer = null;
          if (activeTarget === el) {
            showTooltip(el, false);
          }
        }, OPEN_DELAY_MS);
      }
    };

    document.addEventListener(
      "pointerover",
      (e) => {
        if (e.pointerType === "touch") return;
        const hit = findTarget(e.target);
        if (hit) enterTarget(hit);
        else if (activeTarget) hideTooltip(true);
      },
      true
    );

    document.addEventListener(
      "pointermove",
      (e) => {
        if (e.pointerType === "touch" || !activeTarget) return;
        if (!activeTarget.isConnected) {
          hideTooltip(false);
        }
      },
      { capture: true, passive: true }
    );

    document.addEventListener(
      "pointerout",
      (e) => {
        if (e.pointerType === "touch" || !activeTarget) return;
        if (!activeTarget.isConnected) {
          hideTooltip(false);
          return;
        }
        if (e.relatedTarget && activeTarget.contains(e.relatedTarget)) return;
        const nextHit = findTarget(e.relatedTarget);
        if (nextHit && nextHit === activeTarget) return;
        hideTooltip(true);
      },
      true
    );

    document.addEventListener(
      "focusin",
      (e) => {
        const hit = findTarget(e.target);
        if (!hit) return;
        try {
          if (!hit.matches(":focus-visible")) return;
        } catch {
          return;
        }
        enterTarget(hit);
      },
      true
    );

    document.addEventListener(
      "focusout",
      (e) => {
        if (!activeTarget) return;
        if (e.target === activeTarget || activeTarget.contains(e.target)) {
          hideTooltip(true);
        }
      },
      true
    );

    document.addEventListener("pointerdown", () => hideTooltip(false), true);
    document.addEventListener(
      "keydown",
      (e) => {
        if (e.key === "Escape" || e.key === "Enter" || e.key === " ") {
          hideTooltip(false);
        }
      },
      true
    );
    window.addEventListener("scroll", () => hideTooltip(false), { capture: true, passive: true });
    window.addEventListener("blur", () => hideTooltip(false));
  }

  function attachSwipeToDismiss(surfaceEl, opts) {
    if (!surfaceEl || surfaceEl.dataset.swipeWired === "1") return;
    surfaceEl.dataset.swipeWired = "1";

    const axis = opts.axis === "x" ? "x" : "y";
    const backdropEl = opts.backdropEl || null;
    const isEnabled = typeof opts.isEnabled === "function" ? opts.isEnabled : () => true;
    const getScrollEl = typeof opts.getScrollEl === "function" ? opts.getScrollEl : () => surfaceEl;
    const dismissThreshold = Number(opts.dismissThreshold) || 96;
    const velocityThreshold = Number(opts.velocityThreshold) || 0.11;
    const onDismiss = typeof opts.onDismiss === "function" ? opts.onDismiss : () => {};

    let activePointerId = null;
    let isDragging = false;
    let dismissing = false;
    let startX = 0;
    let startY = 0;
    let dragOrigin = 0;
    let lastRawDelta = 0;
    let startedInHead = false;
    let startTarget = null;
    let snapTimer = null;
    let velocitySamples = [];

    const hasScrolledAncestor = (targetNode) => {
      let node = targetNode;
      while (node && node !== document.body && node !== document.documentElement) {
        if (node.scrollTop > 1) {
          const style = window.getComputedStyle ? window.getComputedStyle(node) : null;
          const oy = style ? style.overflowY : "";
          if (
            (oy === "auto" || oy === "scroll" || oy === "overlay" || node === surfaceEl) &&
            node.scrollHeight > node.clientHeight + 1
          ) {
            return true;
          }
        }
        if (node === surfaceEl) break;
        node = node.parentElement;
      }
      const fallbackScroll = getScrollEl();
      if (fallbackScroll && fallbackScroll.scrollTop > 1) {
        return true;
      }
      return false;
    };

    const recordSample = (coord, now) => {
      velocitySamples.push({ coord, t: now });
      const cutoff = now - 100;
      while (velocitySamples.length > 2 && velocitySamples[0].t < cutoff) {
        velocitySamples.shift();
      }
    };

    const computeReleaseVelocity = (now) => {
      if (velocitySamples.length < 2) return 0;
      const latest = velocitySamples[velocitySamples.length - 1];
      if (now - latest.t > 90) return 0;
      let ref = velocitySamples[0];
      for (let i = velocitySamples.length - 2; i >= 0; i--) {
        ref = velocitySamples[i];
        if (latest.t - ref.t >= 20) break;
      }
      const dt = Math.max(1, latest.t - ref.t);
      return (latest.coord - ref.coord) / dt;
    };

    const suppressNextClick = () => {
      const stopper = (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
      };
      surfaceEl.addEventListener("click", stopper, true);
      setTimeout(() => {
        surfaceEl.removeEventListener("click", stopper, true);
      }, 60);
    };

    const resetStyles = () => {
      if (snapTimer) {
        clearTimeout(snapTimer);
        snapTimer = null;
      }
      surfaceEl.classList.remove("is-swipe-dragging");
      surfaceEl.style.transform = "";
      surfaceEl.style.transition = "";
      surfaceEl.style.opacity = "";
      if (backdropEl) {
        backdropEl.style.opacity = "";
      }
    };

    const rubberBand = (over) => {
      const a = Math.abs(over);
      return -(a / (1 + a / 72)) * 0.45;
    };

    const clearPointerState = (pointerId) => {
      if (pointerId != null) {
        try {
          if (surfaceEl.hasPointerCapture?.(pointerId)) {
            surfaceEl.releasePointerCapture(pointerId);
          }
        } catch {
          // Ignore release failures when pointer already ended.
        }
      }
      activePointerId = null;
      isDragging = false;
      lastRawDelta = 0;
      startedInHead = false;
      startTarget = null;
      velocitySamples = [];
    };

    surfaceEl.addEventListener("pointerdown", (e) => {
      if (dismissing || activePointerId !== null) return;
      if (!isEnabled(e)) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if (e.target?.closest?.("input, select, textarea, option, [contenteditable='true']")) {
        return;
      }
      activePointerId = e.pointerId;
      isDragging = false;
      startX = e.clientX;
      startY = e.clientY;
      lastRawDelta = 0;
      startTarget = e.target || null;
      velocitySamples = [];
      startedInHead = Boolean(
        e.target?.closest?.(".drawer-head, .modal-head, .cp-head, .pop-head")
      );
    });

    surfaceEl.addEventListener("pointermove", (e) => {
      if (dismissing || e.pointerId !== activePointerId) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      const now = performance.now();

      if (!isDragging) {
        const dist = Math.hypot(dx, dy);
        if (dist < 8) return;
        const atTop = !hasScrolledAncestor(startTarget);

        if (axis === "x") {
          if (Math.abs(dx) <= Math.abs(dy) * 1.15) {
            clearPointerState(null);
            return;
          }
        } else {
          if (Math.abs(dy) <= Math.abs(dx) * 1.15) {
            clearPointerState(null);
            return;
          }
          if (!startedInHead && !(dy > 0 && atTop)) {
            clearPointerState(null);
            return;
          }
        }

        isDragging = true;
        dragOrigin = axis === "x" ? e.clientX : e.clientY;
        velocitySamples = [{ coord: dragOrigin, t: now }];
        if (snapTimer) {
          clearTimeout(snapTimer);
          snapTimer = null;
        }
        surfaceEl.style.transition = "";
        surfaceEl.classList.add("is-swipe-dragging");
        try {
          surfaceEl.setPointerCapture?.(e.pointerId);
        } catch {
          // Synthetic pointer events in tests may not support capture.
        }
      }

      const currentCoord = axis === "x" ? e.clientX : e.clientY;
      const rawDelta = currentCoord - dragOrigin;
      lastRawDelta = rawDelta;
      recordSample(currentCoord, now);
      const offset = rawDelta >= 0 ? rawDelta : rubberBand(rawDelta);

      surfaceEl.style.transform =
        axis === "x"
          ? `translate3d(${offset.toFixed(1)}px, 0, 0)`
          : `translate3d(0, ${offset.toFixed(1)}px, 0)`;

      if (backdropEl && offset > 0) {
        const size = (axis === "x" ? surfaceEl.offsetWidth : surfaceEl.offsetHeight) || 360;
        const ratio = Math.max(0.22, 1 - offset / (size * 1.15));
        backdropEl.style.opacity = ratio.toFixed(3);
      } else if (backdropEl) {
        backdropEl.style.opacity = "";
      }
    });

    // Prevent browser vertical scroll/pull-to-refresh from hijacking an active touch sheet drag
    surfaceEl.addEventListener(
      "touchmove",
      (e) => {
        if (isDragging && e.cancelable) {
          e.preventDefault();
        }
      },
      { passive: false }
    );

    const handleEnd = (e) => {
      if (dismissing || e.pointerId !== activePointerId) return;
      const wasDragging = isDragging;
      const rawDelta = lastRawDelta;
      const now = performance.now();
      const endCoord = axis === "x" ? e.clientX : e.clientY;
      if (wasDragging && Number.isFinite(endCoord)) {
        const last = velocitySamples[velocitySamples.length - 1];
        if (!last || Math.abs(endCoord - last.coord) > 0.5) {
          recordSample(endCoord, now);
        }
      }
      const velocity = wasDragging ? computeReleaseVelocity(now) : 0;
      const cancelled = e.type === "pointercancel";

      clearPointerState(e.pointerId);
      if (!wasDragging) return;

      suppressNextClick();
      surfaceEl.classList.remove("is-swipe-dragging");
      const size = (axis === "x" ? surfaceEl.offsetWidth : surfaceEl.offsetHeight) || 360;
      const threshold = Math.min(dismissThreshold, size * 0.32);
      const pullingBack = velocity < -0.18;
      const shouldDismiss =
        !cancelled &&
        !pullingBack &&
        rawDelta > 12 &&
        (rawDelta >= threshold || velocity > velocityThreshold);

      if (shouldDismiss) {
        dismissing = true;
        if (prefersReducedMotion()) {
          resetStyles();
          if (isEnabled(e)) onDismiss();
          dismissing = false;
          return;
        }
        surfaceEl.style.transition =
          "transform 140ms var(--ease-drawer), opacity 140ms var(--ease-out)";
        surfaceEl.style.transform =
          axis === "x" ? "translate3d(100%, 0, 0)" : "translate3d(0, 100%, 0)";
        surfaceEl.style.opacity = "0";
        if (backdropEl) backdropEl.style.opacity = "0";
        const stillOpenAtDismiss = () => (backdropEl ? !backdropEl.hidden : !surfaceEl.hidden);
        snapTimer = setTimeout(() => {
          snapTimer = null;
          surfaceEl.style.transition = "none";
          if (backdropEl) backdropEl.style.transition = "none";
          if (stillOpenAtDismiss()) {
            onDismiss();
          }
          void surfaceEl.offsetHeight;
          resetStyles();
          if (backdropEl) backdropEl.style.transition = "";
          dismissing = false;
        }, 145);
      } else {
        surfaceEl.style.transition = prefersReducedMotion()
          ? "none"
          : "transform 280ms var(--ease-drawer)";
        surfaceEl.style.transform = "translate3d(0, 0, 0)";
        if (backdropEl) backdropEl.style.opacity = "";
        snapTimer = setTimeout(() => {
          resetStyles();
        }, prefersReducedMotion() ? 0 : 290);
      }
    };

    surfaceEl.addEventListener("pointerup", handleEnd);
    surfaceEl.addEventListener("pointercancel", handleEnd);
  }

  function initMobileSwipeDismiss() {
    const isMobileViewport = () =>
      Boolean(window.matchMedia?.("(max-width: 768px)")?.matches || window.innerWidth <= 768);
    const isTouchOrMobile = (e) =>
      isMobileViewport() || Boolean(e && e.pointerType && e.pointerType !== "mouse");

    // 1. Settings Slide-Over Drawer (horizontal swipe-right on mobile viewport or touch/pen input)
    const settingsBackdrop = $("settingsDrawer");
    const settingsPanel = settingsBackdrop?.querySelector(".drawer-panel");
    if (settingsBackdrop && settingsPanel) {
      attachSwipeToDismiss(settingsPanel, {
        axis: "x",
        backdropEl: settingsBackdrop,
        isEnabled: (e) => !settingsBackdrop.hidden && isTouchOrMobile(e),
        getScrollEl: () => settingsPanel.querySelector(".drawer-body"),
        dismissThreshold: 110,
        velocityThreshold: 0.11,
        onDismiss: () => closeModal(settingsBackdrop, false),
      });
    }

    // 2. Course Detail Popover (mobile bottom sheet swipe-down)
    const coursePop = $("coursePopover");
    if (coursePop) {
      attachSwipeToDismiss(coursePop, {
        axis: "y",
        isEnabled: () => isMobileViewport() && !coursePop.hidden,
        getScrollEl: () => coursePop,
        dismissThreshold: 88,
        velocityThreshold: 0.11,
        onDismiss: () => closeCoursePopover(),
      });
    }

    // 3. Mobile Bottom-Sheet Popovers (rubric, profile, alerts, score, variant)
    const sheetPopovers = [
      { id: "rubricPopover", close: () => closeRubricPopover() },
      {
        id: "profilePopover",
        close: () => {
          if ($("profilePopover")) $("profilePopover").hidden = true;
          $("btnProfile")?.setAttribute("aria-expanded", "false");
        },
      },
      {
        id: "alertsPopover",
        close: () => {
          if ($("alertsPopover")) $("alertsPopover").hidden = true;
          $("btnPlanAlerts")?.setAttribute("aria-expanded", "false");
        },
      },
      {
        id: "scorePopover",
        close: () => {
          if ($("scorePopover")) $("scorePopover").hidden = true;
          $("btnPlanScore")?.setAttribute("aria-expanded", "false");
        },
      },
      { id: "variantPopover", close: () => closeVariantPopover() },
    ];
    for (const spec of sheetPopovers) {
      const pop = $(spec.id);
      if (!pop) continue;
      attachSwipeToDismiss(pop, {
        axis: "y",
        isEnabled: () => isMobileViewport() && !pop.hidden,
        getScrollEl: () => pop,
        dismissThreshold: 88,
        velocityThreshold: 0.11,
        onDismiss: spec.close,
      });
    }

    // 4. All Modal Backdrops -> Mobile Bottom-Sheet Swipe-Down
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      const card = backdrop.querySelector(".modal-card");
      if (!card) return;
      attachSwipeToDismiss(card, {
        axis: "y",
        backdropEl: backdrop,
        isEnabled: () => isMobileViewport() && !backdrop.hidden,
        getScrollEl: () => card.querySelector(".radar-modal-body") || card,
        dismissThreshold: 96,
        velocityThreshold: 0.11,
        onDismiss: () =>
          backdrop.id === "radarModal" && typeof closeRadarModal === "function"
            ? closeRadarModal()
            : closeModal(backdrop, false),
      });
    });
  }

  /* ========================================================================
     17. Global Lifecycle, Error Recovery Wiring & Final Boot
     ======================================================================== */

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

  function wireGlobalLifecycleHooks() {
    // Throttled 8-min MyBK session keep-alive (only when tab visible & session live & idle)
    state.sessionKeepAliveTimer = setInterval(() => {
      pingMybkSessionIfActive(false);
    }, SESSION_KEEPALIVE_MS);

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
      if (document.visibilityState === "visible") {
        if (state.scanPollTimer && !state.scanPollInFlight && !state.scanEventSource) {
          scheduleScanFallbackPoll(state.scanRunToken, 0);
        }
        syncMonitorOnVisibilityResume();
        pingMybkSessionIfActive(false);
        resumeRadarOnVisibility();
      }
    });

    window.addEventListener("beforeunload", () => {
      stopHealthReconnectLoop();
      if (errRecovery.recoveredHideTimer) {
        clearTimeout(errRecovery.recoveredHideTimer);
        errRecovery.recoveredHideTimer = null;
      }
      stopScanProgressStream();
      stopMybkMonitorStream();
      teardownRadarOnUnload();
    });
  }

  // Wire global error recovery & lifecycle hooks after all feature modules are initialized
  wireErrorRecoveryControls();
  wireGlobalLifecycleHooks();

  // Read-only storage integrity check at boot (never auto-deletes user data)
  const initialCorruptKeys = inspectCorruptStorageKeys();
  errRecovery.corruptStorageKeys = initialCorruptKeys;

  // Initialize Group B interaction managers once at boot
  initRoadmapTctlGateLinking();
  initFastTooltipManager();
  initMobileSwipeDismiss();
  initCampusNews();
  syncSfxToggleUi();

  // Load persisted custom blocks before initial state hydration
  state.customBlocks = loadCustomBlocks();
  canAddCustomBlocks(0);

  // Start live MyBK health monitor stream immediately (works on landing & workbench)
  startMybkMonitorStream();

  // Boot (fetch 24h updates non-blocking in parallel)
  loadRecentUpdates();
  errRecovery.initialShareCode = extractShareCodeFromUrl();
  if (navigator.onLine === false) {
    reportConnectionLost({ reason: "offline" });
  }
  refreshState()
    .then(() => {
      errRecovery.bootFailed = false;
      if (initialCorruptKeys.length > 0 && !errRecovery.connectionLost && errRecovery.connState !== "session_stale") {
        setConnectionBarState("storage_corrupt", {
          text: `Phát hiện ${initialCorruptKeys.length} khóa dữ liệu cục bộ bị hỏng định dạng. Dữ liệu hợp lệ khác vẫn dùng bình thường.`,
        });
      }
      runPostBootTasks();
    })
    .catch((err) => {
      console.error(err);
      errRecovery.bootFailed = true;
      const isMaint = err?.status === 503 && err?.code !== "QUEUE_FULL";
      const isNet = Boolean(err?.isNetworkError || navigator.onLine === false);
      const retryAfter = err?.retryAfter ?? null;
      showAppErrorOverlay({
        kind: isMaint ? "maintenance" : "boot",
        badge: isMaint ? "Đang bảo trì" : navigator.onLine === false ? "Ngoại tuyến" : "Không thể khởi chạy",
        title: isMaint
          ? "BK Plan đang bảo trì tạm thời"
          : isNet
            ? "Không kết nối được tới máy chủ BK Plan"
            : "Không thể tải dữ liệu khởi tạo BK Plan",
        desc: isMaint
          ? buildDisconnectMessage("maintenance", retryAfter)
          : isNet
            ? buildDisconnectMessage(navigator.onLine === false ? "offline" : "disconnected")
            : "Máy chủ gặp sự cố khi trả về trạng thái ban đầu. Dữ liệu lưu cục bộ trên máy vẫn an toàn — hãy thử kết nối lại hoặc tải lại trang.",
        detail: err?.message || "",
        showRetry: true,
        showReload: true,
        showResetStorage: initialCorruptKeys.length > 0,
        resetScope: "corrupt",
        dismissible: false,
        force: true,
      });
      reportConnectionLost({
        reason: isMaint ? "maintenance" : navigator.onLine === false ? "offline" : "disconnected",
        retryAfter,
      });
    });

  // Mark client bundle ready only after all 18 modules & boot wiring complete
  window.__BKPLAN_APP_READY__ = true;

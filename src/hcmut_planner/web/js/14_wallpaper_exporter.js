  /* ---- Feature #6: Client-Side 2x Retina PNG Wallpaper Exporter ---- */
  function canvasRoundRect(ctx, x, y, w, h, r) {
    const rad = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.lineTo(x + w - rad, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
    ctx.lineTo(x + w, y + h - rad);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
    ctx.lineTo(x + rad, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
    ctx.lineTo(x, y + rad);
    ctx.quadraticCurveTo(x, y, x + rad, y);
    ctx.closePath();
  }

  function canvasTruncateText(ctx, text, maxWidth) {
    const s = String(text || "");
    if (ctx.measureText(s).width <= maxWidth) return s;
    let lo = 0;
    let hi = s.length;
    while (lo < hi) {
      const mid = Math.ceil((lo + hi) / 2);
      if (ctx.measureText(`${s.slice(0, mid)}…`).width <= maxWidth) lo = mid;
      else hi = mid - 1;
    }
    return lo > 0 ? `${s.slice(0, lo)}…` : "…";
  }

  const CANVAS_THEME_PALETTES = {
    "pure-black": {
      bgTop: "#000000",
      bgBot: "#0a0a0d",
      glow: "rgba(255, 255, 255, 0.05)",
      panel: "rgba(24, 24, 31, 0.96)",
      panelBorder: "rgba(255, 255, 255, 0.16)",
      gridLine: "rgba(255, 255, 255, 0.085)",
      headBg: "rgba(20, 20, 26, 0.96)",
      ink: "#f5f5f7",
      inkSub: "#a4a4b2",
      accent: "#f4f4f5",
      logoBg: "#18181f",
      logoFg: "#f5f5f7",
      logoArrow: "#34d399",
      roleBg: {
        d1_keep: "rgba(244, 244, 245, 0.12)",
        d1_swap: "rgba(240, 168, 58, 0.18)",
        retake: "rgba(240, 104, 125, 0.18)",
        focus: "rgba(52, 211, 153, 0.17)",
        light: "rgba(180, 151, 232, 0.16)",
        custom: "rgba(167, 139, 250, 0.20)",
        busy: "rgba(148, 148, 158, 0.18)",
      },
      roleStroke: {
        d1_keep: "#e4e4e7",
        d1_swap: "#f0a83a",
        retake: "#f0687d",
        focus: "#34d399",
        light: "#b497e8",
        custom: "#a78bfa",
        busy: "#a4a4b2",
      },
    },
    "graphite-amber": {
      bgTop: "#121110",
      bgBot: "#1b1815",
      glow: "rgba(240, 184, 76, 0.09)",
      panel: "rgba(41, 37, 33, 0.95)",
      panelBorder: "rgba(248, 236, 218, 0.18)",
      gridLine: "rgba(248, 236, 218, 0.09)",
      headBg: "rgba(34, 31, 28, 0.94)",
      ink: "#f6f2eb",
      inkSub: "#b8b0a4",
      accent: "#f0b84c",
      logoBg: "#292521",
      logoFg: "#f6f2eb",
      logoArrow: "#f0b84c",
      roleBg: {
        d1_keep: "rgba(244, 234, 220, 0.12)",
        d1_swap: "rgba(239, 120, 40, 0.19)",
        retake: "rgba(240, 99, 120, 0.18)",
        focus: "rgba(52, 211, 153, 0.17)",
        light: "rgba(169, 148, 232, 0.16)",
        custom: "rgba(167, 139, 250, 0.20)",
        busy: "rgba(160, 152, 140, 0.18)",
      },
      roleStroke: {
        d1_keep: "#ebe2d4",
        d1_swap: "#ef7828",
        retake: "#f06378",
        focus: "#34d399",
        light: "#a994e8",
        custom: "#a78bfa",
        busy: "#b8b0a4",
      },
    },
    "obsidian-pine": {
      bgTop: "#070d0a",
      bgBot: "#0f1a14",
      glow: "rgba(56, 217, 196, 0.09)",
      panel: "rgba(24, 43, 35, 0.95)",
      panelBorder: "rgba(215, 245, 230, 0.18)",
      gridLine: "rgba(215, 245, 230, 0.09)",
      headBg: "rgba(20, 35, 28, 0.94)",
      ink: "#edf6f1",
      inkSub: "#a4bcaf",
      accent: "#38d9c4",
      logoBg: "#152720",
      logoFg: "#edf6f1",
      logoArrow: "#38d9c4",
      roleBg: {
        d1_keep: "rgba(224, 242, 232, 0.12)",
        d1_swap: "rgba(235, 176, 68, 0.18)",
        retake: "rgba(240, 107, 130, 0.18)",
        focus: "rgba(74, 222, 128, 0.17)",
        light: "rgba(178, 150, 230, 0.16)",
        custom: "rgba(167, 139, 250, 0.20)",
        busy: "rgba(146, 166, 155, 0.18)",
      },
      roleStroke: {
        d1_keep: "#dceae2",
        d1_swap: "#ebb044",
        retake: "#f06b82",
        focus: "#4ade80",
        light: "#b296e6",
        custom: "#a78bfa",
        busy: "#a4bcaf",
      },
    },
    "noir-burgundy": {
      bgTop: "#0f090b",
      bgBot: "#1a1014",
      glow: "rgba(226, 126, 192, 0.09)",
      panel: "rgba(44, 27, 35, 0.95)",
      panelBorder: "rgba(248, 224, 234, 0.18)",
      gridLine: "rgba(248, 224, 234, 0.09)",
      headBg: "rgba(36, 22, 28, 0.94)",
      ink: "#f8eef1",
      inkSub: "#c1aab2",
      accent: "#e27ec0",
      logoBg: "#2a1822",
      logoFg: "#f8eef1",
      logoArrow: "#e27ec0",
      roleBg: {
        d1_keep: "rgba(245, 230, 236, 0.12)",
        d1_swap: "rgba(235, 169, 70, 0.18)",
        retake: "rgba(242, 78, 99, 0.19)",
        focus: "rgba(60, 210, 150, 0.17)",
        light: "rgba(145, 168, 245, 0.16)",
        custom: "rgba(167, 139, 250, 0.20)",
        busy: "rgba(172, 150, 158, 0.18)",
      },
      roleStroke: {
        d1_keep: "#f0e4e8",
        d1_swap: "#eba946",
        retake: "#f24e63",
        focus: "#3cd296",
        light: "#91a8f5",
        custom: "#a78bfa",
        busy: "#c1aab2",
      },
    },
    "warm-paper": {
      bgTop: "#f4f1e8",
      bgBot: "#f9f6ef",
      glow: "rgba(112, 53, 23, 0.06)",
      panel: "rgba(255, 254, 250, 0.98)",
      panelBorder: "rgba(46, 38, 28, 0.14)",
      gridLine: "rgba(46, 38, 28, 0.09)",
      headBg: "rgba(235, 229, 216, 0.96)",
      ink: "#1e1b18",
      inkSub: "#574f45",
      accent: "#703517",
      logoBg: "#703517",
      logoFg: "#ffffff",
      logoArrow: "#f6d08a",
      roleBg: {
        d1_keep: "rgba(46, 38, 28, 0.08)",
        d1_swap: "rgba(189, 112, 4, 0.12)",
        retake: "rgba(199, 34, 77, 0.11)",
        focus: "rgba(18, 117, 82, 0.11)",
        light: "rgba(78, 92, 150, 0.11)",
        custom: "rgba(124, 58, 237, 0.12)",
        busy: "rgba(100, 94, 86, 0.13)",
      },
      roleStroke: {
        d1_keep: "#2c2620",
        d1_swap: "#bd7004",
        retake: "#c7224d",
        focus: "#127552",
        light: "#4e5c96",
        custom: "#7c3aed",
        busy: "#6c665c",
      },
    },
    "swiss-ash": {
      bgTop: "#f3f3f4",
      bgBot: "#f9fafb",
      glow: "rgba(20, 20, 22, 0.04)",
      panel: "#ffffff",
      panelBorder: "rgba(20, 20, 26, 0.14)",
      gridLine: "rgba(20, 20, 26, 0.085)",
      headBg: "#e9eaee",
      ink: "#141416",
      inkSub: "#52525c",
      accent: "#141416",
      logoBg: "#141416",
      logoFg: "#ffffff",
      logoArrow: "#34d399",
      roleBg: {
        d1_keep: "rgba(20, 20, 26, 0.08)",
        d1_swap: "rgba(176, 91, 6, 0.11)",
        retake: "rgba(190, 34, 68, 0.105)",
        focus: "rgba(15, 117, 81, 0.105)",
        light: "rgba(89, 74, 153, 0.105)",
        custom: "rgba(124, 58, 237, 0.11)",
        busy: "rgba(96, 96, 106, 0.12)",
      },
      roleStroke: {
        d1_keep: "#141416",
        d1_swap: "#b05b06",
        retake: "#be2244",
        focus: "#0f7551",
        light: "#594a99",
        custom: "#7c3aed",
        busy: "#5b5b65",
      },
    },
  };

  function buildCustomCanvasPalette(config = customThemeConfig) {
    const derived = deriveCustomTheme(config, false);
    const cfg = derived.config;
    const isDark = derived.scheme === "dark";
    const cRgb = hexToRgb(cfg.canvas);
    const sRgb = hexToRgb(derived.effectiveSurface);
    const aRgb = hexToRgb(derived.effectiveAccent);
    const basePal = CANVAS_THEME_PALETTES[isDark ? "pure-black" : "swiss-ash"];
    const bgBot = isDark
      ? rgbToHex(mixRgb(cRgb, sRgb, 0.55))
      : rgbToHex(mixRgb(cRgb, RGB_WHITE, 0.45));
    return {
      bgTop: cfg.canvas,
      bgBot,
      glow: rgbaStr(aRgb, isDark ? 0.10 : 0.065),
      panel: derived.tokens["--glass-card"],
      panelBorder: derived.tokens["--glass-border-strong"],
      gridLine: derived.tokens["--hairline"],
      headBg: derived.tokens["--table-head-bg"],
      ink: derived.tokens["--ink"],
      inkSub: derived.tokens["--ink-secondary"],
      accent: derived.effectiveAccent,
      logoBg: derived.tokens["--brand-bg"],
      logoFg: derived.tokens["--brand-fg"],
      logoArrow: derived.tokens["--brand-arrow"],
      roleBg: { ...basePal.roleBg, ...derived.semantic.roleBg },
      roleStroke: { ...basePal.roleStroke, ...derived.semantic.roleStroke },
    };
  }

  function resolveCanvasPalette(themeOpt) {
    if (themeOpt === CUSTOM_THEME_ID) {
      return buildCustomCanvasPalette(customThemeConfig);
    }
    if (themeOpt && Object.prototype.hasOwnProperty.call(CANVAS_THEME_PALETTES, themeOpt)) {
      return CANVAS_THEME_PALETTES[themeOpt];
    }
    const activeId = getActiveThemeId();
    if (activeId === CUSTOM_THEME_ID) {
      const customScheme = deriveCustomTheme(customThemeConfig).scheme;
      if (themeOpt === "light") {
        return customScheme === "light"
          ? buildCustomCanvasPalette(customThemeConfig)
          : CANVAS_THEME_PALETTES["warm-paper"];
      }
      return customScheme === "dark"
        ? buildCustomCanvasPalette(customThemeConfig)
        : CANVAS_THEME_PALETTES["pure-black"];
    }
    const activeScheme = THEME_MAP[activeId]?.scheme || "dark";
    if (themeOpt === "light") {
      return CANVAS_THEME_PALETTES[activeScheme === "light" ? activeId : "warm-paper"];
    }
    return CANVAS_THEME_PALETTES[activeScheme === "dark" ? activeId : "pure-black"];
  }

  function renderTimetableToCanvas(canvas, plan, opts = {}) {
    if (!canvas || !plan) return;
    const ratio = opts.ratio || "16:9";
    const themeOpt = opts.theme || "dark";
    const includeCustom = Boolean(opts.includeCustom);
    const includeBusy = Boolean(opts.includeBusy);
    const hideIdentity = opts.hideIdentity !== false;

    const dims =
      ratio === "9:16"
        ? { w: 1080, h: 1920 }
        : ratio === "4:3"
          ? { w: 1600, h: 1200 }
          : { w: 1920, h: 1080 };

    canvas.width = dims.w;
    canvas.height = dims.h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const pal = resolveCanvasPalette(themeOpt);

    const FONT = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
    const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';

    // Background gradient
    const grad = ctx.createLinearGradient(0, 0, dims.w, dims.h);
    grad.addColorStop(0, pal.bgTop);
    grad.addColorStop(1, pal.bgBot);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, dims.w, dims.h);

    // Subtle ambient accent glow
    const glow = ctx.createRadialGradient(dims.w * 0.82, dims.h * 0.12, 20, dims.w * 0.82, dims.h * 0.12, dims.w * 0.55);
    glow.addColorStop(0, pal.glow);
    glow.addColorStop(1, "rgba(0, 0, 0, 0)");
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, dims.w, dims.h);

    // Collect slots (respecting privacy toggles!)
    const slots = [];
    let hasDay7 = false;
    let hasDay8 = false;
    let minP = 16;
    let maxP = 10;

    for (const [dStr, items] of Object.entries(plan.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      if (d === 7 && items?.length) hasDay7 = true;
      if (d === 8 && items?.length) hasDay8 = true;
      for (const it of items || []) {
        const s = Math.max(1, Math.min(16, Number(it.start)));
        const e = Math.max(s, Math.min(16, Number(it.end)));
        minP = Math.min(minP, s);
        maxP = Math.max(maxP, e);
        slots.push({
          day: d,
          start: s,
          end: e,
          code: String(it.code || ""),
          group: String(it.group || ""),
          name: String(it.name || it.code || ""),
          room: String(it.room || it.campus || ""),
          role: String(it.role || "focus"),
          week_list: Array.isArray(it.week_list) ? it.week_list : [],
          start_week: it.start_week ?? null,
          isCustomBlock: false,
        });
      }
    }

    if (includeCustom || includeBusy) {
      for (const b of state.customBlocks || []) {
        if (!b) continue;
        const isBusy = b.kind === "busy";
        if (isBusy && !includeBusy) continue;
        if (!isBusy && !includeCustom) continue;
        const d = Number(b.day);
        if (d < 2 || d > 8) continue;
        if (d === 7) hasDay7 = true;
        if (d === 8) hasDay8 = true;
        const s = Math.max(1, Math.min(16, Number(b.start_period)));
        const e = Math.max(s, Math.min(16, Number(b.end_period)));
        minP = Math.min(minP, s);
        maxP = Math.max(maxP, e);
        slots.push({
          day: d,
          start: s,
          end: e,
          code: b.code || (isBusy ? "BẬN" : "TỰ TẠO"),
          group: "",
          name: String(b.title || "Khối riêng"),
          room: String(b.room || ""),
          role: isBusy ? "busy" : "custom",
          week_list: [],
          start_week: null,
          isCustomBlock: true,
        });
      }
    }

    minP = Math.max(1, Math.min(minP, 2));
    maxP = Math.max(maxP, 11);
    const days = [2, 3, 4, 5, 6];
    if (hasDay7 || hasDay8) days.push(7);
    if (hasDay8) days.push(8);
    const isPhone = ratio === "9:16";

    const padX = isPhone ? 42 : 56;
    const topSafe = isPhone ? 250 : 44; // Phone lockscreen clock safe-zone!
    const headerH = isPhone ? 104 : 84;
    const footerH = isPhone ? 84 : 52;

    // Header
    const dotCode = String(
      state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || state.activeTerm || "HK"
    ).trim();
    const titleStr = `BK Plan · Phương án #${Number(plan.rank || 1)}`;
    const varIdx = Number(plan.variant_index || 1);
    const varTotal = Math.max(1, Number(plan.variant_total || plan.variant_count || 1));
    const subParts = [`${Number(plan.total_credits || 0)} TC`, dotCode];
    if (varIdx > 1 && varTotal > 1) {
      subParts.splice(1, 0, isPhone ? `C${varIdx}` : `Cách ${varIdx}/${varTotal}`);
    }
    if (!hideIdentity && state.studentName) {
      subParts.unshift(state.studentName);
    }

    // Mini BK Plan theme-aware logo badge
    const logoSize = isPhone ? 46 : 42;
    canvasRoundRect(ctx, padX, topSafe + 8, logoSize, logoSize, 11);
    ctx.fillStyle = pal.logoBg;
    ctx.fill();
    ctx.strokeStyle = pal.panelBorder;
    ctx.lineWidth = 1.2;
    ctx.stroke();
    ctx.fillStyle = pal.logoFg;
    canvasRoundRect(ctx, padX + 8, topSafe + 16, 11, 11, 2.5);
    ctx.fill();
    canvasRoundRect(ctx, padX + 8, topSafe + 30, 11, 13, 2.5);
    ctx.fill();
    canvasRoundRect(ctx, padX + 22, topSafe + 33, 13, 10, 2.5);
    ctx.fill();
    ctx.strokeStyle = pal.logoArrow;
    ctx.lineWidth = 3.2;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(padX + 23, topSafe + 27);
    ctx.lineTo(padX + 33, topSafe + 17);
    ctx.moveTo(padX + 25, topSafe + 17);
    ctx.lineTo(padX + 33, topSafe + 17);
    ctx.lineTo(padX + 33, topSafe + 25);
    ctx.stroke();

    ctx.fillStyle = pal.ink;
    ctx.font = `700 ${isPhone ? 34 : 30}px ${FONT}`;
    ctx.textBaseline = "top";
    ctx.fillText(titleStr, padX + logoSize + 16, topSafe + 4);

    ctx.fillStyle = pal.inkSub;
    ctx.font = `500 ${isPhone ? 22 : 18}px ${FONT}`;
    ctx.fillText(subParts.filter(Boolean).join(" · "), padX + logoSize + 16, topSafe + (isPhone ? 46 : 41));

    // Role legend (top-right on desktop/4:3)
    if (!isPhone) {
      const legItems = [
        { label: "Đ1", color: pal.roleStroke.d1_keep },
        { label: "Đổi Đ1", color: pal.roleStroke.d1_swap },
        { label: "Mới", color: pal.roleStroke.focus },
        { label: "Cải thiện", color: pal.roleStroke.retake },
      ];
      ctx.font = `600 15px ${FONT}`;
      let rx = dims.w - padX;
      for (let i = legItems.length - 1; i >= 0; i--) {
        const it = legItems[i];
        const tw = ctx.measureText(it.label).width;
        rx -= tw;
        ctx.fillStyle = pal.inkSub;
        ctx.fillText(it.label, rx, topSafe + 22);
        rx -= 16;
        ctx.beginPath();
        ctx.arc(rx + 4, topSafe + 30, 5, 0, Math.PI * 2);
        ctx.fillStyle = it.color;
        ctx.fill();
        rx -= 18;
      }
    }

    // Grid container panel
    const gridX = padX;
    const gridY = topSafe + headerH;
    const gridW = dims.w - padX * 2;
    const gridH = dims.h - gridY - footerH;

    canvasRoundRect(ctx, gridX, gridY, gridW, gridH, 20);
    ctx.fillStyle = pal.panel;
    ctx.fill();
    ctx.strokeStyle = pal.panelBorder;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    const pColW = isPhone ? 86 : 112;
    const dayHeadH = isPhone ? 58 : 50;
    const colW = (gridW - pColW) / days.length;
    const periodCount = maxP - minP + 1;
    const rowH = (gridH - dayHeadH) / periodCount;

    // Header band
    ctx.save();
    canvasRoundRect(ctx, gridX, gridY, gridW, gridH, 20);
    ctx.clip();
    ctx.fillStyle = pal.headBg;
    ctx.fillRect(gridX, gridY, gridW, dayHeadH);

    // Day headers
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = `700 ${isPhone ? 22 : 19}px ${FONT}`;
    ctx.fillStyle = pal.inkSub;
    ctx.fillText("Tiết", gridX + pColW / 2, gridY + dayHeadH / 2);
    days.forEach((d, idx) => {
      const cx = gridX + pColW + idx * colW + colW / 2;
      ctx.fillStyle = pal.ink;
      const dayLbl = d === 8 ? "CN" : isPhone ? `T${d}` : `Thứ ${d}`;
      ctx.fillText(dayLbl, cx, gridY + dayHeadH / 2);
    });

    // Grid lines + period labels
    ctx.strokeStyle = pal.gridLine;
    ctx.lineWidth = 1;
    for (let i = 0; i <= periodCount; i++) {
      const y = gridY + dayHeadH + i * rowH;
      ctx.beginPath();
      ctx.moveTo(gridX, y);
      ctx.lineTo(gridX + gridW, y);
      ctx.stroke();

      if (i < periodCount) {
        const p = minP + i;
        const cy = y + rowH / 2;
        ctx.textAlign = "center";
        ctx.fillStyle = pal.ink;
        ctx.font = `700 ${isPhone ? 18 : 15}px ${MONO}`;
        ctx.fillText(`T${p}`, gridX + pColW / 2, cy - (isPhone ? 10 : 8));
        const clk = PERIOD_TIMES[p]?.[0] || "";
        if (clk) {
          ctx.fillStyle = pal.inkSub;
          ctx.font = `500 ${isPhone ? 14 : 12}px ${MONO}`;
          ctx.fillText(clk, gridX + pColW / 2, cy + (isPhone ? 11 : 9));
        }
      }
    }
    for (let idx = 0; idx <= days.length; idx++) {
      const x = gridX + pColW + idx * colW;
      ctx.beginPath();
      ctx.moveTo(x, gridY);
      ctx.lineTo(x, gridY + gridH);
      ctx.stroke();
    }

    // Render course cards (assign horizontal sub-lanes when disjoint-week or custom slots overlap)
    const placedCanvasSlots = [];
    for (const d of days) {
      const daySlots = slots.filter((sl) => sl.day === d);
      const clusters =
        typeof buildDayOverlapClusters === "function"
          ? buildDayOverlapClusters(daySlots, (x) => x.start, (x) => x.end)
          : daySlots.map((sl) => ({
              items: [sl],
              laneCount: 1,
              placed: [{ item: sl, lane: 0 }],
            }));
      for (const cl of clusters) {
        for (const { item: sl, lane } of cl.placed) {
          const isDisjoint =
            cl.items.length > 1 &&
            !sl.isCustomBlock &&
            typeof slotsAreDisjointWeeks === "function" &&
            cl.items.some(
              (other) =>
                other !== sl &&
                sl.start <= other.end &&
                other.start <= sl.end &&
                slotsAreDisjointWeeks(sl, other)
            );
          placedCanvasSlots.push({ sl, lane, laneCount: cl.laneCount, isDisjoint });
        }
      }
    }

    for (const { sl, lane, laneCount, isDisjoint } of placedCanvasSlots) {
      const dIdx = days.indexOf(sl.day);
      if (dIdx < 0) continue;
      const gapX = laneCount > 1 ? 4 : 0;
      const availW = colW - 10;
      const w = (availW - gapX * (laneCount - 1)) / laneCount;
      const x = gridX + pColW + dIdx * colW + 5 + lane * (w + gapX);
      const y = gridY + dayHeadH + (sl.start - minP) * rowH + 4;
      const h = (sl.end - sl.start + 1) * rowH - 8;
      if (h < 18 || w < 24) continue;

      const bg = pal.roleBg[sl.role] || pal.roleBg.focus;
      const stroke = pal.roleStroke[sl.role] || pal.roleStroke.focus;

      canvasRoundRect(ctx, x, y, w, h, laneCount > 1 ? 8 : 11);
      ctx.fillStyle = bg;
      ctx.fill();
      ctx.strokeStyle = stroke;
      ctx.lineWidth = 1.6;
      if (isDisjoint) ctx.setLineDash([5, 4]);
      ctx.stroke();
      if (isDisjoint) ctx.setLineDash([]);

      // Left accent pill bar inside card
      const barPad = laneCount > 1 ? 3 : 5;
      const barW = laneCount > 1 ? 3 : 4;
      canvasRoundRect(ctx, x + barPad, y + 7, barW, Math.max(10, h - 14), 2);
      ctx.fillStyle = stroke;
      ctx.fill();

      const tx = x + (laneCount > 1 ? 10 : 15);
      const maxTW = Math.max(16, w - (laneCount > 1 ? 14 : 22));
      ctx.textAlign = "left";
      ctx.textBaseline = "top";

      const weekTag =
        isDisjoint && typeof formatCompactWeekRange === "function"
          ? formatCompactWeekRange(sl.week_list, sl.start_week)
          : "";

      // Code + Group (or Code + compact weeks on narrow disjoint lanes)
      const codeStr =
        laneCount > 1 && weekTag
          ? `${sl.code} · ${weekTag}`
          : sl.group
            ? `${sl.code} · ${sl.group}`
            : sl.code;
      ctx.fillStyle = stroke;
      ctx.font = `700 ${laneCount > 1 ? (isPhone ? 12 : 12) : isPhone ? 15 : 14}px ${MONO}`;
      ctx.fillText(canvasTruncateText(ctx, codeStr, maxTW), tx, y + 8);

      // Course name
      if (h >= 54) {
        ctx.fillStyle = pal.ink;
        ctx.font = `700 ${laneCount > 1 ? (isPhone ? 13 : 13) : isPhone ? 17 : 16}px ${FONT}`;
        ctx.fillText(canvasTruncateText(ctx, sl.name, maxTW), tx, y + (isPhone ? 29 : 27));
      }

      // Room & period meta at bottom
      if (h >= 82) {
        const metaStr = [sl.room, weekTag && laneCount === 1 ? weekTag : `T${sl.start}–${sl.end}`]
          .filter(Boolean)
          .join(" · ");
        ctx.fillStyle = pal.inkSub;
        ctx.font = `600 ${laneCount > 1 ? 12 : isPhone ? 14 : 13}px ${MONO}`;
        ctx.fillText(canvasTruncateText(ctx, metaStr, maxTW), tx, y + h - (isPhone ? 24 : 22));
      }
    }
    ctx.restore();

    // Footer watermark
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillStyle = pal.inkSub;
    ctx.font = `500 ${isPhone ? 17 : 14}px ${FONT}`;
    ctx.fillText("BK Plan · Thời khóa biểu Bách Khoa", padX, dims.h - footerH / 2);
    ctx.textAlign = "right";
    ctx.font = `600 ${isPhone ? 17 : 14}px ${MONO}`;
    ctx.fillText(`${dims.w}×${dims.h}`, dims.w - padX, dims.h - footerH / 2);
  }

  function refreshExportPngPreview() {
    const plan = getSelectedPlan();
    const canvas = $("exportPngPreviewCanvas");
    if (!plan || !canvas) return;
    const ratio = state.pngModal.ratio || "16:9";
    const theme = state.pngModal.theme || "dark";
    const includeCustom = Boolean($("pngIncludeCustom")?.checked);
    const includeBusy = Boolean($("pngIncludeBusy")?.checked);
    const hideIdentity = $("pngHideIdentity") ? Boolean($("pngHideIdentity").checked) : true;

    document.querySelectorAll("#pngRatioSwitch [data-png-ratio]").forEach((btn) => {
      const on = btn.dataset.pngRatio === ratio;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    document.querySelectorAll("#pngThemeSwitch [data-png-theme]").forEach((btn) => {
      const on = btn.dataset.pngTheme === theme;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });

    renderTimetableToCanvas(canvas, plan, {
      ratio,
      theme,
      includeCustom,
      includeBusy,
      hideIdentity,
    });

    if ($("pngPreviewMeta")) {
      $("pngPreviewMeta").textContent = `${canvas.width} × ${canvas.height} px · PNG 2× Retina`;
    }
  }

  function openExportPngModal(triggerEl = null) {
    const plan = getSelectedPlan();
    if (!plan) {
      showToast("Chưa có phương án lịch để xuất ảnh.", "warn");
      return;
    }
    // Enforce strict privacy defaults every time modal opens!
    if ($("pngHideIdentity")) $("pngHideIdentity").checked = true;
    if ($("pngIncludeCustom")) $("pngIncludeCustom").checked = false;
    if ($("pngIncludeBusy")) $("pngIncludeBusy").checked = false;
    state.pngModal.theme = document.documentElement.dataset.scheme === "light" ? "light" : "dark";
    refreshExportPngPreview();
    openModal($("exportPngModal"), triggerEl, $("btnDownloadTimetablePng"));
  }

  window.addEventListener("bkplan:themechange", (e) => {
    const pngModal = $("exportPngModal");
    if (pngModal && !pngModal.hidden) {
      state.pngModal.theme = e.detail?.scheme === "light" ? "light" : "dark";
      refreshExportPngPreview();
    }
  });

  // Event bindings for #1, #2, #4, #5, #6
  $("backupModeChips")?.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-unblock-idx]");
    if (!chip) return;
    const idx = Number(chip.dataset.unblockIdx);
    if (!Number.isInteger(idx) || idx < 0 || idx >= state.blockedSections.length) return;
    const removed = state.blockedSections.splice(idx, 1)[0];
    if (state.blockedSections.length === 0) {
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      state.selectedRank = 1;
    }
    resetVariantState();
    renderBackupModeBar(getSelectedPlan());
    renderEditStabilityBar(null);
    sfx()?.playPop("out");
    showToast(`Đã bỏ chặn ${removed?.code || ""} (${removed?.group || ""}) — đang xếp lại lịch.`);
    runSolve();
  });

  $("btnClearBackupMode")?.addEventListener("click", () => {
    state.blockedSections = [];
    state.anchorPlanCourses = [];
    state.anchorMode = "none";
    state.selectedRank = 1;
    resetVariantState();
    renderBackupModeBar(null);
    renderEditStabilityBar(null);
    sfx()?.playPop("out");
    showToast("Đã khôi phục chế độ xếp lịch bình thường.");
    runSolve();
  });

  $("btnFreeReoptimize")?.addEventListener("click", () => {
    state.anchorPlanCourses = [];
    state.anchorMode = "none";
    state.selectedRank = 1;
    resetVariantState();
    renderEditStabilityBar(null);
    sfx()?.playTap();
    showToast("Đang tối ưu lại tự do toàn bộ phương án...");
    runSolve();
  });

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

  $("btnComparePlans")?.addEventListener("click", (e) => {
    openComparePlansModal(state.selectedRank, null, e.currentTarget);
  });
  $("btnCloseCompareModal")?.addEventListener("click", () => closeModal($("comparePlansModal"), true));
  $("comparePlansModal")?.addEventListener("click", (e) => {
    if (e.target === $("comparePlansModal")) closeModal($("comparePlansModal"), true);
  });
  $("cmpSelectA")?.addEventListener("change", () => renderComparePlansContent());
  $("cmpSelectB")?.addEventListener("change", () => renderComparePlansContent());
  $("btnComparePickA")?.addEventListener("click", () => {
    const r = Number($("cmpSelectA")?.value);
    if (Number.isFinite(r)) {
      state.selectedRank = r;
      closeVariantPopover();
      closeModal($("comparePlansModal"), false);
      renderPlansRail();
      renderSelectedPlanStage();
      syncSelectedPlanReminders({ refreshPreview: true });
      syncUrlHash();
      sfx()?.playSuccess();
      showToast(`Đã chọn Phương án #${r}`);
    }
  });
  $("btnComparePickB")?.addEventListener("click", () => {
    const r = Number($("cmpSelectB")?.value);
    if (Number.isFinite(r)) {
      state.selectedRank = r;
      closeVariantPopover();
      closeModal($("comparePlansModal"), false);
      renderPlansRail();
      renderSelectedPlanStage();
      syncSelectedPlanReminders({ refreshPreview: true });
      syncUrlHash();
      sfx()?.playSuccess();
      showToast(`Đã chọn Phương án #${r}`);
    }
  });

  $("btnOpenRoadmapMobile")?.addEventListener("click", () => {
    state.stageView = "roadmap";
    state.lastPlannerView = "roadmap";
    state.mobileTab = "roadmap";
    renderApp();
    syncUrlHash();
  });

  const handleRoadmapBlockToggle = (cat) => {
    if (!cat) return;
    roadmapExpandedCat = roadmapExpandedCat === cat ? null : cat;
    sfx()?.playTap();
    renderRoadmapView();
    if (roadmapExpandedCat) {
      const blocks = Array.isArray(state.result?.curriculum_health?.blocks)
        ? state.result.curriculum_health.blocks
        : [];
      const blk = blocks.find((b) => String(b.category || "") === roadmapExpandedCat);
      if (blk) {
        triggerRoadmapBlockSatCheck(blk, false);
      }
      $("rmBlockDetailPanel")?.scrollIntoView?.({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "nearest",
      });
    }
  };

  $("roadmapBlocksGrid")?.addEventListener("click", (e) => {
    const closeBtn = e.target.closest("[data-roadmap-close-detail]");
    if (closeBtn) {
      roadmapExpandedCat = null;
      sfx()?.playTap();
      renderRoadmapView();
      return;
    }
    const tctdBtn = e.target.closest("#btnRoadmapOpenTctd");
    if (tctdBtn) {
      openTctdPickerModal(tctdBtn);
      return;
    }
    const recheckBtn = e.target.closest("[data-roadmap-recheck-sat]");
    if (recheckBtn) {
      const cat = String(recheckBtn.dataset.roadmapRecheckSat || "");
      const blocks = Array.isArray(state.result?.curriculum_health?.blocks)
        ? state.result.curriculum_health.blocks
        : [];
      const blk = blocks.find((b) => String(b.category || "") === cat);
      if (blk) {
        sfx()?.playTap();
        triggerRoadmapBlockSatCheck(blk, true);
      }
      return;
    }
    const addBtn = e.target.closest("[data-roadmap-block-add]");
    if (addBtn) {
      const code = String(addBtn.dataset.roadmapBlockAdd || "").trim().toUpperCase();
      if (!code) return;
      const raiseCap = Number(addBtn.dataset.roadmapRaiseCap || 0);
      if (state.pinnedCodes.has(code)) {
        captureEditStabilityAnchor({ excludeCodes: [code] });
        state.pinnedCodes.delete(code);
        sfx()?.playPop("out");
        showToast(`Đã bỏ ghim ${code}`);
      } else {
        captureEditStabilityAnchor();
        if (Number.isFinite(raiseCap) && raiseCap > 0 && $("inpMaxTc")) {
          const curMax = Number($("inpMaxTc").value || 18);
          if (raiseCap > curMax) {
            $("inpMaxTc").value = String(Math.min(30, raiseCap));
            if ($("drawerMaxTc")) $("drawerMaxTc").value = $("inpMaxTc").value;
          }
        }
        state.pinnedCodes.add(code);
        state.excludedCodes.delete(code);
        sfx()?.playPop("in");
        showToast(
          raiseCap > 0
            ? `Đã nới trần ${raiseCap} TC & ghim ${code} vào lịch!`
            : `Đã ghim ${code} vào lịch (SAT thỏa) — đang xếp lại!`
        );
      }
      resetVariantState();
      renderPinChips();
      renderRoadmapView();
      runSolve();
      return;
    }
    const card = e.target.closest("[data-roadmap-block]");
    if (card) {
      handleRoadmapBlockToggle(String(card.dataset.roadmapBlock || ""));
    }
  });

  $("roadmapBlocksGrid")?.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const card = e.target.closest("[data-roadmap-block]");
    if (!card || e.target !== card) return;
    e.preventDefault();
    handleRoadmapBlockToggle(String(card.dataset.roadmapBlock || ""));
  });

  let roadmapResizeTimer = null;
  window.addEventListener(
    "resize",
    () => {
      if (!roadmapExpandedCat || state.stageView !== "roadmap") return;
      if (roadmapResizeTimer) clearTimeout(roadmapResizeTimer);
      roadmapResizeTimer = setTimeout(() => {
        roadmapResizeTimer = null;
        if (roadmapExpandedCat && state.stageView === "roadmap") renderRoadmapView();
      }, 120);
    },
    { passive: true }
  );

  $("roadmapMilestonesList")?.addEventListener("change", (e) => {
    const chk = e.target.closest("input[data-milestone-check]");
    if (!chk) return;
    const msId = String(chk.dataset.milestoneCheck || "").trim();
    if (!msId) return;
    saveMilestoneSelfCheck(msId, Boolean(chk.checked));
    renderRoadmapRequirementsSection(state.result?.requirements_audit || null);
  });

  $("roadmapBottlenecksList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-roadmap-pin]");
    if (!btn) return;
    const code = String(btn.dataset.roadmapPin || "").trim().toUpperCase();
    if (!code) return;
    if (state.pinnedCodes.has(code)) {
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.pinnedCodes.delete(code);
      sfx()?.playPop("out");
      showToast(`Đã bỏ ghim ${code}`);
    } else {
      captureEditStabilityAnchor();
      state.pinnedCodes.add(code);
      state.excludedCodes.delete(code);
      sfx()?.playPop("in");
      showToast(`Đã ghim môn tiên quyết ${code} — đang xếp lại lịch!`);
    }
    resetVariantState();
    renderPinChips();
    renderRoadmapView();
    runSolve();
  });

  $("btnOpenExportPng")?.addEventListener("click", (e) => {
    if ($("exportMenuPopover")) $("exportMenuPopover").hidden = true;
    $("btnExportMenu")?.setAttribute("aria-expanded", "false");
    openExportPngModal(e.currentTarget);
  });
  $("btnOpenExportPngMobile")?.addEventListener("click", (e) => {
    openExportPngModal(e.currentTarget);
  });
  $("btnCloseExportPng")?.addEventListener("click", () => closeModal($("exportPngModal"), true));
  $("exportPngModal")?.addEventListener("click", (e) => {
    if (e.target === $("exportPngModal")) closeModal($("exportPngModal"), true);
  });
  $("pngRatioSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-png-ratio]");
    if (!btn) return;
    state.pngModal.ratio = btn.dataset.pngRatio || "16:9";
    sfx()?.playTap();
    refreshExportPngPreview();
  });
  $("pngThemeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-png-theme]");
    if (!btn) return;
    state.pngModal.theme = btn.dataset.pngTheme === "light" ? "light" : "dark";
    sfx()?.playTap();
    refreshExportPngPreview();
  });
  ["pngHideIdentity", "pngIncludeCustom", "pngIncludeBusy"].forEach((id) => {
    $(id)?.addEventListener("change", () => refreshExportPngPreview());
  });
  $("btnDownloadTimetablePng")?.addEventListener("click", () => {
    const canvas = $("exportPngPreviewCanvas");
    const plan = getSelectedPlan();
    if (!canvas || !plan) return;
    const ratioSlug = String(state.pngModal.ratio || "16:9").replace(":", "x");
    const rankNum = Number(plan.rank || 1);
    const varIdx = getSelectedVariantIndex(rankNum);
    const varSlug = varIdx > 1 ? `-v${varIdx}` : "";
    const filename = `bkplan-tkb-pa${rankNum}${varSlug}-${ratioSlug}.png`;
    const triggerUrl = (url, revoke = false) => {
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      if (revoke) setTimeout(() => URL.revokeObjectURL(url), 1000);
      sfx()?.playSuccess();
      showToast(`Đã tải ảnh ${filename}`);
    };
    if (typeof canvas.toBlob === "function") {
      canvas.toBlob((blob) => {
        if (!blob) {
          triggerUrl(canvas.toDataURL("image/png"), false);
          return;
        }
        triggerUrl(URL.createObjectURL(blob), true);
      }, "image/png");
    } else {
      triggerUrl(canvas.toDataURL("image/png"), false);
    }
  });
  $("btnCopyTimetablePng")?.addEventListener("click", async () => {
    const canvas = $("exportPngPreviewCanvas");
    if (!canvas) return;
    if (!navigator.clipboard?.write || typeof ClipboardItem !== "function") {
      showToast("Trình duyệt không hỗ trợ copy ảnh trực tiếp — hãy dùng nút Tải ảnh PNG.", "warn");
      return;
    }
    try {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
      if (!blob) throw new Error("Không tạo được ảnh PNG.");
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
      sfx()?.playSuccess();
      showToast("Đã copy ảnh thời khóa biểu vào clipboard!");
    } catch {
      showToast("Trình duyệt chặn copy ảnh — hãy dùng nút Tải ảnh PNG.", "warn");
    }
  });


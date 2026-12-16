  const THEME_STORAGE_KEY = "bkplan_theme";
  const CUSTOM_THEME_STORAGE_KEY = "bkplan_custom_theme_v1";
  const CUSTOM_PRESETS_STORAGE_KEY = "bkplan_custom_presets_v1";
  const CUSTOM_CODE_PREFIX = "BKTHEME1:";
  const MAX_SAVED_CUSTOM_PRESETS = 6;
  const DEFAULT_THEME_ID = "pure-black";
  const CUSTOM_THEME_ID = "custom";
  const HEX6_RE = /^#[0-9a-f]{6}$/i;
  const VALID_SURFACE_STYLES = new Set(["layered", "glass", "solid", "contrast"]);
  const VALID_RADIUS_PRESETS = new Set(["sharp", "balanced", "soft"]);
  const VALID_SLOT_PALETTES = new Set(["balanced", "vivid", "minimal"]);
  const VALID_ATMOSPHERES = new Set(["clean", "subtle", "ambient"]);
  const RADIUS_SCALES = {
    sharp: { control: "6px", sm: "6px", md: "9px", lg: "12px", xl: "14px", x2: "16px" },
    balanced: { control: "10px", sm: "10px", md: "14px", lg: "18px", xl: "20px", x2: "22px" },
    soft: { control: "13px", sm: "13px", md: "18px", lg: "22px", xl: "24px", x2: "28px" },
  };
  const DEFAULT_CUSTOM_THEME = Object.freeze({
    canvas: "#000000",
    surface: "#18181f",
    autoSurface: true,
    accent: "#f4f4f5",
    surfaceStyle: "layered",
    radiusPreset: "balanced",
    slotPalette: "balanced",
    atmosphere: "subtle",
    autoGuard: true,
  });
  const CUSTOM_CSS_VARS = [
    "--canvas", "--bg-mesh",
    "--ink", "--ink-secondary", "--ink-muted",
    "--accent", "--accent-hover", "--on-accent",
    "--accent-soft", "--accent-border", "--accent-ring",
    "--accent-ink", "--accent-glow", "--accent-shadow",
    "--brand-bg", "--brand-fg", "--brand-border", "--brand-arrow",
    "--title-accent-ink", "--beam-1", "--beam-2", "--beam-3",
    "--glass-recessed", "--glass-pane", "--glass-card", "--glass-elevated",
    "--glass-well", "--glass-hover", "--surface-calm", "--surface-float", "--surface-disabled",
    "--blur-recessed", "--blur-pane", "--blur-card", "--blur-elevated",
    "--glass-border", "--glass-border-strong", "--border-float",
    "--hairline", "--hairline-strong", "--specular-rim", "--specular-rim-soft",
    "--control-bg", "--control-bg-hover", "--card-bg", "--card-bg-hover",
    "--subcard-bg", "--table-bg", "--table-head-bg", "--seg-active-bg",
    "--btn-sec-bg", "--btn-sec-hover", "--bar-tint", "--well-hover",
    "--select-option-bg", "--toast-bg", "--switch-track", "--switch-track-border",
    "--switch-thumb-checked", "--seat-tag-bg", "--gpa-dot-ring",
    "--scrollbar-thumb", "--scrollbar-thumb-hover",
    "--shadow-sm", "--shadow-md", "--shadow-lg", "--shadow-float",
    "--control-radius", "--radius-sm", "--radius-md", "--radius-lg", "--radius-xl", "--radius-2xl",
    "--emerald", "--emerald-live", "--on-emerald", "--emerald-soft", "--emerald-border", "--emerald-ink",
    "--amber", "--amber-soft", "--amber-border", "--amber-ink",
    "--rose", "--on-rose", "--rose-soft", "--rose-border", "--rose-ink",
    "--teal", "--teal-soft", "--teal-border", "--teal-ink",
    "--slot-d1-dot", "--slot-d1-bg", "--slot-d1-border", "--slot-d1-ink",
    "--slot-swap-bg", "--slot-swap-border",
    "--slot-focus-bg", "--slot-focus-border",
    "--slot-retake-bg", "--slot-retake-border",
    "--slot-light-bg", "--slot-light-border",
  ];
  const THEMES = [
    {
      id: "pure-black",
      label: "Đen thuần",
      desc: "OLED đen sâu, phân tầng sắc nét",
      scheme: "dark",
      themeColor: "#000000",
      swatches: ["#000000", "#18181F", "#F4F4F5"],
    },
    {
      id: "graphite-amber",
      label: "Than chì Hổ phách",
      desc: "Nền than ấm, nhấn vàng sâm-panh",
      scheme: "dark",
      themeColor: "#121110",
      swatches: ["#121110", "#292521", "#F0B84C"],
    },
    {
      id: "obsidian-pine",
      label: "Rừng đêm",
      desc: "Đen rêu sâu lắng, nhấn ngọc lam băng",
      scheme: "dark",
      themeColor: "#070d0a",
      swatches: ["#070D0A", "#182B23", "#38D9C4"],
    },
    {
      id: "noir-burgundy",
      label: "Đỏ vang trầm",
      desc: "Đen espresso, điểm nhấn hồng lan",
      scheme: "dark",
      themeColor: "#0f090b",
      swatches: ["#0F090B", "#2C1B23", "#E27EC0"],
    },
    {
      id: "warm-paper",
      label: "Giấy ấm",
      desc: "Giấy ngà biên tập, êm mắt cả ngày",
      scheme: "light",
      themeColor: "#f4f1e8",
      swatches: ["#F4F1E8", "#FFFEFA", "#703517"],
    },
    {
      id: "swiss-ash",
      label: "Trắng tối giản",
      desc: "Xám bạc Thụy Sĩ, rõ nét như ấn phẩm",
      scheme: "light",
      themeColor: "#f3f3f4",
      swatches: ["#F3F3F4", "#FFFFFF", "#141416"],
    },
  ];
  const THEME_MAP = Object.fromEntries(THEMES.map((t) => [t.id, t]));

  const RGB_WHITE = { r: 255, g: 255, b: 255 };
  const RGB_NEAR_BLACK = { r: 9, g: 9, b: 11 };
  const RGB_DARK_TINT = { r: 16, g: 16, b: 22 };
  const RGB_LIGHT_RECESS = { r: 232, g: 235, b: 240 };
  const RGB_LIGHT_PANE = { r: 245, g: 246, b: 249 };
  const RGB_EMERALD = { r: 52, g: 211, b: 153 };

  function sanitizeHexStrict(val) {
    if (typeof val !== "string") return null;
    const trimmed = val.trim();
    return HEX6_RE.test(trimmed) ? trimmed.toLowerCase() : null;
  }

  function normalizeHexInput(raw) {
    if (typeof raw !== "string") return null;
    const trimmed = raw.trim();
    const prefixed = trimmed.startsWith("#") ? trimmed : /^[0-9a-f]{6}$/i.test(trimmed) ? `#${trimmed}` : trimmed;
    return sanitizeHexStrict(prefixed);
  }

  function hexToRgb(hex) {
    const clean = sanitizeHexStrict(hex) || "#000000";
    return {
      r: parseInt(clean.slice(1, 3), 16),
      g: parseInt(clean.slice(3, 5), 16),
      b: parseInt(clean.slice(5, 7), 16),
    };
  }

  function rgbToHex(rgb) {
    const clamp = (n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0");
    return `#${clamp(rgb.r)}${clamp(rgb.g)}${clamp(rgb.b)}`;
  }

  function mixRgb(a, b, t) {
    return {
      r: Math.round(a.r + (b.r - a.r) * t),
      g: Math.round(a.g + (b.g - a.g) * t),
      b: Math.round(a.b + (b.b - a.b) * t),
    };
  }

  function rgbaStr(rgb, alpha) {
    const a = Math.round(Math.max(0, Math.min(1, alpha)) * 1000) / 1000;
    return `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, ${a})`;
  }

  function rgbDist(a, b) {
    return Math.sqrt((a.r - b.r) ** 2 + (a.g - b.g) ** 2 + (a.b - b.b) ** 2);
  }

  function rgbToHsl(rgb) {
    const r = rgb.r / 255;
    const g = rgb.g / 255;
    const b = rgb.b / 255;
    const max = Math.max(r, g, b);
    const min = Math.min(r, g, b);
    const l = (max + min) / 2;
    if (max === min) return { h: 0, s: 0, l };
    const d = max - min;
    const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    let h = 0;
    if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    return { h: (h * 60 + 360) % 360, s, l };
  }

  function hslToRgb(h, s, l) {
    const hh = ((h % 360) + 360) % 360;
    const ss = Math.max(0, Math.min(1, s));
    const ll = Math.max(0, Math.min(1, l));
    const c = (1 - Math.abs(2 * ll - 1)) * ss;
    const x = c * (1 - Math.abs(((hh / 60) % 2) - 1));
    const m = ll - c / 2;
    let r = 0;
    let g = 0;
    let b = 0;
    if (hh < 60) { r = c; g = x; }
    else if (hh < 120) { r = x; g = c; }
    else if (hh < 180) { g = c; b = x; }
    else if (hh < 240) { g = x; b = c; }
    else if (hh < 300) { r = x; b = c; }
    else { r = c; b = x; }
    return {
      r: Math.round((r + m) * 255),
      g: Math.round((g + m) * 255),
      b: Math.round((b + m) * 255),
    };
  }

  function circularHueDist(a, b) {
    const diff = Math.abs(((a - b + 540) % 360) - 180);
    return diff;
  }

  function relativeLuminance(rgb) {
    const lin = (c) => {
      const s = c / 255;
      return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * lin(rgb.r) + 0.7152 * lin(rgb.g) + 0.0722 * lin(rgb.b);
  }

  function contrastRatio(rgbA, rgbB) {
    const la = relativeLuminance(rgbA);
    const lb = relativeLuminance(rgbB);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }

  function deriveAutoSurface(canvasHex, scheme, surfaceStyle = "layered") {
    const cRgb = hexToRgb(canvasHex);
    if (scheme === "dark") {
      if (canvasHex === "#000000") {
        return surfaceStyle === "contrast" ? "#1d1d26" : "#18181f";
      }
      const boost = surfaceStyle === "contrast" ? 0.145 : surfaceStyle === "solid" ? 0.125 : 0.115;
      return rgbToHex(mixRgb(cRgb, RGB_WHITE, boost));
    }
    const cLum = relativeLuminance(cRgb);
    if (cLum > 0.94) {
      return "#ffffff";
    }
    return rgbToHex(mixRgb(cRgb, RGB_WHITE, surfaceStyle === "contrast" ? 0.88 : 0.80));
  }

  function pickOnAccent(accentRgb) {
    const cDark = contrastRatio(accentRgb, RGB_NEAR_BLACK);
    const cLight = contrastRatio(accentRgb, RGB_WHITE);
    if (cLight >= 4.5 && cLight >= cDark * 0.85) {
      return "#ffffff";
    }
    if (cDark >= cLight) {
      return cDark >= 4.5 ? "#09090b" : "#000000";
    }
    return cLight >= 4.5 ? "#ffffff" : "#000000";
  }

  function blendOverRgb(fg, bg, alpha) {
    const a = Math.max(0, Math.min(1, alpha));
    return {
      r: Math.round(fg.r * a + bg.r * (1 - a)),
      g: Math.round(fg.g * a + bg.g * (1 - a)),
      b: Math.round(fg.b * a + bg.b * (1 - a)),
    };
  }

  function deriveAccessibleAccentInk(accentRgb, canvasRgb, surfaceRgb, scheme, extraSurfaces = []) {
    const inkRef = scheme === "dark" ? hexToRgb("#f5f5f7") : hexToRgb("#141416");
    const surfaces = [canvasRgb, surfaceRgb, ...extraSurfaces].filter(Boolean);
    const minC = (rgb) => Math.min(...surfaces.map((bg) => contrastRatio(rgb, bg)));
    if (minC(accentRgb) >= 4.75) return rgbToHex(accentRgb);
    let best = accentRgb;
    for (let step = 1; step <= 20; step += 1) {
      best = mixRgb(accentRgb, inkRef, step / 20);
      if (minC(best) >= 4.75) break;
    }
    return rgbToHex(best);
  }

  function guardAccentVisibility(accentRgb, canvasRgb, surfaceRgb, isDark) {
    const minC = (rgb) => Math.min(contrastRatio(rgb, canvasRgb), contrastRatio(rgb, surfaceRgb));
    if (minC(accentRgb) >= 2.8) return { rgb: accentRgb, adjusted: false };
    const target = isDark ? hexToRgb("#f5f5f7") : hexToRgb("#141418");
    const minTarget = isDark ? 4.5 : 4.8;
    const hsl = rgbToHsl(accentRgb);
    if (hsl.s >= 0.18) {
      let best = accentRgb;
      for (let step = 1; step <= 14; step += 1) {
        const nextL = isDark
          ? Math.min(0.86, hsl.l + (0.86 - hsl.l) * (step / 14))
          : Math.max(0.20, hsl.l - (hsl.l - 0.20) * (step / 14));
        best = hslToRgb(hsl.h, Math.min(0.85, Math.max(0.35, hsl.s)), nextL);
        if (minC(best) >= minTarget) return { rgb: best, adjusted: true };
      }
    }
    let bestMix = accentRgb;
    for (let step = 1; step <= 14; step += 1) {
      bestMix = mixRgb(accentRgb, target, step / 14);
      if (minC(bestMix) >= minTarget) break;
    }
    return { rgb: bestMix, adjusted: true };
  }

  function ensureReadableInk(baseRgb, canvasRgb, surfaceRgb, isDark, minRatio, extraSurfaces = []) {
    const target = isDark ? RGB_WHITE : RGB_NEAR_BLACK;
    const surfaces = [canvasRgb, surfaceRgb, ...extraSurfaces].filter(Boolean);
    const minC = (rgb) => Math.min(...surfaces.map((bg) => contrastRatio(rgb, bg)));
    if (minC(baseRgb) >= minRatio) return rgbToHex(baseRgb);
    let best = baseRgb;
    for (let step = 1; step <= 16; step += 1) {
      best = mixRgb(baseRgb, target, step / 16);
      if (minC(best) >= minRatio) break;
    }
    return rgbToHex(best);
  }

  function deriveHarmonicSemanticTokens(accentRgb, canvasRgb, surfaceRgb, isDark, slotPalette, autoGuard, elevatedRgb = null, accentSoftOnCardRgb = null) {
    const accHsl = rgbToHsl(accentRgb);
    const hasAccentChroma = accHsl.s >= 0.18;
    const baseRoles = isDark
      ? {
          emerald: { h: 155, s: 0.68, l: 0.54 },
          amber: { h: 36, s: 0.85, l: 0.58 },
          rose: { h: 350, s: 0.82, l: 0.66 },
          teal: { h: 262, s: 0.62, l: 0.74 },
        }
      : {
          emerald: { h: 158, s: 0.76, l: 0.28 },
          amber: { h: 34, s: 0.94, l: 0.36 },
          rose: { h: 346, s: 0.72, l: 0.44 },
          teal: { h: 248, s: 0.42, l: 0.44 },
        };

    const shiftIfClashing = (spec, fallbackShift) => {
      if (!autoGuard || !hasAccentChroma) return { h: spec.h, shifted: false };
      if (circularHueDist(accHsl.h, spec.h) >= 24) return { h: spec.h, shifted: false };
      const candPlus = (spec.h + fallbackShift + 360) % 360;
      const candMinus = (spec.h - fallbackShift + 360) % 360;
      const chosen = circularHueDist(accHsl.h, candPlus) >= circularHueDist(accHsl.h, candMinus)
        ? candPlus
        : candMinus;
      return { h: chosen, shifted: true };
    };

    const shifts = {
      emerald: shiftIfClashing(baseRoles.emerald, 28),
      amber: shiftIfClashing(baseRoles.amber, 22),
      rose: shiftIfClashing(baseRoles.rose, 24),
      teal: shiftIfClashing(baseRoles.teal, 30),
    };
    const anySlotShifted = Object.values(shifts).some((item) => item.shifted);

    const slotAlpha = slotPalette === "vivid"
      ? (isDark ? 0.21 : 0.16)
      : slotPalette === "minimal"
        ? (isDark ? 0.08 : 0.055)
        : (isDark ? 0.14 : 0.10);
    const slotBorderAlpha = slotPalette === "vivid"
      ? (isDark ? 0.48 : 0.40)
      : slotPalette === "minimal"
        ? (isDark ? 0.22 : 0.18)
        : (isDark ? 0.34 : 0.27);
    const softAlpha = isDark ? 0.15 : 0.11;

    const buildRole = (key, spec) => {
      const rgb = hslToRgb(shifts[key].h, spec.s, spec.l);
      const inkBase = hslToRgb(shifts[key].h, Math.min(0.88, spec.s + 0.06), isDark ? 0.80 : 0.24);
      const slotOnCard = blendOverRgb(rgb, surfaceRgb, slotAlpha);
      const slotOnElev = elevatedRgb ? blendOverRgb(rgb, elevatedRgb, slotAlpha) : null;
      const softOnCard = blendOverRgb(rgb, surfaceRgb, softAlpha);
      const softOnAccentCard = accentSoftOnCardRgb ? blendOverRgb(rgb, accentSoftOnCardRgb, softAlpha) : null;
      const inkHex = ensureReadableInk(
        inkBase,
        canvasRgb,
        surfaceRgb,
        isDark,
        4.75,
        [elevatedRgb, slotOnCard, slotOnElev, softOnCard, softOnAccentCard]
      );
      return { rgb, hex: rgbToHex(rgb), on: pickOnAccent(rgb), ink: inkHex };
    };

    const em = buildRole("emerald", baseRoles.emerald);
    const am = buildRole("amber", baseRoles.amber);
    const ro = buildRole("rose", baseRoles.rose);
    const te = buildRole("teal", baseRoles.teal);

    const d1Base = isDark ? mixRgb(RGB_WHITE, canvasRgb, 0.10) : mixRgb(RGB_NEAR_BLACK, canvasRgb, 0.08);
    const d1Alpha = slotPalette === "vivid" ? (isDark ? 0.15 : 0.11) : slotPalette === "minimal" ? (isDark ? 0.065 : 0.045) : (isDark ? 0.105 : 0.075);
    const d1OnCard = blendOverRgb(d1Base, surfaceRgb, d1Alpha);
    const d1Ink = ensureReadableInk(
      isDark ? hexToRgb("#f5f5f7") : hexToRgb("#141416"),
      canvasRgb,
      surfaceRgb,
      isDark,
      7.0,
      [elevatedRgb, d1OnCard]
    );

    return {
      shifted: anySlotShifted,
      tokens: {
        "--emerald": em.hex,
        "--emerald-live": em.hex,
        "--on-emerald": em.on,
        "--emerald-soft": rgbaStr(em.rgb, isDark ? 0.14 : 0.10),
        "--emerald-border": rgbaStr(em.rgb, isDark ? 0.34 : 0.28),
        "--emerald-ink": em.ink,
        "--amber": am.hex,
        "--amber-soft": rgbaStr(am.rgb, isDark ? 0.15 : 0.11),
        "--amber-border": rgbaStr(am.rgb, isDark ? 0.35 : 0.28),
        "--amber-ink": am.ink,
        "--rose": ro.hex,
        "--on-rose": ro.on,
        "--rose-soft": rgbaStr(ro.rgb, isDark ? 0.15 : 0.10),
        "--rose-border": rgbaStr(ro.rgb, isDark ? 0.36 : 0.28),
        "--rose-ink": ro.ink,
        "--teal": te.hex,
        "--teal-soft": rgbaStr(te.rgb, isDark ? 0.14 : 0.10),
        "--teal-border": rgbaStr(te.rgb, isDark ? 0.32 : 0.26),
        "--teal-ink": te.ink,
        "--slot-d1-dot": rgbToHex(d1Base),
        "--slot-d1-bg": rgbaStr(d1Base, slotPalette === "vivid" ? (isDark ? 0.15 : 0.11) : slotPalette === "minimal" ? (isDark ? 0.065 : 0.045) : (isDark ? 0.105 : 0.075)),
        "--slot-d1-border": rgbaStr(d1Base, slotPalette === "vivid" ? 0.36 : slotPalette === "minimal" ? 0.18 : 0.26),
        "--slot-d1-ink": d1Ink,
        "--slot-swap-bg": rgbaStr(am.rgb, slotAlpha),
        "--slot-swap-border": rgbaStr(am.rgb, slotBorderAlpha),
        "--slot-focus-bg": rgbaStr(em.rgb, slotAlpha),
        "--slot-focus-border": rgbaStr(em.rgb, slotBorderAlpha),
        "--slot-retake-bg": rgbaStr(ro.rgb, slotAlpha),
        "--slot-retake-border": rgbaStr(ro.rgb, slotBorderAlpha),
        "--slot-light-bg": rgbaStr(te.rgb, slotAlpha),
        "--slot-light-border": rgbaStr(te.rgb, slotBorderAlpha),
      },
      roleStroke: {
        d1_keep: rgbToHex(d1Base),
        d1_swap: am.hex,
        retake: ro.hex,
        focus: em.hex,
        light: te.hex,
      },
      roleBg: {
        d1_keep: rgbaStr(d1Base, isDark ? 0.12 : 0.08),
        d1_swap: rgbaStr(am.rgb, isDark ? 0.18 : 0.12),
        retake: rgbaStr(ro.rgb, isDark ? 0.18 : 0.11),
        focus: rgbaStr(em.rgb, isDark ? 0.17 : 0.11),
        light: rgbaStr(te.rgb, isDark ? 0.16 : 0.10),
      },
    };
  }

  function sanitizeCustomConfig(raw, fallback = DEFAULT_CUSTOM_THEME) {
    const obj = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    const canvas = sanitizeHexStrict(obj.canvas) || fallback.canvas;
    const accent = sanitizeHexStrict(obj.accent) || fallback.accent;
    const scheme = relativeLuminance(hexToRgb(canvas)) >= 0.20 ? "light" : "dark";
    const surfaceStyle = VALID_SURFACE_STYLES.has(obj.surfaceStyle)
      ? obj.surfaceStyle
      : fallback.surfaceStyle || "layered";
    const radiusPreset = VALID_RADIUS_PRESETS.has(obj.radiusPreset)
      ? obj.radiusPreset
      : fallback.radiusPreset || "balanced";
    const slotPalette = VALID_SLOT_PALETTES.has(obj.slotPalette)
      ? obj.slotPalette
      : fallback.slotPalette || "balanced";
    const atmosphere = VALID_ATMOSPHERES.has(obj.atmosphere)
      ? obj.atmosphere
      : fallback.atmosphere || "subtle";
    const autoGuard = typeof obj.autoGuard === "boolean"
      ? obj.autoGuard
      : fallback.autoGuard !== false;
    const autoSurface = typeof obj.autoSurface === "boolean" ? obj.autoSurface : fallback.autoSurface;
    const manualSurface = sanitizeHexStrict(obj.surface);
    const surface = autoSurface || !manualSurface
      ? deriveAutoSurface(canvas, scheme, surfaceStyle)
      : manualSurface;
    return {
      canvas,
      surface,
      autoSurface,
      accent,
      surfaceStyle,
      radiusPreset,
      slotPalette,
      atmosphere,
      autoGuard,
    };
  }

  function parseStoredCustomThemeStrict() {
    try {
      const rawStr = localStorage.getItem(CUSTOM_THEME_STORAGE_KEY);
      if (!rawStr) return null;
      const parsed = JSON.parse(rawStr);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
      const canvas = sanitizeHexStrict(parsed.canvas);
      const accent = sanitizeHexStrict(parsed.accent);
      if (!canvas || !accent) return null;
      return sanitizeCustomConfig(parsed, DEFAULT_CUSTOM_THEME);
    } catch {
      return null;
    }
  }

  function loadCustomThemeConfig() {
    return parseStoredCustomThemeStrict() || { ...DEFAULT_CUSTOM_THEME };
  }

  function saveCustomThemeConfig(cfg) {
    try {
      localStorage.setItem(CUSTOM_THEME_STORAGE_KEY, JSON.stringify(cfg));
    } catch {
      // Ignore storage errors.
    }
  }

  function encodeCustomThemeCode(cfg = customThemeConfig) {
    const clean = sanitizeCustomConfig(cfg);
    return (
      `${CUSTOM_CODE_PREFIX}${clean.canvas.slice(1)}-${clean.surface.slice(1)}-${clean.autoSurface ? 1 : 0}` +
      `-${clean.accent.slice(1)}-${clean.surfaceStyle}-${clean.radiusPreset}-${clean.slotPalette}-${clean.atmosphere}-${clean.autoGuard ? 1 : 0}`
    );
  }

  function decodeCustomThemeCode(rawCode) {
    if (typeof rawCode !== "string") return null;
    const trimmed = rawCode.trim();
    if (!trimmed.startsWith(CUSTOM_CODE_PREFIX)) return null;
    const parts = trimmed.slice(CUSTOM_CODE_PREFIX.length).split("-");
    if (parts.length !== 9) return null;
    const [cvHex, sfHex, autoS, acHex, style, radius, slots, atmos, guard] = parts;
    const canvas = sanitizeHexStrict(`#${cvHex}`);
    const surface = sanitizeHexStrict(`#${sfHex}`);
    const accent = sanitizeHexStrict(`#${acHex}`);
    if (!canvas || !surface || !accent) return null;
    if (!VALID_SURFACE_STYLES.has(style) || !VALID_RADIUS_PRESETS.has(radius)) return null;
    if (!VALID_SLOT_PALETTES.has(slots) || !VALID_ATMOSPHERES.has(atmos)) return null;
    if ((autoS !== "0" && autoS !== "1") || (guard !== "0" && guard !== "1")) return null;
    return sanitizeCustomConfig({
      canvas,
      surface,
      autoSurface: autoS === "1",
      accent,
      surfaceStyle: style,
      radiusPreset: radius,
      slotPalette: slots,
      atmosphere: atmos,
      autoGuard: guard === "1",
    });
  }

  function loadSavedCustomPresets() {
    try {
      const raw = localStorage.getItem(CUSTOM_PRESETS_STORAGE_KEY);
      if (!raw) return [];
      const arr = JSON.parse(raw);
      if (!Array.isArray(arr)) return [];
      const out = [];
      for (let i = 0; i < arr.length && out.length < MAX_SAVED_CUSTOM_PRESETS; i += 1) {
        const item = arr[i];
        if (!item || typeof item !== "object") continue;
        const canvas = sanitizeHexStrict(item.canvas);
        const accent = sanitizeHexStrict(item.accent);
        if (!canvas || !accent) continue;
        const cfg = sanitizeCustomConfig(item);
        const id = typeof item.id === "string" && item.id.trim() ? item.id.trim().slice(0, 36) : encodeCustomThemeCode(cfg);
        const name = typeof item.name === "string" && item.name.trim()
          ? item.name.trim().slice(0, 24)
          : `${cfg.canvas.toUpperCase().slice(1, 4)}·${cfg.accent.toUpperCase().slice(1, 4)}`;
        out.push({ id, name, ...cfg });
      }
      return out;
    } catch {
      return [];
    }
  }

  function persistSavedCustomPresets(list) {
    try {
      localStorage.setItem(CUSTOM_PRESETS_STORAGE_KEY, JSON.stringify(list.slice(0, MAX_SAVED_CUSTOM_PRESETS)));
    } catch {
      // Ignore storage errors.
    }
  }

  function saveCurrentCustomPreset(customName = "") {
    const cfg = sanitizeCustomConfig(customThemeConfig);
    const code = encodeCustomThemeCode(cfg);
    const existing = loadSavedCustomPresets().filter((item) => encodeCustomThemeCode(item) !== code);
    const idxNum = existing.length + 1;
    const cleanName = typeof customName === "string" && customName.trim()
      ? customName.trim().slice(0, 24)
      : `Bộ ${idxNum}`;
    const next = [{ id: `cp_${Date.now().toString(36)}`, name: cleanName, ...cfg }, ...existing].slice(
      0,
      MAX_SAVED_CUSTOM_PRESETS
    );
    persistSavedCustomPresets(next);
    syncCustomStudioUi();
    return next;
  }

  function deleteSavedCustomPreset(presetId) {
    const next = loadSavedCustomPresets().filter((item) => item.id !== presetId);
    persistSavedCustomPresets(next);
    syncCustomStudioUi();
    return next;
  }

  function prefersReducedTransparency() {
    return Boolean(window.matchMedia?.("(prefers-reduced-transparency: reduce)")?.matches);
  }

  function deriveCustomTheme(rawConfig, reduceAlpha = prefersReducedTransparency()) {
    const cfg = sanitizeCustomConfig(rawConfig);
    const cRgb = hexToRgb(cfg.canvas);
    let sRgb = hexToRgb(cfg.surface);
    const rawARgb = hexToRgb(cfg.accent);
    const cLum = relativeLuminance(cRgb);
    const isDark = cLum < 0.20;
    const scheme = isDark ? "dark" : "light";
    const style = cfg.surfaceStyle;
    const guardsApplied = [];

    // Anti-Clash Guard 1: Keep manual surface polarity & layer separation sane when autoGuard is enabled
    let effectiveSurface = cfg.surface;
    if (cfg.autoGuard && !cfg.autoSurface) {
      const sLum = relativeLuminance(sRgb);
      const sIsDark = sLum < 0.20;
      if (sIsDark !== isDark) {
        effectiveSurface = deriveAutoSurface(cfg.canvas, scheme, style);
        sRgb = hexToRgb(effectiveSurface);
        guardsApplied.push("surface");
      } else if (!(scheme === "light" && cLum > 0.94) && rgbDist(cRgb, sRgb) < 14) {
        effectiveSurface = deriveAutoSurface(cfg.canvas, scheme, style);
        sRgb = hexToRgb(effectiveSurface);
        guardsApplied.push("layers");
      }
    }

    // Anti-Clash Guard 2: Keep accent visibly separated from BOTH canvas and card surface
    let effARgb = rawARgb;
    if (cfg.autoGuard) {
      const guarded = guardAccentVisibility(rawARgb, cRgb, sRgb, isDark);
      effARgb = guarded.rgb;
      if (guarded.adjusted) guardsApplied.push("accent");
    }
    const effectiveAccent = rgbToHex(effARgb);
    const aLum = relativeLuminance(effARgb);

    // True 5-Tier Monotonic Surface Ladder (never inverted, handles pure-white canvas gracefully!)
    const isPureWhiteLight = !isDark && cLum > 0.94;
    const contrastBoost = style === "contrast" ? 1.3 : 1.0;
    const recessedRgb = isDark
      ? mixRgb(cRgb, sRgb, 0.34)
      : isPureWhiteLight
        ? RGB_LIGHT_RECESS
        : mixRgb(cRgb, RGB_DARK_TINT, 0.065 * contrastBoost);
    const paneRgb = isDark
      ? mixRgb(cRgb, sRgb, 0.64)
      : isPureWhiteLight
        ? RGB_LIGHT_PANE
        : mixRgb(cRgb, sRgb, 0.56);
    const cardRgb = sRgb;
    const elevatedRgb = isDark
      ? mixRgb(sRgb, RGB_WHITE, 0.065 * contrastBoost)
      : mixRgb(sRgb, RGB_WHITE, 0.85);
    const hoverRgb = isDark
      ? mixRgb(sRgb, RGB_WHITE, 0.095 * contrastBoost)
      : RGB_WHITE;
    const calmRgb = isDark ? paneRgb : mixRgb(cRgb, sRgb, 0.62);
    const floatRgb = isDark ? elevatedRgb : RGB_WHITE;
    const segActiveRgb = isDark ? mixRgb(sRgb, RGB_WHITE, 0.14 * contrastBoost) : RGB_WHITE;
    const disabledRgb = isDark ? paneRgb : mixRgb(recessedRgb, cRgb, 0.35);

    const wellTintRgb = isDark ? RGB_WHITE : RGB_DARK_TINT;
    const wellOnElevatedRgb = blendOverRgb(wellTintRgb, elevatedRgb, 0.065);
    const wellOnCardRgb = blendOverRgb(wellTintRgb, cardRgb, 0.08);
    const accentSoftAlpha = isDark ? 0.15 : 0.11;
    const accentSoftOnCardRgb = blendOverRgb(effARgb, cardRgb, accentSoftAlpha);
    const accentSoftOnElevRgb = blendOverRgb(effARgb, elevatedRgb, accentSoftAlpha);
    const accentSoftOnPaneRgb = blendOverRgb(effARgb, paneRgb, accentSoftAlpha);
    const accentSoftOnRecessedRgb = blendOverRgb(effARgb, recessedRgb, accentSoftAlpha);
    const wellOnSelectedCardRgb = blendOverRgb(wellTintRgb, accentSoftOnCardRgb, 0.08);

    // Guarantee ink hierarchy against canvas, card, elevated & recessed wells (honest WCAG AA/AAA)
    const minInkTarget = style === "contrast" ? 8.5 : 7.0;
    const minSecTarget = style === "contrast" ? 6.0 : 5.0;
    const minMutedTarget = style === "contrast" ? 5.2 : 4.65;
    const inkBase = isDark ? hexToRgb("#f5f5f7") : hexToRgb("#141416");
    const inkSecBase = isDark ? mixRgb(hexToRgb("#c6c6d0"), cRgb, 0.08) : mixRgb(hexToRgb("#46464e"), cRgb, 0.06);
    const inkMutBase = isDark ? mixRgb(hexToRgb("#9d9da9"), cRgb, 0.08) : mixRgb(hexToRgb("#5b5b65"), cRgb, 0.06);
    const ink = ensureReadableInk(inkBase, cRgb, sRgb, isDark, minInkTarget, [elevatedRgb]);
    const inkSecondary = ensureReadableInk(inkSecBase, cRgb, sRgb, isDark, minSecTarget, [elevatedRgb, wellOnCardRgb, wellOnSelectedCardRgb]);
    const inkMuted = ensureReadableInk(inkMutBase, cRgb, sRgb, isDark, minMutedTarget, [elevatedRgb, wellOnElevatedRgb, wellOnCardRgb, wellOnSelectedCardRgb]);

    const onAccent = pickOnAccent(effARgb);
    const accentInk = deriveAccessibleAccentInk(effARgb, cRgb, sRgb, scheme, [
      elevatedRgb,
      paneRgb,
      recessedRgb,
      accentSoftOnCardRgb,
      accentSoftOnElevRgb,
      accentSoftOnPaneRgb,
      accentSoftOnRecessedRgb,
    ]);
    const accentHover = isDark
      ? aLum > 0.85 ? "#ffffff" : rgbToHex(mixRgb(effARgb, RGB_WHITE, 0.14))
      : aLum < 0.04 ? rgbToHex(mixRgb(effARgb, RGB_WHITE, 0.12)) : rgbToHex(mixRgb(effARgb, RGB_NEAR_BLACK, 0.14));

    const bgMesh = cfg.atmosphere === "clean" || (cfg.canvas === "#000000" && cfg.atmosphere !== "ambient")
      ? "none"
      : isDark
        ? `radial-gradient(ellipse 58% 48% at 14% 10%, ${rgbaStr(effARgb, cfg.atmosphere === "ambient" ? 0.13 : 0.065)}, transparent 62%), radial-gradient(ellipse 52% 46% at 86% 88%, ${rgbaStr(sRgb, cfg.atmosphere === "ambient" ? 0.24 : 0.14)}, transparent 60%)`
        : `radial-gradient(ellipse 60% 52% at 12% 10%, ${rgbaStr(effARgb, cfg.atmosphere === "ambient" ? 0.11 : 0.055)}, transparent 62%), radial-gradient(ellipse 56% 48% at 88% 88%, ${rgbaStr(sRgb, cfg.atmosphere === "ambient" ? 0.22 : 0.14)}, transparent 60%)`;

    const solidMode = reduceAlpha || style === "solid";
    const isGlass = !solidMode && style === "glass";
    const aRec = solidMode ? 1 : isGlass ? (isDark ? 0.78 : 0.74) : (isDark ? 0.92 : 0.90);
    const aPane = solidMode ? 1 : isGlass ? (isDark ? 0.80 : 0.78) : (isDark ? 0.93 : 0.92);
    const aCard = solidMode ? 1 : isGlass ? (isDark ? 0.86 : 0.86) : (isDark ? 0.95 : 0.96);
    const aElev = solidMode ? 1 : isGlass ? 0.94 : 0.98;
    const aHover = solidMode ? 1 : isGlass ? 0.92 : 0.98;
    const aCalm = solidMode ? 1 : isGlass ? 0.84 : 0.94;
    const aFloat = solidMode ? 1 : isGlass ? 0.95 : 0.99;
    const aDis = solidMode ? 1 : isDark ? 0.56 : 0.68;

    const blurRec = solidMode ? "none" : isGlass ? "blur(18px) saturate(140%)" : "blur(12px) saturate(115%)";
    const blurPane = solidMode ? "none" : isGlass ? "blur(26px) saturate(150%)" : "blur(18px) saturate(120%)";
    const blurCard = solidMode ? "none" : isGlass ? "blur(24px) saturate(145%)" : "blur(18px) saturate(120%)";
    const blurElev = solidMode ? "none" : isGlass ? "blur(30px) saturate(155%)" : "blur(22px) saturate(125%)";

    // Harmonized tinted borders & multi-layer elevation shadows
    const borderTint = isDark
      ? mixRgb(RGB_WHITE, sRgb, 0.14)
      : mixRgb(RGB_DARK_TINT, cRgb, 0.12);
    const borderScale = style === "contrast" ? 1.55 : style === "glass" ? 1.25 : 1.0;
    const bAlpha = (base) => Math.min(0.45, base * borderScale);
    const shadowRgb = isDark ? { r: 0, g: 0, b: 0 } : mixRgb(RGB_DARK_TINT, cRgb, 0.18);

    const shadowSm = isDark
      ? `inset 0 1px 0 ${rgbaStr(borderTint, bAlpha(0.09))}, 0 2px 10px ${rgbaStr(shadowRgb, 0.52)}`
      : `0 0 0 1px ${rgbaStr(borderTint, bAlpha(0.06))}, 0 1px 2px ${rgbaStr(shadowRgb, 0.07)}, 0 4px 12px -4px ${rgbaStr(shadowRgb, 0.09)}`;
    const shadowMd = isDark
      ? `inset 0 1px 0 ${rgbaStr(borderTint, bAlpha(0.11))}, 0 12px 30px ${rgbaStr(shadowRgb, 0.64)}`
      : `0 0 0 1px ${rgbaStr(borderTint, bAlpha(0.06))}, 0 2px 8px ${rgbaStr(shadowRgb, 0.07)}, 0 14px 28px -10px ${rgbaStr(shadowRgb, 0.12)}`;
    const shadowLg = isDark
      ? `inset 0 1px 0 ${rgbaStr(borderTint, bAlpha(0.12))}, 0 22px 48px ${rgbaStr(shadowRgb, 0.76)}`
      : `0 0 0 1px ${rgbaStr(borderTint, bAlpha(0.07))}, 0 6px 16px ${rgbaStr(shadowRgb, 0.09)}, 0 24px 46px -14px ${rgbaStr(shadowRgb, 0.17)}`;
    const shadowFloat = isDark
      ? `inset 0 1px 0 ${rgbaStr(borderTint, bAlpha(0.14))}, 0 24px 56px -8px ${rgbaStr(shadowRgb, 0.86)}, 0 0 0 1px ${rgbaStr(borderTint, bAlpha(0.11))}`
      : `0 0 0 1px ${rgbaStr(borderTint, bAlpha(0.09))}, 0 18px 44px -10px ${rgbaStr(shadowRgb, 0.20)}, 0 4px 12px ${rgbaStr(shadowRgb, 0.09)}`;

    const brandBg = isDark ? rgbToHex(mixRgb(sRgb, effARgb, 0.15)) : effectiveAccent;
    const brandBgRgb = hexToRgb(brandBg);
    const brandFg = isDark ? ink : onAccent;
    const brandArrow = isDark
      ? aLum > 0.78
        ? "#34d399"
        : contrastRatio(effARgb, brandBgRgb) >= 3.0 ? effectiveAccent : accentInk
      : contrastRatio(RGB_EMERALD, brandBgRgb) >= 3.0 ? "#34d399" : onAccent;

    const rad = RADIUS_SCALES[cfg.radiusPreset] || RADIUS_SCALES.balanced;
    const semantic = deriveHarmonicSemanticTokens(
      effARgb,
      cRgb,
      sRgb,
      isDark,
      cfg.slotPalette,
      cfg.autoGuard,
      elevatedRgb,
      accentSoftOnCardRgb
    );
    if (semantic.shifted) guardsApplied.push("slots");

    const tokens = {
      "--canvas": cfg.canvas,
      "--bg-mesh": bgMesh,
      "--ink": ink,
      "--ink-secondary": inkSecondary,
      "--ink-muted": inkMuted,
      "--accent": effectiveAccent,
      "--accent-hover": accentHover,
      "--on-accent": onAccent,
      "--accent-soft": rgbaStr(effARgb, isDark ? 0.15 : 0.11),
      "--accent-border": rgbaStr(effARgb, isDark ? 0.38 : 0.32),
      "--accent-ring": rgbaStr(effARgb, isDark ? 0.40 : 0.30),
      "--accent-ink": accentInk,
      "--accent-glow": rgbaStr(effARgb, isDark ? 0.14 : 0.11),
      "--accent-shadow": isDark && aLum > 0.70 ? "rgba(0, 0, 0, 0.58)" : rgbaStr(effARgb, isDark ? 0.24 : 0.24),
      "--brand-bg": brandBg,
      "--brand-fg": brandFg,
      "--brand-border": rgbaStr(effARgb, isDark ? 0.34 : 0.34),
      "--brand-arrow": brandArrow,
      "--title-accent-ink": accentInk,
      "--beam-1": rgbaStr(effARgb, isDark ? 0.54 : 0.48),
      "--beam-2": rgbaStr(hexToRgb(accentInk), isDark ? 0.23 : 0.20),
      "--beam-3": rgbaStr(effARgb, isDark ? 0.35 : 0.30),
      "--glass-recessed": rgbaStr(recessedRgb, aRec),
      "--glass-pane": rgbaStr(paneRgb, aPane),
      "--glass-card": rgbaStr(cardRgb, aCard),
      "--glass-elevated": rgbaStr(elevatedRgb, aElev),
      "--glass-well": rgbaStr(borderTint, isDark ? 0.065 : 0.06),
      "--glass-hover": rgbaStr(hoverRgb, aHover),
      "--surface-calm": rgbaStr(calmRgb, aCalm),
      "--surface-float": rgbaStr(floatRgb, aFloat),
      "--surface-disabled": rgbaStr(disabledRgb, aDis),
      "--blur-recessed": blurRec,
      "--blur-pane": blurPane,
      "--blur-card": blurCard,
      "--blur-elevated": blurElev,
      "--glass-border": rgbaStr(borderTint, bAlpha(isDark ? 0.11 : 0.11)),
      "--glass-border-strong": rgbaStr(borderTint, bAlpha(isDark ? 0.19 : 0.18)),
      "--border-float": rgbaStr(borderTint, bAlpha(isDark ? 0.21 : 0.17)),
      "--hairline": rgbaStr(borderTint, bAlpha(isDark ? 0.09 : 0.09)),
      "--hairline-strong": rgbaStr(borderTint, bAlpha(isDark ? 0.17 : 0.16)),
      "--specular-rim": isDark ? rgbaStr(borderTint, bAlpha(0.15)) : "rgba(255, 255, 255, 0.95)",
      "--specular-rim-soft": isDark ? rgbaStr(borderTint, bAlpha(0.08)) : "rgba(255, 255, 255, 0.78)",
      "--control-bg": isDark ? rgbToHex(mixRgb(cRgb, sRgb, 0.84)) : rgbToHex(mixRgb(sRgb, RGB_WHITE, 0.55)),
      "--control-bg-hover": isDark ? rgbToHex(mixRgb(sRgb, RGB_WHITE, 0.08)) : "#ffffff",
      "--card-bg": effectiveSurface,
      "--card-bg-hover": rgbToHex(hoverRgb),
      "--subcard-bg": rgbToHex(recessedRgb),
      "--table-bg": isDark ? rgbToHex(mixRgb(cRgb, recessedRgb, 0.85)) : rgbToHex(paneRgb),
      "--table-head-bg": isDark ? rgbToHex(mixRgb(cRgb, sRgb, 0.78)) : rgbToHex(mixRgb(recessedRgb, cRgb, 0.25)),
      "--seg-active-bg": rgbToHex(segActiveRgb),
      "--btn-sec-bg": isDark ? rgbaStr(borderTint, 0.08) : rgbToHex(paneRgb),
      "--btn-sec-hover": isDark ? rgbaStr(borderTint, 0.14) : "#ffffff",
      "--bar-tint": rgbaStr(borderTint, 0.03),
      "--well-hover": isDark ? rgbaStr(borderTint, 0.10) : "rgba(255, 255, 255, 0.82)",
      "--select-option-bg": effectiveSurface,
      "--toast-bg": isDark ? rgbToHex(elevatedRgb) : "#18181b",
      "--switch-track": rgbaStr(borderTint, isDark ? 0.17 : 0.19),
      "--switch-track-border": rgbaStr(borderTint, isDark ? 0.22 : 0.17),
      "--switch-thumb-checked": onAccent,
      "--seat-tag-bg": isDark ? rgbaStr(recessedRgb, 0.86) : rgbaStr(RGB_WHITE, 0.94),
      "--gpa-dot-ring": rgbToHex(paneRgb),
      "--scrollbar-thumb": rgbaStr(borderTint, isDark ? 0.21 : 0.22),
      "--scrollbar-thumb-hover": rgbaStr(borderTint, isDark ? 0.35 : 0.36),
      "--shadow-sm": shadowSm,
      "--shadow-md": shadowMd,
      "--shadow-lg": shadowLg,
      "--shadow-float": shadowFloat,
      "--control-radius": rad.control,
      "--radius-sm": rad.sm,
      "--radius-md": rad.md,
      "--radius-lg": rad.lg,
      "--radius-xl": rad.xl,
      "--radius-2xl": rad.x2,
      ...semantic.tokens,
    };

    const inkRgb = hexToRgb(ink);
    const contrastInk = Math.min(contrastRatio(inkRgb, cRgb), contrastRatio(inkRgb, sRgb));
    const contrastAccent = contrastRatio(effARgb, hexToRgb(onAccent));
    const contrastSeparation = Math.min(contrastRatio(effARgb, cRgb), contrastRatio(effARgb, sRgb));

    return {
      config: cfg,
      scheme,
      effectiveSurface,
      effectiveAccent,
      guardsApplied,
      semantic,
      tokens,
      contrastInk,
      contrastAccent,
      contrastSeparation,
    };
  }

  function clearCustomThemeStyles(root = document.documentElement) {
    if (!root || !root.style) return;
    for (let i = 0; i < CUSTOM_CSS_VARS.length; i += 1) {
      root.style.removeProperty(CUSTOM_CSS_VARS[i]);
    }
  }

  function applyCustomThemeStyles(tokens, root = document.documentElement) {
    if (!root || !root.style) return;
    for (let i = 0; i < CUSTOM_CSS_VARS.length; i += 1) {
      const prop = CUSTOM_CSS_VARS[i];
      if (Object.prototype.hasOwnProperty.call(tokens, prop)) {
        root.style.setProperty(prop, tokens[prop]);
      }
    }
  }

  let customThemeConfig = loadCustomThemeConfig();
  let lastPresetThemeId = DEFAULT_THEME_ID;

  function normalizeThemeId(raw) {
    if (raw === "dark") return "pure-black";
    if (raw === "light") return "warm-paper";
    if (raw === CUSTOM_THEME_ID) return CUSTOM_THEME_ID;
    return raw && Object.prototype.hasOwnProperty.call(THEME_MAP, raw) ? raw : DEFAULT_THEME_ID;
  }

  function getStoredTheme() {
    try {
      const id = normalizeThemeId(localStorage.getItem(THEME_STORAGE_KEY));
      if (id === CUSTOM_THEME_ID) {
        const storedCustom = parseStoredCustomThemeStrict();
        if (!storedCustom) return DEFAULT_THEME_ID;
        customThemeConfig = storedCustom;
        return CUSTOM_THEME_ID;
      }
      return id;
    } catch {
      return DEFAULT_THEME_ID;
    }
  }

  function getActiveThemeId() {
    return normalizeThemeId(document.documentElement.dataset.theme);
  }

  function formatContrastGrade(ratio) {
    if (ratio >= 7.0) return { text: "AAA", cls: "is-aaa" };
    if (ratio >= 4.5) return { text: "AA", cls: "is-aa" };
    if (ratio >= 3.0) return { text: "Lớn", cls: "is-warn" };
    return { text: "Thấp", cls: "is-low" };
  }

  function formatSeparationGrade(ratio, guardsApplied) {
    if (ratio >= 3.4) {
      return guardsApplied.length > 0 ? { text: "Đã cân", cls: "is-aa" } : { text: "Rõ", cls: "is-aaa" };
    }
    if (ratio >= 2.4) return { text: "Vừa", cls: "is-warn" };
    return { text: "Trùng", cls: "is-low" };
  }

  function renderSavedCustomPresetsList(currentCode) {
    const listEl = document.getElementById("customSavedList");
    if (!listEl || typeof document.createElement !== "function") return;
    const saved = loadSavedCustomPresets();
    listEl.textContent = "";
    if (!saved.length) {
      const empty = document.createElement("span");
      empty.className = "custom-saved-empty";
      empty.textContent = "Chưa có bộ lưu riêng.";
      listEl.appendChild(empty);
      return;
    }
    for (let i = 0; i < saved.length; i += 1) {
      const item = saved[i];
      const itemCode = encodeCustomThemeCode(item);
      const chip = document.createElement("div");
      chip.className = `custom-saved-chip${itemCode === currentCode ? " is-current" : ""}`;

      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "custom-saved-apply";
      applyBtn.dataset.savedCustomApply = item.id;
      applyBtn.title = `Áp dụng ${item.name} (${item.canvas.toUpperCase()} · ${item.accent.toUpperCase()})`;

      const sw = document.createElement("span");
      sw.className = "custom-saved-swatches";
      sw.setAttribute("aria-hidden", "true");
      [item.canvas, item.surface, item.accent].forEach((hex) => {
        const dot = document.createElement("i");
        dot.style.background = hex;
        sw.appendChild(dot);
      });
      const lbl = document.createElement("span");
      lbl.textContent = item.name;
      applyBtn.appendChild(sw);
      applyBtn.appendChild(lbl);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "custom-saved-del";
      delBtn.dataset.savedCustomDelete = item.id;
      delBtn.setAttribute("aria-label", `Xóa bộ ${item.name}`);
      delBtn.title = `Xóa bộ ${item.name}`;
      delBtn.textContent = "×";

      chip.appendChild(applyBtn);
      chip.appendChild(delBtn);
      listEl.appendChild(chip);
    }
  }

  function syncCustomStudioUi() {
    const derived = deriveCustomTheme(customThemeConfig);
    const cfg = derived.config;
    const isCustomActive = getActiveThemeId() === CUSTOM_THEME_ID;

    const tabDot = document.getElementById("themeCustomTabDot");
    if (tabDot) tabDot.style.background = derived.effectiveAccent;

    const statusBar = document.getElementById("customStudioStatus");
    if (statusBar) statusBar.classList.toggle("is-live", isCustomActive);
    const statusText = document.getElementById("customStatusText");
    if (statusText) statusText.textContent = isCustomActive ? "Đang áp dụng" : "Chưa áp dụng";
    const schemeBadge = document.getElementById("customSchemeBadge");
    if (schemeBadge) schemeBadge.textContent = derived.scheme === "light" ? "Sáng" : "Tối";
    const applyBtn = document.getElementById("btnCustomApply");
    if (applyBtn) applyBtn.hidden = isCustomActive;

    const syncChannel = (pickerId, previewId, hexId, hexVal) => {
      const picker = document.getElementById(pickerId);
      if (picker && picker.value.toLowerCase() !== hexVal) picker.value = hexVal;
      const preview = document.getElementById(previewId);
      if (preview) preview.style.background = hexVal;
      const hexInput = document.getElementById(hexId);
      if (hexInput && document.activeElement !== hexInput) {
        hexInput.value = hexVal.toUpperCase();
        hexInput.classList.remove("is-invalid");
        hexInput.setAttribute("aria-invalid", "false");
      }
    };

    syncChannel("customCanvasPicker", "customCanvasPreview", "customCanvasHex", cfg.canvas);
    syncChannel("customSurfacePicker", "customSurfacePreview", "customSurfaceHex", cfg.surface);
    syncChannel("customAccentPicker", "customAccentPreview", "customAccentHex", cfg.accent);

    const autoSwitch = document.getElementById("customAutoSurface");
    if (autoSwitch) autoSwitch.checked = Boolean(cfg.autoSurface);
    const surfaceControls = document.getElementById("customSurfaceControls");
    if (surfaceControls) surfaceControls.classList.toggle("is-auto", Boolean(cfg.autoSurface));

    const guardSwitch = document.getElementById("customAutoGuard");
    if (guardSwitch) guardSwitch.checked = Boolean(cfg.autoGuard);
    const guardBadge = document.getElementById("customGuardBadge");
    if (guardBadge) {
      if (!cfg.autoGuard) {
        const hasRisk = derived.contrastSeparation < 2.8 || derived.contrastInk < 4.5;
        guardBadge.textContent = hasRisk ? "Có nguy cơ trùng" : "Đang tắt";
        guardBadge.className = `custom-guard-badge${hasRisk ? " is-warn" : ""}`;
      } else if (derived.guardsApplied.length > 0) {
        guardBadge.textContent = "Đã tự tách trùng";
        guardBadge.className = "custom-guard-badge is-fixed";
      } else {
        guardBadge.textContent = "Ổn định";
        guardBadge.className = "custom-guard-badge is-safe";
      }
    }

    const syncGroup = (selector, attrName, activeVal) => {
      document.querySelectorAll(selector).forEach((btn) => {
        const match = (btn.dataset[attrName] || "") === activeVal;
        btn.classList.toggle("is-selected", match);
        btn.setAttribute("aria-pressed", String(match));
      });
    };

    syncGroup("#customSurfaceStyleGroup [data-custom-surface-style]", "customSurfaceStyle", cfg.surfaceStyle);
    syncGroup("#customRadiusGroup [data-custom-radius]", "customRadius", cfg.radiusPreset);
    syncGroup("#customSlotPaletteGroup [data-custom-slot-palette]", "customSlotPalette", cfg.slotPalette);
    syncGroup("#customAtmosphereGroup [data-custom-atmosphere]", "customAtmosphere", cfg.atmosphere);

    document.querySelectorAll("#customBasePresets [data-custom-base]").forEach((chip) => {
      const match = (chip.dataset.customBase || "").toLowerCase() === cfg.canvas;
      chip.classList.toggle("is-selected", match);
      chip.setAttribute("aria-pressed", String(match));
    });

    document.querySelectorAll("#customAccentDots [data-custom-accent]").forEach((dot) => {
      const match = (dot.dataset.customAccent || "").toLowerCase() === cfg.accent;
      dot.classList.toggle("is-selected", match);
      dot.setAttribute("aria-pressed", String(match));
    });

    const inkGrade = formatContrastGrade(derived.contrastInk);
    const inkValEl = document.getElementById("customContrastInkVal");
    if (inkValEl) inkValEl.textContent = `${derived.contrastInk.toFixed(1)}:1`;
    const inkGradeEl = document.getElementById("customContrastInkGrade");
    if (inkGradeEl) {
      inkGradeEl.textContent = inkGrade.text;
      inkGradeEl.className = `custom-contrast-grade ${inkGrade.cls}`;
    }

    const accGrade = formatContrastGrade(derived.contrastAccent);
    const accValEl = document.getElementById("customContrastAccentVal");
    if (accValEl) accValEl.textContent = `${derived.contrastAccent.toFixed(1)}:1`;
    const accGradeEl = document.getElementById("customContrastAccentGrade");
    if (accGradeEl) {
      accGradeEl.textContent = accGrade.text;
      accGradeEl.className = `custom-contrast-grade ${accGrade.cls}`;
    }
    const sampleEl = document.getElementById("customAccentBtnSample");
    if (sampleEl) {
      sampleEl.style.background = derived.effectiveAccent;
      sampleEl.style.color = derived.tokens["--on-accent"];
    }

    const sepGrade = formatSeparationGrade(derived.contrastSeparation, derived.guardsApplied);
    const sepValEl = document.getElementById("customContrastSepVal");
    if (sepValEl) sepValEl.textContent = `${derived.contrastSeparation.toFixed(1)}:1`;
    const sepGradeEl = document.getElementById("customContrastSepGrade");
    if (sepGradeEl) {
      sepGradeEl.textContent = sepGrade.text;
      sepGradeEl.className = `custom-contrast-grade ${sepGrade.cls}`;
    }

    const seedBtn = document.getElementById("btnCustomSeedFromPreset");
    if (seedBtn) {
      const seedMeta = THEME_MAP[lastPresetThemeId] || THEME_MAP[DEFAULT_THEME_ID];
      seedBtn.textContent = `Lấy từ ${seedMeta.label}`;
      seedBtn.title = `Khởi tạo màu từ bộ ${seedMeta.label}`;
    }

    renderSavedCustomPresetsList(encodeCustomThemeCode(cfg));
  }

  function setThemePopoverTab(tab, focusTab = false) {
    const isCustomTab = tab === "custom";
    const tabPresets = document.getElementById("tabThemePresets");
    const tabCustom = document.getElementById("tabThemeCustom");
    const panelPresets = document.getElementById("themePresetsPanel");
    const panelCustom = document.getElementById("themeCustomPanel");
    if (tabPresets) {
      tabPresets.classList.toggle("is-active", !isCustomTab);
      tabPresets.setAttribute("aria-selected", String(!isCustomTab));
      tabPresets.setAttribute("tabindex", !isCustomTab ? "0" : "-1");
    }
    if (tabCustom) {
      tabCustom.classList.toggle("is-active", isCustomTab);
      tabCustom.setAttribute("aria-selected", String(isCustomTab));
      tabCustom.setAttribute("tabindex", isCustomTab ? "0" : "-1");
    }
    if (panelPresets) panelPresets.hidden = isCustomTab;
    if (panelCustom) panelCustom.hidden = !isCustomTab;
    if (isCustomTab) syncCustomStudioUi();
    if (focusTab) {
      (isCustomTab ? tabCustom : tabPresets)?.focus();
    }
  }

  let themeSwitchRafId = 0;
  let themeSwitchInitialized = false;

  function beginThemeTransitionSuppression(root) {
    if (!themeSwitchInitialized || !root || !root.classList) return false;
    root.classList.add("is-theme-switching");
    if (typeof cancelAnimationFrame === "function" && themeSwitchRafId) {
      cancelAnimationFrame(themeSwitchRafId);
      themeSwitchRafId = 0;
    }
    return true;
  }

  function finishThemeTransitionSuppression(root, suppressed) {
    if (!suppressed || !root || !root.classList) return;
    if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
      try {
        void window.getComputedStyle(root).backgroundColor;
      } catch {
        // Ignore style flush errors in headless sandboxes.
      }
    }
    if (typeof requestAnimationFrame === "function") {
      themeSwitchRafId = requestAnimationFrame(() => {
        themeSwitchRafId = 0;
        root.classList?.remove("is-theme-switching");
      });
    } else {
      root.classList.remove("is-theme-switching");
    }
  }

  function applyTheme(themeId, persist = false) {
    const id = normalizeThemeId(themeId);
    const root = document.documentElement;
    const themeMeta = document.querySelector('meta[name="theme-color"]');
    const toggleBtn = document.getElementById("btnThemeToggle");
    const triggerLabel = document.getElementById("themeTriggerLabel");
    const triggerSwatches = document.getElementById("themeTriggerSwatches");
    const suppressed = beginThemeTransitionSuppression(root);

    if (id === CUSTOM_THEME_ID) {
      const derived = deriveCustomTheme(customThemeConfig);
      customThemeConfig = derived.config;
      root.dataset.theme = CUSTOM_THEME_ID;
      root.dataset.scheme = derived.scheme;
      root.dataset.material = derived.config.surfaceStyle;
      root.style.colorScheme = derived.scheme;
      applyCustomThemeStyles(derived.tokens, root);

      if (themeMeta) {
        themeMeta.setAttribute("content", derived.config.canvas);
      }
      if (toggleBtn) {
        toggleBtn.classList.add("is-custom");
        toggleBtn.title = `Giao diện: Tự phối màu (${derived.config.canvas.toUpperCase()} · ${derived.effectiveAccent.toUpperCase()})`;
        toggleBtn.setAttribute("aria-label", "Chọn giao diện màu — hiện tại: Tự phối màu");
      }
      if (triggerLabel) {
        triggerLabel.textContent = "Tự phối";
      }
      if (triggerSwatches) {
        const dotCanvas = triggerSwatches.querySelector(".theme-dot-canvas");
        const dotAccent = triggerSwatches.querySelector(".theme-dot-accent");
        if (dotCanvas) dotCanvas.style.background = derived.config.canvas;
        if (dotAccent) dotAccent.style.background = derived.effectiveAccent;
      }

      document.querySelectorAll("#themeRadioGroup [data-theme-choice]").forEach((opt) => {
        opt.classList.remove("is-active");
        opt.setAttribute("aria-checked", "false");
        opt.setAttribute("tabindex", opt.dataset.themeChoice === lastPresetThemeId ? "0" : "-1");
      });

      if (persist) {
        saveCustomThemeConfig(derived.config);
        try {
          localStorage.setItem(THEME_STORAGE_KEY, CUSTOM_THEME_ID);
        } catch {
          // Ignore storage errors.
        }
      }

      syncCustomStudioUi();
      finishThemeTransitionSuppression(root, suppressed);

      window.dispatchEvent(
        new CustomEvent("bkplan:themechange", {
          detail: {
            theme: CUSTOM_THEME_ID,
            scheme: derived.scheme,
            themeColor: derived.config.canvas,
            custom: { ...derived.config },
            effectiveAccent: derived.effectiveAccent,
            guardsApplied: derived.guardsApplied.slice(),
          },
        })
      );
      return CUSTOM_THEME_ID;
    }

    lastPresetThemeId = id;
    const meta = THEME_MAP[id];
    clearCustomThemeStyles(root);
    root.dataset.theme = id;
    root.dataset.scheme = meta.scheme;
    delete root.dataset.material;
    root.style.colorScheme = meta.scheme;

    if (themeMeta) {
      themeMeta.setAttribute("content", meta.themeColor);
    }

    if (toggleBtn) {
      toggleBtn.classList.remove("is-custom");
      toggleBtn.title = `Giao diện: ${meta.label}`;
      toggleBtn.setAttribute("aria-label", `Chọn giao diện màu — hiện tại: ${meta.label}`);
    }
    if (triggerLabel) {
      triggerLabel.textContent = meta.label;
    }
    if (triggerSwatches) {
      const dotCanvas = triggerSwatches.querySelector(".theme-dot-canvas");
      const dotAccent = triggerSwatches.querySelector(".theme-dot-accent");
      if (dotCanvas) dotCanvas.style.background = meta.swatches[0];
      if (dotAccent) dotAccent.style.background = meta.swatches[2];
    }

    document.querySelectorAll("#themeRadioGroup [data-theme-choice]").forEach((opt) => {
      const on = opt.dataset.themeChoice === id;
      opt.classList.toggle("is-active", on);
      opt.setAttribute("aria-checked", String(on));
      opt.setAttribute("tabindex", on ? "0" : "-1");
    });

    if (persist) {
      try {
        localStorage.setItem(THEME_STORAGE_KEY, id);
      } catch {
        // Ignore storage errors.
      }
    }

    syncCustomStudioUi();
    finishThemeTransitionSuppression(root, suppressed);

    window.dispatchEvent(
      new CustomEvent("bkplan:themechange", {
        detail: { theme: id, scheme: meta.scheme, themeColor: meta.themeColor, custom: null },
      })
    );
    return id;
  }

  function setCustomTheme(partial, persist = true) {
    const patch = partial && typeof partial === "object" ? partial : {};
    const next = { ...customThemeConfig };
    if (patch.canvas !== undefined) {
      const validCanvas = sanitizeHexStrict(patch.canvas);
      if (validCanvas) next.canvas = validCanvas;
    }
    if (patch.accent !== undefined) {
      const validAccent = sanitizeHexStrict(patch.accent);
      if (validAccent) next.accent = validAccent;
    }
    if (typeof patch.autoSurface === "boolean") {
      next.autoSurface = patch.autoSurface;
    }
    if (patch.surface !== undefined) {
      const validSurface = sanitizeHexStrict(patch.surface);
      if (validSurface) {
        next.surface = validSurface;
        if (patch.autoSurface !== true) {
          next.autoSurface = false;
        }
      }
    }
    if (VALID_SURFACE_STYLES.has(patch.surfaceStyle)) {
      next.surfaceStyle = patch.surfaceStyle;
    }
    if (VALID_RADIUS_PRESETS.has(patch.radiusPreset)) {
      next.radiusPreset = patch.radiusPreset;
    }
    if (VALID_SLOT_PALETTES.has(patch.slotPalette)) {
      next.slotPalette = patch.slotPalette;
    }
    if (VALID_ATMOSPHERES.has(patch.atmosphere)) {
      next.atmosphere = patch.atmosphere;
    }
    if (typeof patch.autoGuard === "boolean") {
      next.autoGuard = patch.autoGuard;
    }
    customThemeConfig = sanitizeCustomConfig(next, customThemeConfig);
    applyTheme(CUSTOM_THEME_ID, persist);
    return { ...customThemeConfig };
  }

  function resetCustomTheme(persist = true) {
    customThemeConfig = { ...DEFAULT_CUSTOM_THEME };
    applyTheme(CUSTOM_THEME_ID, persist);
    return { ...customThemeConfig };
  }

  function seedCustomFromPreset(presetId = lastPresetThemeId, persist = true) {
    const norm = normalizeThemeId(presetId);
    const pid = norm !== CUSTOM_THEME_ID && THEME_MAP[norm] ? norm : lastPresetThemeId;
    const preset = THEME_MAP[pid] || THEME_MAP[DEFAULT_THEME_ID];
    return setCustomTheme(
      {
        canvas: preset.swatches[0].toLowerCase(),
        autoSurface: true,
        accent: preset.swatches[2].toLowerCase(),
        surfaceStyle: "layered",
        radiusPreset: "balanced",
        slotPalette: "balanced",
        atmosphere: pid === "pure-black" || pid === "swiss-ash" ? "clean" : "subtle",
        autoGuard: true,
      },
      persist
    );
  }

  window.BKPlanTheme = {
    get: () => getActiveThemeId(),
    set: (id, persist = true) => applyTheme(id, persist),
    list: () => THEMES.map((t) => ({ ...t, swatches: t.swatches.slice() })),
    meta: (id = getActiveThemeId()) => {
      const norm = normalizeThemeId(id);
      if (norm === CUSTOM_THEME_ID) {
        const derived = deriveCustomTheme(customThemeConfig);
        return {
          id: CUSTOM_THEME_ID,
          label: "Tự phối",
          desc: "Tự phối màu cá nhân hóa",
          scheme: derived.scheme,
          themeColor: derived.config.canvas,
          swatches: [derived.config.canvas, derived.effectiveSurface, derived.effectiveAccent],
        };
      }
      const m = THEME_MAP[norm];
      return { ...m, swatches: m.swatches.slice() };
    },
    getCustom: () => ({ ...customThemeConfig }),
    setCustom: (partial, persist = true) => setCustomTheme(partial, persist),
    resetCustom: (persist = true) => resetCustomTheme(persist),
    seedCustomFrom: (presetId = lastPresetThemeId, persist = true) =>
      seedCustomFromPreset(presetId, persist),
    deriveCustom: (cfg = customThemeConfig) => deriveCustomTheme(cfg),
    listSavedCustom: () => loadSavedCustomPresets(),
    saveCustomPreset: (name = "") => saveCurrentCustomPreset(name),
    deleteCustomPreset: (id) => deleteSavedCustomPreset(id),
    encodeCustomCode: (cfg = customThemeConfig) => encodeCustomThemeCode(cfg),
    decodeCustomCode: (code) => decodeCustomThemeCode(code),
    customVarNames: () => CUSTOM_CSS_VARS.slice(),
  };

  applyTheme(getStoredTheme(), false);
  themeSwitchInitialized = true;

  try {
    const rtMql = window.matchMedia?.("(prefers-reduced-transparency: reduce)");
    rtMql?.addEventListener?.("change", () => {
      if (getActiveThemeId() === CUSTOM_THEME_ID) {
        applyTheme(CUSTOM_THEME_ID, false);
      }
    });
  } catch {
    // Ignore unsupported matchMedia listeners.
  }

  function prefersReducedMotion() {
    return document.documentElement.dataset.effects === "minimal" ||
      Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
  }

  function isPointerTrigger(evt) {
    return Boolean(evt && evt.isTrusted && (evt.detail > 0 || Boolean(evt.pointerType)));
  }

  function sfx() {
    return window.BKPlanSFX || null;
  }

  function syncSfxToggleUi() {
    const engine = sfx();
    const btn = document.getElementById("btnSfxToggle");
    const muted = Boolean(engine?.isMuted());
    const reducedMuted = Boolean(engine?.isReducedMotionMuted?.());
    const volPct = Math.round(
      Math.max(0, Math.min(1, Number(engine?.getVolume?.() ?? 1))) * 100
    );
    if (btn) {
      btn.classList.toggle("is-muted", muted);
      btn.setAttribute("aria-pressed", String(!muted));
      const tip = muted
        ? reducedMuted
          ? "Tự tắt theo Giảm chuyển động — bấm để bật lại"
          : "Bật âm thanh giao diện"
        : "Tắt âm thanh giao diện";
      btn.title = tip;
      btn.setAttribute("aria-label", tip);
    }
    const stateLbl = document.getElementById("sfxStateLabel");
    if (stateLbl) {
      stateLbl.textContent = muted ? (reducedMuted ? "Giảm CĐ" : "Đã tắt") : "Đang bật";
    }
    const volSlider = document.getElementById("inpSfxVolume");
    const volVal = document.getElementById("sfxVolumeValue");
    const volRow = document.getElementById("sfxVolumeRow");
    const displayPct = muted ? 0 : volPct;
    if (volSlider && document.activeElement !== volSlider) {
      volSlider.value = String(displayPct);
    }
    if (volVal) {
      volVal.textContent = `${displayPct}%`;
    }
    if (volRow) {
      volRow.classList.toggle("is-muted", muted);
    }
  }

  try {
    const rmSfxMql = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    rmSfxMql?.addEventListener?.("change", () => {
      syncSfxToggleUi();
    });
  } catch {
    // Ignore unsupported matchMedia listeners.
  }

  function runWithViewTransition(updateFn) {
    if (typeof document.startViewTransition === "function" && !prefersReducedMotion()) {
      try {
        document.startViewTransition(() => {
          updateFn();
        });
        return;
      } catch {
        // Fallback synchronously if document is hidden or transition rejected.
      }
    }
    updateFn();
  }

  const sliderRegistry = new WeakMap();

  function syncSlidingIndicator(containerEl, activeEl, instant = false) {
    if (!containerEl) return;
    let meta = sliderRegistry.get(containerEl);
    if (!meta) {
      meta = { mounted: false, observer: null };
      sliderRegistry.set(containerEl, meta);
    }

    let pill = containerEl.querySelector(":scope > .seg-slider-pill");
    if (!activeEl) {
      if (pill) pill.hidden = true;
      return;
    }

    if (!pill) {
      pill = document.createElement("span");
      pill.className = "seg-slider-pill is-instant";
      pill.setAttribute("aria-hidden", "true");
      containerEl.prepend(pill);
    }
    containerEl.classList.add("has-slider");

    const width = activeEl.offsetWidth;
    const left = activeEl.offsetLeft;
    const containerWidth = containerEl.clientWidth || 0;
    if (width <= 0 || containerWidth <= 0) {
      pill.hidden = true;
      return;
    }

    const useInstant = instant || !meta.mounted;
    const leftInset = Math.max(0, left);
    const rightInset = Math.max(0, containerWidth - (left + width));
    const pillRadius = containerEl.classList.contains("rail-mode-tabs") ? "10px" : "9999px";
    pill.classList.toggle("is-instant", useInstant);
    pill.hidden = false;
    pill.style.clipPath = `inset(0 ${rightInset.toFixed(1)}px 0 ${leftInset.toFixed(1)}px round ${pillRadius})`;

    if (useInstant) {
      void pill.offsetWidth;
      pill.classList.remove("is-instant");
      meta.mounted = true;
    }

    if (!meta.observer && typeof ResizeObserver === "function") {
      const obs = new ResizeObserver(() => {
        const curActive = containerEl.querySelector(".is-active");
        if (curActive) syncSlidingIndicator(containerEl, curActive, true);
      });
      obs.observe(containerEl);
      meta.observer = obs;
    }
  }

  function syncAllSlidingIndicators(instant = false) {
    const modeSwitch = document.getElementById("workspaceModeSwitch");
    if (modeSwitch) {
      syncSlidingIndicator(modeSwitch, modeSwitch.querySelector(".workspace-mode-btn.is-active"), instant);
    }
    const viewSwitch = document.querySelector(".view-switch");
    if (viewSwitch) {
      syncSlidingIndicator(viewSwitch, viewSwitch.querySelector(".view-btn.is-active"), instant);
    }
    const railTabs = document.querySelector(".rail-mode-tabs");
    if (railTabs) {
      syncSlidingIndicator(railTabs, railTabs.querySelector(".rail-tab.is-active"), instant);
    }
  }

  const numberTickerRegistry = new WeakMap();

  function animateNumberTick(el, targetNum, formatFn) {
    if (!el || !Number.isFinite(targetNum)) return;
    const prevRec = numberTickerRegistry.get(el);
    if (prevRec?.rafId) {
      cancelAnimationFrame(prevRec.rafId);
    }
    const prevVal = prevRec?.value;
    if (
      prevVal == null ||
      !Number.isFinite(prevVal) ||
      prefersReducedMotion() ||
      Math.abs(targetNum - prevVal) < 0.005
    ) {
      el.textContent = formatFn(targetNum);
      numberTickerRegistry.set(el, { rafId: null, value: targetNum });
      return;
    }

    const startTime = performance.now();
    const duration = 240;
    const step = (now) => {
      const t = Math.min(1, (now - startTime) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      const cur = prevVal + (targetNum - prevVal) * eased;
      el.textContent = formatFn(t >= 1 ? targetNum : cur);
      if (t < 1) {
        const rafId = requestAnimationFrame(step);
        numberTickerRegistry.set(el, { rafId, value: cur });
      } else {
        numberTickerRegistry.set(el, { rafId: null, value: targetNum });
      }
    };
    const rafId = requestAnimationFrame(step);
    numberTickerRegistry.set(el, { rafId, value: prevVal });
  }

  function applyStaggerCascade(containerEl, selector, maxItems = 8) {
    if (!containerEl || prefersReducedMotion()) return;
    if (typeof isCascadeSkipped === "function" && isCascadeSkipped()) return;
    const nodes = containerEl.querySelectorAll(selector);
    const limit = Math.min(nodes.length, maxItems);
    for (let i = 0; i < limit; i++) {
      nodes[i].style.setProperty("--stagger-i", String(i));
      nodes[i].classList.add("is-stagger-in");
    }
  }

  function initGlowSpotlight() {
    if (!window.matchMedia?.("(hover: hover) and (pointer: fine)")?.matches) return;
    const DIRECT_SEL =
      ".glow-surface, .plan-card, .slot-block, .agenda-card, .bkal-grid-card, .rm-block-card";
    const PROX_CONTAINER_SEL =
      ".topbar, .steps-topbar-right, .tm-helper-controls, .filter-bar, .gpa-toolbar, .gpa-target-presets, .bkal-unified-header, .bkal-source-tabs, .roadmap-blocks-grid, .timetable-grid, .bkal-week-grid, .modal-foot, .landing-actions, .left-rail-foot, .rm-detail-list";
    const PROX_TARGET_SEL =
      ".btn:not(:disabled), .icon-btn:not(:disabled), .workspace-mode-btn, .steps-sort-btn, .cal-source-tab, .gpa-preset-chip, .slot-block, .bkal-grid-card, .rm-block-card";
    const PROX_RADIUS = 115;

    let activeCard = null;
    const activeProx = new Set();
    let pendingEvent = null;
    let rafId = null;

    const clearProx = () => {
      for (const el of activeProx) {
        el.classList.remove("is-prox-glow");
        el.style.removeProperty("--glow-prox");
      }
      activeProx.clear();
    };

    const clearAll = () => {
      if (activeCard) {
        activeCard.classList.remove("is-glow-active");
        activeCard = null;
      }
      clearProx();
    };

    const flush = () => {
      rafId = null;
      const ev = pendingEvent;
      pendingEvent = null;
      if (!ev) return;
      if (prefersReducedMotion()) {
        clearAll();
        return;
      }

      const cx = ev.clientX;
      const cy = ev.clientY;
      const targetEl = ev.target instanceof Element ? ev.target : null;

      // 1. Direct card / timetable block / surface spotlight
      const card = targetEl?.closest?.(DIRECT_SEL) || null;
      if (activeCard && activeCard !== card) {
        activeCard.classList.remove("is-glow-active");
      }
      activeCard = card;
      if (card) {
        const rect = card.getBoundingClientRect();
        card.style.setProperty("--glow-x", `${(cx - rect.left).toFixed(1)}px`);
        card.style.setProperty("--glow-y", `${(cy - rect.top).toFixed(1)}px`);
        card.classList.add("is-glow-active");
      }

      // 2. Proximity border/surface reveal near interactive buttons & grid blocks
      const nextProx = new Set();
      const container = document.documentElement.dataset.effects === "enhanced" && targetEl?.closest(PROX_CONTAINER_SEL);
      if (container) {
        const candidates = container.querySelectorAll(PROX_TARGET_SEL);
        const cap = Math.min(candidates.length, 48);
        for (let i = 0; i < cap; i += 1) {
          const el = candidates[i];
          if (el.hidden) continue;
          const rect = el.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) continue;
          const dx = cx < rect.left ? rect.left - cx : cx > rect.right ? cx - rect.right : 0;
          const dy = cy < rect.top ? rect.top - cy : cy > rect.bottom ? cy - rect.bottom : 0;
          const dist = Math.hypot(dx, dy);
          if (dist <= PROX_RADIUS) {
            const prox = Math.pow(1 - dist / PROX_RADIUS, 1.45);
            el.style.setProperty("--glow-x", `${(cx - rect.left).toFixed(1)}px`);
            el.style.setProperty("--glow-y", `${(cy - rect.top).toFixed(1)}px`);
            el.style.setProperty("--glow-prox", prox.toFixed(3));
            el.classList.add("is-prox-glow");
            nextProx.add(el);
          }
        }
      }
      for (const prevEl of activeProx) {
        if (!nextProx.has(prevEl)) {
          prevEl.classList.remove("is-prox-glow");
          prevEl.style.removeProperty("--glow-prox");
        }
      }
      activeProx.clear();
      for (const el of nextProx) activeProx.add(el);
    };

    document.addEventListener(
      "pointermove",
      (e) => {
        if (e.pointerType && e.pointerType !== "mouse" && e.pointerType !== "pen") return;
        pendingEvent = e;
        if (!rafId) rafId = requestAnimationFrame(flush);
      },
      { passive: true }
    );
    document.addEventListener("pointerleave", clearAll, { passive: true });
    window.addEventListener("blur", clearAll, { passive: true });
  }

  syncSfxToggleUi();
  initGlowSpotlight();

  // Each atlas contains three panoramic views of the same campus: day, dusk, night.
  // Map the Vietnam clock to adjacent views, including sunrise in reverse order.
  const campusLightStops = [
    [0, 2], [300, 2], [360, 1], [420, 0], [990, 0], [1065, 1], [1140, 2], [1320, 2], [1440, 2],
  ];

  function campusLight(now) {
    const minute = (Math.floor(now / 60000) + 7 * 60) % 1440;
    const next = campusLightStops.findIndex(([at]) => at > minute);
    const [from, base] = campusLightStops[next - 1];
    const [to, overlay] = campusLightStops[next];
    const blend = (minute - from) / (to - from);
    const wait = base === overlay ? to - minute : 1;
    return { base, overlay, blend, minute, delay: wait * 60000 - now % 60000 };
  }

  // All moving art shares the existing 120-row foreground and its pause lifecycle.
  function drawCampusRush(ctx, t, center, scale, cs1) {
    const lamps = cs1 ? [348, 396, 498, 598] : [270, 343, 436, 527, 592];
    for (const col of lamps) {
      const x = Math.round(center + (col - 448) * scale);
      const y = cs1 ? 54 : 70;
      ctx.fillStyle = "#ffc45440";
      ctx.fillRect(x - 8, y - 5, 16, 10);
      ctx.fillRect(x - 5, y - 8, 10, 16);
      ctx.fillStyle = "#ffdc68";
      ctx.fillRect(x - 4, y - 2, 8, 4);
      ctx.fillStyle = "#fffbd4";
      ctx.fillRect(x - 2, y - 1, 4, 3);
    }
    for (let i = 0; i < 8; i++) {
      const distance = (t * (18 + i % 3) + i * 37) % 225;
      const direction = i % 2 ? 1 : -1;
      const start = cs1 ? direction * 23 : -58;
      const x = Math.round(center + (start + direction * distance) * scale);
      const y = Math.round((cs1 ? 76 : 90) + Math.min(distance / 6, 15) + i % 3);
      const stride = Math.floor(t * 6 + i) % 2;
      ctx.fillStyle = "#15254d";
      ctx.fillRect(x - 2, y - 12 + stride, 5, 4);
      ctx.fillRect(x - 2 - stride, y - 3, 2, 3);
      ctx.fillRect(x + stride, y - 3, 2, 3 - stride);
      ctx.fillStyle = "#ffcd95";
      ctx.fillRect(x - 1 + direction, y - 10 + stride, 3, 3);
      ctx.fillStyle = i % 3 ? "#fff9e6" : "#59caff";
      ctx.fillRect(x - 2, y - 7 + stride, 5, 5);
      ctx.fillStyle = i % 2 ? "#e85a44" : "#3053b5";
      ctx.fillRect(x - 1 - direction * 3, y - 7 + stride, 3, 4);
    }
  }

  function drawCampusWeather(ctx, t, w, night, rain) {
    if (night) {
      for (let i = 0; i < 26; i++) {
        const inset = 12 + (i * 71 % (w * 0.32)) + Math.sin(t + i) * 9;
        const x = Math.round(i % 2 ? inset : w - inset);
        const y = Math.round(55 + 37 * Math.sin(i * 17 + t * 0.5));
        ctx.fillStyle = "#bfff5c55";
        ctx.fillRect(x - 3, y - 3, 8, 8);
        ctx.fillStyle = Math.sin(t * 2 + i) > 0 ? "#ffff92" : "#b4ef63";
        ctx.fillRect(x, y, 2, 2);
      }
    }
    if (rain) {
      ctx.fillStyle = "#bdebffb0";
      for (let i = 0; i < w / 10; i++) {
        const y = Math.floor((i * 47 + t * (72 + i % 5 * 9)) % 128);
        const x = (i * 173 + w - Math.floor(y / 4)) % w;
        ctx.fillRect(x, y, 1, 4);
        ctx.fillRect(x - 1, y + 4, 1, 3);
      }
    }
  }

  function drawCampusSplash(ctx, x, age) {
    const lift = Math.sin(Math.PI * age / 1.6);
    for (let ray = -1; ray <= 1; ray++) {
      ctx.fillStyle = "#fff69a";
      for (let j = 0; j < 14 * lift; j++) {
        ctx.fillRect(x + ray * (j + 6), 65 - j * 2, 2, 3);
      }
    }
    for (let i = 0; i < 22; i++) {
      const p = (age - i % 4 * 0.1) / 1.3;
      if (p < 0) continue;
      const dx = (i % 2 ? 1 : -1) * (22 + i * 13 % 55) * p;
      const dy = (i % 5 + 4) * 27 * p * (1 - p);
      ctx.fillStyle = i % 3 ? "#71eeff" : "#ffffff";
      ctx.fillRect(Math.round(x + dx), Math.round(90 - dy + p * 14), 3, 3);
    }
    ctx.fillStyle = "#d9fbff";
    ctx.fillRect(x - Math.round(43 * lift), 100, Math.round(86 * lift), 2);
  }

  // A ginger campus cat with a blue scarf, drawn once at the first unlock.
  function campusCat() {
    const cat = document.createElement("canvas");
    cat.width = 20;
    cat.height = 18;
    const ctx = cat.getContext("2d");
    const colors = { k: "#282445", o: "#ff963c", w: "#fff2ce", b: "#2483fc", p: "#ff8781" };
    const rows = [
      "      kk        kk",
      "      kok      kok",
      "      kpokkkkkkopk",
      "      kooooowooook",
      "     kooooowwwooook",
      "     kookoowwwokook",
      "     kookwwpwwwkook",
      " kk  kowwwwwwwwwwok",
      "kwk   kwwwwwwwwwwk",
      "kokkkkbbbbbbbbbbk",
      " kokbbbkkoowwwwok",
      "  kkkbkoooowwwwwok",
      "    kkooookwwwwkok",
      "     kooookwwwwkok",
      "      kwwwkkkkwwwk",
      "      kkkk    kkkk",
    ];
    rows.forEach((row, y) => {
      for (let x = 0; x < row.length; x++) {
        if (row[x] === " ") continue;
        ctx.fillStyle = colors[row[x]];
        ctx.fillRect(x, y, 1, 1);
      }
    });
    return cat;
  }

  function initCampusScene() {
    const scene = document.querySelector(".campus-scene");
    const landscape = scene.querySelector(".campus-landscape");
    const life = scene.querySelector(".campus-life");
    const mode = document.getElementById("campusMode");
    const hint = document.getElementById("campusHint");
    const glass = document.getElementById("campusGlass");
    const glassRow = document.getElementById("campusGlassRow");
    const glassValue = document.getElementById("campusGlassValue");
    const ctx = landscape.getContext("2d");
    const sprites = life.getContext("2d");
    if (!ctx || !sprites) {
      mode.disabled = true;
      hint.textContent = "Trình duyệt không hỗ trợ nền";
      return;
    }
    mode.disabled = true;

    const root = document.documentElement;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)");
    const plain = window.matchMedia("(forced-colors: active), (prefers-reduced-transparency: reduce), print");
    const sources = { timetable: "Lịch hiện tại", registration: "Đăng ký đợt 1", default: "Mặc định" };
    const atlas = new Image();
    const shuttle = new Image();
    const brand = document.querySelector(".brand");
    const hit = document.querySelector(".campus-hit");
    const message = document.querySelector(".campus-message");
    const rain = Math.random() < 0.02;
    const secret = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"];
    let minute, cat, neonTimer;
    let taps = 0, lastTap = 0, presses = 0, lastPress = 0, matched = 0, lastKey = 0;
    let splash = -Infinity, boost = -Infinity, jump = -Infinity, shuttleOffset = 0;
    let selectedSite, preferenceKey, automaticSite, source;
    let clockTimer, motionTimer;

    // Keep the bottom 120 pixels aligned with the sprite layer on every screen.
    function paintView(frame) {
      const sourceWidth = Math.min(
        atlas.naturalWidth,
        Math.max(512, Math.round(life.clientWidth * 100 / life.clientHeight))
      );
      const x = (atlas.naturalWidth - sourceWidth) / 2;
      const frameHeight = atlas.naturalHeight / 3;
      const y = frame * frameHeight;
      const sky = frameHeight - 120;
      const destWidth = landscape.width;
      ctx.drawImage(atlas, x, y, sourceWidth, sky, 0, 0, destWidth, landscape.height - 120);
      ctx.drawImage(atlas, x, y + sky, sourceWidth, 120, 0, landscape.height - 120, destWidth, 120);
    }

    function paintSky() {
      const light = campusLight(Date.now());
      minute = light.minute;
      syncCampusExamNote();
      ctx.imageSmoothingEnabled = false;
      paintView(light.base);
      if (light.overlay !== light.base && light.blend) {
        ctx.globalAlpha = light.blend;
        paintView(light.overlay);
        ctx.globalAlpha = 1;
      }
      const shade = light.base + (light.overlay - light.base) * light.blend;
      sprites.globalAlpha = 1 - shade * 0.16;
      clockTimer = setTimeout(paintSky, light.delay);
    }

    function resetSecrets() {
      clearTimeout(neonTimer);
      scene.removeAttribute("data-bk-mode");
      message.textContent = "";
      taps = presses = matched = shuttleOffset = 0;
      splash = boost = jump = -Infinity;
      hit.hidden = true;
      brand.disabled = true;
    }

    brand.addEventListener("click", () => {
      if (scene.hasAttribute("data-bk-mode")) return;
      const now = performance.now();
      presses = now - lastPress < 900 ? presses + 1 : 1;
      lastPress = now;
      if (presses !== 5) return;
      presses = 0;
      scene.setAttribute("data-bk-mode", "");
      neonTimer = setTimeout(() => scene.removeAttribute("data-bk-mode"), 5000);
    });

    hit.addEventListener("click", () => {
      const t = performance.now() / 1000;
      if (selectedSite === "CS2") {
        if (t - boost < 4) return;
        boost = t;
        shuttleOffset += 1.8 * 3;
        return;
      }
      if (t - splash < 3) return;
      taps = t - lastTap < 1 ? taps + 1 : 1;
      lastTap = t;
      if (taps !== 3) return;
      taps = 0;
      splash = t;
      message.textContent = "BK đang online";
    });

    function handleCampusKey(e) {
      if (brand.disabled || still.matches || e.isComposing || e.shiftKey ||
          e.altKey || e.metaKey || e.ctrlKey || e.defaultPrevented) return false;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      if (e.repeat) return secret.includes(key);
      const now = performance.now();
      if (now - lastKey > 1600) matched = 0;
      lastKey = now;
      matched = key === secret[matched] ? matched + 1 : Number(key === secret[0]);
      if (matched === secret.length) {
        matched = 0;
        if (now / 1000 - jump >= 6) {
          cat ||= campusCat();
          jump = now / 1000;
        }
      }
      return secret.includes(key);
    }

    function drawShuttle(t, w) {
      // Earn the extra route time over 1.8s at 4x speed, then keep the lead.
      const age = t - boost;
      const elapsed = t + shuttleOffset - 3 * Math.max(0, 1.8 - age);
      const x = Math.round((elapsed / 32 + 0.2) % 1 * (w + 130)) - 64;
      if (age < 1.8) {
        for (let i = 0; i < 14; i++) {
          const p = (age * 2 + i / 14) % 1;
          sprites.fillStyle = i % 2 ? "#ffe192" : "#fff4d4aa";
          sprites.fillRect(x - Math.floor(p * 45), 113 - Math.floor(p * (i % 6 + 3)), 4, 3);
        }
      }
      sprites.drawImage(shuttle, x, 96);
      hit.style.left = `${(x + shuttle.naturalWidth / 2) / w * 100}%`;
      hit.hidden = x + shuttle.naturalWidth <= 0 || x >= w;
    }

    function animate() {
      const t = performance.now() / 1000;
      const w = life.width;
      sprites.clearRect(0, 0, w, 120);
      const cs1 = selectedSite === "CS1";
      const scale = w / Math.min(w, atlas.naturalWidth);
      if (minute >= 1020 && minute < 1035) drawCampusRush(sprites, t, w / 2, scale, cs1);
      if (cs1) {
        // Small, staggered reflections around the sphere in Hồ Chìa Khóa.
        sprites.fillStyle = "#fff3b6";
        for (let i = 0; i < 12; i++) {
          if (Math.sin(t * 2 + i * 7) > 0.45) {
            sprites.fillRect(Math.round(w / 2 + (i * 9 - 49) * scale), 92 + i * 7 % 5, 2 + i % 3, 1);
          }
        }
        if (t - splash < 1.6) drawCampusSplash(sprites, Math.round(w / 2), t - splash);
        if (t - splash >= 2.2 && message.textContent) message.textContent = "";
      } else if (shuttle.naturalWidth) {
        drawShuttle(t, w);
      }
      drawCampusWeather(sprites, t, w, minute >= 1320 || minute < 300, rain);
      sprites.fillStyle = cs1 ? "#ff8975" : "#c4e38c";
      for (let i = 0; i < 16; i++) {
        const y = (t * (5 + i % 4) + i * 23) % 119;
        const inset = (i * 31) % (w * 0.18) + 5 * Math.sin(t + i) + y / 5;
        sprites.fillRect(Math.round(i % 2 ? inset : w - inset), Math.floor(y), 2, 1 + i % 2);
      }
      const age = t - jump;
      if (age < 4) {
        const x = Math.round(w / 2 - 100 + age * 40);
        const lift = Math.round(43 * Math.abs(Math.sin(Math.PI * age)));
        sprites.fillStyle = "#13204288";
        sprites.fillRect(x + 6, 110, 29, 4);
        sprites.drawImage(cat, x, 80 - lift, 40, 36);
      }
      const active = age < 4 || t - splash < 1.6 || t - boost < 1.8;
      motionTimer = setTimeout(animate, active ? 40 : 100);
    }

    function applyGlass() {
      const percent = `${glass.value}%`;
      glassValue.value = percent;
      glass.setAttribute("aria-valuetext", percent);
      root.style.setProperty("--campus-clear", percent);
      scene.toggleAttribute("data-glass", !glassRow.hidden && glass.valueAsNumber > 0);
    }

    function refresh() {
      if (!preferenceKey) return;
      clearTimeout(clockTimer);
      clearTimeout(motionTimer);
      const blocked = plain.matches || root.dataset.effects === "minimal" ||
        root.dataset.material === "contrast" ||
        (root.dataset.theme === CUSTOM_THEME_ID && customThemeConfig.atmosphere === "clean");
      glassRow.hidden = blocked || mode.value === "off" || root.dataset.material === "solid";
      applyGlass();
      if (blocked || mode.value === "off" || document.hidden || still.matches) resetSecrets();
      if (blocked || mode.value === "off") {
        scene.hidden = true;
        hint.textContent = mode.value === "off" ? "Đã tắt" : "Ẩn theo thiết lập hiển thị";
        return;
      }
      if (document.hidden) return;
      const site = mode.value === "auto" ? automaticSite : mode.value;
      hint.textContent = mode.value === "auto" ? `${site} · ${sources[source]}` : "Chọn thủ công";
      if (selectedSite !== site) {
        resetSecrets();
        selectedSite = site;
        atlas.src = site === "CS2" ? "/static/campus-cs2.png?v=3" : "/static/campus-cs1.png?v=3";
      }
      if (!atlas.complete || !atlas.naturalWidth) {
        scene.hidden = true;
        if (atlas.complete) hint.textContent = "Không tải được nền";
        return;
      }
      scene.hidden = false;
      const height = life.clientHeight;
      if (!height) return;
      const width = Math.max(512, Math.min(1200, Math.round(life.clientWidth * 100 / height)));
      const rows = Math.round(scene.clientHeight * 120 / height);
      if (landscape.width !== width) landscape.width = width;
      if (landscape.height !== rows) landscape.height = rows;
      life.width = width;
      life.height = 120;
      sprites.imageSmoothingEnabled = false;
      brand.disabled = false;
      paintSky();
      if (!still.matches) {
        const cs1 = site === "CS1";
        hit.setAttribute("aria-label", cs1 ? "Quả cầu Hồ Chìa Khóa · nhấn 3 lần" : "Tăng tốc xe buýt CS2");
        hit.style.width = `${cs1 ? 12800 / Math.min(width, atlas.naturalWidth) : 5400 / width}%`;
        hit.style.top = cs1 ? "76%" : "86%";
        hit.hidden = !cs1;
        if (cs1) hit.style.left = "50%";
        if (site === "CS2" && !shuttle.src) shuttle.src = "/static/campus-shuttle.png";
        animate();
      }
    }

    function readChoice() {
      glass.value = glass.defaultValue;
      let saved;
      try {
        saved = localStorage.getItem(preferenceKey);
        const opacity = localStorage.getItem(`${preferenceKey}.glass`);
        if (opacity !== null) glass.value = opacity;
      } catch {
        // Storage may be disabled by browser policy.
      }
      mode.value = ["CS1", "CS2", "off"].includes(saved) ? saved : "auto";
    }

    glass.addEventListener("input", applyGlass);
    glass.addEventListener("change", () => {
      try {
        localStorage.setItem(`${preferenceKey}.glass`, glass.value);
      } catch {
        // The live preview still works when storage is blocked.
      }
    });
    mode.addEventListener("change", () => {
      try {
        if (mode.value === "auto") localStorage.removeItem(preferenceKey);
        else localStorage.setItem(preferenceKey, mode.value);
      } catch {
        // Keep the choice for this page if persistence is unavailable.
      }
      refresh();
    });
    window.addEventListener("storage", (event) => {
      if (event.key === preferenceKey || event.key === `${preferenceKey}.glass` || event.key === null) {
        readChoice();
        refresh();
      }
    });
    atlas.onload = atlas.onerror = refresh;
    const size = new ResizeObserver(refresh);
    size.observe(life);
    size.observe(scene);
    new MutationObserver(refresh).observe(root, { attributes: true, attributeFilter: ["data-effects"] });
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("bkplan:themechange", refresh);
    plain.addEventListener("change", refresh);
    still.addEventListener("change", refresh);

    function syncCampusScene(meta) {
      const key = `bkplan.campus.${meta?.scope || "guest"}`;
      const site = meta?.campus === "CS2" ? "CS2" : "CS1";
      const nextSource = meta?.source || "default";
      if (key === preferenceKey && automaticSite === site && source === nextSource) return;
      if (key !== preferenceKey) {
        resetSecrets();
        preferenceKey = key;
        mode.disabled = false;
        readChoice();
      }
      automaticSite = site;
      source = nextSource;
      refresh();
    }
    return { syncCampusScene, handleCampusKey };
  }

  const { syncCampusScene, handleCampusKey } = initCampusScene() || {};

  let csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  const SESSION_KEEPALIVE_MS = 480000;
  const GCAL_GSI_SCRIPT_URL = "https://accounts.google.com/gsi/client";
  const CSRF_RELOAD_MESSAGE =
    "Phiên trình duyệt đã cũ sau khi khởi động lại app — nhấn F5 để tải lại trang.";

  const ROLE_NAMES = {
    d1_keep: "Đợt 1 giữ nguyên",
    d1_swap: "Đợt 1 đổi nhóm",
    focus: "Môn mới (Đợt 2)",
    retake: "Học cải thiện",
    light: "Môn nhẹ",
  };

  const TIER2_MODE_LABELS = {
    balanced: "Cân bằng",
    prefer_new: "Ưu tiên mới",
    prefer_retake: "Ưu tiên cải thiện",
    new_only: "Chỉ môn mới",
    retake_only: "Chỉ cải thiện",
  };

  const DEFAULT_MAX_WORKLOAD = 5;
  const DEFAULT_TIER2_MODE = "prefer_new";

  const QUICK_PRESETS = {
    light: {
      max_workload: 2,
      tier2_mode: "balanced",
      rank_mode: "light_load",
      min_credits: 14,
      max_credits: 16,
      forbid_same_day_switch: true,
      label: "Nhẹ nhàng (≤ mức 2 · 14–16 TC)",
    },
    balanced: {
      max_workload: DEFAULT_MAX_WORKLOAD,
      tier2_mode: DEFAULT_TIER2_MODE,
      rank_mode: "balanced",
      min_credits: 14,
      max_credits: 18,
      forbid_same_day_switch: false,
      label: "Cân bằng (Mọi mức · 14–18 TC)",
    },
    gpa: {
      max_workload: 3,
      tier2_mode: "prefer_retake",
      rank_mode: "gpa_boost",
      retake_min_grade: "C+",
      min_credits: 14,
      max_credits: 18,
      forbid_same_day_switch: false,
      label: "Kéo GPA (ưu tiên cải thiện ≤ C+)",
    },
  };


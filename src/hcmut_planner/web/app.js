/* BK Plan — Minimal, Calm, Calendar-First Client */

(() => {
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

  function deriveAccessibleAccentInk(accentRgb, canvasRgb, surfaceRgb, scheme) {
    const inkRef = scheme === "dark" ? hexToRgb("#f5f5f7") : hexToRgb("#141416");
    const minC = (rgb) => Math.min(contrastRatio(rgb, canvasRgb), contrastRatio(rgb, surfaceRgb));
    if (minC(accentRgb) >= 4.5) return rgbToHex(accentRgb);
    let best = accentRgb;
    for (let step = 1; step <= 12; step += 1) {
      best = mixRgb(accentRgb, inkRef, step / 12);
      if (minC(best) >= 4.5) break;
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

  function ensureReadableInk(baseRgb, canvasRgb, surfaceRgb, isDark, minRatio) {
    const target = isDark ? RGB_WHITE : RGB_NEAR_BLACK;
    const minC = (rgb) => Math.min(contrastRatio(rgb, canvasRgb), contrastRatio(rgb, surfaceRgb));
    if (minC(baseRgb) >= minRatio) return rgbToHex(baseRgb);
    let best = baseRgb;
    for (let step = 1; step <= 12; step += 1) {
      best = mixRgb(baseRgb, target, step / 12);
      if (minC(best) >= minRatio) break;
    }
    return rgbToHex(best);
  }

  function deriveHarmonicSemanticTokens(accentRgb, canvasRgb, surfaceRgb, isDark, slotPalette, autoGuard) {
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

    const buildRole = (key, spec) => {
      const rgb = hslToRgb(shifts[key].h, spec.s, spec.l);
      const inkBase = hslToRgb(shifts[key].h, Math.min(0.88, spec.s + 0.06), isDark ? 0.78 : 0.24);
      const inkHex = ensureReadableInk(inkBase, canvasRgb, surfaceRgb, isDark, 4.5);
      return { rgb, hex: rgbToHex(rgb), on: pickOnAccent(rgb), ink: inkHex };
    };

    const em = buildRole("emerald", baseRoles.emerald);
    const am = buildRole("amber", baseRoles.amber);
    const ro = buildRole("rose", baseRoles.rose);
    const te = buildRole("teal", baseRoles.teal);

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
    const d1Base = isDark ? mixRgb(RGB_WHITE, canvasRgb, 0.10) : mixRgb(RGB_NEAR_BLACK, canvasRgb, 0.08);
    const d1Ink = ensureReadableInk(isDark ? hexToRgb("#f5f5f7") : hexToRgb("#141416"), canvasRgb, surfaceRgb, isDark, 7.0);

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

    // Guarantee ink hierarchy against BOTH canvas & effective surface (honest WCAG AA/AAA)
    const minInkTarget = style === "contrast" ? 8.5 : 7.0;
    const minSecTarget = style === "contrast" ? 6.0 : 5.0;
    const minMutedTarget = style === "contrast" ? 5.2 : 4.5;
    const inkBase = isDark ? hexToRgb("#f5f5f7") : hexToRgb("#141416");
    const inkSecBase = isDark ? mixRgb(hexToRgb("#c6c6d0"), cRgb, 0.08) : mixRgb(hexToRgb("#46464e"), cRgb, 0.06);
    const inkMutBase = isDark ? mixRgb(hexToRgb("#9898a6"), cRgb, 0.08) : mixRgb(hexToRgb("#5d5d67"), cRgb, 0.06);
    const ink = ensureReadableInk(inkBase, cRgb, sRgb, isDark, minInkTarget);
    const inkSecondary = ensureReadableInk(inkSecBase, cRgb, sRgb, isDark, minSecTarget);
    const inkMuted = ensureReadableInk(inkMutBase, cRgb, sRgb, isDark, minMutedTarget);

    const onAccent = pickOnAccent(effARgb);
    const accentInk = deriveAccessibleAccentInk(effARgb, cRgb, sRgb, scheme);
    const accentHover = isDark
      ? aLum > 0.85 ? "#ffffff" : rgbToHex(mixRgb(effARgb, RGB_WHITE, 0.14))
      : aLum < 0.04 ? rgbToHex(mixRgb(effARgb, RGB_WHITE, 0.12)) : rgbToHex(mixRgb(effARgb, RGB_NEAR_BLACK, 0.14));

    const bgMesh = cfg.atmosphere === "clean" || (cfg.canvas === "#000000" && cfg.atmosphere !== "ambient")
      ? "none"
      : isDark
        ? `radial-gradient(ellipse 58% 48% at 14% 10%, ${rgbaStr(effARgb, cfg.atmosphere === "ambient" ? 0.13 : 0.065)}, transparent 62%), radial-gradient(ellipse 52% 46% at 86% 88%, ${rgbaStr(sRgb, cfg.atmosphere === "ambient" ? 0.24 : 0.14)}, transparent 60%)`
        : `radial-gradient(ellipse 60% 52% at 12% 10%, ${rgbaStr(effARgb, cfg.atmosphere === "ambient" ? 0.11 : 0.055)}, transparent 62%), radial-gradient(ellipse 56% 48% at 88% 88%, ${rgbaStr(sRgb, cfg.atmosphere === "ambient" ? 0.22 : 0.14)}, transparent 60%)`;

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
      cfg.autoGuard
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
    return Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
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
    if (state.skipNextCascade) return;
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
      const container = targetEl?.closest?.(PROX_CONTAINER_SEL) || null;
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

  let csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";
  const SESSION_KEEPALIVE_MS = 480000;
  const GCAL_GSI_SCRIPT_URL = "https://accounts.google.com/gsi/client";
  const CSRF_RELOAD_MESSAGE =
    "Phiên trình duyệt đã cũ sau khi khởi động lại app — nhấn F5 để tải lại trang.";

  const PERIOD_TIMES = {
    1: ["06:00", "06:50"],
    2: ["07:00", "07:50"],
    3: ["08:00", "08:50"],
    4: ["09:00", "09:50"],
    5: ["10:00", "10:50"],
    6: ["11:00", "11:50"],
    7: ["12:00", "12:50"],
    8: ["13:00", "13:50"],
    9: ["14:00", "14:50"],
    10: ["15:00", "15:50"],
    11: ["16:00", "16:50"],
    12: ["17:00", "17:50"],
    13: ["18:00", "18:50"],
    14: ["19:00", "19:50"],
  };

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

  const state = {
    hasWorkspace: false,
    hasCache: false,
    hasMybkSession: false,
    mybkSessionAgeSeconds: null,
    studentName: "",
    forceAccountSwitch: false,
    loginContext: "default",
    scanScreenMode: "hidden",
    scanAutoEnterTimer: null,
    scanNameBlurTimer: null,
    scanScreenRenderedName: "",
    lastScanMeta: null,
    lastScanError: "",
    workspaceMeta: null,
    filter: null,
    result: null,
    railMode: "plans",
    stageView: "calendar",
    lastPlannerView: "calendar",
    mobileTab: "calendar",
    mobileDay: "ALL",
    mobileCalendarGrid: false,
    publicDemo: false,
    isDemoWorkspace: false,
    cloudMode: false,
    allowInteractiveBrowser: true,
    allowLocalDkmhBrowser: false,
    creditFilter: "ALL",
    clusterQuery: "",
    candidateRoleFilter: "all",
    candidateQuery: "",
    excludedQuery: "",
    excludedCategory: "all",
    conflictsCollapsed: true,
    conflictsExpandedAll: false,
    railCollapsed: false,
    selectedRank: 1,
    pinnedCodes: new Set(),
    excludedCodes: new Set(),
    forceIncludeCodes: new Set(),
    zeroCreditBuckets: new Set(),
    lockedGroups: {},
    blockedSections: [],
    anchorPlanCourses: [],
    anchorMode: "none",
    stepsSortMode: "hot",
    stepsKeepExpanded: false,
    updatesData: null,
    compareModal: { rankA: 1, rankB: 2 },
    pngModal: { ratio: "16:9", theme: "dark" },
    friendTargets: [],
    friendMatchMode: "off",
    shareModal: {
      tab: "export",
      decoded: null,
      viewMode: "grid",
      selectedCodes: new Set(),
      focusedCode: "",
      previewVisible: true,
      openedFromHash: false,
      lastRawCode: "",
      decodeSeq: 0,
    },
    customBlocks: [],
    slotCtx: null,
    cbModal: {
      tab: "custom",
      editId: null,
      day: 2,
      startPeriod: 2,
      endPeriod: 3,
      color: "violet",
      sourceGrid: "timetable",
      replacingCourse: null,
    },
    variantsCache: new Map(),
    activeVariantByRank: {},
    solveSeq: 0,
    loginMode: "credentials",
    landingLoginMode: "credentials",
    quickRefreshCodes: [],
    activeScanOnlyCodes: [],
    tkbOnlyScan: false,
    activeScanTkbOnly: false,
    scanPollTimer: null,
    scanEventSource: null,
    scanPollInFlight: false,
    scanPollErrors: 0,
    scanRunToken: 0,
    handledDoneScanToken: 0,
    scanInlineMode: false,
    lastScanPartialFailed: [],
    sessionKeepAliveTimer: null,
    lastSessionPingAt: 0,
    isPingingSession: false,
    solveDebounceTimer: null,
    isSolving: false,
    pendingSolve: false,
    activeModal: null,
    modalTrigger: null,
    catalogPrograms: null,
    catalogLoading: false,
    catalogFacultyId: "ALL",
    catalogQuery: "",
    catalogMajorKey: null,
    catalogSemesterTouched: false,
    catalogUpdatesResult: null,
    catalogUpdatesChecking: false,
    catalogUpdatesError: null,
    catalogUpdatesFetchingKeys: new Set(),
    tctdModal: {
      mode: "recommended",
      query: "",
      faculty: "",
      includeIneligible: false,
      activeCombo: "",
      items: [],
      faculties: [],
      audit: null,
      quickPicks: [],
      customCodeCandidate: null,
      totalMatched: 0,
      isQlcnStudent: false,
      programKnown: false,
      isDemo: false,
      hasLiveSession: false,
      loading: false,
      submitting: false,
      error: "",
      selected: new Map(),
      debounceTimer: null,
      reqSeq: 0,
    },
    smartProfileDismissed: false,
    smartProfileWorkspaceKey: null,
    hasCurrentTkb: false,
    currentTkbCount: 0,
    activeTerm: "",
    googleClientId: "",
    dkmhGoogleUrl: "",
    calExport: {
      source: "current_tkb",
      planScope: "current_week",
      pasteExpanded: false,
      colorMode: "rainbow",
      previewView: "grid",
      userEditedName: false,
      userEditedSemester: false,
      userEditedDkmhStart: false,
      userEditedDkmhEnd: false,
      preview: null,
      previewKey: "",
      loading: false,
      pushing: false,
      previewTimer: null,
      gsiLoadPromise: null,
    },
    gpa: {
      initializedKey: null,
      dataFingerprint: null,
      calcMode: "components",
      compactCards: false,
      expandedCardIds: new Set(),
      targetCumGpa4: 3.2,
      activeCourses: [],
      retakeSelections: {},
      showBRetakes: false,
      auditFilter: "all",
      programPickerOpen: false,
      programPickerSaving: false,
      programPickerFacultyId: "ALL",
      programPickerQuery: "",
      programPickerMajorKey: null,
      nextId: 1,
    },
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function foldVi(str) {
    return String(str ?? "")
      .toLowerCase()
      .replaceAll("đ", "d")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "");
  }

  const VI_DIACRITIC_RE =
    /[àáảãạăằắẳẵặâầấẩẫậđèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ]/i;

  function splitUnicodeWords(text) {
    return String(text ?? "")
      .normalize("NFC")
      .toLowerCase()
      .split(/[^\p{L}\p{N}]+/u)
      .filter(Boolean);
  }

  function matchesCourseSearch(rawQuery, item) {
    const qNorm = String(rawQuery ?? "").trim().normalize("NFC").toLowerCase();
    if (!qNorm) return 1;
    const tokens = qNorm.split(/\s+/).filter(Boolean);
    if (!tokens.length) return 1;

    const code = String(item?.code ?? "").trim().normalize("NFC").toLowerCase();
    const nameRaw = String(item?.name ?? "").trim().normalize("NFC").toLowerCase();
    const nameFold = foldVi(nameRaw);
    const nameWords = splitUnicodeWords(nameRaw);
    const nameWordsFold = nameWords.map((w) => foldVi(w));
    const extraRaw = String(item?.extra ?? "").trim().normalize("NFC").toLowerCase();
    const extraFold = extraRaw ? foldVi(extraRaw) : "";
    const extraParts = extraFold ? extraFold.split(/\s+/).filter(Boolean) : [];
    const extraWords = extraRaw ? splitUnicodeWords(extraRaw) : [];
    const extraWordsFold = extraWords.length ? extraWords.map((w) => foldVi(w)) : [];

    let totalScore = 0;
    for (const tok of tokens) {
      const tokFold = foldVi(tok);
      const hasDiacritic = VI_DIACRITIC_RE.test(tok);
      let tokScore = 0;

      if (!hasDiacritic && code) {
        if (code === tokFold) tokScore = Math.max(tokScore, 120);
        else if (code.startsWith(tokFold)) tokScore = Math.max(tokScore, 95);
        else if (code.includes(tokFold)) tokScore = Math.max(tokScore, 75);
      }

      if (hasDiacritic) {
        if (nameWords[0]?.startsWith(tok)) {
          tokScore = Math.max(tokScore, 85);
        } else if (nameWords.some((w) => w.startsWith(tok))) {
          tokScore = Math.max(tokScore, 60);
        }
        if (extraRaw) {
          if (extraWords.some((w) => w.startsWith(tok))) {
            tokScore = Math.max(tokScore, 55);
          } else if (extraRaw.includes(tok)) {
            tokScore = Math.max(tokScore, 50);
          }
        }
      } else {
        if (nameWordsFold[0]?.startsWith(tokFold)) {
          tokScore = Math.max(tokScore, 80);
        } else if (nameWordsFold.some((w) => w.startsWith(tokFold))) {
          tokScore = Math.max(tokScore, 55);
        }
        if (extraFold) {
          if (extraParts.some((p) => p === tokFold)) {
            tokScore = Math.max(tokScore, 90);
          } else if (
            extraParts.some((p) => p.startsWith(tokFold)) ||
            extraWordsFold.some((w) => w.startsWith(tokFold))
          ) {
            tokScore = Math.max(tokScore, 70);
          } else if (extraFold.includes(tokFold)) {
            tokScore = Math.max(tokScore, 50);
          }
        }
      }

      if (tokScore === 0) return 0;
      totalScore += tokScore;
    }

    if (tokens.length > 1) {
      const qHasDiac = VI_DIACRITIC_RE.test(qNorm);
      if (qHasDiac ? nameRaw.startsWith(qNorm) : nameFold.startsWith(foldVi(qNorm))) {
        totalScore += 40;
      } else if (qHasDiac ? nameRaw.includes(qNorm) : nameFold.includes(foldVi(qNorm))) {
        totalScore += 20;
      }
    }
    return totalScore;
  }

  const EXCLUDED_CATEGORY_ORDER = [
    "user_hidden",
    "time_conflict",
    "filtered",
    "no_section",
    "prereq_gate",
    "active",
    "completed",
    "grad_cond",
  ];

  const FORCE_INCLUDABLE_EXCLUDED_CATS = new Set(["completed", "prereq_gate", "filtered"]);

  function parseExtraCourseCodesInput(raw) {
    const items = Array.isArray(raw) ? raw : String(raw || "").split(/[\s,;]+/);
    const out = [];
    const seen = new Set();
    for (const item of items) {
      const code = String(item || "").trim().toUpperCase();
      if (/^[A-Z]{2}\d{3}[0-9A-Z]$/.test(code) && !seen.has(code)) {
        seen.add(code);
        out.push(code);
        if (out.length >= 20) break;
      }
    }
    return out;
  }

  const EXCLUDED_CATEGORY_LABELS = {
    all: "Tất cả",
    user_hidden: "Đã ẩn bởi bạn",
    time_conflict: "Trùng lịch / Giờ bận",
    filtered: "Bộ lọc hiện tại",
    no_section: "Không mở / Full",
    prereq_gate: "Tiên quyết / TCTL",
    active: "Đang học",
    completed: "Đã đạt / Xong",
    grad_cond: "Điều kiện TN",
  };

  function inferExcludedCategory(item) {
    const rawCat = String(item?.category || "").trim();
    if (EXCLUDED_CATEGORY_ORDER.includes(rawCat)) return rawCat;
    const code = String(item?.code || "").trim();
    if (code && state.excludedCodes.has(code)) return "user_hidden";
    const r = foldVi(item?.reason || "");
    if (r.includes("lua chon cua ban") || r.includes("da loai tru")) return "user_hidden";
    if (r.includes("dang hoc")) return "active";
    if (
      r.includes("da dat") ||
      r.includes("da qua") ||
      r.includes("da hoan thanh") ||
      r.includes("da du")
    ) {
      return "completed";
    }
    if (
      r.includes("tien quyet") ||
      r.includes("tctl") ||
      r.includes("tin chi tich luy") ||
      r.includes("bac sv") ||
      r.includes("sv_n")
    ) {
      return "prereq_gate";
    }
    if (
      r.includes("khong mo lop") ||
      r.includes("khong co lop") ||
      r.includes("du si so") ||
      r.includes("full")
    ) {
      return "no_section";
    }
    if (r.includes("tot nghiep") || r.includes("cong tac xa hoi") || r.includes("sinh hoat")) {
      return "grad_cond";
    }
    if (r.includes("trung gio") || r.includes("trung lich")) {
      return "time_conflict";
    }
    return "filtered";
  }

  function formatYearVi(level) {
    const map = { SV_N1: "Năm 1", SV_N2: "Năm 2", SV_N3: "Năm 3", SV_N4: "Năm 4" };
    return map[level] || level || "SV";
  }

  function friendlyWorkload(w) {
    if (w <= 1) return "Rất nhẹ";
    if (w === 2) return "Nhẹ";
    if (w === 3) return "Vừa sức";
    if (w === 4) return "Khá nặng";
    return "Nặng";
  }

  /* ---- Toast Notifications ---- */
  function dismissToastEl(toast) {
    if (!toast || !toast.isConnected || toast.dataset.leaving === "1") return;
    toast.dataset.leaving = "1";
    if (prefersReducedMotion()) {
      toast.remove();
      return;
    }
    toast.classList.add("is-leaving");
    const finalize = () => {
      if (toast.isConnected) toast.remove();
    };
    toast.addEventListener("transitionend", finalize, { once: true });
    setTimeout(finalize, 180);
  }

  function showToast(message, type = "info") {
    const region = $("toastRegion");
    if (!region) return;
    if (type === "error") {
      const existing = Array.from(region.querySelectorAll(".toast.is-error:not(.is-leaving) span")).some(
        (el) => el.textContent === String(message)
      );
      if (existing) return;
    } else {
      region.querySelectorAll(".toast:not(.is-error)").forEach((el) => dismissToastEl(el));
    }
    const toast = document.createElement("div");
    const toneCls = type === "error" ? "is-error" : type === "warn" ? "is-warn" : "";
    toast.className = `toast ${toneCls}`.trim();
    toast.innerHTML = `<span>${escapeHtml(message)}</span><button type="button" class="toast-close" aria-label="Đóng">×</button>`;
    toast.querySelector(".toast-close")?.addEventListener("click", () => dismissToastEl(toast));
    region.appendChild(toast);
    if (type === "error" && state.scanScreenMode !== "error") {
      sfx()?.playError();
    }
    if (type !== "error") {
      setTimeout(() => {
        dismissToastEl(toast);
      }, 2200);
    }
  }

  /* ---- URL Hash Sync ---- */
  function extractShareCodeFromUrl() {
    const rawHash = (window.location.hash || "").replace(/^#/, "");
    if (rawHash) {
      const m = rawHash.match(/(?:^|&)share=([^&]+)/i);
      if (m && m[1]) {
        try {
          return decodeURIComponent(m[1]).trim();
        } catch {
          return m[1].trim();
        }
      }
    }
    const rawSearch = (window.location.search || "").replace(/^\?/, "");
    if (rawSearch) {
      const sp = new URLSearchParams(rawSearch);
      const qVal = sp.get("share");
      if (qVal && qVal.trim()) return qVal.trim();
    }
    return "";
  }

  function clearShareHashFromUrl() {
    const rawHash = (window.location.hash || "").replace(/^#/, "");
    const rawSearch = (window.location.search || "").replace(/^\?/, "");
    let nextSearch = window.location.search || "";
    if (rawSearch && /(?:^|&)share=/i.test(rawSearch)) {
      const sp = new URLSearchParams(rawSearch);
      sp.delete("share");
      nextSearch = sp.toString() ? `?${sp.toString()}` : "";
    }
    let nextHash = window.location.hash || "";
    if (rawHash && /(?:^|&)share=/i.test(rawHash)) {
      const hp = new URLSearchParams(rawHash);
      hp.delete("share");
      nextHash = hp.toString() ? `#${hp.toString()}` : "";
    }
    const nextUrl = `${window.location.pathname}${nextSearch}${nextHash}`;
    if (nextUrl !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
      history.replaceState(null, "", nextUrl);
    }
  }

  function syncUrlHash() {
    if (!state.hasWorkspace) return;
    if (extractShareCodeFromUrl()) return;
    const params = new URLSearchParams();
    if (state.stageView !== "calendar") params.set("view", state.stageView);
    if (state.selectedRank > 1) params.set("rank", String(state.selectedRank));
    if (state.creditFilter !== "ALL") params.set("tc", state.creditFilter);
    if (state.clusterQuery.trim()) params.set("q", state.clusterQuery.trim());
    const nextHash = params.toString() ? `#${params.toString()}` : "";
    const curHash = window.location.hash || "";
    if (curHash !== nextHash) {
      history.replaceState(null, "", nextHash || window.location.pathname + window.location.search);
    }
  }

  function applyHashToState() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) return;
    const params = new URLSearchParams(raw);
    if (params.has("share") && !params.has("view") && !params.has("rank") && !params.has("tc") && !params.has("q")) {
      return;
    }
    const view = params.get("view");
    state.stageView =
      view && ["calendar", "steps", "excluded", "roadmap", "gpa", "bkalendar"].includes(view)
        ? view
        : "calendar";
    if (!["gpa", "bkalendar"].includes(state.stageView)) {
      state.lastPlannerView = state.stageView;
    }
    if (state.stageView === "gpa") state.mobileTab = "gpa";
    else if (state.stageView === "bkalendar") state.mobileTab = "bkalendar";
    else if (state.stageView === "steps" || state.stageView === "excluded" || state.stageView === "roadmap") state.mobileTab = "steps";
    else if (state.mobileTab === "gpa" || state.mobileTab === "bkalendar") state.mobileTab = "calendar";
    const rank = Number(params.get("rank") || "1");
    if (Number.isFinite(rank) && rank >= 1) state.selectedRank = rank;
    state.creditFilter = params.get("tc") || "ALL";
    state.clusterQuery = params.get("q") || "";
    if ($("inpClusterSearch")) $("inpClusterSearch").value = state.clusterQuery;
  }

  /* ---- Client Error Recovery, Reconnect & Storage Health ---- */
  const RECONNECT_BACKOFF_MS = [2000, 4000, 8000, 15000];
  let appErrorOverlayDepth = 0;
  let appErrorOverlayOpen = false;

  const errRecovery = {
    connState: "",
    connectionLost: false,
    bootFailed: false,
    initialShareHandled: false,
    initialShareCode: "",
    healthReconnectTimer: null,
    healthProbeInFlight: false,
    healthProbeAbort: null,
    healthBackoffIndex: 0,
    recoveredHideTimer: null,
    liveAnnounceTimer: null,
    liveClearTimer: null,
    overlayDismissible: false,
    overlayTriggerEl: null,
    overlayInertSiblings: [],
    pendingResetScope: "corrupt",
    corruptStorageKeys: [],
  };

  function isLocalLoopbackHost() {
    const host = String(window.location?.hostname || "").toLowerCase();
    return host === "127.0.0.1" || host === "localhost" || host === "::1" || host === "[::1]";
  }

  function announceStatus(message, { urgent = false } = {}) {
    const region = $("appLiveRegion");
    const text = String(message || "").trim();
    if (!region || !text) return;
    if (errRecovery.liveAnnounceTimer) {
      clearTimeout(errRecovery.liveAnnounceTimer);
      errRecovery.liveAnnounceTimer = null;
    }
    if (errRecovery.liveClearTimer) {
      clearTimeout(errRecovery.liveClearTimer);
      errRecovery.liveClearTimer = null;
    }
    region.setAttribute("role", urgent ? "alert" : "status");
    region.setAttribute("aria-live", urgent ? "assertive" : "polite");
    region.textContent = "";
    errRecovery.liveAnnounceTimer = setTimeout(() => {
      errRecovery.liveAnnounceTimer = null;
      region.textContent = text;
      errRecovery.liveClearTimer = setTimeout(() => {
        errRecovery.liveClearTimer = null;
        region.textContent = "";
      }, 4500);
    }, 45);
  }

  function parseRetryAfterSeconds(res, data) {
    const bodyVal = Number(data?.retry_after ?? data?.retry_after_s);
    if (Number.isFinite(bodyVal) && bodyVal > 0) {
      return Math.ceil(bodyVal);
    }
    const rawHeader = res?.headers?.get?.("Retry-After");
    if (!rawHeader) return null;
    const trimmed = String(rawHeader).trim();
    if (/^\d+$/.test(trimmed)) {
      const secs = Number(trimmed);
      return secs > 0 ? secs : null;
    }
    const parsedMs = Date.parse(trimmed);
    if (Number.isFinite(parsedMs)) {
      const diff = Math.ceil((parsedMs - Date.now()) / 1000);
      return diff > 0 ? diff : null;
    }
    return null;
  }

  function buildDisconnectMessage(mode, retryAfter = null) {
    if (mode === "offline") {
      return "Thiết bị đang ngoại tuyến. Các thay đổi cục bộ vẫn được giữ nguyên — kết nối sẽ tự khôi phục khi có mạng.";
    }
    if (mode === "maintenance") {
      return retryAfter
        ? `Máy chủ BK Plan đang bảo trì tạm thời (dự kiến khoảng ${retryAfter} giây). Hệ thống sẽ tự kiểm tra lại.`
        : "Máy chủ BK Plan đang bảo trì tạm thời. Hệ thống sẽ tự kiểm tra lại sau giây lát.";
    }
    if (isLocalLoopbackHost()) {
      return "Không kết nối được tới máy chủ BK Plan cục bộ (127.0.0.1). Có thể cửa sổ ứng dụng trên máy đã đóng — hãy mở lại BK Plan rồi thử kết nối lại.";
    }
    return "Không kết nối được tới máy chủ BK Plan. Đường truyền mạng có thể vừa gián đoạn — hệ thống đang tự thử kết nối lại.";
  }

  function inspectCorruptStorageKeys() {
    const corrupt = [];
    let len = 0;
    try {
      len = localStorage.length;
    } catch {
      return corrupt;
    }
    const isPlainObj = (val) => Boolean(val && typeof val === "object" && !Array.isArray(val));
    const checkKey = (key) => {
      let raw = null;
      try {
        raw = localStorage.getItem(key);
      } catch {
        return;
      }
      if (raw == null || raw === "") return;
      let parsed = null;
      try {
        parsed = JSON.parse(raw);
      } catch {
        corrupt.push(key);
        return;
      }
      if (key === CUSTOM_THEME_STORAGE_KEY) {
        const cv = isPlainObj(parsed) ? String(parsed.canvas || "").trim() : "";
        const ac = isPlainObj(parsed) ? String(parsed.accent || "").trim() : "";
        if (!HEX6_RE.test(cv) || !HEX6_RE.test(ac)) {
          corrupt.push(key);
        }
      } else if (key === CUSTOM_BLOCKS_STORAGE_KEY) {
        if (!Array.isArray(parsed)) {
          corrupt.push(key);
        }
      } else if (key.startsWith("hcmut_gpa_studio_v1_") || key.startsWith("hcmut_d2_checks::")) {
        if (!isPlainObj(parsed)) {
          corrupt.push(key);
        }
      }
    };

    const keys = [];
    for (let i = 0; i < len; i += 1) {
      try {
        const k = localStorage.key(i);
        if (k) keys.push(k);
      } catch {
        // Ignore storage read errors.
      }
    }
    for (const k of keys) {
      if (
        k === CUSTOM_THEME_STORAGE_KEY ||
        k === CUSTOM_BLOCKS_STORAGE_KEY ||
        k.startsWith("hcmut_gpa_studio_v1_") ||
        k.startsWith("hcmut_d2_checks::")
      ) {
        checkKey(k);
      }
    }
    return corrupt;
  }

  const CONN_STATE_META = Object.freeze({
    offline: {
      badge: "Ngoại tuyến",
      urgent: true,
      retryLabel: "Thử kết nối lại",
      showRetry: true,
      showDismiss: true,
    },
    disconnected: {
      badge: "Mất kết nối",
      urgent: true,
      retryLabel: "Thử kết nối lại",
      showRetry: true,
      showDismiss: true,
    },
    reconnecting: {
      badge: "Đang kết nối lại",
      urgent: false,
      retryLabel: "Đang kiểm tra...",
      showRetry: true,
      showDismiss: false,
    },
    maintenance: {
      badge: "Đang bảo trì",
      urgent: false,
      retryLabel: "Thử kết nối lại",
      showRetry: true,
      showDismiss: true,
    },
    session_stale: {
      badge: "Phiên cũ",
      urgent: true,
      retryLabel: "Tải lại trang",
      showRetry: true,
      showDismiss: false,
    },
    storage_corrupt: {
      badge: "Dữ liệu cục bộ lỗi",
      urgent: false,
      retryLabel: "Dọn dữ liệu lỗi",
      showRetry: true,
      showDismiss: true,
    },
    recovered: {
      badge: "Đã kết nối lại",
      urgent: false,
      retryLabel: "",
      showRetry: false,
      showDismiss: true,
    },
  });

  function setConnectionBarState(mode, { text = "", retryAfter = null, announce = true } = {}) {
    const bar = $("connectionStatusBar");
    const badgeEl = $("connectionStatusBadge");
    const textEl = $("connectionStatusText");
    const retryBtn = $("btnConnectionRetry");
    const dismissBtn = $("btnConnectionDismiss");
    if (!bar) return;

    if (errRecovery.recoveredHideTimer) {
      clearTimeout(errRecovery.recoveredHideTimer);
      errRecovery.recoveredHideTimer = null;
    }

    const wasHidden = bar.hidden;
    errRecovery.connState = mode;

    const meta = CONN_STATE_META[mode] || CONN_STATE_META.disconnected;
    const finalText = text || buildDisconnectMessage(mode, retryAfter);

    bar.dataset.connState = mode;
    bar.setAttribute("role", meta.urgent ? "alert" : "status");
    bar.setAttribute("aria-live", meta.urgent ? "assertive" : "polite");
    if (badgeEl) badgeEl.textContent = meta.badge;
    if (textEl) textEl.textContent = finalText;
    if (retryBtn) {
      const isActionBypassProbe = mode === "session_stale" || mode === "storage_corrupt";
      retryBtn.hidden = !meta.showRetry;
      retryBtn.disabled = mode === "reconnecting" || (errRecovery.healthProbeInFlight && !isActionBypassProbe);
      if (meta.showRetry) {
        retryBtn.textContent =
          errRecovery.healthProbeInFlight && !isActionBypassProbe ? "Đang kiểm tra..." : meta.retryLabel;
      }
    }
    if (dismissBtn) {
      dismissBtn.hidden = !meta.showDismiss;
    }

    bar.hidden = false;

    if (announce && wasHidden) {
      announceStatus(`${meta.badge}. ${finalText}`, { urgent: meta.urgent });
    }

    if (mode === "recovered") {
      errRecovery.recoveredHideTimer = setTimeout(() => {
        errRecovery.recoveredHideTimer = null;
        if (errRecovery.connState === "recovered") {
          hideConnectionBar();
        }
      }, 2500);
    }
  }

  function hideConnectionBar() {
    const bar = $("connectionStatusBar");
    if (errRecovery.recoveredHideTimer) {
      clearTimeout(errRecovery.recoveredHideTimer);
      errRecovery.recoveredHideTimer = null;
    }
    if (bar) {
      bar.hidden = true;
      bar.dataset.connState = "";
    }
    errRecovery.connState = "";
  }

  function stopHealthReconnectLoop() {
    if (errRecovery.healthReconnectTimer) {
      clearTimeout(errRecovery.healthReconnectTimer);
      errRecovery.healthReconnectTimer = null;
    }
    if (errRecovery.healthProbeAbort) {
      try {
        errRecovery.healthProbeAbort.abort();
      } catch {
        // Ignore abort errors.
      }
      errRecovery.healthProbeAbort = null;
    }
  }

  function scheduleNextHealthProbe(overrideDelayMs = null) {
    if (errRecovery.healthReconnectTimer) {
      clearTimeout(errRecovery.healthReconnectTimer);
      errRecovery.healthReconnectTimer = null;
    }
    if (document.hidden || (!errRecovery.connectionLost && !errRecovery.bootFailed)) {
      return;
    }
    const idx = Math.max(0, Math.min(errRecovery.healthBackoffIndex, RECONNECT_BACKOFF_MS.length - 1));
    const delay = overrideDelayMs != null ? Math.max(1000, Number(overrideDelayMs)) : RECONNECT_BACKOFF_MS[idx];
    errRecovery.healthReconnectTimer = setTimeout(() => {
      errRecovery.healthReconnectTimer = null;
      probeServerHealth({ manual: false });
    }, delay);
  }

  function syncRetryButtonsBusy(busy) {
    const barBtn = $("btnConnectionRetry");
    if (
      barBtn &&
      !barBtn.hidden &&
      errRecovery.connState !== "session_stale" &&
      errRecovery.connState !== "storage_corrupt"
    ) {
      barBtn.disabled = busy;
      barBtn.textContent = busy ? "Đang kiểm tra..." : "Thử kết nối lại";
    }
    const ovBtn = $("btnAppErrorRetry");
    if (ovBtn && !ovBtn.hidden) {
      ovBtn.disabled = busy;
      ovBtn.textContent = busy ? "Đang kiểm tra..." : "Thử kết nối lại";
    }
  }

  function markConnectionRecoveredIfNeeded() {
    if (!errRecovery.connectionLost) return;
    errRecovery.connectionLost = false;
    errRecovery.healthBackoffIndex = 0;
    stopHealthReconnectLoop();
    if (errRecovery.connState !== "session_stale") {
      setConnectionBarState("recovered", {
        text: "Đã khôi phục kết nối với máy chủ BK Plan.",
      });
    }
  }

  function reportConnectionLost({ reason = "disconnected", detail = "", retryAfter = null } = {}) {
    if (errRecovery.connState === "session_stale" && reason !== "maintenance") {
      return;
    }
    errRecovery.connectionLost = true;
    const mode =
      reason === "maintenance"
        ? "maintenance"
        : reason === "offline" || navigator.onLine === false
          ? "offline"
          : "disconnected";
    setConnectionBarState(mode, {
      text: detail || buildDisconnectMessage(mode, retryAfter),
      retryAfter,
    });
    if (mode !== "offline" && !errRecovery.healthProbeInFlight && !errRecovery.healthReconnectTimer) {
      const initialDelay =
        mode === "maintenance" && retryAfter ? Math.min(retryAfter * 1000, 15000) : null;
      scheduleNextHealthProbe(initialDelay);
    }
  }

  function reportSessionStale(message = CSRF_RELOAD_MESSAGE) {
    setConnectionBarState("session_stale", {
      text: `${message} Các khối lịch cá nhân đã lưu cục bộ vẫn được giữ nguyên.`,
    });
  }

  async function probeServerHealth({ manual = false } = {}) {
    if (errRecovery.healthProbeInFlight) return false;
    if (!manual && document.hidden) return false;
    if (errRecovery.healthReconnectTimer) {
      clearTimeout(errRecovery.healthReconnectTimer);
      errRecovery.healthReconnectTimer = null;
    }

    errRecovery.healthProbeInFlight = true;
    syncRetryButtonsBusy(true);
    if (manual && errRecovery.connState && errRecovery.connState !== "session_stale") {
      setConnectionBarState("reconnecting", {
        text: "Đang kiểm tra kết nối tới máy chủ BK Plan...",
        announce: true,
      });
    }

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    errRecovery.healthProbeAbort = controller;
    let abortedByTimeout = false;
    const timeoutId = controller
      ? setTimeout(() => {
          abortedByTimeout = true;
          try {
            controller.abort();
          } catch {
            // Ignore abort errors.
          }
        }, 6000)
      : null;

    let ok = false;
    let inMaintenance = false;
    let retryAfter = null;
    let externallyAborted = false;
    try {
      const res = await fetch("/health", {
        cache: "no-store",
        signal: controller ? controller.signal : undefined,
      });
      let data = {};
      try {
        data = await res.json();
      } catch {
        data = {};
      }
      if (res.ok) {
        if (data && data.maintenance === true) {
          inMaintenance = true;
          retryAfter = parseRetryAfterSeconds(res, data);
        } else {
          ok = true;
        }
      } else if (res.status === 503) {
        inMaintenance = true;
        retryAfter = parseRetryAfterSeconds(res, data);
      }
    } catch {
      if (controller && controller.signal?.aborted && !abortedByTimeout) {
        externallyAborted = true;
      }
      ok = false;
    } finally {
      if (timeoutId) clearTimeout(timeoutId);
      if (errRecovery.healthProbeAbort === controller) {
        errRecovery.healthProbeAbort = null;
      }
      errRecovery.healthProbeInFlight = false;
      syncRetryButtonsBusy(false);
    }

    if (externallyAborted) {
      return false;
    }

    if (ok) {
      stopHealthReconnectLoop();
      const prevBackoff = errRecovery.healthBackoffIndex;

      if (errRecovery.bootFailed) {
        try {
          await refreshState();
          errRecovery.bootFailed = false;
          errRecovery.connectionLost = false;
          errRecovery.healthBackoffIndex = 0;
          hideAppErrorOverlay(false);
          runPostBootTasks();
          startMybkMonitorStream();
          setConnectionBarState("recovered", {
            text: "Đã kết nối lại và tải xong dữ liệu BK Plan.",
          });
          return true;
        } catch (bootErr) {
          errRecovery.bootFailed = true;
          errRecovery.connectionLost = true;
          errRecovery.healthBackoffIndex = Math.min(
            prevBackoff + 1,
            RECONNECT_BACKOFF_MS.length - 1
          );
          if (bootErr?.status === 503 && bootErr?.code === "MAINTENANCE") {
            setConnectionBarState("maintenance", { retryAfter: bootErr.retryAfter });
          } else {
            setConnectionBarState("disconnected", { text: bootErr?.message || "" });
          }
          scheduleNextHealthProbe();
          return false;
        }
      }

      errRecovery.healthBackoffIndex = 0;
      errRecovery.connectionLost = false;

      if (!monitorState.eventSource) {
        startMybkMonitorStream();
      }
      if (errRecovery.connState !== "session_stale") {
        setConnectionBarState("recovered", {
          text: "Đã khôi phục kết nối với máy chủ BK Plan.",
        });
      }
      return true;
    }

    errRecovery.connectionLost = true;
    errRecovery.healthBackoffIndex = Math.min(
      errRecovery.healthBackoffIndex + 1,
      RECONNECT_BACKOFF_MS.length - 1
    );
    if (inMaintenance) {
      setConnectionBarState("maintenance", { retryAfter });
    } else {
      const nextMode = navigator.onLine === false ? "offline" : "disconnected";
      setConnectionBarState(nextMode, { announce: manual });
    }
    if (errRecovery.bootFailed && appErrorOverlayOpen) {
      const overlayMode = inMaintenance ? "maintenance" : navigator.onLine === false ? "offline" : "disconnected";
      const overlayDesc = buildDisconnectMessage(overlayMode, retryAfter);
      if ($("appErrorBadge")) {
        $("appErrorBadge").textContent = inMaintenance
          ? "Đang bảo trì"
          : navigator.onLine === false
            ? "Ngoại tuyến"
            : "Mất kết nối máy chủ";
      }
      if ($("appErrorDesc")) $("appErrorDesc").textContent = overlayDesc;
      if ($("appErrorOverlay")) {
        $("appErrorOverlay").dataset.errorKind = inMaintenance ? "maintenance" : "boot";
      }
      if (manual) {
        announceStatus(`Chưa kết nối lại được. ${overlayDesc}`, { urgent: false });
      }
    }
    if (navigator.onLine !== false || inMaintenance) {
      scheduleNextHealthProbe(inMaintenance && retryAfter ? Math.min(retryAfter * 1000, 15000) : null);
    }
    return false;
  }

  function setAppShellSiblingsInert(active) {
    const shell = document.querySelector(".app-shell");
    if (!shell) return;
    if (active) {
      if (errRecovery.overlayInertSiblings.length) return;
      const overlay = $("appErrorOverlay");
      const liveRegion = $("appLiveRegion");
      const marked = [];
      for (const child of Array.from(shell.children)) {
        if (child === overlay || child === liveRegion) continue;
        if (!child.inert) {
          child.inert = true;
          marked.push(child);
        }
      }
      errRecovery.overlayInertSiblings = marked;
    } else {
      for (const child of errRecovery.overlayInertSiblings) {
        child.inert = false;
      }
      errRecovery.overlayInertSiblings = [];
    }
  }

  function hideStorageResetConfirm(restoreFocusToBtn = false) {
    const confirmBox = $("appErrorResetConfirm");
    if (confirmBox) confirmBox.hidden = true;
    if (restoreFocusToBtn) {
      const btn = $("btnAppErrorResetStorage");
      if (btn && !btn.hidden) btn.focus();
    }
  }

  function openStorageResetConfirm() {
    const confirmBox = $("appErrorResetConfirm");
    const confirmText = $("appErrorResetConfirmText");
    const keepBtn = $("btnAppErrorResetKeep");
    const confirmBtn = $("btnAppErrorResetConfirm");
    if (!confirmBox || !confirmText || !confirmBtn) return;

    const corrupt = inspectCorruptStorageKeys();
    errRecovery.corruptStorageKeys = corrupt;
    if (errRecovery.pendingResetScope === "corrupt" && corrupt.length > 0) {
      const keyPreview = corrupt.slice(0, 4).join(", ") + (corrupt.length > 4 ? ` (+${corrupt.length - 4})` : "");
      confirmText.textContent = `Thao tác này chỉ xóa ${corrupt.length} khóa cấu hình bị lỗi (${keyPreview}) và giữ nguyên mọi dữ liệu hợp lệ khác. Bạn không thể hoàn tác khóa đã lỗi.`;
      confirmBtn.textContent = "Xóa khóa bị lỗi";
    } else {
      confirmText.textContent =
        "Thao tác này chỉ xóa cấu hình giao diện và khối tự tạo lưu cục bộ (bkplan_*), không ảnh hưởng dữ liệu trên MyBK. Bạn có muốn tiếp tục?";
      confirmBtn.textContent = "Xóa cấu hình bkplan_*";
    }
    confirmBox.hidden = false;
    if (keepBtn && typeof keepBtn.focus === "function") {
      keepBtn.focus();
    }
  }

  function executeScopedStorageReset() {
    const corrupt = inspectCorruptStorageKeys();
    let removed = 0;
    try {
      if (errRecovery.pendingResetScope === "corrupt" && corrupt.length > 0) {
        for (const k of corrupt) {
          localStorage.removeItem(k);
          removed += 1;
        }
      } else {
        const toRemove = [];
        for (let i = 0; i < localStorage.length; i += 1) {
          const k = localStorage.key(i);
          if (k && k.startsWith("bkplan_")) toRemove.push(k);
        }
        for (const k of toRemove) {
          localStorage.removeItem(k);
          removed += 1;
        }
      }
    } catch {
      showToast("Trình duyệt không cho phép xóa bộ nhớ cục bộ trong chế độ hiện tại.", "error");
      return;
    }

    hideStorageResetConfirm(false);
    errRecovery.corruptStorageKeys = inspectCorruptStorageKeys();

    if (errRecovery.pendingResetScope === "corrupt" && !errRecovery.bootFailed) {
      if (errRecovery.connState === "storage_corrupt") {
        hideConnectionBar();
      }
      hideAppErrorOverlay(true);
      const msg =
        removed > 0
          ? `Đã xóa ${removed} khóa cấu hình bị lỗi. Dữ liệu hợp lệ khác vẫn được giữ nguyên.`
          : "Không còn khóa dữ liệu cục bộ bị lỗi.";
      showToast(msg, "info");
      announceStatus(msg);
      return;
    }

    window.location.reload();
  }

  function showAppErrorOverlay({
    kind = "runtime",
    badge = "Sự cố ứng dụng",
    title = "Không thể tiếp tục thao tác trên BK Plan",
    desc = "Đã xảy ra lỗi ngoài dự kiến. Dữ liệu đã lưu cục bộ vẫn được giữ nguyên — hãy tải lại trang để tiếp tục.",
    detail = "",
    showRetry = false,
    showReload = true,
    showResetStorage = false,
    resetScope = "corrupt",
    dismissible = false,
    force = false,
  } = {}) {
    if (appErrorOverlayDepth > 0) return;
    if (appErrorOverlayOpen && kind === "runtime" && !force) return;

    appErrorOverlayDepth += 1;
    try {
      const overlay = $("appErrorOverlay");
      if (!overlay) return;
      if (!overlay.hidden && overlay.dataset.errorKind === "asset") return;

      if (!appErrorOverlayOpen) {
        errRecovery.overlayTriggerEl = document.activeElement;
      }
      errRecovery.overlayDismissible = Boolean(dismissible);
      errRecovery.pendingResetScope = resetScope === "bkplan_all" ? "bkplan_all" : "corrupt";

      overlay.dataset.errorKind = kind;
      if ($("appErrorBadge")) $("appErrorBadge").textContent = String(badge || "Sự cố ứng dụng");
      if ($("appErrorTitle")) $("appErrorTitle").textContent = String(title || "Đã xảy ra lỗi");
      if ($("appErrorDesc")) $("appErrorDesc").textContent = String(desc || "");

      const detailEl = $("appErrorDetail");
      const cleanDetail = String(detail || "").trim().slice(0, 280);
      if (detailEl) {
        detailEl.textContent = cleanDetail;
        detailEl.hidden = !cleanDetail;
      }

      const noteEl = $("appErrorResetNote");
      const corrupt = inspectCorruptStorageKeys();
      errRecovery.corruptStorageKeys = corrupt;
      const shouldOfferReset = Boolean(showResetStorage || corrupt.length > 0);
      if (noteEl) {
        if (shouldOfferReset && corrupt.length > 0 && errRecovery.pendingResetScope === "corrupt") {
          const preview = corrupt.slice(0, 3).join(", ") + (corrupt.length > 3 ? ` (+${corrupt.length - 3})` : "");
          noteEl.textContent = `Phát hiện ${corrupt.length} khóa dữ liệu cục bộ bị hỏng định dạng (${preview}). Chỉ xóa khi bạn chọn đặt lại.`;
          noteEl.hidden = false;
        } else {
          noteEl.textContent = "";
          noteEl.hidden = true;
        }
      }

      hideStorageResetConfirm(false);

      const retryBtn = $("btnAppErrorRetry");
      const reloadBtn = $("btnAppErrorReload");
      const resetBtn = $("btnAppErrorResetStorage");
      const dismissBtn = $("btnAppErrorDismiss");

      if (retryBtn) {
        retryBtn.hidden = !showRetry;
        retryBtn.disabled = errRecovery.healthProbeInFlight;
        retryBtn.textContent = errRecovery.healthProbeInFlight ? "Đang kiểm tra..." : "Thử kết nối lại";
      }
      if (reloadBtn) reloadBtn.hidden = !showReload;
      if (resetBtn) {
        resetBtn.hidden = !shouldOfferReset;
        resetBtn.textContent =
          corrupt.length > 0 && errRecovery.pendingResetScope === "corrupt"
            ? "Đặt lại dữ liệu lỗi"
            : "Đặt lại cấu hình cục bộ";
      }
      if (dismissBtn) dismissBtn.hidden = !dismissible;

      setAppShellSiblingsInert(true);
      overlay.hidden = false;
      appErrorOverlayOpen = true;

      const focusTarget =
        (retryBtn && !retryBtn.hidden ? retryBtn : null) ||
        (reloadBtn && !reloadBtn.hidden ? reloadBtn : null) ||
        (dismissBtn && !dismissBtn.hidden ? dismissBtn : null) ||
        $("appErrorTitle");
      if (focusTarget && typeof focusTarget.focus === "function") {
        focusTarget.focus();
      }
    } finally {
      appErrorOverlayDepth -= 1;
    }
  }

  function hideAppErrorOverlay(restoreFocus = true) {
    const overlay = $("appErrorOverlay");
    if (!overlay || overlay.hidden) {
      appErrorOverlayOpen = false;
      return;
    }
    if (overlay.dataset.errorKind === "asset") return;
    hideStorageResetConfirm(false);
    overlay.hidden = true;
    appErrorOverlayOpen = false;
    errRecovery.overlayDismissible = false;
    setAppShellSiblingsInert(false);
    if (
      restoreFocus &&
      errRecovery.overlayTriggerEl &&
      errRecovery.overlayTriggerEl.isConnected &&
      typeof errRecovery.overlayTriggerEl.focus === "function"
    ) {
      errRecovery.overlayTriggerEl.focus();
    }
    errRecovery.overlayTriggerEl = null;
  }

  function openCorruptStorageDialog() {
    const corrupt = inspectCorruptStorageKeys();
    errRecovery.corruptStorageKeys = corrupt;
    if (!corrupt.length) {
      hideConnectionBar();
      showToast("Không phát hiện khóa dữ liệu cục bộ bị lỗi.", "info");
      return;
    }
    showAppErrorOverlay({
      kind: "storage",
      badge: "Dữ liệu cục bộ lỗi",
      title: "Phát hiện khóa cấu hình cục bộ bị hỏng",
      desc: "Một số dữ liệu lưu trên trình duyệt không đọc được định dạng JSON. Bạn có thể chọn xóa riêng các khóa bị lỗi hoặc giữ nguyên để tự kiểm tra.",
      showRetry: false,
      showReload: false,
      showResetStorage: true,
      resetScope: "corrupt",
      dismissible: true,
      force: true,
    });
  }

  function isBenignGlobalError(message, filename, errObj) {
    const msg = String(message || "");
    if (/ResizeObserver loop (limit exceeded|completed with undelivered notifications)/i.test(msg)) {
      return true;
    }
    if (msg === "Script error." && !filename && !errObj) {
      return true;
    }
    return false;
  }

  function createNetworkError(origErr) {
    const isOffline = navigator.onLine === false;
    const msg = buildDisconnectMessage(isOffline ? "offline" : "disconnected");
    const netErr = new Error(msg);
    netErr.isNetworkError = true;
    netErr.cause = origErr;
    reportConnectionLost({ reason: isOffline ? "offline" : "disconnected", detail: msg });
    return netErr;
  }

  function buildHttpErrorFallback(status, code, retryAfter) {
    if (status === 429) {
      return retryAfter
        ? `Bạn gửi yêu cầu quá nhanh. Vui lòng đợi ${retryAfter} giây rồi thử lại.`
        : "Bạn gửi yêu cầu quá nhanh. Vui lòng đợi giây lát rồi thử lại.";
    }
    if (status === 502 || status === 504) {
      return `Máy chủ hoặc cổng kết nối phản hồi quá chậm (HTTP ${status}). Vui lòng thử lại sau vài giây.`;
    }
    if (status === 503) {
      if (code === "MAINTENANCE") {
        return retryAfter
          ? `Máy chủ BK Plan đang bảo trì tạm thời. Vui lòng thử lại sau khoảng ${retryAfter} giây.`
          : "Máy chủ BK Plan đang bảo trì tạm thời. Vui lòng thử lại sau giây lát.";
      }
      return "Hệ thống đang tạm quá tải. Vui lòng thử lại sau vài giây.";
    }
    if (status === 413) {
      return "Dữ liệu gửi lên vượt quá giới hạn 2 MB. Hãy chọn tệp nhỏ hơn rồi thử lại.";
    }
    if (status === 401) {
      return "Phiên đăng nhập MyBK đã hết hạn. Vui lòng đăng nhập lại để tiếp tục.";
    }
    return `Máy chủ trả về lỗi HTTP ${status}. Vui lòng thử lại.`;
  }

  function createCsrfError(status = 403, code = "CSRF_INVALID") {
    showToast(CSRF_RELOAD_MESSAGE, "error");
    reportSessionStale(CSRF_RELOAD_MESSAGE);
    const csrfErr = new Error(CSRF_RELOAD_MESSAGE);
    csrfErr.status = status;
    csrfErr.code = code || "CSRF_INVALID";
    csrfErr.isSessionStale = true;
    return csrfErr;
  }

  function showRuntimeCrashOverlay(title, desc, detail) {
    showAppErrorOverlay({
      kind: "runtime",
      badge: "Lỗi thực thi",
      title,
      desc,
      detail,
      showRetry: false,
      showReload: true,
      showResetStorage: true,
      resetScope: inspectCorruptStorageKeys().length > 0 ? "corrupt" : "bkplan_all",
      dismissible: true,
    });
  }

  /* ---- API Helpers ---- */
  async function apiGet(url) {
    let res;
    try {
      res = await fetch(url, { cache: "no-store" });
    } catch (fetchErr) {
      throw createNetworkError(fetchErr);
    }
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (!res.ok) {
      const code = String(data.code || "");
      const retryAfter = parseRetryAfterSeconds(res, data);
      const rawErr = String(data.error || "");
      const apiErr = new Error(rawErr || buildHttpErrorFallback(res.status, code, retryAfter));
      apiErr.status = res.status;
      apiErr.code = code;
      apiErr.data = data;
      if (retryAfter != null) apiErr.retryAfter = retryAfter;
      if (res.status === 503 && code !== "QUEUE_FULL") {
        reportConnectionLost({ reason: "maintenance", retryAfter });
      } else if (res.status === 401 || code === "SESSION_EXPIRED") {
        if (!String(url).startsWith("/api/scan/")) {
          handleSessionExpired();
        }
      }
      throw apiErr;
    }
    markConnectionRecoveredIfNeeded();
    return data;
  }

  async function apiPost(url, payload) {
    let res;
    try {
      res = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify(payload),
      });
    } catch (fetchErr) {
      throw createNetworkError(fetchErr);
    }
    const contentType = res.headers.get("content-type") || "";
    if (contentType.includes("text/csv") || contentType.includes("text/calendar")) {
      if (!res.ok) {
        if (res.status === 403) {
          throw createCsrfError(403, "CSRF_INVALID");
        }
        throw new Error(`HTTP ${res.status}`);
      }
      markConnectionRecoveredIfNeeded();
      return { blob: await res.blob(), disposition: res.headers.get("content-disposition") || "" };
    }
    let data = {};
    try {
      data = await res.json();
    } catch {
      data = {};
    }
    if (!res.ok) {
      const rawErr = String(data.error || "");
      const code = String(data.code || "");
      const retryAfter = parseRetryAfterSeconds(res, data);
      if (res.status === 403 && (code === "CSRF_INVALID" || !rawErr || /csrf|token|forbidden/i.test(rawErr))) {
        throw createCsrfError(res.status, code);
      }
      const apiErr = new Error(rawErr || buildHttpErrorFallback(res.status, code, retryAfter));
      apiErr.status = res.status;
      apiErr.code = code;
      apiErr.data = data;
      if (retryAfter != null) apiErr.retryAfter = retryAfter;
      if (res.status === 503 && code !== "QUEUE_FULL") {
        reportConnectionLost({ reason: "maintenance", retryAfter });
      } else if (res.status === 401 || code === "SESSION_EXPIRED") {
        if (!String(url).startsWith("/api/scan/")) {
          handleSessionExpired();
        }
      }
      throw apiErr;
    }
    markConnectionRecoveredIfNeeded();
    return data;
  }

  function downloadCsvBlob(blob, fallbackName, disposition) {
    const match = /filename="([^"]+)"/.exec(disposition || "");
    const fname = match ? match[1] : fallbackName;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    sfx()?.playSuccess();
    showToast(`Đã tải xuống ${fname}`);
  }

  /* ---- Populate Official HCMUT Prefix Select ---- */
  function abbreviatePrefixLabel(rawLabel) {
    const clean = String(rawLabel || "").replace(/\s*\([^)]*\)/g, "").trim();
    if (!clean) return "";
    const low = foldVi(clean);
    if (low.includes("nhat")) return "ĐHNB";
    if (low.includes("tai nang")) return "KSTN";
    if (low.includes("chat luong cao") || low === "clc") return "CLC";
    if (low.includes("tien tien")) return "TT";
    if (low.includes("tieng anh")) return "CTTA";
    if (low.includes("chuyen tiep") || low.includes("quoc te") || low.includes("lien ket")) return "CTQT";
    if (low.includes("viet phap") || low.includes("pfiev")) return "PFIEV";
    if (low.includes("chuan") || low.includes("dai tra")) return "Đại trà";
    return clean;
  }

  function parsePrefixListValue(rawVal) {
    const arr = Array.isArray(rawVal)
      ? rawVal
      : String(rawVal || "")
          .split(/[,+\s]+/)
          .filter(Boolean);
    const out = [];
    for (const item of arr) {
      const code = String(item || "").trim().toUpperCase();
      if (code && !out.includes(code)) out.push(code);
      if (out.length >= 8) break;
    }
    return out;
  }

  function formatPrefixListValue(prefixes) {
    return parsePrefixListValue(prefixes).join(",");
  }

  function getDefaultPrefixes() {
    const metaDefaults = parsePrefixListValue(state.workspaceMeta?.default_prefixes);
    if (metaDefaults.length) return metaDefaults;
    const fallback = String(state.workspaceMeta?.detected_prefix || "L").trim().toUpperCase();
    return fallback ? [fallback] : ["L"];
  }

  function renderPrefixMultiChips(selectedList) {
    const wrap = $("prefixMultiChips");
    if (!wrap) return;
    const avail = state.workspaceMeta?.available_prefixes || [];
    const selectedSet = new Set(parsePrefixListValue(selectedList));
    const chipCodes = [];
    const seen = new Set();
    for (const item of avail) {
      const code = String(item?.code || "").trim().toUpperCase();
      if (code && !seen.has(code)) {
        seen.add(code);
        chipCodes.push({ code, count: Number(item?.count || 0), label: abbreviatePrefixLabel(item?.label) || code });
      }
    }
    for (const code of selectedSet) {
      if (!seen.has(code)) {
        seen.add(code);
        chipCodes.push({ code, count: 0, label: code });
      }
    }
    if (chipCodes.length < 2) {
      wrap.hidden = true;
      wrap.innerHTML = "";
      return;
    }
    wrap.hidden = false;
    wrap.innerHTML = chipCodes
      .slice(0, 12)
      .map((it) => {
        const active = selectedSet.has(it.code);
        return `<button type="button" class="prefix-chip ${active ? "is-active" : ""}" data-prefix-toggle="${escapeHtml(it.code)}" aria-pressed="${active}" title="Bật/tắt nhóm lớp ${escapeHtml(it.code)} (${escapeHtml(it.label)})">${escapeHtml(it.code)}${it.count > 0 ? `<span class="num">·${it.count}</span>` : ""}</button>`;
      })
      .join("");
  }

  function renderPrefixOptions(selectedPrefix) {
    const sel = $("selPrefix");
    if (!sel) return;
    const selectedList = parsePrefixListValue(selectedPrefix);
    const selectedVal = formatPrefixListValue(selectedList);
    const avail = state.workspaceMeta?.available_prefixes || [];
    const availCodes = new Set(
      avail.map((item) => String(item?.code || "").trim().toUpperCase()).filter(Boolean)
    );
    const seen = new Set();
    const opts = [];
    for (const item of avail) {
      const code = String(item?.code || "").trim().toUpperCase();
      if (!code || seen.has(code)) continue;
      seen.add(code);
      const shortLabel = abbreviatePrefixLabel(item.label) || code;
      opts.push(
        `<option value="${escapeHtml(code)}">Lớp ${escapeHtml(code)} · ${escapeHtml(shortLabel)} (${item.count})</option>`
      );
    }

    const presets = Array.isArray(state.workspaceMeta?.track_prefix_presets)
      ? state.workspaceMeta.track_prefix_presets
      : [];
    const presetOpts = [];
    for (const pr of presets) {
      const pList = parsePrefixListValue(pr?.prefixes || []);
      if (pList.length < 2) continue;
      const pVal = formatPrefixListValue(pList);
      if (seen.has(pVal)) continue;
      const hasAnyAvail = !availCodes.size || pList.some((c) => availCodes.has(c));
      if (!hasAnyAvail && pVal !== selectedVal) continue;
      seen.add(pVal);
      const pLabel = String(pr?.label || `${pr?.track || ""} (${pList.join(" + ")})`).trim();
      presetOpts.push(`<option value="${escapeHtml(pVal)}">${escapeHtml(pLabel)}</option>`);
    }
    if (presetOpts.length) {
      opts.push(`<optgroup label="Tổ hợp liên hệ (đa nhóm)">${presetOpts.join("")}</optgroup>`);
    }

    if (selectedVal && !seen.has(selectedVal)) {
      const customLabel =
        selectedList.length > 1
          ? `Nhóm ${selectedList.join(" + ")}`
          : `Lớp ${selectedList[0]}`;
      opts.unshift(`<option value="${escapeHtml(selectedVal)}">${escapeHtml(customLabel)}</option>`);
    }
    opts.push(`<option value="">Tất cả nhóm lớp</option>`);
    sel.innerHTML = opts.join("");
    sel.value = selectedVal;
    renderPrefixMultiChips(selectedList);
  }

  function getDefaultFocusTrack() {
    const tracks = state.result?.focus_tracks;
    if (Array.isArray(tracks) && tracks.length) {
      if (tracks.some((t) => t.id === "all")) return "all";
      return String(tracks[0].id || "all");
    }
    const sel = $("selFocus");
    if (sel) {
      const vals = Array.from(sel.options).map((o) => o.value);
      if (vals.includes("all")) return "all";
      if (vals.length) return vals[0];
    }
    return "all";
  }

  function renderFocusTrackOptions(focusTracks, preferredValue) {
    const sel = $("selFocus");
    if (!sel) return;
    if (!Array.isArray(focusTracks) || !focusTracks.length) {
      if (preferredValue && Array.from(sel.options).some((o) => o.value === preferredValue)) {
        sel.value = preferredValue;
      }
      return;
    }
    const prevValue = sel.value;
    const validIds = new Set(focusTracks.map((t) => String(t.id)));
    sel.innerHTML = focusTracks
      .map(
        (t) =>
          `<option value="${escapeHtml(String(t.id))}">${escapeHtml(String(t.label || t.id))}</option>`
      )
      .join("");
    const resFilterTrack = state.result?.filter?.focus_track;
    let nextVal;
    if (preferredValue && validIds.has(String(preferredValue))) {
      nextVal = String(preferredValue);
    } else if (prevValue && validIds.has(String(prevValue))) {
      nextVal = String(prevValue);
    } else if (resFilterTrack && validIds.has(String(resFilterTrack))) {
      nextVal = String(resFilterTrack);
    } else if (validIds.has("all")) {
      nextVal = "all";
    } else {
      nextVal = String(focusTracks[0].id);
    }
    sel.value = nextVal;
  }

  const COMPACT_RANK_MODE_LABELS = {
    balanced: "Hợp lý nhất",
    on_track: "Đúng tiến độ",
    capstone_prep: "Dọn đường Đồ án",
    free_days: "Trống tuần tối đa",
    max_credits: "Ưu tiên đủ TC",
    keep_d1: "Giữ Đợt 1",
    light_load: "Nhẹ & gọn lịch",
    gpa_boost: "Tối ưu kéo GPA",
    exam_safe: "An toàn thi cử",
  };

  function renderRankModeOptions(modes, preferredValue) {
    const sel = $("selRankMode");
    if (!sel) return;
    if (!Array.isArray(modes) || !modes.length) {
      if (preferredValue && Array.from(sel.options).some((o) => o.value === preferredValue)) {
        sel.value = preferredValue;
      }
      return;
    }
    const prevValue = sel.value;
    const validIds = new Set(modes.map((m) => String(m.id)));
    sel.innerHTML = modes
      .map((m) => {
        const id = String(m.id);
        const rawLabel = String(m.label || id).trim();
        const shortLabel =
          COMPACT_RANK_MODE_LABELS[id] ||
          rawLabel.replace(/\s*\([^)]*\)\s*$/g, "").trim() ||
          rawLabel;
        const fullTip = String(m.description || m.label || shortLabel).trim();
        const tipAttr = fullTip ? ` title="${escapeHtml(fullTip)}"` : "";
        return `<option value="${escapeHtml(id)}"${tipAttr}>${escapeHtml(shortLabel)}</option>`;
      })
      .join("");
    let nextVal;
    if (preferredValue && validIds.has(String(preferredValue))) {
      nextVal = String(preferredValue);
    } else if (prevValue && validIds.has(String(prevValue))) {
      nextVal = String(prevValue);
    } else if (validIds.has("balanced")) {
      nextVal = "balanced";
    } else {
      nextVal = String(modes[0].id);
    }
    sel.value = nextVal;
    const activeOpt = sel.selectedOptions[0];
    if (activeOpt?.title) sel.title = activeOpt.title;
  }

  function formatCohortLabel(rawCohort) {
    const s = String(rawCohort ?? "").trim();
    if (!s) return "";
    if (/^k\d{2,4}/i.test(s)) return s.toUpperCase();
    if (/^\d{4}$/.test(s)) return `K${s}`;
    return s;
  }

  function formatProgramMetaSummary(facultyName, programName, cohortRaw) {
    const fac = String(facultyName || "").trim();
    const major = String(programName || "HCMUT").trim();
    const cohortLabel = formatCohortLabel(cohortRaw);
    const majorFold = foldVi(major);

    const parts = [];
    if (fac && !majorFold.includes(foldVi(fac))) {
      parts.push(fac);
    }
    if (major) {
      parts.push(major);
    }
    if (cohortLabel) {
      const yearMatch = /\b(20\d{2})\b/.exec(String(cohortRaw ?? ""));
      const hasYearInMajor = Boolean(
        yearMatch && new RegExp(`(?:^|[^0-9])${yearMatch[1]}(?:$|[^0-9])`).test(major)
      );
      const hasCohortInMajor = majorFold.includes(foldVi(cohortLabel)) || hasYearInMajor;
      if (!hasCohortInMajor) {
        parts.push(cohortLabel);
      }
    }
    return parts.join(" · ");
  }

  /* ---- Filter Controls <-> State ---- */
  function resolveEffectiveTier2Mode(flt) {
    if (!flt) return DEFAULT_TIER2_MODE;
    if (
      flt.allow_retake === false &&
      (!flt.tier2_mode || flt.tier2_mode === "balanced" || flt.tier2_mode === DEFAULT_TIER2_MODE)
    ) {
      return "new_only";
    }
    return flt.tier2_mode || DEFAULT_TIER2_MODE;
  }

  function syncRetakeSubRow() {
    const mode = $("selTier2Mode")?.value || DEFAULT_TIER2_MODE;
    if ($("retakeSubRow")) {
      $("retakeSubRow").hidden = mode === "new_only";
    }
  }

  function syncPresetChips(flt) {
    if (!flt) return;
    const maxW = Number(flt.max_workload ?? DEFAULT_MAX_WORKLOAD);
    const forbidSwitch = Boolean(flt.forbid_same_day_switch);
    const rankMode = flt.rank_mode || "balanced";
    const effTier2 = resolveEffectiveTier2Mode(flt);

    let activePreset = null;
    if (
      rankMode === "gpa_boost" ||
      ((effTier2 === "prefer_retake" || effTier2 === "retake_only") && rankMode === "balanced")
    ) {
      activePreset = "gpa";
    } else if (maxW <= 2 && forbidSwitch && (rankMode === "light_load" || rankMode === "balanced")) {
      activePreset = "light";
    } else if (
      maxW === DEFAULT_MAX_WORKLOAD &&
      effTier2 === DEFAULT_TIER2_MODE &&
      !forbidSwitch &&
      rankMode === "balanced"
    ) {
      activePreset = "balanced";
    }

    document.querySelectorAll("#quickPresets [data-preset]").forEach((btn) => {
      const on = btn.dataset.preset === activePreset;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
  }

  function computeFilterOverrides(flt) {
    const f = flt || {};
    const tier2 = resolveEffectiveTier2Mode(f);
    const retakeMin = f.retake_min_grade || "C+";
    const maxRetakes =
      f.max_retakes != null && f.max_retakes !== "" ? String(f.max_retakes) : "";
    const keepD1 = !f.allow_d1_edits || Number(f.max_d1_edits) === 0;
    const maxD1 = Number.isFinite(Number(f.max_d1_edits)) ? Number(f.max_d1_edits) : 2;
    const forbidSwitch = Boolean(f.forbid_same_day_switch);
    const minGap = Number.isFinite(Number(f.min_gap_periods)) ? Number(f.min_gap_periods) : 2;
    const excludeProjects = f.exclude_projects !== undefined ? Boolean(f.exclude_projects) : true;
    const excludeFull = f.exclude_full !== undefined ? Boolean(f.exclude_full) : true;
    const assumePassed =
      f.assume_current_term_passed !== undefined ? Boolean(f.assume_current_term_passed) : true;
    const hasStrictField =
      f.enforce_tctl_gate !== undefined ||
      f.exclude_unmet_kn_specialty !== undefined ||
      f.exclude_political_skip !== undefined ||
      f.enforce_dhnb_japanese_groups !== undefined;
    const strictRules = hasStrictField
      ? Boolean(
          f.enforce_tctl_gate ||
            f.exclude_unmet_kn_specialty ||
            f.exclude_political_skip ||
            f.enforce_dhnb_japanese_groups
        )
      : true;

    const g1 =
      (tier2 !== DEFAULT_TIER2_MODE ? 1 : 0) +
      (tier2 !== "new_only" && retakeMin !== "C+" ? 1 : 0) +
      (tier2 !== "new_only" && maxRetakes !== "" ? 1 : 0);
    const g2 =
      (keepD1 ? 1 : maxD1 !== 2 ? 1 : 0) +
      (forbidSwitch ? 1 : minGap !== 2 ? 1 : 0) +
      (!excludeProjects ? 1 : 0);
    const zcMode = String(f.zero_credit_mode || "auto").trim().toLowerCase() || "auto";
    const zcBucketsActive = zcMode !== "pin_only" && zcMode !== "exclude";
    const zcBuckets =
      zcBucketsActive && Array.isArray(f.zero_credit_buckets)
        ? f.zero_credit_buckets.filter((b) => String(b || "").trim())
        : [];
    const advCount =
      (!excludeFull ? 1 : 0) +
      (!assumePassed ? 1 : 0) +
      (!strictRules ? 1 : 0) +
      (zcMode !== "auto" ? 1 : 0) +
      (zcBuckets.length > 0 ? 1 : 0);
    return { g1, g2, advCount, drawerCount: g1 + g2 + advCount };
  }

  function syncDrawerUi(flt) {
    const cur = flt || readFilterFromControls();

    // 1. Two-way sync segmented button groups from native <select> values
    document.querySelectorAll("#advancedForm [data-sync-select]").forEach((group) => {
      const selEl = $(group.dataset.syncSelect);
      if (!selEl) return;
      const val = selEl.value;
      group.querySelectorAll(".seg-btn").forEach((btn) => {
        const on = btn.dataset.val === val;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", String(on));
      });
    });

    // 2. Conditional retake subpanel & zero-credit bucket selector
    const tier2Val = $("selTier2Mode")?.value || DEFAULT_TIER2_MODE;
    syncRetakeSubRow();
    const zcModeVal = ($("selZeroCreditMode")?.value || cur.zero_credit_mode || "auto")
      .trim()
      .toLowerCase();
    const zcBucketsField = $("zeroCreditBucketsField");
    if (zcBucketsField) {
      zcBucketsField.hidden = zcModeVal === "pin_only" || zcModeVal === "exclude";
    }
    document.querySelectorAll("#zeroCreditBucketChips [data-zc-bucket]").forEach((btn) => {
      const bid = String(btn.dataset.zcBucket || "").trim().toLowerCase();
      const on = state.zeroCreditBuckets.has(bid);
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });

    // 3. Nielsen Error Prevention on Stepper Rows
    const keepD1 = Boolean($("chkKeepD1")?.checked);
    const inpD1 = $("inpMaxD1Edits");
    const rowD1 = $("stepperMaxD1Edits") || $("stepperMaxD1");
    const hintD1 = $("hintMaxD1Edits");
    if (rowD1) rowD1.classList.toggle("is-disabled", keepD1);
    if (inpD1) inpD1.disabled = keepD1;
    const d1Val = Number(inpD1?.value ?? 2);
    document.querySelectorAll('[data-stepper-for="inpMaxD1Edits"] .stepper-btn').forEach((btn) => {
      const step = Number(btn.dataset.step);
      btn.disabled = keepD1 || (step < 0 ? d1Val <= 0 : d1Val >= 6);
    });
    if (hintD1) {
      hintD1.textContent = keepD1
        ? "Đang khóa ở 0 (Giữ Đợt 1)"
        : "Giới hạn số môn Đ1 đổi nhóm.";
    }

    const forbidSwitch = Boolean($("chkForbidSwitch")?.checked);
    const inpGap = $("inpMinGap");
    const rowGap = $("stepperMinGap");
    const hintGap = $("hintMinGap");
    if (rowGap) rowGap.classList.toggle("is-disabled", forbidSwitch);
    if (inpGap) inpGap.disabled = forbidSwitch;
    const gapVal = Number(inpGap?.value ?? 2);
    document.querySelectorAll('[data-stepper-for="inpMinGap"] .stepper-btn').forEach((btn) => {
      const step = Number(btn.dataset.step);
      btn.disabled = forbidSwitch || (step < 0 ? gapVal <= 0 : gapVal >= 8);
    });
    if (hintGap) {
      hintGap.textContent = forbidSwitch
        ? "Không cần (Cấm chuyển CS)"
        : "Tiết trống tối thiểu giữa CS1 và CS2.";
    }

    // 4. Live override count badge, section summary pills, suggest dot, and reset button state
    const { g1, g2, advCount, drawerCount } = computeFilterOverrides(cur);
    const deskBadge = $("settingsActiveCount");
    if (deskBadge) {
      deskBadge.hidden = drawerCount === 0;
      deskBadge.textContent = String(drawerCount);
    }
    $("btnOpenSettings")?.classList.toggle("has-active-filters", drawerCount > 0);

    const tier2Pill = $("drawerTier2SummaryPill");
    if (tier2Pill) {
      tier2Pill.classList.toggle("pill-blue", g1 > 0);
      const baseTier2 = TIER2_MODE_LABELS[tier2Val] || TIER2_MODE_LABELS[DEFAULT_TIER2_MODE];
      const retakeMin = $("selRetakeMinGrade")?.value || cur.retake_min_grade || "C+";
      const retakeSuffix =
        tier2Val !== "new_only" && retakeMin !== "C+"
          ? retakeMin === "D"
            ? " · Chỉ D"
            : ` · ≤ ${retakeMin}`
          : "";
      tier2Pill.textContent = `${baseTier2}${retakeSuffix}`;
    }

    const schedPill = $("drawerScheduleSummaryPill");
    if (schedPill) {
      schedPill.classList.toggle("pill-blue", g2 > 0);
      if (g2 === 0) {
        schedPill.textContent = "Mặc định";
      } else {
        const excludeProjects = $("chkExcludeProjects")
          ? Boolean($("chkExcludeProjects").checked)
          : true;
        const parts = [keepD1 ? "Giữ Đ1" : `Đổi ≤ ${d1Val} Đ1`];
        if (forbidSwitch) parts.push("Cấm CS");
        else if (gapVal !== 2) parts.push(`Cách ${gapVal} tiết`);
        if (!excludeProjects) parts.push("Gồm ĐA");
        schedPill.textContent = parts.join(" · ");
      }
    }

    const advPill = $("drawerAdvSummaryPill");
    if (advPill) {
      advPill.classList.remove("pill-emerald", "pill-amber");
      if (advCount === 0) {
        advPill.classList.add("pill-emerald");
        advPill.textContent = "Chuẩn Bách Khoa";
      } else {
        advPill.classList.add("pill-amber");
        advPill.textContent = `Đã chỉnh ${advCount}`;
      }
    }

    const sp = state.result?.student_profile || null;
    if ($("filterSuggestDot")) {
      const recPatch = sp?.recommended_preset?.filter_patch;
      const isRecApplied = Boolean(recPatch && filterMatchesPatch(cur, recPatch));
      $("filterSuggestDot").hidden = !sp || isRecApplied;
    }

    const resetBtn = $("btnResetFilters");
    if (resetBtn) {
      const defaultPref = formatPrefixListValue(getDefaultPrefixes());
      const curPref = formatPrefixListValue($("selPrefix")?.value);
      const defaultFocus = getDefaultFocusTrack();
      const isCoreDefault =
        ($("selFocus")?.value || defaultFocus) === defaultFocus &&
        Number($("inpMinTc")?.value) === 14 &&
        Number($("inpMaxTc")?.value) === 18 &&
        Number($("selMaxWorkload")?.value) === DEFAULT_MAX_WORKLOAD &&
        ($("selRankMode")?.value || "balanced") === "balanced" &&
        curPref === defaultPref;
      resetBtn.disabled =
        drawerCount === 0 &&
        isCoreDefault &&
        state.pinnedCodes.size === 0 &&
        state.excludedCodes.size === 0 &&
        state.forceIncludeCodes.size === 0 &&
        state.zeroCreditBuckets.size === 0 &&
        Object.keys(state.lockedGroups || {}).length === 0 &&
        state.friendMatchMode === "off" &&
        state.blockedSections.length === 0 &&
        state.anchorMode === "none";
    }
  }

  function updateDrawerLiveStatus() {
    const statusEl = $("drawerLiveStatus");
    const textEl = $("drawerLiveStatusText");
    const relaxBtn = $("btnDrawerRelax");
    const doneBtn = $("btnDoneSettings");
    if (!statusEl || !textEl) return;

    statusEl.classList.remove("is-solving", "is-ok", "is-empty");
    if (state.isSolving) {
      statusEl.classList.add("is-solving");
      textEl.textContent = "Đang xếp lại phương án...";
      if (relaxBtn) relaxBtn.hidden = true;
      if (doneBtn) doneBtn.textContent = "Đang xếp lịch...";
      return;
    }

    const clusters = state.result?.clusters || [];
    const n = clusters.length;
    const hasPinErr = Boolean(state.result?.pin_errors?.length);
    if (n > 0 && !hasPinErr) {
      statusEl.classList.add("is-ok");
      textEl.textContent = `✓ ${n} phương án phù hợp`;
      if (relaxBtn) relaxBtn.hidden = true;
      if (doneBtn) doneBtn.textContent = `Xem ${n} lịch`;
      return;
    }

    statusEl.classList.add("is-empty");
    const hasD1 = Array.isArray(state.result?.d1_courses) && state.result.d1_courses.length > 0;
    const d1Credits = Number(state.result?.summary?.d1_credits || 0);
    const curMaxTc = Number($("inpMaxTc")?.value ?? state.filter?.max_credits ?? 18);
    const d1ExceedsMax =
      !hasPinErr &&
      hasD1 &&
      Number.isFinite(d1Credits) &&
      Number.isFinite(curMaxTc) &&
      d1Credits > curMaxTc;
    const curMinGap = Number($("inpMinGap")?.value ?? state.filter?.min_gap_periods ?? 2);
    textEl.textContent = hasPinErr
      ? "Môn đang ghim không xếp được"
      : d1ExceedsMax
        ? `Đã ĐK ${d1Credits} TC vượt trần ${curMaxTc} TC`
        : "Không tìm thấy lịch phù hợp";
    if (relaxBtn) {
      relaxBtn.hidden = false;
      if (d1ExceedsMax && curMaxTc < 30) {
        const targetMax = Math.min(30, d1Credits);
        relaxBtn.textContent = `Nới trần ${targetMax} TC`;
        relaxBtn.dataset.relax = "raise_max_credits";
      } else if ($("chkKeepD1")?.checked) {
        relaxBtn.textContent = "Cho đổi lớp Đợt 1";
        relaxBtn.dataset.relax = "allow_d1";
      } else if ($("chkForbidSwitch")?.checked) {
        relaxBtn.textContent = "Bỏ cấm chuyển CS";
        relaxBtn.dataset.relax = "allow_switch";
      } else if (Number($("selMaxWorkload")?.value) < 4) {
        relaxBtn.textContent = "Nới độ nặng ≤ 4";
        relaxBtn.dataset.relax = "workload4";
      } else if (Number($("selMaxWorkload")?.value) === 4) {
        relaxBtn.textContent = "Độ nặng mọi mức";
        relaxBtn.dataset.relax = "workload5";
      } else if (!$("chkForbidSwitch")?.checked && Number.isFinite(curMinGap) && curMinGap > 0) {
        relaxBtn.textContent = "Giảm trống CS (0 tiết)";
        relaxBtn.dataset.relax = "gap0";
      } else {
        relaxBtn.textContent = "Đặt lại";
        relaxBtn.dataset.relax = "reset";
      }
    }
    if (doneBtn) doneBtn.textContent = "Đóng (0 lịch)";
  }

  function pulsePlanRank() {
    const el = $("planRankLabel");
    if (!el) return;
    el.classList.remove("is-updated");
    void el.offsetWidth;
    el.classList.add("is-updated");
  }

  function applyFilterToControls(flt) {
    if (!flt) return;
    if (Array.isArray(state.result?.focus_tracks) && state.result.focus_tracks.length) {
      renderFocusTrackOptions(state.result.focus_tracks, flt.focus_track);
    } else {
      const defFocus = getDefaultFocusTrack();
      const targetFocus = flt.focus_track || defFocus;
      if (Array.from($("selFocus").options).some((o) => o.value === targetFocus)) {
        $("selFocus").value = targetFocus;
      } else {
        $("selFocus").value = defFocus;
      }
    }
    $("inpMinTc").value = flt.min_credits ?? 14;
    $("inpMaxTc").value = flt.max_credits ?? 18;
    $("selMaxWorkload").value = String(flt.max_workload ?? DEFAULT_MAX_WORKLOAD);
    if ($("selRankMode")) {
      if (Array.isArray(state.result?.plan_ranking_modes) && state.result.plan_ranking_modes.length) {
        renderRankModeOptions(state.result.plan_ranking_modes, flt.rank_mode || "balanced");
      } else {
        $("selRankMode").value = flt.rank_mode || "balanced";
      }
    }
    const chosenPrefs = parsePrefixListValue(flt.allowed_prefixes);
    renderPrefixOptions(chosenPrefs);
    $("inpMaxD1Edits").value = flt.max_d1_edits ?? 2;
    $("inpMinGap").value = flt.min_gap_periods ?? 2;

    const effTier2 = resolveEffectiveTier2Mode(flt);
    $("selTier2Mode").value = effTier2;
    $("selRetakeMinGrade").value = flt.retake_min_grade || "C+";
    $("selMaxRetakes").value = flt.max_retakes != null ? String(flt.max_retakes) : "";
    syncRetakeSubRow();

    $("chkExcludeProjects").checked = Boolean(flt.exclude_projects);
    $("chkKeepD1").checked = !flt.allow_d1_edits || flt.max_d1_edits === 0;
    $("chkForbidSwitch").checked = Boolean(flt.forbid_same_day_switch);
    $("chkExcludeFull").checked = Boolean(flt.exclude_full);
    $("chkAssumePassed").checked = Boolean(flt.assume_current_term_passed);
    $("chkStrictRules").checked = Boolean(
      flt.enforce_tctl_gate ||
        flt.exclude_unmet_kn_specialty ||
        flt.exclude_political_skip ||
        flt.enforce_dhnb_japanese_groups
    );

    const zcModeRaw = String(flt.zero_credit_mode || "auto").trim().toLowerCase();
    const validZcModes = new Set(["auto", "include", "pin_only", "exclude"]);
    if ($("selZeroCreditMode")) {
      $("selZeroCreditMode").value = validZcModes.has(zcModeRaw) ? zcModeRaw : "auto";
    }
    state.zeroCreditBuckets = new Set(
      (Array.isArray(flt.zero_credit_buckets) ? flt.zero_credit_buckets : [])
        .map((b) => String(b || "").trim().toLowerCase())
        .filter(Boolean)
    );

    state.pinnedCodes = new Set(flt.pinned_codes || []);
    state.excludedCodes = new Set(flt.excluded_codes || []);
    state.forceIncludeCodes = new Set(
      (Array.isArray(flt.force_include_codes) ? flt.force_include_codes : [])
        .map((c) => String(c || "").trim().toUpperCase())
        .filter(Boolean)
    );
    state.lockedGroups =
      flt.locked_groups && typeof flt.locked_groups === "object"
        ? { ...flt.locked_groups }
        : {};
    if (typeof flt.friend_match_mode === "string") {
      state.friendMatchMode = ["off", "important_first", "balanced", "max_match"].includes(flt.friend_match_mode)
        ? flt.friend_match_mode
        : "off";
    }
    if (Array.isArray(flt.friend_targets)) {
      if (state.friendMatchMode !== "off") {
        state.friendTargets = flt.friend_targets
          .filter((t) => t && t.code)
          .slice(0, 25)
          .map((t) => ({
            code: String(t.code).trim().toUpperCase(),
            group: String(t.group || "").trim().toUpperCase(),
          }));
      } else if (flt.friend_targets.length === 0) {
        state.friendTargets = [];
      }
    }
    if (Array.isArray(flt.blocked_sections)) {
      const prevNames = new Map(
        (state.blockedSections || []).map((b) => [
          `${b.code}::${normalizeGroupKey(b.group)}`,
          b.name || b.code,
        ])
      );
      state.blockedSections = flt.blocked_sections
        .filter((b) => b && b.code && b.group)
        .slice(0, 60)
        .map((b) => {
          const code = String(b.code).trim().toUpperCase();
          const group = String(b.group).trim().toUpperCase();
          return {
            code,
            group,
            name: prevNames.get(`${code}::${normalizeGroupKey(group)}`) || code,
          };
        });
    }
    if (Array.isArray(flt.anchor_plan_courses)) {
      state.anchorPlanCourses = flt.anchor_plan_courses
        .filter((a) => a && a.code)
        .slice(0, 25)
        .map((a) => ({
          code: String(a.code).trim().toUpperCase(),
          group: String(a.group || "").trim().toUpperCase(),
        }));
    }
    if (typeof flt.anchor_mode === "string") {
      const m = flt.anchor_mode.trim().toLowerCase();
      state.anchorMode = ["none", "edit", "backup", "auto"].includes(m) ? m : "none";
    }
    if ((state.blockedSections || []).length > 0) {
      state.anchorMode = "backup";
    } else if (state.anchorMode === "auto") {
      state.anchorMode = state.anchorPlanCourses.length > 0 ? "edit" : "none";
    } else if (state.anchorMode !== "edit" || !state.anchorPlanCourses.length) {
      state.anchorMode = "none";
    }
    renderPinChips();
    syncPresetChips(flt);
    syncDrawerUi(flt);
    updateFilterSummary();
  }

  function readFilterFromControls() {
    const prefList = parsePrefixListValue($("selPrefix")?.value);
    const keepD1 = $("chkKeepD1").checked;
    const tier2Mode = $("selTier2Mode")?.value || DEFAULT_TIER2_MODE;
    const retakeMinGrade = $("selRetakeMinGrade")?.value || "C+";
    const maxRetakesRaw = $("selMaxRetakes")?.value ?? "";
    const maxRetakes = maxRetakesRaw === "" ? null : Number(maxRetakesRaw);
    const strictRules = $("chkStrictRules").checked;
    const minTc = Number($("inpMinTc").value);
    const maxTc = Number($("inpMaxTc").value);
    const safeMin = Number.isFinite(minTc) ? minTc : 14;
    const safeMax = Number.isFinite(maxTc) ? maxTc : 18;
    const rawEdits = Number($("inpMaxD1Edits").value);
    const safeEdits = Number.isFinite(rawEdits) ? Math.max(1, Math.min(6, Math.round(rawEdits))) : 2;
    const rawGap = Number($("inpMinGap").value);
    const minGap = Number.isFinite(rawGap) ? Math.max(0, Math.min(8, Math.round(rawGap))) : 2;
    const effAnchorMode =
      (state.blockedSections || []).length > 0
        ? "backup"
        : state.anchorMode === "edit" && (state.anchorPlanCourses || []).length > 0
          ? "edit"
          : "none";
    const zcModeCtrl = $("selZeroCreditMode")?.value || "auto";
    const zcBucketsActiveCtrl = zcModeCtrl !== "pin_only" && zcModeCtrl !== "exclude";
    return {
      focus_track: $("selFocus").value,
      rank_mode: $("selRankMode")?.value || "balanced",
      min_credits: Math.min(safeMin, safeMax),
      max_credits: Math.max(1, safeMax, safeMin),
      allowed_prefixes: prefList,
      max_workload: Number($("selMaxWorkload").value) || DEFAULT_MAX_WORKLOAD,
      allow_d1_edits: !keepD1,
      max_d1_edits: keepD1 ? 0 : safeEdits,
      min_gap_periods: minGap,
      exclude_projects: $("chkExcludeProjects").checked,
      tier2_mode: tier2Mode,
      retake_min_grade: retakeMinGrade,
      max_retakes: maxRetakes,
      allow_retake: tier2Mode !== "new_only",
      prefer_retake_over_hard_specialty: tier2Mode === "prefer_retake",
      exclude_full: $("chkExcludeFull").checked,
      assume_current_term_passed: $("chkAssumePassed").checked,
      enforce_tctl_gate: strictRules,
      exclude_unmet_kn_specialty: strictRules,
      exclude_political_skip: strictRules,
      enforce_dhnb_japanese_groups: strictRules,
      zero_credit_mode: zcModeCtrl,
      zero_credit_buckets: zcBucketsActiveCtrl ? Array.from(state.zeroCreditBuckets) : [],
      forbid_same_day_switch: $("chkForbidSwitch").checked,
      pinned_codes: Array.from(state.pinnedCodes),
      excluded_codes: Array.from(state.excludedCodes),
      force_include_codes: Array.from(state.forceIncludeCodes),
      locked_groups: { ...state.lockedGroups },
      blocked_sections: (state.blockedSections || []).slice(0, 60).map((b) => ({
        code: String(b.code || "").trim().toUpperCase(),
        group: String(b.group || "").trim().toUpperCase(),
      })),
      anchor_plan_courses:
        effAnchorMode === "none"
          ? []
          : (state.anchorPlanCourses || []).slice(0, 25).map((a) => ({
              code: String(a.code || "").trim().toUpperCase(),
              group: String(a.group || "").trim().toUpperCase(),
            })),
      anchor_mode: effAnchorMode,
      custom_busy_slots: getCustomBusySlotsPayload(),
      friend_targets:
        state.friendMatchMode !== "off"
          ? (state.friendTargets || []).slice(0, 25).map((t) => ({
              code: String(t.code || "").trim().toUpperCase(),
              group: String(t.group || "").trim().toUpperCase(),
            }))
          : [],
      friend_match_mode: state.friendMatchMode || "off",
      max_clusters: 60,
      time_limit_seconds: 8.0,
    };
  }

  function getDroppedD1CodeSet() {
    const out = new Set();
    for (const d of state.result?.d1_dropped || []) {
      if (d?.code) out.add(String(d.code).trim().toUpperCase());
    }
    return out;
  }

  function isKnownD1CourseCode(code) {
    const up = String(code || "").trim().toUpperCase();
    if (!up) return false;
    if (getDroppedD1CodeSet().has(up)) return true;
    for (const d of state.result?.d1_courses || []) {
      if (String(d?.code || "").trim().toUpperCase() === up) return true;
    }
    const secs = state.result?.course_sections?.[up];
    if (Array.isArray(secs) && secs.some((s) => s?.is_d1_original)) return true;
    return false;
  }

  function renderPinChips() {
    const box = $("pinBox");
    const wrap = $("pinChips");
    const items = [];
    for (const [code, grp] of Object.entries(state.lockedGroups || {})) {
      if (!code || !grp) continue;
      items.push(
        `<button type="button" class="pill pill-btn pill-blue mono" data-unlock-group="${escapeHtml(code)}" title="Bỏ khóa nhóm ${escapeHtml(grp)} cho ${escapeHtml(code)}">🔒 ${escapeHtml(code)}: ${escapeHtml(grp)} ×</button>`
      );
    }
    for (const code of state.forceIncludeCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-amber" data-unforce-include-code="${escapeHtml(code)}" title="Bỏ ép môn ${escapeHtml(code)} vào danh sách nghiệm">Đang ép vào nghiệm: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.pinnedCodes) {
      items.push(
        `<button type="button" class="pill pill-btn pill-emerald" data-unpin="${escapeHtml(code)}">Ghim: ${escapeHtml(code)} ×</button>`
      );
    }
    for (const code of state.excludedCodes) {
      const isD1 = isKnownD1CourseCode(code);
      items.push(
        isD1
          ? `<button type="button" class="pill pill-btn pill-crimson is-drop-d1-chip" data-unexclude="${escapeHtml(code)}" title="Bấm để khôi phục môn Đợt 1 ${escapeHtml(code)} vào lịch">Hủy Đ1: ${escapeHtml(code)} ×</button>`
          : `<button type="button" class="pill pill-btn pill-crimson" data-unexclude="${escapeHtml(code)}">Bỏ: ${escapeHtml(code)} ×</button>`
      );
    }
    box.hidden = items.length === 0;
    wrap.innerHTML = items.join("");
  }

  function unforceIncludeCourse(rawCode) {
    const code = String(rawCode || "").trim().toUpperCase();
    if (!code) return;
    captureEditStabilityAnchor({ excludeCodes: [code] });
    state.forceIncludeCodes.delete(code);
    state.pinnedCodes.delete(code);
    delete state.lockedGroups[code];
    resetVariantState();
    sfx()?.playPop("out");
    renderPinChips();
    showToast(`Đã bỏ ép ${code} khỏi danh sách nghiệm`);
    runSolve();
  }

  function scheduleAutoSolve(delayMs = 0) {
    // Filter / strategy / preference changes request a fresh global solve (unless in Seat-Loss Backup mode).
    const wasEditAnchor = state.anchorMode === "edit";
    clearEditStabilityAnchor();
    if (wasEditAnchor) state.selectedRank = 1;
    if (state.solveDebounceTimer) {
      clearTimeout(state.solveDebounceTimer);
      state.solveDebounceTimer = null;
    }
    if (delayMs <= 0) {
      runSolve();
      return;
    }
    state.solveDebounceTimer = setTimeout(() => {
      state.solveDebounceTimer = null;
      runSolve();
    }, delayMs);
  }

  /* ---- D2 Checklist Storage ---- */
  function stepStorageKey(plan) {
    const dot = state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || "HK";
    return `hcmut_d2_checks::${dot}::${plan.cluster_id}`;
  }

  function readStepChecks(plan) {
    try {
      const raw = localStorage.getItem(stepStorageKey(plan));
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
    } catch {
      return {};
    }
  }

  function writeStepChecks(plan, map) {
    try {
      localStorage.setItem(stepStorageKey(plan), JSON.stringify(map));
    } catch {
      // Ignore storage errors.
    }
  }

  function computeStudentInitials(fullName) {
    const parts = String(fullName || "")
      .trim()
      .split(/\s+/)
      .filter(Boolean);
    if (!parts.length) return "BK";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    const lastTwo = parts.slice(-2);
    return (lastTwo[0][0] + lastTwo[1][0]).toUpperCase();
  }

  function updateHeaderStudentGreeting() {
    const greetingEl = $("headerStudentGreeting");
    const nameEl = $("headerStudentName");
    const avatarEl = $("profileAvatar");
    const isLanding = !state.hasWorkspace || !state.result;
    const isScanning = state.scanScreenMode !== "hidden";
    const cleanName = String(state.studentName || "").trim();
    if (avatarEl) {
      avatarEl.textContent = computeStudentInitials(cleanName);
    }
    if (!greetingEl || !nameEl) return;
    nameEl.textContent = cleanName;
    greetingEl.hidden = isLanding || isScanning || !cleanName;
    greetingEl.title = cleanName ? `Xin chào, ${cleanName}` : "";
  }

  function applyRailCollapsedState(persist = false) {
    const collapsed = Boolean(state.railCollapsed);
    document.body.classList.toggle("is-rail-collapsed", collapsed);
    const btn = $("btnToggleSidebar");
    if (btn) {
      btn.setAttribute("aria-pressed", String(collapsed));
      btn.classList.toggle("is-active", collapsed);
      btn.title = collapsed ? "Mở lại cột phương án (B)" : "Thu gọn cột phương án (B)";
    }
    if (persist) {
      try {
        localStorage.setItem("bkplan_rail_collapsed", collapsed ? "1" : "0");
      } catch {
        // Ignore storage errors.
      }
    }
  }

  try {
    state.railCollapsed = localStorage.getItem("bkplan_rail_collapsed") === "1";
  } catch {
    state.railCollapsed = false;
  }

  /* ---- Master Render ---- */
  function renderApp() {
    $("btnLoadCache").hidden = !state.hasCache;
    $("btnLandingCache").hidden = !state.hasCache;
    const hasClusters = Boolean(state.result && state.result.clusters?.length);
    if ($("btnExportPlanCsv2")) $("btnExportPlanCsv2").disabled = !hasClusters;
    $("btnExportAllCsv").disabled = !hasClusters;

    const isLanding = !state.hasWorkspace || !state.result;
    document.body.classList.toggle("is-landing", isLanding);
    if ($("btnOpenLogin")) {
      $("btnOpenLogin").classList.toggle("btn-primary", isLanding);
      $("btnOpenLogin").classList.toggle("btn-secondary", !isLanding);
    }
    updateHeaderStudentGreeting();
    applyRailCollapsedState(false);

    if (isLanding) {
      document.body.classList.remove(
        "is-gpa-mode",
        "is-bkalendar-mode",
        "is-steps-mode",
        "is-excluded-mode",
        "is-roadmap-mode",
        "is-full-canvas-mode"
      );
      document.body.dataset.appMode = "landing";
      $("landingView").hidden = false;
      $("workbenchView").hidden = true;
      $("profileAnchor").hidden = true;
      $("headerTermPill").hidden = true;
      if ($("headerDotWindow")) $("headerDotWindow").hidden = true;
      closeRubricPopover();
      if ($("drawerSmartSection")) $("drawerSmartSection").hidden = true;
      if ($("filterSuggestDot")) $("filterSuggestDot").hidden = true;
      if ($("smartProfileStrip")) $("smartProfileStrip").hidden = true;
      applyDeploymentModeUi();
      return;
    }

    const isStepsMode = state.stageView === "steps";
    const isExcludedMode = state.stageView === "excluded";
    const isRoadmapMode = state.stageView === "roadmap";
    const isGpaMode = state.stageView === "gpa";
    const isBkalMode = state.stageView === "bkalendar";
    const isCalendarMode = !isStepsMode && !isExcludedMode && !isRoadmapMode && !isGpaMode && !isBkalMode;
    const isFullCanvasMode = !isCalendarMode;

    if (isCalendarMode) {
      state.lastPlannerView = "calendar";
    }
    document.body.classList.toggle("is-steps-mode", isStepsMode);
    document.body.classList.toggle("is-excluded-mode", isExcludedMode);
    document.body.classList.toggle("is-roadmap-mode", isRoadmapMode);
    document.body.classList.toggle("is-gpa-mode", isGpaMode);
    document.body.classList.toggle("is-bkalendar-mode", isBkalMode);
    document.body.classList.toggle("is-full-canvas-mode", isFullCanvasMode);
    document.body.dataset.appMode = isGpaMode
      ? "gpa"
      : isBkalMode
        ? "bkalendar"
        : isStepsMode
          ? "steps"
          : isRoadmapMode
            ? "roadmap"
            : isExcludedMode
              ? "excluded"
              : "planner";

    const plannerTabActive = isCalendarMode || isExcludedMode;
    const modeTabMap = [
      ["btnModePlanner", plannerTabActive],
      ["btnTabSteps", isStepsMode],
      ["btnTabRoadmap", isRoadmapMode],
      ["btnTabGpa", isGpaMode],
      ["btnTabBkalendar", isBkalMode],
    ];
    for (const [id, active] of modeTabMap) {
      const el = $(id);
      if (el) {
        el.classList.toggle("is-active", active);
        el.setAttribute("aria-selected", String(active));
      }
    }

    $("landingView").hidden = true;
    $("workbenchView").hidden = false;
    $("profileAnchor").hidden = false;

    const meta = state.workspaceMeta;
    const res = state.result;
    const st = res.standing;

    if (Array.isArray(res.focus_tracks) && res.focus_tracks.length) {
      renderFocusTrackOptions(res.focus_tracks, state.filter?.focus_track);
    }
    if (Array.isArray(res.plan_ranking_modes) && res.plan_ranking_modes.length) {
      renderRankModeOptions(res.plan_ranking_modes, state.filter?.rank_mode);
    }

    if (meta) {
      const termLabel = (meta.dot_dk_name || meta.term || "HK262").replace("_", " ");
      $("headerTermPill").hidden = false;
      $("headerTermPill").textContent = termLabel;
      const availDots = Array.isArray(meta.available_dots) ? meta.available_dots : [];
      $("headerTermPill").title = availDots.length
        ? `Đợt ĐK đã quét: ${meta.dot_dk_name || meta.term} (các đợt phát hiện: ${availDots.join(", ")})`
        : `Đợt ĐK đã quét: ${meta.dot_dk_name || meta.term}`;
      renderRegistrationWindow(meta);
      const dotListEl = $("dotHintList");
      if (dotListEl) {
        dotListEl.innerHTML = availDots
          .map((d) => `<option value="${escapeHtml(d)}"></option>`)
          .join("");
      }
      const audit = meta.scan_audit;
      if ($("roBadge")) {
        const blockedCnt = Number(audit?.blocked_requests || 0);
        const blockedList = Array.isArray(audit?.blocked_urls) ? audit.blocked_urls.filter(Boolean) : [];
        const blockedNote =
          blockedCnt > 0 && blockedList.length
            ? ` (${blockedList.slice(0, 2).join(", ")}${blockedList.length > 2 ? ` +${blockedList.length - 2}` : ""})`
            : "";
        $("roBadge").title =
          audit && audit.allowed_requests > 0
            ? `Chỉ đọc: ${audit.allowed_requests} yêu cầu đọc / ${blockedCnt} bị chặn${blockedNote}`
            : "Khóa 100% chế độ chỉ đọc — không bao giờ tự bấm ĐKMH";
      }
    }

    // Compact Profile Pill & Popover
    const sp = res.student_profile || null;
    const health = res.curriculum_health || null;
    const cls = sp?.class_detection || {};
    const prog = sp?.program_detection || {};
    const facName = String(meta?.faculty_name || health?.faculty || prog.faculty || "").trim();
    const rawMajorName = String(meta?.program_name || health?.major || prog.major || "HCMUT").trim();
    const cohortRaw = meta?.cohort_year ?? health?.cohort ?? prog.cohort ?? "";
    const fullMetaTip = formatProgramMetaSummary(facName, rawMajorName, cohortRaw);

    if ($("profileSummary")) {
      $("profileSummary").textContent = `${formatYearVi(st.year_level)} · ${st.projected_tctl} TC`;
    }
    if ($("profilePopTitle")) {
      const cleanMajorTitle = String(prog.major || health?.major || "Hồ sơ học vụ").trim();
      $("profilePopTitle").textContent = cleanMajorTitle;
      $("profilePopTitle").title = fullMetaTip || cleanMajorTitle;
    }
    if ($("popProgramMeta")) {
      const subParts = [];
      if (cls.prefix) {
        const shortLbl = abbreviatePrefixLabel(cls.label) || cls.label || "";
        subParts.push(`Lớp ${cls.prefix}${shortLbl ? ` · ${shortLbl}` : ""}`);
      }
      const semInfo = formatSemesterProgressSummary(sp?.progress_summary);
      if (semInfo.text) {
        subParts.push(semInfo.text);
      }
      const fallbackSub = String(meta?.dot_dk_name || meta?.term || "").trim();
      $("popProgramMeta").textContent = subParts.length ? subParts.join(" · ") : fallbackSub;
      $("popProgramMeta").title = [cls.reason, semInfo.tip].filter(Boolean).join(" · ");
    }
    if ($("metricGpa")) {
      const gpaCur = res.gpa_summary?.current;
      const computedG4 =
        gpaCur &&
        Number(gpaCur.gpa_credits || 0) > 0 &&
        gpaCur.computed_gpa_4 != null &&
        Number.isFinite(Number(gpaCur.computed_gpa_4))
          ? Number(gpaCur.computed_gpa_4)
          : null;
      const metricG4 =
        computedG4 != null
          ? computedG4
          : st.gpa_4 != null && Number.isFinite(Number(st.gpa_4))
            ? Number(st.gpa_4)
            : null;
      const hasGpa = metricG4 != null;
      $("metricGpa").textContent = hasGpa ? `${metricG4.toFixed(2)}/4` : "--";
      $("metricGpa").classList.toggle("is-accent", hasGpa);
    }
    if ($("metricProjected")) {
      $("metricProjected").textContent = `${st.projected_tctl} TC`;
      $("metricProjected").classList.add("is-accent");
    }
    if ($("metricCreditSplit")) {
      $("metricCreditSplit").textContent = `${st.earned_credits} + ${st.active_credits}`;
    }
    if ($("metricUnlockLevel")) {
      const unlockLabel = st.unlocks_4xxx ? "Mở 4xxx" : st.unlocks_3xxx ? "Mở 3xxx" : "Cơ sở";
      $("metricUnlockLevel").textContent = unlockLabel;
      $("metricUnlockLevel").classList.toggle("is-emerald", Boolean(st.unlocks_3xxx || st.unlocks_4xxx));
    }

    const wsProfileKey = `${meta?.program_id || meta?.program_name || ""}|${meta?.dot_dk_name || meta?.term || ""}|${st?.earned_credits ?? ""}|${st?.active_credits ?? ""}`;
    const workspaceChanged = state.smartProfileWorkspaceKey !== wsProfileKey;
    if (workspaceChanged) {
      state.smartProfileWorkspaceKey = wsProfileKey;
      state.smartProfileDismissed = false;
    }

    const d1Wrap = $("popD1Wrap");
    if (d1Wrap) {
      if (workspaceChanged) d1Wrap.open = false;
      if (res.d1_courses && res.d1_courses.length) {
        d1Wrap.hidden = false;
        if ($("metricD1")) {
          $("metricD1").textContent = `${res.summary.d1_count} môn · ${res.summary.d1_credits} TC ▾`;
        }
        if ($("d1CourseList")) {
          $("d1CourseList").innerHTML = res.d1_courses
            .map(
              (c) =>
                `<li><span>${escapeHtml(c.name)} <strong class="mono">(${escapeHtml(c.code)})</strong></span><span class="num"><span class="mono">${escapeHtml(c.group)}</span> · ${c.credits} TC</span></li>`
            )
            .join("");
        }
      } else {
        d1Wrap.hidden = true;
        d1Wrap.open = false;
      }
    }

    $("countClusters").textContent = String(res.clusters.length);
    $("countCandidates").textContent = String(res.candidates.length);
    if ($("railExcludedCount")) {
      $("railExcludedCount").textContent = String((res.excluded || []).length);
    }
    if ($("mobCountPlans")) $("mobCountPlans").textContent = String(res.clusters.length);
    if ($("mobCountCourses")) $("mobCountCourses").textContent = String(res.candidates.length);

    if (res.clusters.length && !res.clusters.some((c) => c.rank === state.selectedRank)) {
      state.selectedRank = res.clusters[0].rank;
    }

    renderRecoveryBanner(res);
    renderSmartProfileStrip(plannerTabActive ? res.student_profile : null);
    renderRubricPopover(res);
    renderCreditChips();
    renderPlansRail();
    renderCoursePickerRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: false });
    renderExcludedView();
    renderRoadmapView();
    syncGpaStudioWithWorkspace();

    $("railTabPlans").classList.toggle("is-active", state.railMode === "plans");
    $("railTabCourses").classList.toggle("is-active", state.railMode === "courses");
    $("railPlansPane").hidden = state.railMode !== "plans";
    $("railCoursesPane").hidden = state.railMode !== "courses";

    document.querySelectorAll(".view-btn").forEach((b) => {
      const on =
        b.id === "btnModePlanner"
          ? plannerTabActive
          : b.dataset.view === state.stageView;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", String(on));
    });
    $("viewCalendar").hidden = state.stageView !== "calendar";
    $("viewSteps").hidden = state.stageView !== "steps";
    $("viewExcluded").hidden = state.stageView !== "excluded";
    if ($("viewRoadmap")) $("viewRoadmap").hidden = state.stageView !== "roadmap";
    if ($("viewGpa")) $("viewGpa").hidden = !isGpaMode;
    if ($("viewBkalendar")) $("viewBkalendar").hidden = !isBkalMode;

    applyMobileState();
    syncDrawerUi(state.filter || readFilterFromControls());
    updateDrawerLiveStatus();
    syncUrlHash();
    syncAllSlidingIndicators();
  }

  function syncAuthSubmitLabels() {
    const demoMode = Boolean(state.publicDemo);
    const cloudMode = Boolean(state.cloudMode) && !demoMode;
    const allowInteractive = Boolean(state.allowInteractiveBrowser) && !demoMode && !cloudMode;

    const landingBtn = $("btnLandingSubmit");
    if (landingBtn) {
      const isEdge = allowInteractive && state.landingLoginMode === "interactive";
      const label = isEdge ? "Mở Edge" : "Quét MyBK";
      const span = landingBtn.querySelector("span");
      if (span) span.textContent = label;
      else landingBtn.textContent = label;
      landingBtn.title = isEdge
        ? "Mở cửa sổ trình duyệt Edge đăng nhập MyBK SSO (hỗ trợ 2FA) và tự quét"
        : "Đăng nhập MyBK SSO và quét dữ liệu học vụ chỉ đọc";
    }

    const modalBtn = $("btnStartScan");
    if (modalBtn) {
      const isEdge = allowInteractive && state.loginMode === "interactive";
      modalBtn.textContent = isEdge ? "Mở Edge" : "Quét MyBK";
      modalBtn.title = isEdge
        ? "Mở cửa sổ trình duyệt Edge đăng nhập MyBK SSO (hỗ trợ 2FA) và tự quét"
        : "Đăng nhập MyBK SSO và quét dữ liệu học vụ chỉ đọc";
    }
  }

  function applyDeploymentModeUi() {
    const demoMode = Boolean(state.publicDemo);
    const cloudMode = Boolean(state.cloudMode) && !demoMode;
    const allowInteractive = Boolean(state.allowInteractiveBrowser) && !demoMode && !cloudMode;

    if (!allowInteractive && state.loginMode !== "credentials") {
      state.loginMode = "credentials";
    }
    if (!allowInteractive && state.landingLoginMode !== "credentials") {
      state.landingLoginMode = "credentials";
    }

    const useSavedSession = Boolean(state.hasMybkSession) && !state.forceAccountSwitch && !demoMode;

    if ($("savedSessionBox")) $("savedSessionBox").hidden = !useSavedSession;
    const modeSwitch = document.querySelector("#loginModal .mode-switch");
    if (modeSwitch) modeSwitch.hidden = demoMode || !allowInteractive || useSavedSession;
    if ($("credFields")) {
      $("credFields").hidden = demoMode || useSavedSession || state.loginMode !== "credentials";
    }
    if ($("interactiveNote")) {
      $("interactiveNote").hidden =
        demoMode || useSavedSession || !allowInteractive || state.loginMode !== "interactive";
    }
    const headlessToggle = $("chkHeadless")?.closest(".ui-switch-inline, .toggle-item");
    if (headlessToggle) headlessToggle.hidden = !allowInteractive;
    if ($("inpDotHint")?.closest(".field-group")) {
      $("inpDotHint").closest(".field-group").hidden = demoMode;
    }
    if ($("inpScanExtraCodes")?.closest(".field-group")) {
      $("inpScanExtraCodes").closest(".field-group").hidden = demoMode;
    }
    if ($("btnStartScan")) $("btnStartScan").hidden = demoMode || useSavedSession;
    const quickSeatBtn = $("btnQuickSeatCheck");
    if (quickSeatBtn) {
      quickSeatBtn.hidden = demoMode;
      const isLiveSession = Boolean(state.hasMybkSession) && !demoMode;
      quickSeatBtn.classList.toggle("has-live-session", isLiveSession);
      if ($("quickSeatLiveDot")) $("quickSeatLiveDot").hidden = !isLiveSession;
      if ($("quickSeatLabel")) $("quickSeatLabel").textContent = "Sĩ số";
      else quickSeatBtn.textContent = "Sĩ số";
      quickSeatBtn.title = isLiveSession
        ? "Phiên MyBK đang hoạt động trong RAM — kiểm tra lại sĩ số ~1 giây không cần mở trình duyệt"
        : "Đang xem bản lưu cục bộ — đăng nhập MyBK 1 lần trong phiên mở app để kiểm tra sĩ số";
    }
    const localDkmhBtn = $("btnOpenLocalCachedDkmh");
    if (localDkmhBtn) {
      const showLocalDkmh = Boolean(state.allowLocalDkmhBrowser) && !demoMode && !cloudMode;
      localDkmhBtn.hidden = !showLocalDkmh;
      localDkmhBtn.title = state.hasMybkSession
        ? "Mở cửa sổ Edge đã đăng nhập sẵn MyBK từ phiên RAM hiện tại + tự động tô sáng (chỉ đọc 100%)"
        : "Cần đăng nhập MyBK 1 lần trong app để mở Edge mang sẵn phiên đăng nhập";
    }
    if ($("publicDemoNote")) $("publicDemoNote").hidden = !demoMode;
    const showLocalMybkLogout = !cloudMode && !demoMode && Boolean(state.hasMybkSession);
    if ($("btnLogoutMybk")) $("btnLogoutMybk").hidden = !showLocalMybkLogout;
    if ($("btnClearSession")) $("btnClearSession").hidden = !cloudMode && !demoMode;
    if ($("cloudSessionFoot")) $("cloudSessionFoot").hidden = !cloudMode && !demoMode && !showLocalMybkLogout;

    const ctxBanner = $("loginContextBanner");
    if (ctxBanner) {
      if (useSavedSession || demoMode) {
        ctxBanner.hidden = true;
      } else if (state.loginContext === "session_expired") {
        ctxBanner.hidden = false;
        ctxBanner.className = "info-box info-box-amber";
        ctxBanner.innerHTML =
          "<strong>Phiên MyBK đã hết hạn</strong> — đăng nhập lại để tiếp tục.";
      } else if (
        state.loginContext === "local_cache_quick" ||
        (!cloudMode && state.hasWorkspace && !state.hasMybkSession)
      ) {
        ctxBanner.hidden = false;
        ctxBanner.className = "info-box";
        ctxBanner.innerHTML =
          "<strong>Đang xem bản lưu cục bộ</strong> — chỉ cần đăng nhập MyBK 1 lần trong phiên mở app.";
      } else {
        ctxBanner.hidden = true;
      }
    }

    if ($("loginModalLead")) {
      $("loginModalLead").textContent = cloudMode
        ? "Chỉ đọc 100% · RAM cô lập 30p · Không lưu mật khẩu"
        : "Chỉ đọc 100% · Chạy cục bộ · Không lưu mật khẩu";
    }
    if ($("sessionLiveDot")) {
      $("sessionLiveDot").hidden = !(Boolean(state.hasMybkSession) && !demoMode);
    }
    if ($("btnOpenLogin")) {
      const spanTxt = $("btnOpenLogin").querySelector(".btn-login-text");
      if (spanTxt) spanTxt.textContent = demoMode ? "Nguồn dữ liệu" : "Quét MyBK";
      $("btnOpenLogin").title =
        state.hasMybkSession && !demoMode
          ? "Đang giữ phiên MyBK trong RAM — bấm để quét lại 1 chạm"
          : "";
    }

    // Embedded Direct MyBK Sign-In Card on Landing Screen
    if ($("landingModeSwitch")) $("landingModeSwitch").hidden = demoMode || !allowInteractive;
    if ($("landingCredFields")) {
      $("landingCredFields").hidden = demoMode || state.landingLoginMode !== "credentials";
    }
    if ($("landingInteractiveNote")) {
      $("landingInteractiveNote").hidden =
        demoMode || !allowInteractive || state.landingLoginMode !== "interactive";
    }
    const landingHeadless = $("chkLandingHeadless")?.closest(".ui-switch-inline, .toggle-item");
    if (landingHeadless) landingHeadless.hidden = !allowInteractive;
    if ($("landingAdvancedDot")) $("landingAdvancedDot").hidden = demoMode;
    if ($("btnLandingSubmit")) $("btnLandingSubmit").hidden = demoMode;
    if ($("landingPublicDemoNote")) $("landingPublicDemoNote").hidden = !demoMode;
    if ($("landingCloudStrip")) $("landingCloudStrip").hidden = !cloudMode;
    if ($("landingCardLead")) {
      $("landingCardLead").textContent = demoMode
        ? "Nạp file workspace.json từ máy bạn để xem lịch."
        : cloudMode
          ? "Phiên RAM cô lập · Tự xóa sau 30 phút không hoạt động."
          : "Chạy cục bộ 100% chỉ đọc trên máy bạn · Không lưu mật khẩu.";
    }
    syncAuthSubmitLabels();
  }

  function updateFilterSummary() {
    const summaryEl = $("mobileFilterSummary");
    const triggerEl = $("btnOpenSettings");
    if (!summaryEl && !triggerEl) return;

    const focusMap = {
      "Tất cả môn": "Tất cả",
      "Tất cả định hướng": "Tất cả",
      "Chưa khóa chuyên ngành": "Chưa khóa CN",
      "Công nghệ Phần mềm": "CNPM",
      "Trí tuệ nhân tạo": "AI",
      "An ninh mạng": "An ninh",
      "KHMT tổng hợp": "KHMT",
      "Data & AI": "Data & AI",
      "Dữ liệu & AI": "Dữ liệu & AI",
    };
    const focusOpt = $("selFocus")?.selectedOptions[0]?.textContent?.trim() || "Tất cả môn";
    const cleanFocus = focusOpt.replace(/^Hướng:\s*|^Ưu tiên:\s*/i, "");
    const strippedFocus = cleanFocus.replace(/\s*\([^)]*\)\s*$/g, "").trim() || cleanFocus;
    const mappedFocus = focusMap[strippedFocus] || focusMap[cleanFocus] || strippedFocus;
    const shortFocus =
      mappedFocus.length > 16 ? `${mappedFocus.slice(0, 15).trimEnd()}…` : mappedFocus;
    const minTc = $("inpMinTc")?.value || "14";
    const maxTc = $("inpMaxTc")?.value || "18";
    const maxW = Number($("selMaxWorkload")?.value || String(DEFAULT_MAX_WORKLOAD));
    const wLabel = maxW >= 5 ? "Mọi mức" : `≤ ${maxW}`;
    const wFull = $("selMaxWorkload")?.selectedOptions[0]?.textContent?.trim() || wLabel;
    const prefList = parsePrefixListValue($("selPrefix")?.value);
    const prefLabel = prefList.length ? `Lớp ${prefList.join("+")}` : "Mọi lớp";
    const prefFull = $("selPrefix")?.selectedOptions[0]?.textContent?.trim() || prefLabel;

    if (summaryEl) {
      summaryEl.textContent = `${shortFocus} · ${minTc}–${maxTc} TC`;
    }
    if (triggerEl) {
      triggerEl.title = `Bộ lọc: ${cleanFocus} · ${minTc}–${maxTc} TC · Độ nặng ${wFull} · ${prefFull}`;
    }
  }

  function applyMobileState() {
    document.body.dataset.mobileTab = state.mobileTab;
    document.querySelectorAll(".mobile-nav-btn").forEach((b) => {
      const on = b.dataset.mobileTab === state.mobileTab;
      b.classList.toggle("is-active", on);
      if (on) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });

    updateFilterSummary();
    applyDeploymentModeUi();
  }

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

  function renderRecoveryBanner(res) {
    const box = $("solveErrorBanner");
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
      const curMaxTc = Number($("inpMaxTc")?.value ?? fltState?.max_credits ?? 18);
      const curD1Edits = Number($("inpMaxD1Edits")?.value ?? 0);
      const rawMinGap = $("inpMinGap")?.value ?? fltState?.min_gap_periods;
      const curMinGap = rawMinGap != null ? Number(rawMinGap) : 0;
      const d1ExceedsMax =
        hasD1 && Number.isFinite(d1Credits) && Number.isFinite(curMaxTc) && d1Credits > curMaxTc;
      const actions = [];
      if (d1ExceedsMax && curMaxTc < 30) {
        const targetMax = Math.min(30, d1Credits);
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
    const filtered = getFilteredClusters();
    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">Không có lịch khớp từ khóa.</div>`;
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
              ${editBadge}
            </div>
            <ul class="plan-courses-ul">${itemsHtml}</ul>
            ${footHtml}
          </article>`;
      })
      .join("");
    applyStaggerCascade(listEl, ".plan-card", 8);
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
    applyStaggerCascade(listEl, ".pick-card", 8);
  }

  function resetVariantState() {
    state.variantsCache.clear();
    state.activeVariantByRank = {};
    state.calExport.preview = null;
    state.calExport.previewKey = "";
    state.solveSeq += 1;
    closeVariantPopover();
  }

  function closeVariantPopover() {
    if ($("variantPopover")) $("variantPopover").hidden = true;
    $("btnVariantLabel")?.setAttribute("aria-expanded", "false");
  }

  function renderVariantControls(baseCluster, activePlan) {
    const anchor = $("variantAnchor");
    if (!anchor) return;
    if (!baseCluster || !activePlan) {
      anchor.hidden = true;
      closeVariantPopover();
      return;
    }
    const total = Math.max(
      1,
      Number(activePlan.variant_total || baseCluster.variant_count || 1)
    );
    const curIdx = Math.max(1, Math.min(total, Number(activePlan.variant_index || 1)));
    if (total <= 1) {
      anchor.hidden = true;
      closeVariantPopover();
      return;
    }
    anchor.hidden = false;
    if ($("btnVariantLabel")) {
      $("btnVariantLabel").textContent = `Cách xếp ${curIdx}/${total} ▾`;
      $("btnVariantLabel").title = activePlan.diff_label
        ? `${activePlan.diff_label} — bấm để xem ${total} cách xếp nhóm lớp`
        : `Xem tất cả ${total} cách xếp nhóm lớp của Phương án #${baseCluster.rank}`;
    }
    if ($("btnPrevVariant")) $("btnPrevVariant").disabled = curIdx <= 1;
    if ($("btnNextVariant")) $("btnNextVariant").disabled = curIdx >= total;
  }

  async function fetchVariantsForRank(rank) {
    const seqAtStart = state.solveSeq;
    const key = `${seqAtStart}:${rank}`;
    if (state.variantsCache.has(key)) {
      return state.variantsCache.get(key);
    }
    const data = await apiPost("/api/plan/variants", {
      rank,
      filter: state.filter || readFilterFromControls(),
      max_variants: 24,
    });
    const variants = Array.isArray(data?.variants) ? data.variants : [];
    if (state.solveSeq === seqAtStart) {
      state.variantsCache.set(key, variants);
      const base = (state.result?.clusters || []).find((c) => c.rank === rank);
      if (base && Number(data?.variant_count) > 0) {
        base.variant_count = Number(data.variant_count);
      }
    }
    return variants;
  }

  function renderVariantPopoverList(rank, variants) {
    const listEl = $("variantList");
    if (!listEl) return;
    if (!variants.length) {
      listEl.innerHTML = `<div class="variant-loading-row">Phương án này chỉ có 1 cách xếp duy nhất.</div>`;
      return;
    }
    const activePlan = getSelectedPlan();
    const activeIdx = Number(activePlan?.variant_index || 1);
    if ($("variantPopSub")) {
      $("variantPopSub").textContent = `Phương án #${rank} · ${variants.length} cách xếp nhóm lớp không trùng lịch`;
    }
    listEl.innerHTML = variants
      .map((v, i) => {
        const vIdx = Number(v.variant_index || i + 1);
        const isActive = vIdx === activeIdx;
        const diffLabel = String(
          v.diff_label || (vIdx === 1 ? "Mặc định tối ưu" : `Cách xếp #${vIdx}`)
        ).trim();
        const daysUsed = Array.isArray(v.days_used)
          ? v.days_used.length
          : Number.isFinite(Number(v.days_used)) && Number(v.days_used) > 0
            ? Number(v.days_used)
            : Object.keys(v.day_schedule || {}).filter((k) => (v.day_schedule[k] || []).length > 0).length;
        const d1Edits = Number(
          v.d1_edits_count ?? (Array.isArray(v.d1_edits) ? v.d1_edits.length : v.d1_edits) ?? 0
        );
        const d1Pill = d1Edits
          ? `<span class="pill pill-amber">Đổi ${d1Edits} Đ1</span>`
          : `<span class="pill pill-emerald">Giữ Đ1</span>`;
        const sc = Number(v.rubric_score);
        const scorePill = Number.isFinite(sc)
          ? `<span class="pill pill-blue num">${sc.toFixed(1).replace(/\.0$/, "")}đ</span>`
          : "";
        const fmPill =
          v.friend_match && Number(v.friend_match.total_targets || 0) > 0
            ? `<span class="plan-friend-pill num">👥 ${Number(v.friend_match.matched_exact_groups || 0)} chung nhóm</span>`
            : "";
        return `
          <button type="button" class="variant-item ${isActive ? "is-active" : ""}" data-select-variant-idx="${vIdx}">
            <div class="variant-item-top">
              <span class="variant-item-title"><span class="variant-item-idx mono">#${vIdx}</span>${escapeHtml(diffLabel)}</span>
              ${scorePill}
            </div>
            <div class="variant-item-meta">
              <span class="pill pill-neutral num">${daysUsed} ngày/tuần</span>
              ${d1Pill}
              ${fmPill}
              <span class="muted num">Chờ ${Number(v.idle_periods || 0)} tiết</span>
            </div>
          </button>`;
      })
      .join("");
  }

  async function selectVariantByIndex(rank, targetIdx) {
    const seqAtStart = state.solveSeq;
    try {
      const variants = await fetchVariantsForRank(rank);
      if (state.solveSeq !== seqAtStart || !variants.length) return;
      const clamped = Math.max(1, Math.min(variants.length, targetIdx));
      const chosen =
        variants.find((v, i) => Number(v.variant_index || i + 1) === clamped) ||
        variants[clamped - 1];
      if (!chosen) return;
      state.activeVariantByRank[rank] = {
        ...chosen,
        rank,
        variant_index: Number(chosen.variant_index || clamped),
        variant_total: Number(chosen.variant_total || variants.length),
      };
      renderSelectedPlanStage();
      syncSelectedPlanReminders({ refreshPreview: true });
      pulsePlanRank();
    } catch (err) {
      if (state.solveSeq === seqAtStart) {
        showToast(`Không thể tải cách xếp khác: ${err.message}`, "error");
      }
    }
  }

  function renderSelectedPlanStage() {
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0] || null;
    const plan = getSelectedPlan();
    if (!plan || !baseCluster) {
      $("planRankLabel").textContent = "0 / 0";
      $("btnPrevPlan").disabled = true;
      $("btnNextPlan").disabled = true;
      renderVariantControls(null, null);
      $("stageTcBadge").textContent = "0 TC";
      if ($("stageTuitionHint")) $("stageTuitionHint").hidden = true;
      if ($("stageFloorHint")) $("stageFloorHint").hidden = true;
      if ($("scoreAnchor")) $("scoreAnchor").hidden = true;
      if ($("scorePopover")) $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      $("alertsAnchor").hidden = true;
      $("stageIdleChip").textContent = "";
      $("timetableGrid").innerHTML = "";
      $("stepsTableBody").innerHTML = "";
      if ($("mobileAgendaList")) $("mobileAgendaList").innerHTML = "";
      if ($("mobileDayTabs")) $("mobileDayTabs").innerHTML = "";
      if ($("stepsKeepDetails")) {
        $("stepsKeepDetails").hidden = true;
        $("stepsKeepDetails").open = false;
      }
      if ($("stepsKeepTableBody")) $("stepsKeepTableBody").innerHTML = "";
      if ($("tabStepsCount")) {
        $("tabStepsCount").hidden = true;
        $("tabStepsCount").textContent = "0";
      }
      if ($("stepProgressBadge")) $("stepProgressBadge").hidden = true;
      if ($("btnResetChecks")) $("btnResetChecks").hidden = true;
      renderBackupModeBar(null);
      renderEditStabilityBar(null);
      renderFriendMatchBar(null);
      syncTampermonkeyHelper(null);
      renderPlanDock(null);
      return;
    }

    renderBackupModeBar(plan);
    renderEditStabilityBar(plan);
    renderFriendMatchBar(plan);

    const idx = clusters.findIndex((c) => c.rank === baseCluster.rank);
    $("planRankLabel").textContent = `#${baseCluster.rank} / ${clusters.length}`;
    $("btnPrevPlan").disabled = idx <= 0;
    $("btnNextPlan").disabled = idx < 0 || idx >= clusters.length - 1;
    if ($("stepsPlanLabel")) {
      const varIdx = Number(plan.variant_index || 1);
      const varTotal = Math.max(1, Number(plan.variant_total || baseCluster.variant_count || 1));
      const varSuffix = varIdx > 1 && varTotal > 1 ? ` · Cách ${varIdx}/${varTotal}` : "";
      $("stepsPlanLabel").textContent = `Phương án #${baseCluster.rank}/${clusters.length}${varSuffix} · ${plan.total_credits} TC`;
    }
    if ($("btnStepsPrevPlan")) $("btnStepsPrevPlan").disabled = idx <= 0;
    if ($("btnStepsNextPlan")) $("btnStepsNextPlan").disabled = idx < 0 || idx >= clusters.length - 1;
    renderVariantControls(baseCluster, plan);
    $("stageTcBadge").textContent = `${plan.total_credits} TC`;
    const tuitionHintEl = $("stageTuitionHint");
    if (tuitionHintEl) {
      const flatLimit = Number(state.result?.free_elective_summary?.tuition_flat_limit || 18);
      const totalTc = Number(plan.total_credits || 0);
      const overFlat = totalTc > flatLimit;
      tuitionHintEl.hidden = !overFlat;
      if (overFlat) {
        tuitionHintEl.textContent = `>${flatLimit} TC: phụ trội học phí`;
        tuitionHintEl.title = `Phương án này có ${totalTc} TC, vượt mức học phí trọn gói ${flatLimit} TC/học kỳ (+${totalTc - flatLimit} TC phụ trội).`;
      }
    }
    const floorWarn = String(plan.credit_floor_warning || "").trim();
    const floorHintEl = $("stageFloorHint");
    if (floorHintEl) {
      floorHintEl.hidden = !floorWarn;
      if (floorWarn) {
        floorHintEl.textContent = "< 11 TC sàn";
        floorHintEl.title = floorWarn;
      }
    }
    const idleChipEl = $("stageIdleChip");
    if (idleChipEl) {
      const chipParts = [];
      const effFreeWd = Number(plan.effective_avg_free_weekdays ?? plan.free_weekdays ?? 0);
      const freeHd = Number(plan.free_half_days ?? 0);
      if (Number.isFinite(effFreeWd) && (effFreeWd > 0 || freeHd > 0)) {
        const wdLabel =
          Math.abs(effFreeWd - Math.round(effFreeWd)) < 0.05
            ? String(Math.round(effFreeWd))
            : effFreeWd.toFixed(1);
        chipParts.push(`Trống ${wdLabel} ngày · ${freeHd} buổi`);
      }
      chipParts.push(`Chờ ${plan.idle_periods} tiết`);
      if (plan.campus_switches) chipParts.push(`Chuyển CS ${plan.campus_switches}`);
      const lateLoad = Number(plan.projected_late_load);
      const totalTerms = Number(plan.total_terms || 8);
      const targetSem = Number(plan.target_semester || 4);
      if (
        Number.isFinite(lateLoad) &&
        lateLoad > 0 &&
        targetSem <= totalTerms - 3 &&
        (state.result?.rank_mode === "capstone_prep" || state.result?.rank_mode === "on_track")
      ) {
        chipParts.push(`Kỳ cuối ~${lateLoad.toFixed(1)} TC/kỳ`);
      }
      idleChipEl.textContent = chipParts.join(" · ");
      const tipParts = [`Chờ ${plan.idle_periods} tiết`];
      if (Number.isFinite(effFreeWd)) {
        tipParts.push(
          `Trống ${effFreeWd.toFixed(1)} ngày T2–T6 (${plan.free_weekdays ?? 0} trọn, ${freeHd} buổi sáng/chiều liền mạch)`
        );
      }
      if (Number(plan.week_packed_pairs || 0) > 0) {
        tipParts.push(`Ghép lệch tuần ${plan.week_packed_pairs} cặp`);
      }
      if (Number.isFinite(lateLoad) && lateLoad > 0 && targetSem <= totalTerms - 3) {
        tipParts.push(`Dự kiến tải giai đoạn Đồ án ~${lateLoad.toFixed(1)} TC/kỳ`);
      }
      idleChipEl.title = tipParts.join(" · ");
    }

    // Plan Ranking Rubric v2 Score Pill + 4-Pillar 12-Criterion Breakdown Popover
    const scoreAnchor = $("scoreAnchor");
    const btnPlanScore = $("btnPlanScore");
    if (scoreAnchor && btnPlanScore) {
      if (plan.rubric_score != null && Number.isFinite(Number(plan.rubric_score))) {
        const sc = Number(plan.rubric_score);
        const gradeSuffix = plan.rubric_grade ? ` · ${plan.rubric_grade}` : "";
        scoreAnchor.hidden = false;
        animateNumberTick(btnPlanScore, sc, (v) => {
          const disp = Number.isInteger(v) ? String(v) : v.toFixed(1).replace(/\.0$/, "");
          return `${disp}/100đ${gradeSuffix}`;
        });
        btnPlanScore.classList.remove("pill-emerald", "pill-blue", "pill-amber");
        btnPlanScore.classList.add(sc >= 85 ? "pill-emerald" : sc >= 74 ? "pill-blue" : "pill-amber");
        const breakdown = Array.isArray(plan.rubric_breakdown) ? plan.rubric_breakdown : [];
        if ($("scorePopSub")) {
          const activeItems = breakdown.filter(
            (it) => it.active !== false && Number(it.max_score ?? 0) > 0
          );
          const inactiveItems = breakdown.filter(
            (it) => it.active === false && Number(it.max_score ?? 0) === 0
          );
          const totalCrit = breakdown.length || 12;
          if (inactiveItems.length > 0 && activeItems.length > 0) {
            const notes = [];
            if (inactiveItems.some((it) => it.key === "d1_stability")) notes.push("chưa có Đ1");
            if (inactiveItems.some((it) => it.key === "zero_credit_compliance")) notes.push("đủ 0 TC");
            const suffix = notes.length ? notes.join(", ") : `${inactiveItems.length} tự phân bổ`;
            $("scorePopSub").textContent = `Phương án #${plan.rank} · ${activeItems.length}/${totalCrit} tiêu chí hoạt động · 100đ (${suffix})`;
          } else {
            $("scorePopSub").textContent = `Phương án #${plan.rank} · 4 trụ cột · ${totalCrit} tiêu chí · 100đ`;
          }
        }
        if ($("scoreBreakdownList")) {
          const groups = groupRubricItemsByPillar(breakdown);
          $("scoreBreakdownList").innerHTML = groups
            .map((grp) => {
              const pillarScore = grp.items.reduce(
                (acc, it) => acc + (it.active === false ? 0 : Number(it.score ?? 0)),
                0
              );
              const pillarMax = grp.items.reduce(
                (acc, it) => acc + (it.active === false ? 0 : Number(it.max_score ?? 0)),
                0
              );
              const rowsHtml = grp.items
                .map((item) => {
                  const rawMax = Number(item.max_score ?? 0);
                  const isInactive = item.active === false && rawMax === 0;
                  if (isInactive) {
                    return `
                      <div class="score-bar-item is-inactive">
                        <div class="score-bar-head">
                          <span class="score-bar-label">${escapeHtml(item.label || item.key || "")}</span>
                          <span class="pill pill-neutral">Tự phân bổ</span>
                        </div>
                        <div class="score-bar-track" aria-hidden="true"></div>
                        ${item.detail ? `<div class="score-bar-detail">${escapeHtml(item.detail)}</div>` : ""}
                      </div>`;
                  }
                  const val = Number(item.score ?? 0);
                  const maxVal = Math.max(0.1, rawMax || 1);
                  const pct = Math.max(0, Math.min(100, (val / maxVal) * 100));
                  const fillCls = pct >= 85 ? "is-great" : pct >= 65 ? "is-good" : "is-fair";
                  return `
                    <div class="score-bar-item">
                      <div class="score-bar-head">
                        <span class="score-bar-label">${escapeHtml(item.label || item.key || "")}</span>
                        <span class="score-bar-val num">${formatRubricPoints(val)}/${formatRubricPoints(maxVal)}đ</span>
                      </div>
                      <div class="score-bar-track" aria-hidden="true">
                        <div class="score-bar-fill ${fillCls}" style="width: ${pct.toFixed(1)}%"></div>
                      </div>
                      ${item.detail ? `<div class="score-bar-detail">${escapeHtml(item.detail)}</div>` : ""}
                    </div>`;
                })
                .join("");
              return `
                <div class="rubric-pillar-group" data-pillar="${escapeHtml(grp.id)}">
                  <div class="rubric-pillar-head">
                    <span>${escapeHtml(grp.label)}</span>
                    <span class="rubric-pillar-sub num">${formatRubricPoints(pillarScore)}/${formatRubricPoints(pillarMax)}đ</span>
                  </div>
                  ${rowsHtml}
                </div>`;
            })
            .join("");
        }
      } else {
        scoreAnchor.hidden = true;
        if ($("scorePopover")) $("scorePopover").hidden = true;
        btnPlanScore.setAttribute("aria-expanded", "false");
      }
    }

    // Compact Alerts Pill + Popover
    const alerts = [];
    for (const tip of plan.lunch_tips || []) {
      alerts.push(`<div class="alert alert-amber"><strong>Giờ ăn trưa:</strong> ${escapeHtml(tip)}</div>`);
    }
    if (plan.kn_warnings && plan.kn_warnings.length) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Khuyến nghị học trước:</strong> ${escapeHtml(plan.kn_warnings.join(" ; "))}</div>`
      );
    }
    const busyLockWarns = Array.isArray(state.result?.busy_lock_warnings)
      ? state.result.busy_lock_warnings
      : [];
    if (busyLockWarns.length) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Nhóm khóa đè giờ bận:</strong> ${escapeHtml(
          busyLockWarns.map((w) => w?.reason || `${w?.code || ""} (${w?.group || ""})`).join(" ; ")
        )}</div>`
      );
    }
    if (floorWarn) {
      alerts.push(
        `<div class="alert alert-amber"><strong>Sàn 11 TC/HK:</strong> ${escapeHtml(floorWarn)}</div>`
      );
    }
    if (alerts.length) {
      $("alertsAnchor").hidden = false;
      const hasLunch = Boolean(plan.lunch_tips && plan.lunch_tips.length);
      $("btnPlanAlerts").textContent = hasLunch
        ? `⚠ Liền trưa (${alerts.length})`
        : `⚠ Lưu ý (${alerts.length})`;
      $("alertsPopBody").innerHTML = alerts.join("");
    } else {
      $("alertsAnchor").hidden = true;
      $("alertsPopover").hidden = true;
    }

    renderMergedTimetable(plan);
    renderMobileAgenda(plan);
    renderD2StepsChecklist(plan);
    renderPlanDock(plan);
  }

  function getSlotSeatStats(it) {
    if (!it || it.role === "d1_keep") return null;
    if ((it.capacity == null || it.registered == null) && it.seats_left == null) return null;
    const cap = it.capacity != null ? Number(it.capacity) : null;
    const reg = it.registered != null ? Number(it.registered) : null;
    const left =
      it.seats_left != null
        ? Math.max(0, Number(it.seats_left))
        : cap != null && reg != null
          ? Math.max(0, cap - reg)
          : null;
    if (left == null || !Number.isFinite(left)) return null;
    const safeCap = cap != null && Number.isFinite(cap) ? cap : 0;
    const safeReg = reg != null && Number.isFinite(reg) ? reg : 0;
    const remPct = safeCap > 0 ? left / safeCap : 0;
    const fillPct = safeCap > 0 ? Math.min(100, Math.round((safeReg / safeCap) * 100)) : 0;
    let lvl = 4;
    if (left >= 25 || (safeCap > 0 && remPct >= 0.45 && left >= 15)) {
      lvl = 0;
    } else if (left >= 13 || (safeCap > 0 && remPct >= 0.25 && left >= 10)) {
      lvl = 1;
    } else if (left >= 7) {
      lvl = 2;
    } else if (left >= 3) {
      lvl = 3;
    }
    return {
      cap: safeCap,
      reg: safeReg,
      left,
      remPct,
      fillPct,
      lvl,
      hasCapReg: cap != null && reg != null && Number.isFinite(cap) && Number.isFinite(reg),
    };
  }

  function renderSlotSeatBadge(it) {
    const st = getSlotSeatStats(it);
    if (!st) return "";
    const label = st.left <= 0 ? "Hết" : `Còn ${st.left}`;
    const seatTitle = st.hasCapReg
      ? `Còn ${st.left} chỗ trống (${st.reg}/${st.cap} đã ĐK · ${st.fillPct}% đầy)`
      : `Còn ${st.left} chỗ trống`;
    return `<span class="seat-tag seat-lvl-${st.lvl} num" title="${escapeHtml(seatTitle)}"><span class="seat-dot" aria-hidden="true"></span>${escapeHtml(label)}</span>`;
  }

  function normalizeSlotWeekList(it) {
    const raw = Array.isArray(it)
      ? it
      : Array.isArray(it?.week_list)
        ? it.week_list
        : Array.isArray(it?.weeks)
          ? it.weeks
          : [];
    const uniq = new Set();
    for (const v of raw) {
      const n = Number(v);
      if (Number.isInteger(n) && n >= 1 && n <= 53) uniq.add(n);
    }
    return Array.from(uniq).sort((a, b) => a - b);
  }

  function slotsOverlapPeriods(a, b) {
    const as = Number(a?.start);
    const ae = Number(a?.end);
    const bs = Number(b?.start);
    const be = Number(b?.end);
    return Number.isFinite(as) && Number.isFinite(ae) && Number.isFinite(bs) && Number.isFinite(be) && as <= be && bs <= ae;
  }

  function slotsShareWeekJs(a, b) {
    const wa = normalizeSlotWeekList(a);
    const wb = normalizeSlotWeekList(b);
    if (!wa.length || !wb.length) return true;
    const setB = new Set(wb);
    return wa.some((w) => setB.has(w));
  }

  function slotsAreDisjointWeeks(a, b) {
    if (!a || !b || a.isCustomBlock || b.isCustomBlock) return false;
    const wa = normalizeSlotWeekList(a);
    const wb = normalizeSlotWeekList(b);
    if (!wa.length || !wb.length) return false;
    return !slotsShareWeekJs(wa, wb);
  }

  function formatCompactWeekRange(weekList, startWeek) {
    const ws = normalizeSlotWeekList(weekList);
    if (!ws.length) {
      const sw = Number(startWeek);
      return Number.isInteger(sw) && sw > 0 ? `T${sw}` : "";
    }
    if (ws.length === 1) return `T${ws[0]}`;
    let contiguous = true;
    let sameParityGapped = true;
    for (let i = 1; i < ws.length; i += 1) {
      const diff = ws[i] - ws[i - 1];
      if (diff !== 1) contiguous = false;
      if (diff < 2 || diff % 2 !== 0) sameParityGapped = false;
    }
    if (contiguous) return `T${ws[0]}–${ws[ws.length - 1]}`;
    if (sameParityGapped) {
      return ws.length <= 3
        ? `T${ws.join(",")}`
        : `T${ws[0]},${ws[1]}…${ws[ws.length - 1]}`;
    }
    const runs = [];
    let runStart = ws[0];
    let runEnd = ws[0];
    for (let i = 1; i < ws.length; i += 1) {
      if (ws[i] === runEnd + 1) {
        runEnd = ws[i];
      } else {
        runs.push(runStart === runEnd ? String(runStart) : `${runStart}–${runEnd}`);
        runStart = ws[i];
        runEnd = ws[i];
      }
    }
    runs.push(runStart === runEnd ? String(runStart) : `${runStart}–${runEnd}`);
    const joined = `T${runs.join(",")}`;
    return joined.length <= 10 ? joined : `T${runs[0]}…${ws[ws.length - 1]}`;
  }

  function formatSectionCompactWeeks(sec) {
    const slots = Array.isArray(sec?.slots) ? sec.slots : [];
    const labels = [];
    const seen = new Set();
    for (const sl of slots) {
      const ws = normalizeSlotWeekList(sl);
      if (!ws.length) continue;
      const lbl = formatCompactWeekRange(ws, ws[0]);
      if (lbl && !seen.has(lbl)) {
        seen.add(lbl);
        labels.push(lbl);
      }
    }
    return labels.join(" / ");
  }

  function renderMobileAgenda(plan) {
    const tabsEl = $("mobileDayTabs");
    const listEl = $("mobileAgendaList");
    const cardEl = document.querySelector("#viewCalendar .calendar-card");
    if (!tabsEl || !listEl || !cardEl) return;

    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"]?.length) days.push(7);
    if (plan.day_schedule["8"]?.length) days.push(8);

    const activeDay =
      state.mobileDay !== "ALL" && !days.includes(Number(state.mobileDay))
        ? "ALL"
        : state.mobileDay;
    state.mobileDay = activeDay;

    cardEl.classList.toggle("is-agenda-mode", !state.mobileCalendarGrid);

    const dayChips = [
      `<button type="button" class="credit-chip ${!state.mobileCalendarGrid && activeDay === "ALL" ? "is-active" : ""}" data-mob-day="ALL">Cả tuần</button>`,
      ...days.map((d) => {
        const cnt = (plan.day_schedule[String(d)] || []).length;
        const lbl = d === 8 ? "CN" : `T${d}`;
        const on = !state.mobileCalendarGrid && String(d) === String(activeDay);
        return `<button type="button" class="credit-chip ${on ? "is-active" : ""}" data-mob-day="${d}">${lbl}${cnt ? ` (${cnt})` : ""}</button>`;
      }),
      `<button type="button" class="credit-chip ${state.mobileCalendarGrid ? "is-active" : ""}" data-mob-day="GRID">Lưới tuần</button>`,
    ];
    tabsEl.innerHTML = dayChips.join("");

    if (state.mobileCalendarGrid) {
      listEl.innerHTML = "";
      return;
    }

    const showDays = activeDay === "ALL" ? days : [Number(activeDay)];
    const sections = showDays
      .map((d) => {
        const items = plan.day_schedule[String(d)] || [];
        const dayTitle = d === 8 ? "Chủ nhật" : `Thứ ${d}`;
        if (!items.length) {
          if (activeDay === "ALL") return "";
          return `<div class="agenda-empty">Không có lịch học vào ${dayTitle}.</div>`;
        }
        const cards = items
          .map((it) => {
            const t1 = PERIOD_TIMES[it.start]?.[0] || "";
            const t2 = PERIOD_TIMES[it.end]?.[1] || "";
            const pLabel = it.start === it.end ? `T${it.start}` : `T${it.start}–${it.end}`;
            const startWeek = Number(it.start_week);
            const normWeeks = normalizeSlotWeekList(it);
            const isDisjointMob = items.some(
              (other) => other !== it && slotsOverlapPeriods(it, other) && slotsAreDisjointWeeks(it, other)
            );
            const compactWeeks = formatCompactWeekRange(normWeeks, startWeek);
            const weekBadge = isDisjointMob && compactWeeks
              ? `<span class="week-tag is-disjoint-week num" title="${escapeHtml(`Tuần ${normWeeks.join(", ")} · Khác tuần — không trùng lịch`)}">${escapeHtml(compactWeeks)}</span>`
              : Number.isInteger(startWeek) && startWeek > 0
                ? `<span class="week-tag${startWeek > 1 ? " is-late" : ""}">Tuần ${startWeek}</span>`
                : "";
            const seatBadge = renderSlotSeatBadge(it);
            const cs2Badge = it.campus === "CS2" ? `<span class="cs2-tag">CS2</span>` : "";
            const catBadge = it.catalog ? `<span class="week-tag">${escapeHtml(it.catalog)}</span>` : "";
            const payloadAttr = escapeHtml(JSON.stringify(it));
            return `
              <button type="button" class="agenda-card slot-${escapeHtml(it.role)}" data-slot="${payloadAttr}">
                <div class="agenda-card-top mono">
                  <span>${pLabel}${t1 && t2 ? ` · ${t1}–${t2}` : ""}</span>
                  <span>${escapeHtml(it.room || it.campus)}</span>
                </div>
                <div class="agenda-card-title">${escapeHtml(it.name)}</div>
                <div class="agenda-card-foot mono">
                  <span class="slot-code">${escapeHtml(it.code)} · ${escapeHtml(it.group)}</span>
                  <span class="slot-meta-right">${seatBadge}${catBadge}${cs2Badge}${weekBadge}</span>
                </div>
              </button>`;
          })
          .join("");
        return `
          <div class="agenda-day-group">
            <div class="agenda-day-head">
              <strong>${dayTitle}</strong>
              <span class="muted mono">${items.length} ca</span>
            </div>
            <div class="agenda-day-cards">${cards}</div>
          </div>`;
      })
      .filter(Boolean)
      .join("");

    listEl.innerHTML = sections || `<div class="agenda-empty">Chưa có lịch học trong phương án này.</div>`;
  }

  function assignOverlapLanes(items, clusterStart, maxEnd, getStart, getEnd) {
    const normalized = items.map((item, idx) => {
      const s = Math.max(clusterStart, Math.min(maxEnd, Number(getStart(item)) || clusterStart));
      const e = Math.max(s, Math.min(maxEnd, Number(getEnd(item)) || s));
      return { item, idx, s, e };
    });
    normalized.sort((a, b) => a.s - b.s || (b.e - b.s) - (a.e - a.s) || a.idx - b.idx);
    const laneEnds = [];
    const placed = [];
    for (const entry of normalized) {
      let lane = -1;
      for (let i = 0; i < laneEnds.length; i += 1) {
        if (laneEnds[i] < entry.s) {
          lane = i;
          break;
        }
      }
      if (lane < 0) {
        lane = laneEnds.length;
        laneEnds.push(entry.e);
      } else {
        laneEnds[lane] = entry.e;
      }
      placed.push({
        item: entry.item,
        lane,
        rowStart: entry.s - clusterStart + 1,
        rowSpan: Math.max(1, entry.e - entry.s + 1),
      });
    }
    return { laneCount: Math.max(1, laneEnds.length), placed };
  }

  function buildDayOverlapClusters(items, getStart, getEnd) {
    const sorted = [...(items || [])].sort(
      (a, b) => Number(getStart(a)) - Number(getStart(b)) || Number(getEnd(b)) - Number(getEnd(a))
    );
    const clusters = [];
    for (const item of sorted) {
      const s = Number(getStart(item));
      const e = Math.max(s, Number(getEnd(item)));
      const cur = clusters[clusters.length - 1];
      if (!cur || s > cur.end) {
        clusters.push({ start: s, end: e, items: [item] });
      } else {
        cur.items.push(item);
        if (e > cur.end) cur.end = e;
      }
    }
    return clusters.map((cl) => ({
      ...cl,
      ...assignOverlapLanes(cl.items, cl.start, cl.end, getStart, getEnd),
    }));
  }

  function renderMergedTimetable(plan) {
    const customBlocks = Array.isArray(state.customBlocks) ? state.customBlocks : [];
    const days = [2, 3, 4, 5, 6];
    if (plan.day_schedule["7"] || customBlocks.some((b) => Number(b.day) === 7)) days.push(7);
    if (plan.day_schedule["8"] || customBlocks.some((b) => Number(b.day) === 8)) days.push(8);

    const byDayStart = new Map();
    const byDayPeriod = new Map();
    let hasP1 = false;
    let maxEnd = 12;

    const addGridItem = (d, it) => {
      const s = Math.max(1, Math.min(14, Number(it.start)));
      const e = Math.max(s, Math.min(14, Number(it.end)));
      if (s <= 1) hasP1 = true;
      if (e > maxEnd) maxEnd = Math.min(14, e);
      const sKey = `${d}_${s}`;
      if (!byDayStart.has(sKey)) byDayStart.set(sKey, []);
      byDayStart.get(sKey).push(it);
      for (let p = s; p <= e; p++) {
        const pKey = `${d}_${p}`;
        if (!byDayPeriod.has(pKey)) byDayPeriod.set(pKey, []);
        byDayPeriod.get(pKey).push(it);
      }
    };

    for (const [dStr, items] of Object.entries(plan.day_schedule || {})) {
      const d = Number(dStr);
      for (const it of items) {
        addGridItem(d, it);
      }
    }

    for (const b of customBlocks) {
      addGridItem(Number(b.day), {
        isCustomBlock: true,
        customBlock: b,
        start: Number(b.start_period),
        end: Number(b.end_period),
      });
    }

    const startP = hasP1 ? 1 : 2;
    const covered = new Set();
    const formatClock = (s, e) => {
      const t1 = PERIOD_TIMES[s]?.[0] || "";
      const t2 = PERIOD_TIMES[e]?.[1] || "";
      return t1 && t2 ? `${t1}–${t2}` : "";
    };

    const friendMatchLookup = buildFriendMatchSlotLookup(plan);

    const renderSlotFooter = (it, { hideWeekBadge = false } = {}) => {
      const seatBadge = renderSlotSeatBadge(it);
      const cs2Badge = it.campus === "CS2" ? `<span class="cs2-tag">CS2</span>` : "";
      const startWeek = Number(it.start_week);
      let weekBadge = "";
      if (!hideWeekBadge && Number.isInteger(startWeek) && startWeek > 0) {
        const weekList = Array.isArray(it.week_list) && it.week_list.length ? ` (${it.week_list.join(", ")})` : "";
        const weekTitle = `Bắt đầu học từ Tuần ${startWeek}${weekList}`;
        weekBadge = `<span class="week-tag${startWeek > 1 ? " is-late" : ""}" title="${escapeHtml(weekTitle)}">T${startWeek}</span>`;
      }
      let friendBadge = "";
      if (friendMatchLookup) {
        const cUp = String(it.code || "").trim().toUpperCase();
        const gKey = normalizeGroupKey(it.group || "");
        const targetGrp = friendMatchLookup.targets.get(cUp);
        const isExact =
          friendMatchLookup.exactCodes.has(cUp) ||
          (targetGrp && gKey && targetGrp === gKey);
        const isCourse =
          isExact ||
          friendMatchLookup.matchedCodes.has(cUp) ||
          friendMatchLookup.targets.has(cUp);
        if (isExact) {
          friendBadge = `<span class="slot-friend-badge is-exact" title="Chung nhóm lớp với lịch bạn bè">👥</span>`;
        } else if (isCourse) {
          friendBadge = `<span class="slot-friend-badge" title="Cùng môn học với lịch bạn bè (khác nhóm)">~👥</span>`;
        }
      }
      const codeGroup = it.group ? `${it.code} ${it.group}` : `${it.code}`;
      return `<div class="slot-sub"><span class="slot-code mono" title="${escapeHtml(`${it.code} · Nhóm ${it.group}`)}">${escapeHtml(codeGroup)}</span><span class="slot-meta-right num">${friendBadge}${seatBadge}${cs2Badge}${weekBadge}</span></div>`;
    };

    const formatSlotTip = (it, catFull, pLabel, clockStr, isDisjointOverlap = false) => {
      const st = getSlotSeatStats(it);
      const seatSuffix = st && st.hasCapReg ? ` · Còn ${st.left}/${st.cap} chỗ` : "";
      const normWeeks = normalizeSlotWeekList(it);
      const disjointSuffix = isDisjointOverlap
        ? `${normWeeks.length ? ` · Tuần ${normWeeks.join(", ")}` : ""} · Khác tuần — không trùng lịch`
        : "";
      return `${it.name} · ${catFull} (${pLabel}${clockStr ? `, ${clockStr}` : ""})${seatSuffix}${disjointSuffix}`;
    };

    const renderItemButton = (it, gridStyle = "", opts = null) => {
      const styleAttr = gridStyle ? ` style="${gridStyle}"` : "";
      if (it.isCustomBlock && it.customBlock) {
        const b = it.customBlock;
        const pLabel =
          b.start_period === b.end_period
            ? `Tiết ${b.start_period}`
            : `Tiết ${b.start_period}–${b.end_period}`;
        const clockStr = formatClock(b.start_period, b.end_period);
        const isBusy = b.kind === "busy";
        const kindLabel = isBusy ? "Bận" : "Tự tạo";

        const d1ClashCodes = [];
        if (b.avoid_conflict) {
          const seenD1 = new Set();
          for (let q = Number(b.start_period); q <= Number(b.end_period); q += 1) {
            for (const other of byDayPeriod.get(`${Number(b.day)}_${q}`) || []) {
              if (
                other &&
                !other.isCustomBlock &&
                (other.role === "d1_keep" || other.role === "d1_swap") &&
                other.code &&
                !seenD1.has(other.code)
              ) {
                seenD1.add(other.code);
                d1ClashCodes.push(String(other.code));
              }
            }
          }
        }
        const hasD1Clash = d1ClashCodes.length > 0;
        const colorCls = `is-cb-${escapeHtml(b.color || "violet")}${isBusy ? " is-cb-busy" : ""}${hasD1Clash ? " is-d1-clash" : ""}`;
        const subLeft = hasD1Clash
          ? "⚠ Trùng Đ1"
          : b.code || (b.avoid_conflict ? "Tránh trùng" : pLabel);
        const subCls = hasD1Clash ? "slot-code mono is-cb-d1-clash" : "slot-code mono";
        const clashTip = hasD1Clash
          ? `Trùng môn Đ1 (${d1ClashCodes.join(", ")}) — bấm vào môn Đ1 để Hủy Đ1 nếu muốn trống giờ này`
          : b.avoid_conflict
            ? "Xếp lịch tự tránh"
            : "";
        const tipStr = [
          b.title,
          b.code ? `(${b.code})` : "",
          `${pLabel}${clockStr ? ` · ${clockStr}` : ""}`,
          b.room || "",
          clashTip,
          b.note || "",
          "Nhấn để sửa hoặc xóa",
        ]
          .filter(Boolean)
          .join(" · ");
        return `
          <button type="button" class="slot-block slot-custom ${colorCls}" data-custom-block-id="${escapeHtml(b.id)}"${styleAttr} title="${escapeHtml(tipStr)}">
            <div class="slot-top">
              <span class="cb-kind-pill">${escapeHtml(kindLabel)}</span>
              <span class="slot-room mono">${escapeHtml(b.room || pLabel)}</span>
            </div>
            <div class="slot-title">${escapeHtml(b.title)}</div>
            <div class="slot-sub">
              <span class="${subCls}">${escapeHtml(subLeft)}</span>
              <span class="slot-meta-right num">${b.include_in_calendar ? `<span class="week-tag" title="Xuất trên BKalendar &amp; .ics">Cal</span>` : ""}</span>
            </div>
          </button>`;
      }
      const pLabel = it.start === it.end ? `Tiết ${it.start}` : `Tiết ${it.start}–${it.end}`;
      const catFull = it.catalog_full || it.catalog || pLabel;
      const payloadAttr = escapeHtml(JSON.stringify(it));
      const clockStr = formatClock(Number(it.start), Number(it.end));
      const isDisjointOverlap = Boolean(opts?.isDisjointOverlap);
      const normWeeks = isDisjointOverlap ? normalizeSlotWeekList(it) : [];
      const compactWeeks = isDisjointOverlap ? formatCompactWeekRange(normWeeks, it.start_week) : "";
      const topWeekHtml = isDisjointOverlap && compactWeeks
        ? `<span class="week-tag is-disjoint-week num" title="${escapeHtml(`${normWeeks.length ? `Tuần ${normWeeks.join(", ")} · ` : ""}Khác tuần — không trùng lịch`)}">${escapeHtml(compactWeeks)}</span>`
        : "";
      const tipStr = formatSlotTip(it, catFull, pLabel, clockStr, isDisjointOverlap);
      const sharedCls = isDisjointOverlap ? " is-week-shared" : "";
      const disjointAttr = isDisjointOverlap ? ` data-week-disjoint="1"` : "";
      return `
        <button type="button" class="slot-block slot-${escapeHtml(it.role)}${sharedCls}" data-course-code="${escapeHtml(it.code)}" data-slot="${payloadAttr}"${disjointAttr}${styleAttr} title="${escapeHtml(tipStr)}">
          <div class="slot-top">
            <span class="slot-room mono">${escapeHtml(it.room || it.campus)}</span>
            ${topWeekHtml}
          </div>
          <div class="slot-title">${escapeHtml(it.name)}</div>
          ${renderSlotFooter(it, { hideWeekBadge: Boolean(topWeekHtml) })}
        </button>`;
    };

    const headerCells = days.map((d) => `<th>${d === 8 ? "Chủ nhật" : `Thứ ${d}`}</th>`).join("");
    let rowsHtml = `<thead><tr><th class="col-period">Tiết</th>${headerCells}</tr></thead><tbody>`;

    for (let p = startP; p <= maxEnd; p++) {
      const clock = PERIOD_TIMES[p] ? `${PERIOD_TIMES[p][0]}–${PERIOD_TIMES[p][1]}` : "";
      rowsHtml += `<tr class="${p === 6 ? "is-lunch-after" : ""}"><td class="col-period mono">Tiết ${p}<span class="period-clock">${clock}</span></td>`;

      for (const d of days) {
        if (covered.has(`${d}_${p}`)) continue;
        const starters = byDayStart.get(`${d}_${p}`) || [];
        const allAtP = byDayPeriod.get(`${d}_${p}`) || [];

        if (starters.length === 1 && allAtP.length === 1) {
          const it = starters[0];
          const s = Number(it.start);
          const e = Math.min(maxEnd, Number(it.end));
          const span = Math.max(1, e - s + 1);
          let cleanSpan = true;
          for (let q = p + 1; q <= e; q++) {
            const atQ = byDayPeriod.get(`${d}_${q}`) || [];
            if (atQ.length > 1 || (byDayStart.get(`${d}_${q}`) || []).length > 0) {
              cleanSpan = false;
              break;
            }
          }

          if (cleanSpan) {
            for (let q = p; q <= e; q++) covered.add(`${d}_${q}`);
            rowsHtml += `
              <td rowspan="${span}" data-day="${d}" data-period="${p}" class="${span > 1 ? "tt-cell-merged" : ""}">
                ${renderItemButton(it)}
              </td>`;
            continue;
          }
        }

        if (allAtP.length === 0) {
          rowsHtml += `<td class="tt-cell-empty" data-day="${d}" data-period="${p}" title="Kéo / chuột phải để thêm khối"></td>`;
        } else {
          let clusterEnd = p;
          const uniqueItems = [];
          const seenItems = new Set();
          for (let q = p; q <= clusterEnd; q++) {
            for (const item of byDayPeriod.get(`${d}_${q}`) || []) {
              if (!seenItems.has(item)) {
                seenItems.add(item);
                uniqueItems.push(item);
                const iEnd = Math.min(maxEnd, Math.max(q, Number(item.end) || q));
                if (iEnd > clusterEnd) clusterEnd = iEnd;
              }
            }
          }
          for (let q = p; q <= clusterEnd; q++) covered.add(`${d}_${q}`);
          const clusterSpan = Math.max(1, clusterEnd - p + 1);
          const tdCls = [clusterSpan > 1 ? "tt-cell-merged" : "", uniqueItems.length > 1 ? "is-overlap-cell" : ""]
            .filter(Boolean)
            .join(" ");
          let cellHtml;
          if (uniqueItems.length > 1) {
            const { laneCount, placed } = assignOverlapLanes(
              uniqueItems,
              p,
              clusterEnd,
              (item) => item.start,
              (item) => item.end
            );
            const gridStyle = `--cluster-span: ${clusterSpan}; grid-template-columns: repeat(${laneCount}, minmax(0, 1fr)); grid-template-rows: repeat(${clusterSpan}, minmax(0, 1fr));`;
            const inner = placed
              .map(({ item, lane, rowStart, rowSpan }) => {
                const isDisjointOverlap =
                  !item.isCustomBlock &&
                  uniqueItems.some(
                    (other) =>
                      other !== item &&
                      slotsOverlapPeriods(item, other) &&
                      slotsAreDisjointWeeks(item, other)
                  );
                return renderItemButton(
                  item,
                  `grid-column: ${lane + 1}; grid-row: ${rowStart} / span ${rowSpan};`,
                  { isDisjointOverlap }
                );
              })
              .join("");
            cellHtml = `<div class="tt-cell-overlap-grid" style="${gridStyle}">${inner}</div>`;
          } else {
            cellHtml = uniqueItems.map((item) => renderItemButton(item)).join("");
          }
          rowsHtml += `<td rowspan="${clusterSpan}" data-day="${d}" data-period="${p}"${tdCls ? ` class="${tdCls}"` : ""}>${cellHtml}</td>`;
        }
      }
      rowsHtml += `</tr>`;
    }
    rowsHtml += `</tbody>`;
    $("timetableGrid").innerHTML = rowsHtml;
    applyStaggerCascade($("timetableGrid"), ".slot-block", 8);
  }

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
    state.filter = nextFlt;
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
    const activeVar = state.activeVariantByRank?.[base.rank];
    if (activeVar) {
      return {
        ...activeVar,
        rank: base.rank,
        variant_count: Number(base.variant_count || activeVar.variant_total || 1),
      };
    }
    return base;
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

  function parseViDateTimeHcm(raw, defaultHour = 8, defaultMinute = 0) {
    if (!raw) return null;
    const m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})(?:\s+(\d{1,2}):(\d{2}))?$/.exec(String(raw).trim());
    if (!m) return null;
    const dd = Number(m[1]);
    const mm = Number(m[2]);
    const yyyy = Number(m[3]);
    const hh = m[4] !== undefined ? Number(m[4]) : defaultHour;
    const mi = m[5] !== undefined ? Number(m[5]) : defaultMinute;
    if (mm < 1 || mm > 12 || dd < 1 || dd > 31 || hh < 0 || hh > 23 || mi < 0 || mi > 59) {
      return null;
    }
    const utcMs = Date.UTC(yyyy, mm - 1, dd, hh - 7, mi, 0);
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
      const varPart = varIdx > 1 && varTotal > 1 ? ` · Cách ${varIdx}/${varTotal}` : "";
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
    const startDt = parseViDateTime(startStr);
    const endDt = parseViDateTime(endStr);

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

  const TM_MIN_COMPAT_VERSION = "1.2.0";
  const TM_EXPECTED_VERSION = "1.2.5";

  function compareSemver(a, b) {
    const pa = String(a || "")
      .trim()
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const pb = String(b || "")
      .trim()
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const len = Math.max(pa.length, pb.length, 3);
    for (let i = 0; i < len; i += 1) {
      const da = pa[i] || 0;
      const db = pb[i] || 0;
      if (da !== db) return da > db ? 1 : -1;
    }
    return 0;
  }

  function detectTampermonkeyStoreTarget(ua) {
    const s = String(ua || "");
    if (/Edg\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Edge",
        url: "https://microsoftedge.microsoft.com/addons/detail/tampermonkey/iikmkjmpaadaobahmlepeloendndfphd",
      };
    }
    if (/Firefox\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Firefox",
        url: "https://addons.mozilla.org/firefox/addon/tampermonkey/",
      };
    }
    if (/Chrome\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Chrome",
        url: "https://chromewebstore.google.com/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo",
      };
    }
    return {
      label: "Tampermonkey ↗",
      title: "Cài tiện ích mở rộng Tampermonkey trên trình duyệt",
      url: "https://www.tampermonkey.net/",
    };
  }

  function detectBrowserExtensionsTarget(ua) {
    const s = String(ua || "");
    if (/Edg\//i.test(s)) {
      return {
        url: "edge://extensions",
        label: "edge://extensions",
        needsAllowUserScripts: true,
        browser: "Edge",
      };
    }
    if (/Firefox\//i.test(s)) {
      return {
        url: "about:addons",
        label: "about:addons",
        needsAllowUserScripts: false,
        browser: "Firefox",
      };
    }
    return {
      url: "chrome://extensions",
      label: "chrome://extensions",
      needsAllowUserScripts: true,
      browser: "Chrome",
    };
  }

  function detectInstalledTampermonkeyVersion() {
    return String(document.documentElement?.dataset?.bkplanTmVersion || "").trim();
  }

  function syncTampermonkeyInstallBadge() {
    const badge = $("tmInstallState");
    const extBtn = $("btnInstallTmExtension");
    const installBtn = $("btnInstallTampermonkey");
    const moreUpdateBtn = $("btnTmMoreUpdate");
    const installedVer = detectInstalledTampermonkeyVersion();
    const isBreaking =
      Boolean(installedVer) && compareSemver(installedVer, TM_MIN_COMPAT_VERSION) < 0;
    const hasMinorUpdate =
      Boolean(installedVer) &&
      !isBreaking &&
      compareSemver(installedVer, TM_EXPECTED_VERSION) < 0;
    const ua = typeof navigator !== "undefined" ? navigator.userAgent : "";
    const storeTarget = detectTampermonkeyStoreTarget(ua);
    const extTarget = detectBrowserExtensionsTarget(ua);

    const syncSetupStrip = (stripEl, allowStepEl, codeEl, copyBtnEl) => {
      if (stripEl) {
        stripEl.hidden = Boolean(installedVer);
      }
      if (codeEl) {
        codeEl.textContent = extTarget.label;
      }
      if (allowStepEl && typeof allowStepEl.querySelectorAll === "function") {
        allowStepEl.querySelectorAll("[data-tm-allow-chromium]").forEach((el) => {
          el.hidden = !extTarget.needsAllowUserScripts;
        });
        allowStepEl.querySelectorAll("[data-tm-allow-firefox]").forEach((el) => {
          el.hidden = Boolean(extTarget.needsAllowUserScripts);
        });
      }
      if (copyBtnEl) {
        copyBtnEl.hidden = !extTarget.needsAllowUserScripts;
        copyBtnEl.title = `Copy ${extTarget.url} để dán lên thanh địa chỉ trình duyệt`;
      }
    };

    const applyBadgeState = (el) => {
      if (!el) return;
      el.classList.remove("is-ready", "is-outdated", "is-missing");
      if (!installedVer) {
        el.classList.add("is-missing");
        el.textContent = "Chưa cài trợ lý";
      } else if (isBreaking) {
        el.classList.add("is-outdated");
        el.textContent = "Cần cập nhật";
      } else {
        el.classList.add("is-ready");
        el.textContent = "Đã sẵn sàng";
      }
    };

    if (extBtn) {
      extBtn.href = storeTarget.url;
      extBtn.textContent = storeTarget.label;
      extBtn.title = storeTarget.title;
      extBtn.hidden = Boolean(installedVer);
    }
    applyBadgeState(badge);
    syncSetupStrip(
      $("tmSetupStrip"),
      $("tmSetupAllowStep"),
      $("tmExtUrlCode"),
      $("btnCopyExtUrl")
    );
    const isReady = Boolean(installedVer && !isBreaking);
    if ($("tmHelperBar")) {
      $("tmHelperBar").classList.toggle("tm-is-ready", isReady);
    }
    const launchBtn = $("btnLaunchMybkHighlight");
    if (launchBtn) {
      launchBtn.classList.toggle("is-tm-ready", isReady);
      launchBtn.classList.toggle("is-tm-missing", !installedVer);
      launchBtn.title = isReady
        ? "Trợ lý Tampermonkey đã sẵn sàng — mở MyBK ĐKMH và tự động tô sáng từng môn"
        : "Mở MyBK ĐKMH kèm dữ liệu phương án (cài thêm Trợ lý ở bên dưới để tự tô sáng)";
    }
    if (installBtn) {
      if (!installedVer) {
        installBtn.hidden = false;
        installBtn.textContent = "Cài trợ lý";
        installBtn.classList.add("btn-primary");
        installBtn.classList.remove("btn-secondary");
      } else if (isBreaking) {
        installBtn.hidden = false;
        installBtn.textContent = "Cập nhật trợ lý";
        installBtn.classList.add("btn-primary");
        installBtn.classList.remove("btn-secondary");
      } else {
        installBtn.hidden = true;
      }
    }
    if (moreUpdateBtn) {
      if (installedVer && !isBreaking) {
        moreUpdateBtn.hidden = false;
        moreUpdateBtn.textContent = hasMinorUpdate ? "Cập nhật trợ lý" : "Cài lại trợ lý";
      } else {
        moreUpdateBtn.hidden = true;
      }
    }

    // Keep no-login Share -> Tampermonkey card synced live with userscript status
    const shareBadge = $("shareTmInstallState");
    const shareCard = $("shareTmCard");
    const shareLinks = $("shareTmInstallLinks");
    const shareExtBtn = $("btnShareInstallTmExt");
    const shareScriptBtn = $("btnShareInstallTmScript");
    applyBadgeState(shareBadge);
    syncSetupStrip(
      $("shareTmSetupStrip"),
      $("shareTmSetupAllowStep"),
      $("shareTmExtUrlCode"),
      $("btnShareCopyExtUrl")
    );
    if (shareCard) {
      shareCard.classList.toggle("tm-is-ready", isReady);
    }
    if (shareExtBtn) {
      shareExtBtn.href = storeTarget.url;
      shareExtBtn.textContent = storeTarget.label;
      shareExtBtn.title = storeTarget.title;
      shareExtBtn.hidden = Boolean(installedVer);
    }
    if (shareScriptBtn) {
      if (!installedVer) {
        shareScriptBtn.hidden = false;
        shareScriptBtn.textContent = "Cài trợ lý";
      } else if (isBreaking) {
        shareScriptBtn.hidden = false;
        shareScriptBtn.textContent = "Cập nhật trợ lý";
      } else {
        shareScriptBtn.hidden = true;
      }
    }
    if (shareLinks) {
      shareLinks.hidden = isReady;
    }
  }

  function encodePayloadToBase64Url(payload) {
    try {
      const jsonStr = JSON.stringify(payload);
      const bytes = new TextEncoder().encode(jsonStr);
      let binary = "";
      for (let i = 0; i < bytes.length; i += 1) {
        binary += String.fromCharCode(bytes[i]);
      }
      return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    } catch {
      return "";
    }
  }

  function pushPayloadToTampermonkey(payload) {
    if (!payload || typeof window === "undefined") return false;
    try {
      window.postMessage(
        { type: "bkplan-tm-push", payload },
        window.location.origin
      );
      return true;
    } catch {
      return false;
    }
  }

  function mapStepToTampermonkeyAction(rawAction) {
    const act = String(rawAction || "").trim().toUpperCase();
    if (act === "ĐĂNG KÝ MỚI Đ2") return "new";
    if (act === "ĐỔI NHÓM Đ1") return "swap_d1";
    if (act === "HỦY MÔN Đ1") return "drop_d1";
    return "keep_d1";
  }

  function computeStepHotness(step, result) {
    const code = String(step?.code || "").trim().toUpperCase();
    const targetGrp = normalizeGroupKey(step?.to_group || step?.group || "");
    const secs = Array.isArray(result?.course_sections?.[code]) ? result.course_sections[code] : [];

    const secRem = (sec) => {
      if (!sec) return null;
      if (sec.remaining != null && Number.isFinite(Number(sec.remaining))) return Number(sec.remaining);
      if (sec.capacity != null && sec.registered != null) {
        return Math.max(0, Number(sec.capacity) - Number(sec.registered));
      }
      return null;
    };

    const openGroupsCount = secs.filter((s) => {
      const r = secRem(s);
      return r == null ? !s.is_full : r > 0;
    }).length;

    let matchedSec = targetGrp
      ? secs.find((s) => normalizeGroupKey(s?.group) === targetGrp) || null
      : null;
    if (!matchedSec && secs.length === 1) matchedSec = secs[0];

    let remaining = secRem(matchedSec);
    let capacity =
      matchedSec?.capacity != null && Number.isFinite(Number(matchedSec.capacity))
        ? Number(matchedSec.capacity)
        : null;

    if (remaining == null && step?.seats) {
      const m = String(step.seats).match(/(\d+)\s*\/\s*(\d+)/);
      if (m) {
        const reg = Number(m[1]);
        const cap = Number(m[2]);
        if (Number.isFinite(reg) && Number.isFinite(cap) && cap > 0) {
          capacity = cap;
          remaining = Math.max(0, cap - reg);
        }
      }
    }

    const cand = (result?.candidates || []).find(
      (c) => String(c?.code || "").trim().toUpperCase() === code
    );
    const d1Info = (result?.d1_courses || []).find(
      (d) => String(d?.code || "").trim().toUpperCase() === code
    );
    const unlocksCnt = Number(
      cand?.transitive_unlocks_tq_count ??
        d1Info?.transitive_unlocks_tq_count ??
        cand?.unlocks_tq_codes?.length ??
        0
    );
    const isMandatory = Boolean(cand?.tier === 1 || cand?.is_failed_retake);

    const ratio = capacity && capacity > 0 && remaining != null ? remaining / capacity : 1;
    let level = "calm";
    if (
      (remaining != null && remaining <= 5) ||
      (capacity && capacity > 0 && remaining != null && ratio <= 0.15) ||
      (openGroupsCount === 1 && remaining != null && remaining <= 12)
    ) {
      level = "hot";
    } else if (
      (remaining != null && remaining <= 15) ||
      Boolean(step?.tight) ||
      openGroupsCount === 1
    ) {
      level = "tight";
    }

    const remLabel = remaining != null ? `còn ${remaining}` : String(step?.seats || "—");
    const label =
      level === "hot"
        ? `🔥 Rất nóng · ${remLabel}`
        : level === "tight"
          ? `⚡ Chặt · ${remLabel}`
          : `✓ Thoáng · ${remLabel}`;

    let score = level === "hot" ? 300 : level === "tight" ? 180 : 60;
    if (remaining != null) score += Math.max(0, 60 - Math.min(60, remaining * 2));
    if (openGroupsCount === 1) score += 35;
    if (isMandatory) score += 25;
    score += Math.min(30, unlocksCnt * 6);

    return {
      level,
      label,
      remaining,
      capacity,
      openGroupsCount,
      singleGroup: openGroupsCount === 1,
      score,
    };
  }

  function getOrderedPlanSteps(plan) {
    if (!plan || !Array.isArray(plan.steps)) return [];
    let origActionIdx = 0;
    const decorated = plan.steps.map((st, idx) => {
      const isActionable = String(st.step).startsWith("Bước");
      const actionKey = isActionable ? `${st.code}__${origActionIdx++}` : null;
      const mappedAction = mapStepToTampermonkeyAction(st.action);
      const hotness =
        isActionable && mappedAction !== "drop_d1"
          ? computeStepHotness(st, state.result)
          : null;
      return { st, idx, isActionable, actionKey, mappedAction, hotness };
    });

    if (state.stepsSortMode === "hot") {
      decorated.sort((a, b) => {
        const rankOf = (x) => {
          if (!x.isActionable) return 3;
          if (x.mappedAction === "drop_d1") return 0;
          return 1;
        };
        const ra = rankOf(a);
        const rb = rankOf(b);
        if (ra !== rb) return ra - rb;
        if (ra === 1) {
          const sa = a.hotness?.score ?? 0;
          const sb = b.hotness?.score ?? 0;
          if (sb !== sa) return sb - sa;
        }
        return a.idx - b.idx;
      });
    }
    return decorated;
  }

  function buildTampermonkeyPayload(plan) {
    if (!plan || !Array.isArray(plan.steps)) return null;
    const rankNum = Number(plan.rank || state.selectedRank || 1);
    const varTotal = Number(plan.variant_total || plan.variant_count || 1);
    const varIdx = Number(plan.variant_index || 1);
    const varSuffix = varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
    const tcSuffix = Number.isFinite(Number(plan.total_credits)) ? ` · ${plan.total_credits} TC` : "";
    const planLabel = `Phương án #${rankNum}${varSuffix}${tcSuffix}`;

    const ordered = getOrderedPlanSteps(plan);
    let stepNum = 0;
    const targets = ordered.map(({ st, isActionable, mappedAction, hotness }) => {
      const displayStep = isActionable ? `Bước ${++stepNum}` : String(st.step || "").trim();
      return {
        step: displayStep,
        action: mappedAction,
        code: String(st.code || "").trim().toUpperCase(),
        name: String(st.name || "").trim(),
        from_group: String(st.from_group || "").trim().toUpperCase(),
        to_group: String(st.to_group || "").trim().toUpperCase(),
        tight: Boolean(st.tight || hotness?.level === "hot" || hotness?.level === "tight"),
        schedule: String(st.schedule || "").trim(),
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
      if (!/^[A-Z]{2}\d{4}$/.test(code)) continue;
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
      return {
        step: `Bước ${idx + 1}`,
        action: "new",
        code: c.code,
        name: String(c.name || "").trim(),
        from_group: "",
        to_group: String(c.group || "").trim().toUpperCase(),
        tight: false,
        schedule: scheduleStr,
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
          ? `<button type="button" class="btn btn-secondary btn-xs step-btn-seatloss" data-seatloss-code="${escapeHtml(st.code)}" data-seatloss-group="${escapeHtml(targetGroup)}" data-seatloss-name="${escapeHtml(st.name || st.code)}" title="Nhóm ${escapeHtml(targetGroup)} đã hết chỗ? Tìm Phương án B ít xáo trộn nhất">Hết chỗ</button>`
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

    $("stepsTableBody").onchange = (e) => {
      const cb = e.target.closest("[data-step-key]");
      if (!cb) return;
      const cur = readStepChecks(plan);
      cur[cb.dataset.stepKey] = cb.checked;
      writeStepChecks(plan, cur);
      cb.closest("tr")?.classList.toggle("is-step-done", cb.checked);
      updateBadge(cur);
      updateNextHighlight(cur);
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
        triggerSeatLossBackup(
          seatLossBtn.dataset.seatlossCode,
          seatLossBtn.dataset.seatlossGroup,
          seatLossBtn.dataset.seatlossName
        );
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
              .filter((c) => /^[A-Z]{2}\d{3}[0-9A-Z]$/.test(c))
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

  /* ========================================================================
     GPA Calculator & Retake Strategy Studio (HCMUT Official Scale)
     ======================================================================== */

  const GPA_DEFAULT_SCALE = [
    { letter: "A+", min_score: 9.5, max_score: 10.0, gpa4: 4.0, label: "Xuất sắc" },
    { letter: "A", min_score: 8.5, max_score: 9.4, gpa4: 4.0, label: "Giỏi" },
    { letter: "B+", min_score: 8.0, max_score: 8.4, gpa4: 3.5, label: "Khá giỏi" },
    { letter: "B", min_score: 7.0, max_score: 7.9, gpa4: 3.0, label: "Khá" },
    { letter: "C+", min_score: 6.5, max_score: 6.9, gpa4: 2.5, label: "TB khá" },
    { letter: "C", min_score: 5.5, max_score: 6.4, gpa4: 2.0, label: "Trung bình" },
    { letter: "D+", min_score: 5.0, max_score: 5.4, gpa4: 1.5, label: "TB yếu" },
    { letter: "D", min_score: 4.0, max_score: 4.9, gpa4: 1.0, label: "Yếu (đạt)" },
    { letter: "F", min_score: 0.0, max_score: 3.9, gpa4: 0.0, label: "Không đạt" },
  ];

  const GPA_TARGET_LETTERS = ["F", "D", "D+", "C", "C+", "B", "B+", "A", "A+"];
  const GPA_AUTO_STEPS = ["D", "D+", "C", "C+", "B", "B+", "A"];
  const GPA_RETAKE_LETTERS = ["B", "B+", "A", "A+"];

  const GPA_CUTOFFS = {
    "A+": 9.5,
    A: 8.5,
    "B+": 8.0,
    B: 7.0,
    "C+": 6.5,
    C: 5.5,
    "D+": 5.0,
    D: 4.0,
    F: 0.0,
  };

  const GPA_LETTER_4 = {
    "A+": 4.0,
    A: 4.0,
    "B+": 3.5,
    B: 3.0,
    "C+": 2.5,
    C: 2.0,
    "D+": 1.5,
    D: 1.0,
    F: 0.0,
  };

  const GPA_LETTER_REP10 = {
    "A+": 9.6,
    A: 8.8,
    "B+": 8.2,
    B: 7.5,
    "C+": 6.7,
    C: 6.0,
    "D+": 5.2,
    D: 4.5,
    F: 2.0,
  };

  const GPA_LETTER_RANK = {
    F: 0,
    D: 1,
    "D+": 2,
    C: 3,
    "C+": 4,
    B: 5,
    "B+": 6,
    A: 7,
    "A+": 8,
  };

  const GPA_WEIGHT_PRESETS = {
    "20/30/50": [
      { name: "BTL / Bài tập", weight: 20 },
      { name: "Giữa kỳ", weight: 30 },
      { name: "Cuối kỳ", weight: 50 },
    ],
    "10/20/20/50": [
      { name: "Chuyên cần / Quiz", weight: 10 },
      { name: "Bài tập / Lab", weight: 20 },
      { name: "Giữa kỳ", weight: 20 },
      { name: "Cuối kỳ", weight: 50 },
    ],
    "30/70": [
      { name: "Quá trình / GK", weight: 30 },
      { name: "Cuối kỳ", weight: 70 },
    ],
  };

  function roundHalfUp1(x) {
    return Math.floor(x * 10 + 0.5 + 1e-9) / 10;
  }

  function getGpaScale() {
    const raw = state.result?.gpa_summary?.scale;
    return Array.isArray(raw) && raw.length ? raw : GPA_DEFAULT_SCALE;
  }

  function scoreToHcmutGrade(score10) {
    const rounded = roundHalfUp1(Math.max(0, Math.min(10, Number(score10) || 0)));
    const scale = getGpaScale();
    for (const row of scale) {
      if (rounded >= Number(row.min_score) - 1e-9) {
        return {
          letter: row.letter,
          gpa4: Number(row.gpa4),
          label: row.label || "",
          rounded,
        };
      }
    }
    return { letter: "F", gpa4: 0.0, label: "Không đạt", rounded };
  }

  function classifyGpa4(g4) {
    const val = Number(g4) || 0;
    if (val >= 3.6 - 1e-9) {
      return { label: "Xuất sắc", rank: 4, nextLabel: null, nextThreshold: null };
    }
    if (val >= 3.2 - 1e-9) {
      return { label: "Giỏi", rank: 3, nextLabel: "Xuất sắc", nextThreshold: 3.6 };
    }
    if (val >= 2.5 - 1e-9) {
      return { label: "Khá", rank: 2, nextLabel: "Giỏi", nextThreshold: 3.2 };
    }
    if (val >= 2.0 - 1e-9) {
      return { label: "Trung bình", rank: 1, nextLabel: "Khá", nextThreshold: 2.5 };
    }
    return { label: "Yếu / Cảnh báo", rank: 0, nextLabel: "Trung bình", nextThreshold: 2.0 };
  }

  function gpaClassPillTone(label) {
    if (label === "Xuất sắc" || label === "Giỏi") return "pill-emerald";
    if (label === "Khá") return "pill-blue";
    if (label === "Trung bình") return "pill-amber";
    return "pill-crimson";
  }

  function formatWeightNum(val) {
    const n = Math.round((Number(val) || 0) * 100) / 100;
    return Number.isInteger(n) ? String(n) : String(n);
  }

  function nextGpaUid(prefix = "g") {
    state.gpa.nextId += 1;
    return `${prefix}_${state.gpa.nextId}`;
  }

  const GPA_NON_GPA_PREFIXES = ["PE", "MI", "SA", "SK", "ENG_", "JPN_", "FRA_", "CNTT", "MOS"];
  const GPA_NON_GPA_CATEGORIES = new Set(["pe", "defense", "grad_condition"]);
  const GPA_CNTN_D3_RE = /^[A-Z]{2}\d{3}[A-Z]$/;
  const GPA_NON_GPA_EXACT_CODES = new Set([
    "LA0017",
    "LA0019",
    "SP1041",
    "SP1043",
    "SP1013",
    "SP1015",
    "SP1017",
    "SP1019",
    "SP1021",
    "SP1023",
    "SP1025",
    "SP1027",
    "SP1045",
    "LA1045",
    "LA1047",
    "LA2017",
    "LA2019",
    "LA3025",
    "LA3027",
    "LA4007",
    "LA4009",
    "LA1049",
    "LA1051",
    "LA1053",
    "LA1055",
    "LA2021",
    "LA2023",
    "LA2025",
    "LA2027",
    "LA3029",
    "LA3031",
    "LA3033",
    "LA3035",
    "LA4011",
    "LA4013",
    "LA4015",
    "LA4017",
    "LA1021",
    "LA1023",
    "LA2005",
    "LA2007",
    "LA2009",
    "LA3013",
    "LA1025",
    "LA2011",
    "LA2013",
    "LA3017",
  ]);

  function isNonGpaCourseClient(course) {
    if (!course || typeof course !== "object") return true;
    const rawCredits = Number(course.credits);
    if (!Number.isFinite(rawCredits) || rawCredits <= 0) return true;
    if (course.counted_in_gpa === false) return true;
    const st = String(course.gpa_status || "").toLowerCase();
    if (st === "exempt" || st === "non_gpa") return true;
    const cat = String(course.category || course.canonical_category || "").toLowerCase();
    if (GPA_NON_GPA_CATEGORIES.has(cat)) return true;
    const code = String(course.code || "").trim().toUpperCase();
    if (
      code &&
      (GPA_NON_GPA_PREFIXES.some((p) => code.startsWith(p)) ||
        GPA_CNTN_D3_RE.test(code) ||
        GPA_NON_GPA_EXACT_CODES.has(code))
    ) {
      return true;
    }
    return false;
  }

  function hashShortHex(str) {
    let h = 0x811c9dc5;
    const s = String(str ?? "");
    for (let i = 0; i < s.length; i += 1) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 0x01000193);
    }
    return (h >>> 0).toString(16).padStart(8, "0");
  }

  function resolveGpaProgramContext(summary) {
    const raw = summary?.program_context;
    const meta = state.workspaceMeta || {};
    const ch = state.result?.curriculum_health || {};
    const pd = state.result?.student_profile?.program_detection || {};
    const totalReq = Number(
      raw?.total_credits_required ??
        ch.total_credits_required ??
        ch.total_required ??
        meta.total_credits_required ??
        0
    );
    return {
      program_id: String(raw?.program_id || pd.program_id || meta.program_id || "").trim(),
      program_code: String(raw?.program_code || meta.program_code || "").trim(),
      major: String(raw?.major || pd.major || ch.major || meta.program_name || "").trim(),
      faculty: String(raw?.faculty || pd.faculty || ch.faculty || meta.faculty_name || "").trim(),
      cohort: String(raw?.cohort || pd.cohort || ch.cohort || "").trim(),
      cohort_year:
        raw?.cohort_year != null
          ? Number(raw.cohort_year)
          : pd.cohort_year != null
            ? Number(pd.cohort_year)
            : meta.cohort_year != null
              ? Number(meta.cohort_year)
              : null,
      applicable_label: String(raw?.applicable_label || pd.applicable_label || "").trim(),
      confidence_pct:
        raw?.confidence_pct != null
          ? Number(raw.confidence_pct)
          : pd.confidence_pct != null
            ? Number(pd.confidence_pct)
            : null,
      match_source: String(raw?.match_source || pd.reason || "").trim(),
      is_manual_override: Boolean(raw?.is_manual_override ?? meta.manual_program_override),
      total_credits_required: Number.isFinite(totalReq) && totalReq > 0 ? totalReq : 0,
      total_credits_source: String(raw?.total_credits_source || ch.total_credits_source || "").trim(),
    };
  }

  function resolveGpaCreditReconciliation(summary, progCtx = null) {
    const raw = summary?.credit_reconciliation;
    const ctx = progCtx || resolveGpaProgramContext(summary);
    const cur = summary?.current || {};
    const ch = state.result?.curriculum_health || {};
    const st = state.result?.standing || {};
    const graded = Array.isArray(summary?.graded_courses) ? summary.graded_courses : [];

    const totalReq = Number(
      raw?.total_required ?? ctx.total_credits_required ?? ch.total_required ?? ch.total_credits_required ?? 0
    );
    const earnedTctl = Number(
      raw?.earned_tctl ?? cur.earned_credits ?? ch.total_earned ?? ch.earned_credits ?? st.earned_credits ?? 0
    );
    const gpaCredits = Number(raw?.gpa_credits ?? cur.gpa_credits ?? 0);
    const exemptCredits = Number(raw?.exempt_credits ?? cur.exempt_credits ?? 0);
    const failedGpaCredits = Number(
      raw?.failed_gpa_credits ??
        cur.failed_gpa_credits ??
        graded.reduce(
          (acc, g) =>
            acc +
            (String(g.letter || "").toUpperCase() === "F" && g.counted_in_gpa
              ? Math.max(0, Number(g.credits) || 0)
              : 0),
          0
        )
    );
    const nonGpaExcluded = Number(
      raw?.non_gpa_excluded_credits ??
        graded.reduce((acc, g) => {
          const lt = String(g.letter || "").toUpperCase();
          if (lt === "MT" || lt === "DT") return acc;
          return acc + (g.counted_in_gpa === false ? Math.max(0, Number(g.credits) || 0) : 0);
        }, 0)
    );
    const outsideCtdt = Number(
      raw?.outside_ctdt_credits ??
        graded.reduce((acc, g) => acc + (g.in_ctdt === false ? Math.max(0, Number(g.credits) || 0) : 0), 0)
    );
    const outsideCtdtEarned = Number(raw?.outside_ctdt_earned_credits ?? 0);
    const activeNew = Number(
      raw?.active_new_credits ?? cur.active_new_credits ?? st.active_credits ?? ch.total_active ?? 0
    );
    const activeRetake = Number(
      raw?.active_retake_credits ??
        cur.active_retake_credits ??
        Math.max(0, Number(cur.active_credits ?? 0) - activeNew)
    );
    const plannedNew = Number(raw?.planned_new_credits ?? 0);
    const plannedRetake = Number(raw?.planned_retake_credits ?? 0);
    const remNow =
      raw?.remaining_to_graduate_now != null
        ? Math.max(0, Number(raw.remaining_to_graduate_now))
        : totalReq > 0
          ? Math.max(0, totalReq - earnedTctl)
          : 0;
    const remAfterActive =
      raw?.remaining_after_active != null
        ? Math.max(0, Number(raw.remaining_after_active))
        : totalReq > 0
          ? Math.max(0, totalReq - earnedTctl - activeNew)
          : 0;
    const retakeTotal = Number(
      raw?.retake_total_credits ??
        graded.reduce(
          (acc, g) =>
            acc +
            (Number(g.retake_credits || 0) ||
              (Number(g.attempts || 1) > 1 ? Math.max(0, Number(g.credits) || 0) : 0)),
          0
        )
    );
    const retakeRatioPct =
      raw?.retake_ratio_pct != null
        ? Number(raw.retake_ratio_pct)
        : totalReq > 0
          ? Math.round((retakeTotal / totalReq) * 1000) / 10
          : 0;
    const retakeExceeds5 = Boolean(
      raw?.retake_exceeds_5pct ??
        summary?.graduation_horizon?.retake_honors_downgrade_risk ??
        (totalReq > 0 && retakeRatioPct > 5.0)
    );

    return {
      total_required: totalReq,
      earned_tctl: earnedTctl,
      gpa_credits: gpaCredits,
      exempt_credits: exemptCredits,
      failed_gpa_credits: failedGpaCredits,
      non_gpa_excluded_credits: nonGpaExcluded,
      outside_ctdt_credits: outsideCtdt,
      outside_ctdt_earned_credits: outsideCtdtEarned,
      active_new_credits: activeNew,
      active_retake_credits: activeRetake,
      planned_new_credits: plannedNew,
      planned_retake_credits: plannedRetake,
      remaining_to_graduate_now: remNow,
      remaining_after_active: remAfterActive,
      retake_total_credits: retakeTotal,
      retake_ratio_pct: retakeRatioPct,
      retake_exceeds_5pct: retakeExceeds5,
    };
  }

  function computeGpaDataFingerprint(summary) {
    const cur = summary?.current || {};
    const progCtx = resolveGpaProgramContext(summary);
    const activeSig = (summary?.active_courses || [])
      .map((c) => `${String(c.code || "").toUpperCase()}:${Number(c.credits) || 0}:${c.is_retake ? 1 : 0}`)
      .sort()
      .join(",");
    const gradedSig = (summary?.graded_courses || [])
      .map(
        (g) =>
          `${String(g.code || "").toUpperCase()}:${String(g.letter || "")}:${Number(g.attempts || 1)}:${g.in_ctdt === false ? 0 : 1}`
      )
      .sort()
      .join(",");
    return hashShortHex(
      [
        progCtx.program_id,
        progCtx.total_credits_required,
        progCtx.is_manual_override ? 1 : 0,
        Number(cur.earned_credits ?? 0),
        Number(cur.gpa_credits ?? 0),
        Math.round(Number(cur.total_points_4 ?? 0) * 100),
        cur.mybk_gpa_4 ?? "",
        activeSig,
        gradedSig,
        (summary?.retake_candidates || []).length,
        (summary?.d1_extra_courses || []).length,
        (state.result?.candidates || []).length,
      ].join("|")
    );
  }

  function getGpaStorageKey(summary = null) {
    const meta = state.workspaceMeta || {};
    const sum = summary || getFallbackGpaSummary();
    const progCtx = resolveGpaProgramContext(sum);
    const cur = sum?.current || {};
    const srcMode = String(meta.source_mode || meta.scan_audit?.source_mode || "").toLowerCase();
    const isDemo = Boolean(
      state.isDemoWorkspace || srcMode === "demo" || srcMode.startsWith("catalog_demo:")
    );
    const modeTag = isDemo ? "demo" : "live";
    const prog =
      String(progCtx.program_id || meta.program_id || meta.program_code || meta.program_name || "hcmut")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_|_$/g, "") || "hcmut";
    const cohort =
      String(progCtx.cohort_year ?? meta.cohort_year ?? "0")
        .trim()
        .replace(/[^0-9a-zA-Z]+/g, "") || "0";
    const term =
      String(meta.active_term || meta.dot_dk_name || meta.term || "term")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_|_$/g, "") || "term";
    const activeCodes = (sum?.active_courses || [])
      .map((c) => `${String(c.code || "").toUpperCase()}:${Number(c.credits) || 0}`)
      .sort()
      .join(",");
    const txHash = hashShortHex(
      `${Number(cur.earned_credits ?? 0)}|${Number(cur.gpa_credits ?? 0)}|${Math.round(Number(cur.total_points_4 ?? 0) * 100)}|${activeCodes}`
    );
    return `hcmut_gpa_studio_v1_${modeTag}_${prog}_${cohort}_${term}_${txHash}`;
  }

  function getFallbackGpaSummary() {
    const raw = state.result?.gpa_summary;
    if (raw && raw.current) return raw;
    const st = state.result?.standing || {};
    const g4 = Number(st.gpa_4 ?? 0);
    const hasG10 = st.gpa_10 != null && Number.isFinite(Number(st.gpa_10));
    const g10 = hasG10 ? Number(st.gpa_10) : null;
    const earned = Number(st.earned_credits ?? 0);
    const cls = classifyGpa4(g4);
    return {
      scale: GPA_DEFAULT_SCALE,
      current: {
        earned_credits: earned,
        gpa_credits: earned,
        exempt_credits: 0,
        active_credits: Number(st.active_credits ?? 0),
        active_new_credits: Number(st.active_credits ?? 0),
        active_retake_credits: 0,
        failed_gpa_credits: 0,
        total_points_4: earned * g4,
        total_points_10: g10 != null ? earned * g10 : null,
        computed_gpa_4: g4,
        computed_gpa_10: g10,
        mybk_gpa_4: st.gpa_4 ?? null,
        mybk_gpa_10: g10,
        classification: cls.label,
        next_tier_label: cls.nextLabel,
        next_tier_gpa4: cls.nextThreshold,
      },
      graded_courses: [],
      retake_candidates: [],
      active_courses: [],
      d1_extra_courses: [],
      planned_courses: [],
    };
  }

  function cloneDefaultComponents(rawComps) {
    const base =
      Array.isArray(rawComps) && rawComps.length
        ? rawComps
        : [
            { name: "BTL / Bài tập", weight: 20, score: null },
            { name: "Giữa kỳ", weight: 30, score: null },
            { name: "Cuối kỳ", weight: 50, score: null },
          ];
    return base.slice(0, 10).map((c, idx) => ({
      id: nextGpaUid("cmp"),
      name: String(c?.name ?? `Thành phần ${idx + 1}`),
      weight: Number.isFinite(Number(c?.weight)) ? Number(c.weight) : 0,
      score:
        c?.score === null || c?.score === undefined || c?.score === ""
          ? null
          : Number.isFinite(Number(c.score))
            ? Number(c.score)
            : null,
    }));
  }

  function allowedRetakeTargets(currentLetter) {
    const curRank = GPA_LETTER_RANK[String(currentLetter || "F").toUpperCase()] ?? 0;
    const opts = GPA_RETAKE_LETTERS.filter((l) => (GPA_LETTER_RANK[l] ?? 0) > curRank);
    return opts.length ? opts : ["A+"];
  }

  function defaultRetakeTarget(currentLetter) {
    const opts = allowedRetakeTargets(currentLetter);
    return opts.includes("A") ? "A" : opts[opts.length - 1];
  }

  function buildDefaultGpaState(summary) {
    const cur = summary?.current || {};
    const curG4Val = Number(cur.computed_gpa_4 ?? 0);
    const defaultTarget =
      cur.next_tier_gpa4 != null && Number.isFinite(Number(cur.next_tier_gpa4))
        ? Number(cur.next_tier_gpa4)
        : curG4Val >= 3.6 - 1e-9
          ? Math.min(4.0, Math.max(3.6, Number(curG4Val.toFixed(2))))
          : 3.2;
    const activeCourses = (summary?.active_courses || [])
      .filter((c) => !isNonGpaCourseClient(c))
      .map((c) => ({
        id: nextGpaUid("crs"),
        code: String(c.code || "").trim().toUpperCase(),
        name: String(c.name || c.code || "Môn học"),
        credits: Math.max(0, Number(c.credits) || 0),
        catalog: String(c.catalog || ""),
        source: c.source || "active",
        is_custom: false,
        is_user_added: false,
        is_retake: Boolean(c.is_retake),
        prior_gpa4: c.prior_gpa4 != null ? Number(c.prior_gpa4) : null,
        prior_score: c.prior_score != null ? Number(c.prior_score) : null,
        included: true,
        targetLetter: "B+",
        manualScore: null,
        components: cloneDefaultComponents(c.default_components),
      }));
    const retakeSelections = {};
    for (const cand of summary?.retake_candidates || []) {
      const code = String(cand.code || "").trim().toUpperCase();
      if (!code) continue;
      retakeSelections[code] = {
        selected: false,
        targetLetter: defaultRetakeTarget(cand.current_letter),
      };
    }
    return {
      calcMode: "components",
      compactCards: false,
      targetCumGpa4: Math.max(0, Math.min(4, defaultTarget)),
      activeCourses,
      retakeSelections,
      showBRetakes: false,
    };
  }

  function saveGpaStateToStorage() {
    if (!state.gpa.initializedKey) return;
    try {
      const payload = {
        calcMode: state.gpa.calcMode,
        compactCards: Boolean(state.gpa.compactCards),
        targetCumGpa4: state.gpa.targetCumGpa4,
        showBRetakes: state.gpa.showBRetakes,
        retakeSelections: state.gpa.retakeSelections,
        activeCourses: state.gpa.activeCourses.map((c) => ({
          code: c.code,
          name: c.name,
          credits: c.credits,
          catalog: c.catalog,
          source: c.source,
          is_custom: c.is_custom,
          is_user_added: c.is_user_added,
          is_retake: c.is_retake,
          prior_gpa4: c.prior_gpa4,
          prior_score: c.prior_score,
          included: c.included,
          targetLetter: c.targetLetter,
          manualScore: c.manualScore,
          components: c.components.map((cm) => ({
            name: cm.name,
            weight: cm.weight,
            score: cm.score,
          })),
        })),
      };
      localStorage.setItem(state.gpa.initializedKey, JSON.stringify(payload));
    } catch {
      // Ignore storage quota/privacy errors.
    }
  }

  function initGpaStateForWorkspace(storageKey, summary, ignoreStorage = false) {
    const def = buildDefaultGpaState(summary);
    let restored = null;
    if (!ignoreStorage) {
      try {
        const raw = localStorage.getItem(storageKey);
        if (raw) restored = JSON.parse(raw);
      } catch {
        restored = null;
      }
    }

    if (restored && typeof restored === "object") {
      if (restored.calcMode === "manual" || restored.calcMode === "components") {
        def.calcMode = restored.calcMode;
      }
      if (typeof restored.compactCards === "boolean") {
        def.compactCards = restored.compactCards;
      }
      if (Number.isFinite(Number(restored.targetCumGpa4))) {
        def.targetCumGpa4 = Math.max(0, Math.min(4, Number(restored.targetCumGpa4)));
      }
      if (typeof restored.showBRetakes === "boolean") {
        def.showBRetakes = restored.showBRetakes;
      }
      if (restored.retakeSelections && typeof restored.retakeSelections === "object") {
        for (const [code, sel] of Object.entries(restored.retakeSelections)) {
          if (def.retakeSelections[code] && sel && typeof sel === "object") {
            const cand = (summary?.retake_candidates || []).find(
              (r) => String(r.code || "").toUpperCase() === code
            );
            const allowed = cand ? allowedRetakeTargets(cand.current_letter) : GPA_RETAKE_LETTERS;
            const tgt = allowed.includes(sel.targetLetter)
              ? sel.targetLetter
              : def.retakeSelections[code].targetLetter;
            def.retakeSelections[code] = {
              selected: Boolean(sel.selected),
              targetLetter: tgt,
            };
          }
        }
      }
      if (Array.isArray(restored.activeCourses)) {
        const validRestored = restored.activeCourses
          .filter((c) => c && typeof c === "object" && Array.isArray(c.components) && c.components.length >= 1)
          .map((c) => ({
            id: nextGpaUid("crs"),
            code: String(c.code || "").trim().toUpperCase(),
            name: String(c.name || c.code || "Môn tùy chỉnh"),
            credits: Math.max(0, Number(c.credits) || 0),
            catalog: String(c.catalog || ""),
            source: String(c.source || "active"),
            is_custom: Boolean(c.is_custom),
            is_user_added: Boolean(c.is_user_added),
            is_retake: Boolean(c.is_retake),
            prior_gpa4: c.prior_gpa4 != null && Number.isFinite(Number(c.prior_gpa4)) ? Number(c.prior_gpa4) : null,
            prior_score: c.prior_score != null && Number.isFinite(Number(c.prior_score)) ? Number(c.prior_score) : null,
            included: c.included !== false,
            targetLetter: GPA_TARGET_LETTERS.includes(c.targetLetter) ? c.targetLetter : "B+",
            manualScore:
              c.manualScore !== null && c.manualScore !== undefined && c.manualScore !== "" && Number.isFinite(Number(c.manualScore))
                ? Number(c.manualScore)
                : null,
            components: cloneDefaultComponents(c.components),
          }));

        // Reconcile restored edits onto fresh backend active_courses without discarding newly scanned courses
        const restoredByCode = new Map();
        const extraRestored = [];
        for (const rc of validRestored) {
          if (rc.code && !rc.is_custom && !restoredByCode.has(rc.code)) {
            restoredByCode.set(rc.code, rc);
          } else {
            extraRestored.push(rc);
          }
        }
        const merged = [];
        const usedCodes = new Set();
        for (const fresh of def.activeCourses) {
          const prev = fresh.code ? restoredByCode.get(fresh.code) : null;
          if (prev) {
            merged.push({
              ...fresh,
              included: prev.included,
              targetLetter: prev.targetLetter,
              manualScore: prev.manualScore,
              components: prev.components,
            });
          } else {
            merged.push(fresh);
          }
          if (fresh.code) usedCodes.add(fresh.code);
        }
        for (const rc of validRestored) {
          if (rc.is_custom) {
            merged.push(rc);
          } else if (rc.is_user_added && rc.code && !usedCodes.has(rc.code) && rc.credits > 0) {
            merged.push(rc);
            usedCodes.add(rc.code);
          }
        }
        def.activeCourses = merged;
      }
    }

    state.gpa.initializedKey = storageKey;
    state.gpa.dataFingerprint = computeGpaDataFingerprint(summary);
    state.gpa.calcMode = def.calcMode;
    state.gpa.compactCards = Boolean(def.compactCards);
    if (state.gpa.expandedCardIds instanceof Set) {
      state.gpa.expandedCardIds.clear();
    } else {
      state.gpa.expandedCardIds = new Set();
    }
    state.gpa.targetCumGpa4 = def.targetCumGpa4;
    state.gpa.activeCourses = def.activeCourses;
    state.gpa.retakeSelections = def.retakeSelections;
    state.gpa.showBRetakes = def.showBRetakes;
  }

  function evaluateGpaCourse(course) {
    const comps = course.components || [];
    let weightSum = 0;
    let earnedWeighted = 0;
    let blankWeight = 0;
    const blankComps = [];
    let hasInvalidScore = false;

    for (const cm of comps) {
      const w = Number.isFinite(Number(cm.weight)) ? Math.max(0, Number(cm.weight)) : 0;
      weightSum += w;
      const isBlank = cm.score === null || cm.score === undefined || cm.score === "";
      if (isBlank) {
        if (w > 0) {
          blankWeight += w;
          blankComps.push({ name: cm.name || "Thành phần", weight: w });
        }
      } else {
        const sc = Number(cm.score);
        if (!Number.isFinite(sc) || sc < 0 || sc > 10) {
          hasInvalidScore = true;
        } else {
          earnedWeighted += sc * (w / 100);
        }
      }
    }

    const roundedWeightSum = Math.round(weightSum * 100) / 100;

    // 1. Direct manual 10-point score takes immediate precedence in both modes
    const hasManual =
      course.manualScore !== null && course.manualScore !== undefined && course.manualScore !== "";
    if (hasManual) {
      const sc = Number(course.manualScore);
      if (!Number.isFinite(sc) || sc < 0 || sc > 10) {
        return {
          status: "invalid_manual",
          isManual: true,
          isCompleted: false,
          weightSum: roundedWeightSum,
        };
      }
      const final10 = roundHalfUp1(sc);
      const grade = scoreToHcmutGrade(final10);
      return {
        status: "manual",
        isManual: true,
        isCompleted: true,
        weightSum: roundedWeightSum,
        rawManual: sc,
        final10,
        letter: grade.letter,
        gpa4: grade.gpa4,
        label: grade.label,
      };
    }

    // 2. Manual mode with blank manualScore: cleanly use selected letter grade without weight warnings
    if (state.gpa.calcMode === "manual") {
      return {
        status: "manual_blank",
        isManual: true,
        isCompleted: false,
        weightSum: roundedWeightSum,
      };
    }

    // 3. Weighted component mode
    const weightOk = Math.abs(roundedWeightSum - 100) <= 0.01;

    if (!weightOk) {
      return {
        status: "weight_mismatch",
        weightSum: roundedWeightSum,
        isCompleted: false,
      };
    }

    if (hasInvalidScore) {
      return {
        status: "invalid_score",
        weightSum: roundedWeightSum,
        isCompleted: false,
      };
    }

    if (blankComps.length === 0) {
      const final10 = roundHalfUp1(earnedWeighted);
      const grade = scoreToHcmutGrade(final10);
      return {
        status: "completed",
        weightSum: roundedWeightSum,
        isCompleted: true,
        final10,
        letter: grade.letter,
        gpa4: grade.gpa4,
        label: grade.label,
      };
    }

    const remFrac = blankWeight / 100;
    const maxRaw = earnedWeighted + 10.0 * remFrac;
    const maxFinal10 = roundHalfUp1(maxRaw);
    const maxGrade = scoreToHcmutGrade(maxFinal10);

    const calcForLetter = (letter) => {
      const cutoff = GPA_CUTOFFS[letter] ?? 7.0;
      if (roundHalfUp1(earnedWeighted) >= cutoff - 1e-9) {
        return { kind: "guaranteed", required: 0, tone: "emerald" };
      }
      const rawTarget = cutoff > 0 ? Math.max(0, cutoff - 0.05) : 0;
      const rawReq = (rawTarget - earnedWeighted) / remFrac;
      if (maxFinal10 < cutoff - 1e-9) {
        return {
          kind: "impossible",
          required: rawReq,
          maxFinal10,
          maxLetter: maxGrade.letter,
          tone: "rose",
        };
      }
      let req = Math.max(0, Math.min(10.0, Math.ceil((rawReq - 1e-9) * 10) / 10));
      if (roundHalfUp1(earnedWeighted + req * remFrac) < cutoff - 1e-9 && req < 10.0) {
        req = Math.min(10.0, Math.round((req + 0.1) * 10) / 10);
      }
      const tone = req <= 7.0 ? "emerald" : req <= 8.5 ? "blue" : "amber";
      return { kind: "needed", required: req, tone };
    };

    return {
      status: "pending",
      weightSum: roundedWeightSum,
      isCompleted: false,
      earnedWeighted,
      blankComps,
      blankWeight: Math.round(blankWeight * 100) / 100,
      maxFinal10,
      maxLetter: maxGrade.letter,
      targetOutcome: calcForLetter(course.targetLetter || "B+"),
      calcForLetter,
    };
  }

  function solveRequiredTermAvgGpa4(fixedPts4, crTotal, targetCum, pendingItems) {
    let pendingCredits = 0;
    for (const item of pendingItems || []) {
      pendingCredits += Number(item?.credits || 0);
    }
    if (pendingCredits <= 0 || crTotal <= 0) {
      const maxRaw = crTotal > 0 ? fixedPts4 / crTotal : 0.0;
      const status = maxRaw >= targetCum - 1e-9 ? "already_met" : "impossible";
      return { required: null, maxAchievable: maxRaw, status };
    }

    let maxPts4 = fixedPts4;
    for (const item of pendingItems) {
      maxPts4 += item.credits * Math.max(0.0, 4.0 - item.floor);
    }
    const maxAchievable = maxPts4 / crTotal;
    const targetPts4 = targetCum * crTotal;
    if (targetPts4 <= fixedPts4 + 1e-9) {
      return { required: 0.0, maxAchievable, status: "already_met" };
    }

    const sorted = [...pendingItems].sort((a, b) => a.floor - b.floor);
    let curX = sorted[0].floor;
    let curPts = fixedPts4;
    let slope = 0;
    let reqRaw = null;
    let idx = 0;
    const nItems = sorted.length;
    while (idx < nItems) {
      const xK = sorted[idx].floor;
      if (xK > curX && slope > 0) {
        const nextPts = curPts + slope * (xK - curX);
        if (targetPts4 <= nextPts + 1e-9) {
          reqRaw = curX + (targetPts4 - curPts) / slope;
          break;
        }
        curPts = nextPts;
      }
      curX = xK;
      while (idx < nItems && sorted[idx].floor <= xK + 1e-12) {
        slope += sorted[idx].credits;
        idx += 1;
      }
    }
    if (reqRaw === null) {
      reqRaw = curX + (targetPts4 - curPts) / slope;
    }

    if (reqRaw <= 1e-9) {
      return { required: 0.0, maxAchievable, status: "already_met" };
    }
    if (reqRaw <= 4.0 + 1e-9) {
      return { required: reqRaw, maxAchievable, status: "feasible" };
    }
    return { required: reqRaw, maxAchievable, status: "impossible" };
  }

  function computeGpaProjection() {
    const summary = getFallbackGpaSummary();
    const cur = summary.current || {};
    const progCtx =
      typeof resolveGpaProgramContext === "function"
        ? resolveGpaProgramContext(summary)
        : summary?.program_context || { total_credits_required: 0 };
    const recon =
      typeof resolveGpaCreditReconciliation === "function"
        ? resolveGpaCreditReconciliation(summary, progCtx)
        : summary?.credit_reconciliation || {
            total_required: Number(progCtx.total_credits_required || 0),
            failed_gpa_credits: Number(cur.failed_gpa_credits || 0),
            remaining_to_graduate_now: 0,
          };
    const baseGpaCredits = Number(cur.gpa_credits ?? 0);
    const basePoints4 = Number(cur.total_points_4 ?? 0);
    const hasBasePoints10 = cur.total_points_10 != null && Number.isFinite(Number(cur.total_points_10));
    const basePoints10 = hasBasePoints10 ? Number(cur.total_points_10) : null;
    const curGpa4 =
      cur.computed_gpa_4 != null && Number.isFinite(Number(cur.computed_gpa_4))
        ? Number(cur.computed_gpa_4)
        : baseGpaCredits > 0
          ? basePoints4 / baseGpaCredits
          : 0;
    const curGpa10 =
      cur.computed_gpa_10 != null && Number.isFinite(Number(cur.computed_gpa_10))
        ? Number(cur.computed_gpa_10)
        : baseGpaCredits > 0 && basePoints10 != null
          ? basePoints10 / baseGpaCredits
          : null;

    const gradedByCode = new Map();
    for (const gc of summary.graded_courses || []) {
      const code = String(gc.code || "").trim().toUpperCase();
      if (code) gradedByCode.set(code, gc);
    }

    let addedGpaCredits = 0;
    let deltaPoints4 = 0;
    let deltaPoints10 = 0;

    let fixedAddedCredits = 0;
    let fixedDeltaPts4 = 0;
    let pendingNewCredits = 0;
    let pendingTotalCredits = 0;
    const pendingItems = [];

    let activeIncludedCount = 0;
    let activeIncludedCredits = 0;
    let activeFailedRetakeCredits = 0;
    let pendingActiveCount = 0;
    let termCredits = 0;
    let termPoints4 = 0;
    let termPoints10 = 0;
    let termCompletedCount = 0;
    const activeCodeSet = new Set();

    for (const course of state.gpa.activeCourses) {
      if (!course.included) continue;
      const tc = Math.max(0, Number(course.credits) || 0);
      if (tc <= 0) continue;
      activeIncludedCount += 1;
      activeIncludedCredits += tc;
      const code = String(course.code || "").trim().toUpperCase();
      if (code) activeCodeSet.add(code);

      const ev = evaluateGpaCourse(course);
      const gradedRec = code ? gradedByCode.get(code) : null;
      const isPriorCounted =
        (course.is_retake && course.prior_gpa4 != null) ||
        Boolean(gradedRec && gradedRec.counted_in_gpa);
      const priorGpa4 =
        course.prior_gpa4 != null
          ? Number(course.prior_gpa4)
          : gradedRec?.gpa4 != null
            ? Number(gradedRec.gpa4)
            : 0;
      const priorScore10 =
        course.prior_score != null
          ? Number(course.prior_score)
          : gradedRec?.score != null
            ? Number(gradedRec.score)
            : 0;
      const isPriorFailed =
        isPriorCounted &&
        (String(gradedRec?.letter || "").toUpperCase() === "F" || priorGpa4 <= 1e-9);

      const courseGpa4 = ev.isCompleted
        ? ev.gpa4
        : GPA_LETTER_4[course.targetLetter] ?? 3.5;
      const courseScore10 = ev.isCompleted
        ? ev.final10
        : GPA_LETTER_REP10[course.targetLetter] ?? 8.2;

      termCredits += tc;
      termPoints4 += tc * courseGpa4;
      termPoints10 += tc * courseScore10;
      if (ev.isCompleted) termCompletedCount += 1;

      if (isPriorCounted) {
        if (isPriorFailed) activeFailedRetakeCredits += tc;
        const d4 = tc * Math.max(0, courseGpa4 - priorGpa4);
        const d10 = tc * Math.max(0, courseScore10 - priorScore10);
        deltaPoints4 += d4;
        deltaPoints10 += d10;
        if (ev.isCompleted) {
          fixedDeltaPts4 += d4;
        } else {
          pendingActiveCount += 1;
          pendingTotalCredits += tc;
          pendingItems.push({ credits: tc, floor: Math.max(0, Math.min(4, priorGpa4)) });
        }
      } else {
        addedGpaCredits += tc;
        deltaPoints4 += tc * courseGpa4;
        deltaPoints10 += tc * courseScore10;
        if (ev.isCompleted) {
          fixedAddedCredits += tc;
          fixedDeltaPts4 += tc * courseGpa4;
        } else {
          pendingActiveCount += 1;
          pendingNewCredits += tc;
          pendingTotalCredits += tc;
          pendingItems.push({ credits: tc, floor: 0 });
        }
      }
    }

    let selectedRetakeCount = 0;
    let selectedFailedRetakeCredits = 0;
    let retakeDeltaPts4 = 0;
    let retakeDeltaPts10 = 0;
    for (const cand of summary.retake_candidates || []) {
      const code = String(cand.code || "").trim().toUpperCase();
      if (!code) continue;
      const sel = state.gpa.retakeSelections[code];
      if (!sel?.selected) continue;
      if (activeCodeSet.has(code)) continue;
      selectedRetakeCount += 1;
      const tc = Math.max(0, Number(cand.credits) || 0);
      if (String(cand.current_letter || "").toUpperCase() === "F") {
        selectedFailedRetakeCredits += tc;
      }
      const tgt = sel.targetLetter || defaultRetakeTarget(cand.current_letter);
      const proj = cand.projections?.[tgt];
      const tgtGpa4 = proj?.gpa4 != null ? Number(proj.gpa4) : GPA_LETTER_4[tgt] ?? 4.0;
      const tgtScore10 = proj?.score10 != null ? Number(proj.score10) : GPA_LETTER_REP10[tgt] ?? 8.8;
      const curG4 = Number(cand.current_gpa4 ?? 0);
      const curS10 = Number(cand.current_score ?? 0);
      const d4 = tc * Math.max(0, tgtGpa4 - curG4);
      const d10 = tc * Math.max(0, tgtScore10 - curS10);
      retakeDeltaPts4 += d4;
      retakeDeltaPts10 += d10;
    }

    deltaPoints4 += retakeDeltaPts4;
    deltaPoints10 += retakeDeltaPts10;
    fixedDeltaPts4 += retakeDeltaPts4;

    const projGpaCredits = baseGpaCredits + addedGpaCredits;
    const projPoints4 = basePoints4 + deltaPoints4;
    const projPoints10 = basePoints10 != null ? basePoints10 + deltaPoints10 : null;
    const projGpa4 = projGpaCredits > 0 ? projPoints4 / projGpaCredits : curGpa4;
    const projGpa10 =
      projGpaCredits > 0 && projPoints10 != null
        ? projPoints10 / projGpaCredits
        : curGpa10;
    const deltaGpa4 = projGpa4 - curGpa4;
    const retakeOnlyDelta4 = projGpaCredits > 0 ? retakeDeltaPts4 / projGpaCredits : 0;

    const targetCum = Math.max(0, Math.min(4, Number(state.gpa.targetCumGpa4) || 0));
    const totalCreditsWithPending = baseGpaCredits + fixedAddedCredits + pendingNewCredits;
    const fixedPts4 = basePoints4 + fixedDeltaPts4;
    const rev = solveRequiredTermAvgGpa4(fixedPts4, totalCreditsWithPending, targetCum, pendingItems);
    const requiredTermAvg = rev.required;
    const maxPossibleGpa4 = totalCreditsWithPending > 0 ? rev.maxAchievable : projGpa4;
    const targetStatus = rev.status;

    // Horizon 2: Graduation target over remaining CTĐT credits
    // Parity with gpa_engine.py: failed_gpa_credits (F) are already in baseGpaCredits with 0 pts,
    // so passing them fills remaining TCTL without increasing the final graduation GPA denominator.
    const gh = summary.graduation_horizon || null;
    const failedGpaCredits = Math.max(
      0,
      Number(recon.failed_gpa_credits ?? cur.failed_gpa_credits ?? 0)
    );
    const studioFailedRetakeCredits = Math.min(
      failedGpaCredits,
      activeFailedRetakeCredits + selectedFailedRetakeCredits
    );
    const baseRemBeforeActive =
      gh?.remaining_gpa_credits_now != null && Number.isFinite(Number(gh.remaining_gpa_credits_now))
        ? Math.max(0, Number(gh.remaining_gpa_credits_now))
        : recon.total_required > 0
          ? Math.max(0, recon.remaining_to_graduate_now)
          : 0;
    const hasGradHorizon = recon.total_required > 0 || baseRemBeforeActive > 0;
    const gradFutureCredits = hasGradHorizon
      ? Math.max(0, baseRemBeforeActive - addedGpaCredits - studioFailedRetakeCredits)
      : 0;
    const unretakenFailedFuture = Math.max(0, failedGpaCredits - studioFailedRetakeCredits);
    const futureNewGpaDenom = Math.max(0, gradFutureCredits - unretakenFailedFuture);
    const gradPendingItems = [
      ...pendingItems,
      ...(gradFutureCredits > 0 ? [{ credits: gradFutureCredits, floor: 0 }] : []),
    ];
    const gradAllRemainingCredits = pendingTotalCredits + gradFutureCredits;
    const gradTotalCredits = totalCreditsWithPending + futureNewGpaDenom;
    const gradRev =
      hasGradHorizon && gradAllRemainingCredits > 0
        ? solveRequiredTermAvgGpa4(fixedPts4, gradTotalCredits, targetCum, gradPendingItems)
        : null;
    const gradAfterActiveDenom = projGpaCredits + futureNewGpaDenom;
    const gradAfterActiveRequired =
      hasGradHorizon && gradFutureCredits > 0
        ? (targetCum * gradAfterActiveDenom - projPoints4) / gradFutureCredits
        : null;
    const gradAfterActiveMax =
      hasGradHorizon && gradFutureCredits > 0 && gradAfterActiveDenom > 0
        ? Math.min(4.0, (projPoints4 + gradFutureCredits * 4.0) / gradAfterActiveDenom)
        : projGpa4;

    const termGpa4 = termCredits > 0 ? termPoints4 / termCredits : null;
    const termGpa10 = termCredits > 0 ? termPoints10 / termCredits : null;
    const termClass = termGpa4 != null ? classifyGpa4(termGpa4) : null;

    const curClass = classifyGpa4(curGpa4);
    const projClass = classifyGpa4(projGpa4);
    const rankUp =
      projClass.rank > curClass.rank
        ? `${cur.classification || curClass.label} → ${projClass.label}`
        : null;

    return {
      summary,
      cur,
      progCtx,
      recon,
      curGpa4,
      curGpa10,
      baseGpaCredits,
      termGpa4,
      termGpa10,
      termCredits,
      termCompletedCount,
      termClass,
      projGpaCredits,
      projPoints4,
      projGpa4,
      projGpa10,
      deltaGpa4,
      curClass,
      projClass,
      rankUp,
      activeIncludedCount,
      activeIncludedCredits,
      pendingActiveCount,
      pendingTotalCredits,
      selectedRetakeCount,
      retakeOnlyDelta4,
      targetCum,
      fixedPts4,
      targetStatus,
      requiredTermAvg,
      maxPossibleGpa4,
      hasGradHorizon,
      gradFutureCredits,
      gradAllRemainingCredits,
      gradRev,
      gradAfterActiveRequired,
      gradAfterActiveMax,
      activeCodeSet,
    };
  }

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
    const curGpa4 = ev.isCompleted ? ev.gpa4 : (GPA_LETTER_4[rawLetter] ?? 3.5);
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
    const nextGpa4 = GPA_LETTER_4[nextLetter] ?? 4.0;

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

    if (ev.isCompleted && ev.letter) {
      course.targetLetter = ev.letter;
      if (targetSel && document.activeElement !== targetSel) {
        targetSel.value = ev.letter;
      }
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
      curBar.style.clipPath = `inset(0 ${curRight.toFixed(2)}% 0 0 round 9999px)`;
    }
    if (projBar) {
      const isGain = p.deltaGpa4 > 0.005;
      const isDrop = p.deltaGpa4 < -0.005;
      const leftPct = Math.min(curPct, projPct);
      const rightPct = Math.max(0, 100 - Math.max(curPct, projPct));
      projBar.style.clipPath = `inset(0 ${rightPct.toFixed(2)}% 0 ${leftPct.toFixed(2)}% round 9999px)`;
      projBar.classList.toggle("is-gain", isGain);
      projBar.classList.toggle("is-drop", isDrop);
    }
    if (curDot) {
      curDot.style.left = `${curPct.toFixed(2)}%`;
      curDot.title = `GPA hiện tại: ${p.curGpa4.toFixed(2)} / 4.0`;
    }
    if (projDot) {
      const isGain = p.deltaGpa4 > 0.005;
      const isDrop = p.deltaGpa4 < -0.005;
      projDot.style.left = `${projPct.toFixed(2)}%`;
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

  function updateGpaSummaryInPlace() {
    if (!$("viewGpa")) return;
    const p = computeGpaProjection();
    const cur = p.cur;
    const curClassLabel = cur.classification || p.curClass.label;

    // Ledger Col 1: Current GPA
    if ($("gpaCur4")) animateNumberTick($("gpaCur4"), p.curGpa4, (v) => v.toFixed(2));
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
      if (hasTermGpa) {
        animateNumberTick($("gpaTerm4"), p.termGpa4, (v) => v.toFixed(2));
      } else {
        $("gpaTerm4").textContent = "--";
      }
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
    if ($("gpaProj4")) animateNumberTick($("gpaProj4"), p.projGpa4, (v) => v.toFixed(2));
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

  function renderGpaActiveCoursesList() {
    const container = $("gpaActiveList");
    if (!container) return;
    const courses = state.gpa.activeCourses;

    if (!courses.length) {
      container.innerHTML = `<div class="empty-state">Chưa có môn đang học. Chọn môn ở trên hoặc bấm <strong>+ Tùy chỉnh</strong>.</div>`;
      return;
    }

    const p = computeGpaProjection();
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
    const tgt4 = GPA_LETTER_4[targetLetter] ?? 4.0;
    const cur4 = Number(cand.current_gpa4 ?? 0);
    const d = baseGpaCredits > 0 ? (tc * Math.max(0, tgt4 - cur4)) / baseGpaCredits : 0;
    const nextGpa = curGpa4 + d;
    return {
      text: `+${d.toFixed(2)}`,
      title: `GPA tích lũy tăng +${d.toFixed(2)} lên ${nextGpa.toFixed(2)} / 4.0`,
    };
  }

  function renderGpaRetakesList() {
    const container = $("gpaRetakeList");
    if (!container) return;
    const p = computeGpaProjection();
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
        const detailTip = [
          cand.priority_label || "",
          cand.catalog ? `Khối ${cand.catalog}` : "",
          cand.workload != null ? `Độ nặng ${cand.workload}/5` : "",
          cand.open_in_term ? `Đang mở lớp ${termTag}` : "",
          impact.title || "",
        ]
          .filter(Boolean)
          .join(" · ");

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
          trackEl.classList.toggle("has-earned", hasEarned);
          trackEl.classList.toggle("has-active", hasActive);
        }
        if (earnedEl) {
          earnedEl.style.width = `${earnedPct.toFixed(1)}%`;
          earnedEl.classList.toggle("is-empty", !hasEarned);
        }
        if (activeEl) {
          activeEl.style.width = `${activePct.toFixed(1)}%`;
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
      state.gpa.programPickerMajorKey = filtered[0].majorKey;
    }
    majSel.disabled = false;
    majSel.innerHTML = filtered
      .map(
        (e) =>
          `<option value="${escapeHtml(e.majorKey)}">${escapeHtml(e.majorName)}${
            state.gpa.programPickerFacultyId === "ALL" && e.facultyName ? ` — ${escapeHtml(e.facultyName)}` : ""
          }</option>`
      )
      .join("");
    majSel.value = state.gpa.programPickerMajorKey;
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

  function classifyGpaAuditItem(item) {
    const rawStatus = String(item?.gpa_status || "").toLowerCase();
    const letter = String(item?.letter || "").trim().toUpperCase();
    const inCtdt = item?.in_ctdt !== false;
    const counted = Boolean(item?.counted_in_gpa);
    const attempts = Math.max(1, Number(item?.attempts) || 1);
    const retakeTc = Math.max(0, Number(item?.retake_credits) || 0);

    let status = rawStatus;
    if (!status) {
      if (letter === "MT" || letter === "DT") status = "exempt";
      else if (letter === "F" && counted) status = "failed_in_gpa";
      else if (!counted) status = "non_gpa";
      else if (!inCtdt) status = "outside_ctdt";
      else status = "counted";
    }

    const isCounted = counted || status === "counted" || status === "failed_in_gpa";
    const isExemptOrNonGpa = status === "exempt" || status === "non_gpa" || (!counted && status !== "outside_ctdt");
    const isOutside = !inCtdt || status === "outside_ctdt";
    const isFailedOrRetake = letter === "F" || status === "failed_in_gpa" || attempts > 1 || retakeTc > 0;

    return { status, letter, inCtdt, counted, attempts, isCounted, isExemptOrNonGpa, isOutside, isFailedOrRetake };
  }

  function renderGpaAuditTable() {
    const detailsEl = $("gpaAuditDetails");
    const tbody = $("gpaAuditTableBody");
    if (!detailsEl || !tbody) return;
    const summary = getFallbackGpaSummary();
    const graded = Array.isArray(summary.graded_courses) ? summary.graded_courses : [];

    const enriched = graded.map((item) => ({ item, meta: classifyGpaAuditItem(item) }));
    const counts = {
      all: enriched.length,
      counted: enriched.filter((e) => e.meta.isCounted).length,
      exempt_non_gpa: enriched.filter((e) => e.meta.isExemptOrNonGpa).length,
      outside_ctdt: enriched.filter((e) => e.meta.isOutside).length,
      failed_retake: enriched.filter((e) => e.meta.isFailedOrRetake).length,
    };

    if ($("gpaAuditSummaryTitle")) {
      $("gpaAuditSummaryTitle").textContent = `Đối chiếu bảng điểm & tín chỉ (${counts.all} môn)`;
    }
    if ($("gpaAuditSummaryMeta")) {
      const metaParts = [`${counts.counted} tính GPA`];
      if (counts.exempt_non_gpa > 0) metaParts.push(`${counts.exempt_non_gpa} miễn/0 TC`);
      if (counts.outside_ctdt > 0) metaParts.push(`${counts.outside_ctdt} ngoài CTĐT`);
      if (counts.failed_retake > 0) metaParts.push(`${counts.failed_retake} F/học lại`);
      $("gpaAuditSummaryMeta").textContent = counts.all > 0 ? metaParts.join(" · ") : "Chưa có dữ liệu bảng điểm";
    }

    const filterLabels = {
      all: "Tất cả",
      counted: "Tính GPA",
      exempt_non_gpa: "Miễn / Không tính GPA",
      outside_ctdt: "Ngoài CTĐT",
      failed_retake: "Điểm F / Học lại",
    };
    const activeFilter = state.gpa.auditFilter || "all";
    document.querySelectorAll("#gpaAuditFilters [data-gpa-audit-filter]").forEach((btn) => {
      const fk = btn.dataset.gpaAuditFilter;
      const on = fk === activeFilter;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
      btn.textContent = `${filterLabels[fk] || fk} (${counts[fk] ?? 0})`;
    });

    const filtered = enriched.filter(({ meta }) => {
      if (activeFilter === "counted") return meta.isCounted;
      if (activeFilter === "exempt_non_gpa") return meta.isExemptOrNonGpa;
      if (activeFilter === "outside_ctdt") return meta.isOutside;
      if (activeFilter === "failed_retake") return meta.isFailedOrRetake;
      return true;
    });

    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted gpa-audit-empty">Không có môn nào khớp bộ lọc này.</td></tr>`;
      return;
    }

    const statusBadge = (meta) => {
      if (meta.status === "exempt") return `<span class="gpa-audit-tag is-neutral">Miễn (${escapeHtml(meta.letter || "MT")})</span>`;
      if (meta.status === "non_gpa") return `<span class="gpa-audit-tag is-neutral">Không tính GPA</span>`;
      if (meta.status === "failed_in_gpa") return `<span class="gpa-audit-tag is-rose">Chưa đạt · Tính GPA</span>`;
      if (meta.status === "outside_ctdt") {
        return meta.counted
          ? `<span class="gpa-audit-tag is-amber">Ngoài CTĐT · Tính GPA</span>`
          : `<span class="gpa-audit-tag is-amber">Ngoài CTĐT</span>`;
      }
      return `<span class="gpa-audit-tag is-emerald">Tính GPA</span>`;
    };

    tbody.innerHTML = filtered
      .map(({ item, meta }) => {
        const code = String(item.code || "").trim().toUpperCase();
        const name = String(item.name || code || "Môn học").trim();
        const credits = Math.max(0, Number(item.credits) || 0);
        const letter = meta.letter || "--";
        const gpa4Str =
          item.gpa4 != null && Number.isFinite(Number(item.gpa4))
            ? Number(item.gpa4).toFixed(1)
            : "--";
        const scoreStr =
          item.score != null && Number.isFinite(Number(item.score))
            ? Number(item.score).toFixed(1)
            : "";
        const gradeTone =
          letter === "F"
            ? "is-rose"
            : ["A+", "A", "B+"].includes(letter)
              ? "is-emerald"
              : ["D", "D+", "C"].includes(letter)
                ? "is-amber"
                : "is-neutral";
        const blockTxt = String(item.block_label || item.catalog || "").trim();
        const blockHtml = blockTxt
          ? `<span class="gpa-audit-block">${escapeHtml(blockTxt)}</span>`
          : !meta.inCtdt
            ? `<span class="gpa-audit-block is-muted">Ngoài CTĐT</span>`
            : "";
        const extraOutsideBadge =
          !meta.inCtdt && meta.status !== "outside_ctdt"
            ? `<span class="gpa-audit-tag is-amber">Ngoài CTĐT</span>`
            : "";
        const attemptsHtml =
          meta.attempts > 1
            ? `<span class="pill pill-amber num">${meta.attempts} lần</span>`
            : `<span class="num muted">1</span>`;

        return `
          <tr>
            <td class="mono"><strong>${escapeHtml(code)}</strong></td>
            <td class="gpa-audit-name-cell">${escapeHtml(name)}</td>
            <td class="num">${credits}</td>
            <td class="num">
              <span class="gpa-audit-grade ${gradeTone}">${escapeHtml(letter)}</span>
              <span class="muted">${escapeHtml(gpa4Str)}${scoreStr ? ` (${escapeHtml(scoreStr)})` : ""}</span>
            </td>
            <td>
              <div class="gpa-audit-status-cell">
                ${blockHtml}
                ${statusBadge(meta)}
                ${extraOutsideBadge}
              </div>
            </td>
            <td class="num">${attemptsHtml}</td>
          </tr>`;
      })
      .join("");
  }

  function importSelectedPlanCoursesToGpa() {
    const summary = getFallbackGpaSummary();
    const plan = getPlanByRankOrVariant(state.selectedRank);
    const existingCodes = new Set(
      state.gpa.activeCourses.map((c) => String(c.code || "").trim().toUpperCase()).filter(Boolean)
    );
    const gradedByCode = new Map();
    for (const g of summary.graded_courses || []) {
      const c = String(g.code || "").trim().toUpperCase();
      if (c) gradedByCode.set(c, g);
    }
    const retakeByCode = new Map();
    for (const r of summary.retake_candidates || []) {
      const c = String(r.code || "").trim().toUpperCase();
      if (c) retakeByCode.set(c, r);
    }

    const rawList = [];
    let sourceLabel = "phương án Xếp lịch";
    if (plan) {
      sourceLabel = `Phương án #${plan.rank}`;
      const steps = Array.isArray(plan.steps) ? plan.steps : [];
      if (steps.length) {
        for (const st of steps) {
          if (!st || String(st.action || "").trim().toUpperCase() === "HỦY MÔN Đ1") continue;
          rawList.push(st);
        }
      } else if (Array.isArray(plan.added_courses) && plan.added_courses.length) {
        for (const c of plan.added_courses) rawList.push(c);
      }
    }
    if (!rawList.length && Array.isArray(summary.planned_courses)) {
      for (const c of summary.planned_courses) rawList.push(c);
    }

    if (!rawList.length) {
      showToast("Chưa có phương án xếp lịch để nhập môn vào bảng tính GPA.", "warn");
      return;
    }

    let addedCount = 0;
    let skippedNonGpa = 0;
    for (const src of rawList) {
      const code = String(src.code || "").trim().toUpperCase();
      if (!code || existingCodes.has(code)) continue;
      if (isNonGpaCourseClient(src)) {
        skippedNonGpa += 1;
        continue;
      }
      const credits = Number(src.credits);
      if (!Number.isFinite(credits) || credits <= 0) {
        skippedNonGpa += 1;
        continue;
      }
      const gradedMatch = gradedByCode.get(code);
      const retakeMatch = retakeByCode.get(code);
      const isRetake = Boolean(
        src.is_retake || retakeMatch || (gradedMatch && gradedMatch.counted_in_gpa)
      );
      const priorGpa4 =
        src.prior_gpa4 != null
          ? Number(src.prior_gpa4)
          : retakeMatch?.current_gpa4 != null
            ? Number(retakeMatch.current_gpa4)
            : gradedMatch?.gpa4 != null
              ? Number(gradedMatch.gpa4)
              : null;
      const priorScore =
        src.prior_score != null
          ? Number(src.prior_score)
          : retakeMatch?.current_score != null
            ? Number(retakeMatch.current_score)
            : gradedMatch?.score != null
              ? Number(gradedMatch.score)
              : null;

      state.gpa.activeCourses.push({
        id: nextGpaUid("crs"),
        code,
        name: String(src.name || code),
        credits,
        catalog: String(src.catalog || ""),
        source: "plan",
        is_custom: false,
        is_user_added: true,
        is_retake: isRetake,
        prior_gpa4: priorGpa4,
        prior_score: priorScore,
        included: true,
        targetLetter: "B+",
        manualScore: null,
        components: cloneDefaultComponents(src.default_components),
      });
      existingCodes.add(code);
      addedCount += 1;
    }

    if (addedCount > 0) {
      renderGpaAddCourseSelect();
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      const skipNote = skippedNonGpa > 0 ? ` (bỏ qua ${skippedNonGpa} môn 0 TC/không tính GPA)` : "";
      showToast(`Đã thêm ${addedCount} môn từ ${sourceLabel}${skipNote}`);
    } else {
      showToast(`Tất cả môn tính GPA trong ${sourceLabel} đã có sẵn trong bảng tính.`);
    }
  }

  function renderGpaScaleTable() {
    const tbody = $("gpaScaleTableBody");
    if (!tbody) return;
    const scale = getGpaScale();
    tbody.innerHTML = scale
      .map(
        (row) => `
          <tr>
            <td class="num"><strong>${escapeHtml(row.letter)}</strong></td>
            <td class="num">${Number(row.min_score).toFixed(1)} – ${Number(row.max_score).toFixed(1)}</td>
            <td class="num">${Number(row.gpa4).toFixed(1)}</td>
            <td>${escapeHtml(row.label || "")}</td>
          </tr>`
      )
      .join("");
  }

  function renderGpaFull() {
    if (!$("viewGpa")) return;
    if ($("inpGpaTargetCum") && document.activeElement !== $("inpGpaTargetCum")) {
      $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
    }
    if ($("chkGpaShowB")) {
      $("chkGpaShowB").checked = state.gpa.showBRetakes;
    }
    renderGpaProgramStrip();
    renderGpaAddCourseSelect();
    syncGpaCalcModeUi();
    renderGpaActiveCoursesList();
    renderGpaRetakesList();
    renderGpaAuditTable();
    renderGpaScaleTable();
    updateGpaSummaryInPlace();
  }

  function syncGpaStudioWithWorkspace() {
    if (!$("viewGpa")) return;
    const summary = getFallbackGpaSummary();
    const key = getGpaStorageKey(summary);
    const fp = computeGpaDataFingerprint(summary);
    if (state.gpa.initializedKey !== key) {
      closeGpaProgramPicker();
      initGpaStateForWorkspace(key, summary, false);
      renderGpaFull();
      return;
    }
    if (state.gpa.dataFingerprint !== fp) {
      state.gpa.dataFingerprint = fp;
      renderGpaProgramStrip();
      renderGpaAddCourseSelect();
      renderGpaRetakesList();
      renderGpaAuditTable();
      updateGpaSummaryInPlace();
      return;
    }
    renderGpaProgramStrip();
    renderGpaAddCourseSelect();
    updateGpaSummaryInPlace();
  }

  function autoAssignCourseTargets() {
    const p = computeGpaProjection();
    const gradedByCode = new Map();
    for (const g of p.summary?.graded_courses || []) {
      if (g?.code) gradedByCode.set(String(g.code).trim().toUpperCase(), g);
    }

    const pendingEntries = [];
    for (const course of state.gpa.activeCourses) {
      const tc = Math.max(0, Number(course.credits) || 0);
      if (!course.included || tc <= 0) continue;
      const ev = evaluateGpaCourse(course);
      if (ev.isCompleted) continue;

      let achievable = [...GPA_AUTO_STEPS];
      if (ev.status === "pending" && typeof ev.calcForLetter === "function") {
        const filtered = GPA_AUTO_STEPS.filter((l) => ev.calcForLetter(l).kind !== "impossible");
        if (filtered.length) achievable = filtered;
        else achievable = ["D"];
      }
      const code = String(course.code || "").trim().toUpperCase();
      const gradedRec = code ? gradedByCode.get(code) : null;
      const isPriorCounted =
        (course.is_retake && course.prior_gpa4 != null) ||
        Boolean(gradedRec && gradedRec.counted_in_gpa);
      const rawPrior =
        course.prior_gpa4 != null
          ? Number(course.prior_gpa4)
          : gradedRec?.gpa4 != null
            ? Number(gradedRec.gpa4)
            : 0;
      const floor = isPriorCounted ? Math.max(0, Math.min(4, Number.isFinite(rawPrior) ? rawPrior : 0)) : 0;

      pendingEntries.push({
        course,
        ev,
        credits: tc,
        floor,
        achievable,
        stepIdx: 0,
      });
    }

    if (!pendingEntries.length) {
      showToast("Không có môn đang học chưa có điểm để chia mục tiêu.");
      return;
    }

    const targetPts4 = p.targetCum * p.projGpaCredits;
    const achievedPts = () => {
      let pts = p.fixedPts4;
      for (const e of pendingEntries) {
        const g4 = GPA_LETTER_4[e.achievable[e.stepIdx]] ?? 0;
        pts += e.credits * Math.max(0, g4 - e.floor);
      }
      return pts;
    };
    const nextImprovingIdx = (entry) => {
      for (let i = entry.stepIdx + 1; i < entry.achievable.length; i += 1) {
        const g4 = GPA_LETTER_4[entry.achievable[i]] ?? 0;
        if (g4 > entry.floor + 1e-9) return i;
      }
      return -1;
    };

    // Start at the lowest achievable step and evenly bump the lowest effective-grade course (prefer higher credits)
    let guard = 0;
    while (achievedPts() < targetPts4 - 1e-9 && guard < 200) {
      guard += 1;
      const candidates = pendingEntries.filter((e) => nextImprovingIdx(e) !== -1);
      if (!candidates.length) break;
      candidates.sort((a, b) => {
        const gA = Math.max(a.floor, GPA_LETTER_4[a.achievable[a.stepIdx]] ?? 0);
        const gB = Math.max(b.floor, GPA_LETTER_4[b.achievable[b.stepIdx]] ?? 0);
        if (Math.abs(gA - gB) > 1e-9) return gA - gB;
        return b.credits - a.credits;
      });
      const pick = candidates[0];
      pick.stepIdx = nextImprovingIdx(pick);
    }

    const reached = achievedPts() >= targetPts4 - 1e-9;
    for (const e of pendingEntries) {
      const nextLetter = e.achievable[e.stepIdx];
      e.course.targetLetter = nextLetter;
      const card = document.querySelector(`[data-gpa-course-id="${e.course.id}"]`);
      const sel = card?.querySelector("[data-course-target]");
      if (sel) sel.value = nextLetter;
      updateGpaCourseCardInPlace(e.course.id);
    }

    updateGpaSummaryInPlace();
    saveGpaStateToStorage();

    if (reached) {
      showToast(`Đã tự chia mục tiêu vào ${pendingEntries.length} môn để đạt GPA ${p.targetCum.toFixed(2)}`);
    } else {
      showToast(
        `Đã đặt mục tiêu tối đa khả thi — kết hợp thêm môn cải thiện để đạt ${p.targetCum.toFixed(2)}`
      );
    }
  }

  function findSectionClashes(sec, courseCode, curPlan, opts = {}) {
    const secSlots = Array.isArray(sec?.slots) ? sec.slots : [];
    if (!secSlots.length && !sec?.hits_busy) return [];

    const ignored = new Set();
    const selfNorm = String(courseCode || "").trim().toUpperCase();
    if (selfNorm) ignored.add(selfNorm);
    for (const c of opts.ignoreCodes || []) {
      const norm = String(c || "").trim().toUpperCase();
      if (norm) ignored.add(norm);
    }

    const resolveMinGap = () => {
      if (
        opts.minGapPeriods !== undefined &&
        opts.minGapPeriods !== null &&
        String(opts.minGapPeriods).trim() !== ""
      ) {
        const n = Number(opts.minGapPeriods);
        if (Number.isFinite(n)) return Math.max(0, Math.min(12, Math.round(n)));
      }
      const domEl = $("inpMinGap");
      if (domEl && String(domEl.value ?? "").trim() !== "") {
        const n = Number(domEl.value);
        if (Number.isFinite(n)) return Math.max(0, Math.min(12, Math.round(n)));
      }
      if (
        state.filter?.min_gap_periods !== undefined &&
        state.filter?.min_gap_periods !== null
      ) {
        const n = Number(state.filter.min_gap_periods);
        if (Number.isFinite(n)) return Math.max(0, Math.min(12, Math.round(n)));
      }
      return 2;
    };
    const minGap = resolveMinGap();
    const forbidSwitch =
      opts.forbidSameDaySwitch !== undefined
        ? Boolean(opts.forbidSameDaySwitch)
        : $("chkForbidSwitch")
          ? Boolean($("chkForbidSwitch").checked)
          : Boolean(state.filter?.forbid_same_day_switch);

    const isPhysicalCampusSwitch = (cA, cB) => {
      const a = String(cA || "").trim().toUpperCase();
      const b = String(cB || "").trim().toUpperCase();
      return (a === "CS1" && b === "CS2") || (a === "CS2" && b === "CS1");
    };

    const shareWeek = (a, b) => {
      if (typeof slotsShareWeekJs === "function") return slotsShareWeekJs(a, b);
      const extract = (obj) => {
        const raw = Array.isArray(obj?.week_list)
          ? obj.week_list
          : Array.isArray(obj?.weeks)
            ? obj.weeks
            : [];
        return raw.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53);
      };
      const wa = extract(a);
      const wb = extract(b);
      if (!wa.length || !wb.length) return true;
      const setB = new Set(wb);
      return wa.some((w) => setB.has(w));
    };

    const courseClashKind = new Map();
    if (secSlots.length && curPlan?.day_schedule) {
      for (const dayArr of Object.values(curPlan.day_schedule)) {
        if (!Array.isArray(dayArr)) continue;
        for (const other of dayArr) {
          if (!other) continue;
          const otherCode = String(other.code || "").trim().toUpperCase();
          if (!otherCode || ignored.has(otherCode)) continue;
          const oDay = Number(other.day);
          const oStart = Number(other.start);
          const oEnd = Number(other.end);
          for (const s of secSlots) {
            if (Number(s.day) !== oDay) continue;
            if (!shareWeek(s, other)) continue;
            const sStart = Number(s.start);
            const sEnd = Number(s.end);
            const gap = Math.max(sStart, oStart) - Math.min(sEnd, oEnd) - 1;
            if (gap < 0) {
              courseClashKind.set(otherCode, "overlap");
            } else if (
              isPhysicalCampusSwitch(s.campus, other.campus) &&
              (forbidSwitch || gap < minGap)
            ) {
              if (!courseClashKind.has(otherCode)) {
                courseClashKind.set(otherCode, "travel");
              }
            }
          }
        }
      }
    }

    const clashes = [];
    for (const [codeKey, kind] of courseClashKind.entries()) {
      clashes.push(kind === "travel" ? `${codeKey} (CS1↔CS2)` : codeKey);
    }

    const customBlocks = Array.isArray(opts.customBlocks)
      ? opts.customBlocks
      : Array.isArray(state.customBlocks)
        ? state.customBlocks
        : [];
    const seenBusyLabels = new Set();
    let matchedBusy = false;
    if (secSlots.length && customBlocks.length) {
      for (const b of customBlocks) {
        if (!b || !b.avoid_conflict) continue;
        const bDay = Number(b.day);
        const bStart = Number(b.start_period);
        const bEnd = Number(b.end_period);
        const hits = secSlots.some(
          (s) =>
            Number(s.day) === bDay &&
            Number(s.start) <= bEnd &&
            bStart <= Number(s.end)
        );
        if (hits) {
          matchedBusy = true;
          const lbl =
            b.kind === "busy"
              ? "Giờ bận"
              : String(b.title || "").trim().slice(0, 18) || "Khối riêng";
          if (!seenBusyLabels.has(lbl)) {
            seenBusyLabels.add(lbl);
            clashes.push(lbl);
          }
        }
      }
    }
    if (Boolean(sec?.hits_busy) && !matchedBusy && !seenBusyLabels.has("Giờ bận")) {
      clashes.push("Giờ bận");
    }

    return clashes;
  }

  function renderSectionSeatTag(sec) {
    if (sec?.remaining == null || sec?.capacity == null) return "";
    const rem = Number(sec.remaining);
    const cap = Number(sec.capacity);
    if (!Number.isFinite(rem) || !Number.isFinite(cap) || cap <= 0) return "";
    const lvl = rem <= 0 ? 4 : rem <= 3 || sec.tight ? 3 : rem <= 10 ? 2 : 0;
    const lbl = rem <= 0 ? "Đầy" : sec.tight && rem <= 3 ? `Sát chỗ (${rem})` : `Còn ${rem}`;
    return `<span class="seat-tag seat-lvl-${lvl} num" title="${escapeHtml(`${sec.registered ?? cap - rem}/${cap} đã ĐK`)}"><span class="seat-dot" aria-hidden="true"></span>${escapeHtml(lbl)}</span>`;
  }

  /* ---- Course Click Popover (Ultra-Minimal 1-Popup Surface) ---- */
  function openCoursePopover(slot, anchorEl) {
    closeSlotContextMenu();
    closeVariantPopover();
    state.coursePopOpenedAt = Date.now();

    const pop = $("coursePopover");
    const clock1 = PERIOD_TIMES[slot.start]?.[0] || "";
    const clock2 = PERIOD_TIMES[slot.end]?.[1] || "";
    const clockStr = clock1 && clock2 ? `${clock1}–${clock2}` : "";
    const shortDay = Number(slot.day) === 8 ? "CN" : `T${slot.day}`;
    const periodStr =
      Number(slot.start) === Number(slot.end)
        ? `Tiết ${slot.start}`
        : `Tiết ${slot.start}–${slot.end}`;
    const locStr = [slot.room, slot.campus === "CS2" && !String(slot.room || "").includes("CS2") ? "CS2" : ""]
      .filter(Boolean)
      .join(" ");

    const curPlan = getSelectedPlan();
    const isD1 = slot.role === "d1_keep" || slot.role === "d1_swap";
    const roleShortMap = {
      d1_keep: { text: "Đ1", cls: "pill-blue" },
      d1_swap: { text: "Đổi Đ1", cls: "pill-amber" },
      retake: { text: "Cải thiện", cls: "pill-crimson" },
      focus: { text: "Mới", cls: "pill-emerald" },
      light: { text: "Mới", cls: "pill-emerald" },
    };
    const roleInfo = roleShortMap[slot.role] || { text: "Mới", cls: "pill-emerald" };

    const badgeEl = $("cpRoleBadge");
    if (badgeEl) {
      badgeEl.className = `pill ${roleInfo.cls}`;
      badgeEl.textContent = roleInfo.text;
    }
    $("cpTitle").textContent = slot.name || slot.code;
    $("cpSub").textContent = [slot.code, slot.group, slot.credits ? `${slot.credits} TC` : ""]
      .filter(Boolean)
      .join(" · ");

    // Crisp 2-row compact meta strip (zero filler labels)
    const row1 = `${shortDay} · ${periodStr}${clockStr ? ` (${clockStr})` : ""}${locStr ? ` · ${locStr}` : ""}`;
    const row2Parts = [];
    if (slot.capacity != null && slot.registered != null) {
      const seatBadge = renderSlotSeatBadge(slot);
      if (seatBadge) {
        row2Parts.push(`${seatBadge} <span class="muted mono">(${Number(slot.registered)}/${Number(slot.capacity)})</span>`);
      }
    }
    if (Array.isArray(slot.week_list) && slot.week_list.length) {
      const wList = slot.week_list.slice(0, 6).join(", ");
      const more = slot.week_list.length > 6 ? "…" : "";
      row2Parts.push(`<span class="muted">Tuần ${escapeHtml(wList)}${more}</span>`);
    } else if (slot.weeks && String(slot.weeks).trim()) {
      row2Parts.push(`<span class="muted mono">Tuần ${escapeHtml(String(slot.weeks).trim())}</span>`);
    }
    const unlockInfo = getCourseTransitiveUnlockInfo(slot.code, curPlan);
    const unlockStripHtml =
      unlockInfo.count > 0
        ? `<div class="cp-unlock-strip num">🔗 Khóa ${unlockInfo.count} môn sau${unlockInfo.codes.length ? `: <span class="mono">${escapeHtml(unlockInfo.codes.slice(0, 6).join(", "))}${unlockInfo.codes.length > 6 ? "…" : ""}</span>` : ""}</div>`
        : "";
    $("cpMeta").innerHTML = `
      <div class="cp-meta-row num">${escapeHtml(row1)}</div>
      ${row2Parts.length ? `<div class="cp-meta-sub num">${row2Parts.join(' <span class="muted" aria-hidden="true">·</span> ')}</div>` : ""}
      ${unlockStripHtml}
    `;

    // Compact Section Picker (for BOTH D1 and non-D1 courses)
    const secWrap = $("cpSectionsWrap");
    const availSections = Array.isArray(state.result?.course_sections?.[slot.code])
      ? state.result.course_sections[slot.code]
      : [];
    const lockedGrp = String(state.lockedGroups?.[slot.code] || "");
    if (secWrap) {
      if (availSections.length > 0) {
        secWrap.hidden = false;
        const unlockBtnHtml = lockedGrp
          ? `<button type="button" class="text-btn cp-unlock-group-btn" id="cpBtnUnlockGroup">Mở khóa (${escapeHtml(lockedGrp)})</button>`
          : "";
        const schedKeyCounts = new Map();
        for (const sec of availSections) {
          const sk = `${String(sec.day_labels || "")}|${String(sec.periods_label || "")}`;
          schedKeyCounts.set(sk, (schedKeyCounts.get(sk) || 0) + 1);
        }
        const rowsHtml = availSections
          .map((sec) => {
            const grpStr = String(sec.group || "").trim();
            const isCurrent = grpStr === String(slot.group || "").trim();
            const clashes = isCurrent ? [] : findSectionClashes(sec, slot.code, curPlan);
            const hasClash = clashes.length > 0;
            const daysText =
              typeof sec.day_labels === "string" && sec.day_labels.trim()
                ? sec.day_labels.trim()
                : Array.isArray(sec.day_labels) && sec.day_labels.length
                  ? sec.day_labels.join(", ")
                  : Array.isArray(sec.days) && sec.days.length
                    ? sec.days.map((d) => (Number(d) === 8 ? "CN" : `T${d}`)).join(", ")
                    : "";
            const sk = `${String(sec.day_labels || "")}|${String(sec.periods_label || "")}`;
            const weekSummary =
              (schedKeyCounts.get(sk) || 0) > 1 && typeof formatSectionCompactWeeks === "function"
                ? formatSectionCompactWeeks(sec)
                : "";
            const schedLabel = [daysText, sec.periods_label, weekSummary].filter(Boolean).join(" · ");
            const locLabel = [sec.room, sec.campus].filter(Boolean).join(" · ");
            const seatHtml = renderSectionSeatTag(sec);
            const d1Badge = sec.is_d1_original
              ? `<span class="cp-sec-badge is-d1">Đ1 gốc</span>`
              : "";
            const statusBadge = isCurrent
              ? `<span class="cp-sec-badge is-current">Đang chọn</span>`
              : hasClash
                ? `<span class="cp-sec-badge is-clash">Trùng ${escapeHtml(clashes.slice(0, 2).join(", "))}</span>`
                : `<span class="cp-sec-badge is-fit">Khớp lịch</span>`;
            const restrNote = String(sec.restriction_note || "").trim();
            const restrHtml = restrNote
              ? `<div class="cp-sec-restriction" title="${escapeHtml(restrNote)}">⚠ ${escapeHtml(restrNote)}</div>`
              : "";
            return `
              <button type="button" class="cp-sec-row ${isCurrent ? "is-current" : ""} ${hasClash ? "is-clash" : ""}" data-lock-group="${escapeHtml(grpStr)}" ${isCurrent ? "disabled" : ""}>
                <div class="cp-sec-top">
                  <span class="cp-sec-left">
                    <span class="cp-sec-grp mono">${escapeHtml(grpStr)}</span>
                    ${schedLabel ? `<span class="cp-sec-sched num">${escapeHtml(schedLabel)}</span>` : ""}
                  </span>
                  <span class="cp-sec-badges">${d1Badge}${statusBadge}</span>
                </div>
                <div class="cp-sec-bottom">
                  <span class="mono">${escapeHtml(locLabel || "—")}</span>
                  ${seatHtml}
                </div>
                ${restrHtml}
              </button>`;
          })
          .join("");
        secWrap.innerHTML = `
          <div class="cp-sections-head">
            <span>Đổi nhóm (${availSections.length})</span>
            ${unlockBtnHtml}
          </div>
          <div class="cp-sections-list" id="cpSectionsList">${rowsHtml}</div>
        `;
        $("cpBtnUnlockGroup")?.addEventListener("click", () => {
          captureEditStabilityAnchor({ excludeCodes: [slot.code] });
          delete state.lockedGroups[slot.code];
          sfx()?.playPop("out");
          closeCoursePopover();
          resetVariantState();
          renderPinChips();
          showToast(`Đã mở khóa nhóm ${slot.code}`);
          runSolve();
        });
        $("cpSectionsList")?.addEventListener("click", (e) => {
          const row = e.target.closest("[data-lock-group]");
          if (!row || row.disabled) return;
          const nextGrp = row.dataset.lockGroup || "";
          if (!nextGrp) return;
          captureEditStabilityAnchor({ excludeCodes: [slot.code] });
          state.lockedGroups[slot.code] = nextGrp;
          state.excludedCodes.delete(slot.code);
          sfx()?.playPop("in");
          closeCoursePopover();
          resetVariantState();
          renderPinChips();
          showToast(`Đã đổi ${slot.code} → ${nextGrp}`);
          runSolve();
        });
      } else {
        secWrap.hidden = true;
        secWrap.innerHTML = "";
      }
    }

    // Compact 3-pill slot action strip (Busy / Another DKMH Course / Custom Block at this exact slot)
    const slotStrip = $("cpSlotStrip");
    if (slotStrip) {
      const slotDay = Math.max(2, Math.min(8, Number(slot.day) || 2));
      const slotStart = Math.max(1, Math.min(14, Number(slot.start) || 2));
      const slotEnd = Math.max(slotStart, Math.min(14, Number(slot.end) || slotStart));
      slotStrip.hidden = false;
      slotStrip.innerHTML = `
        <button type="button" class="cp-slot-btn is-busy" id="cpBtnSlotBusy" title="Đánh dấu bận khung giờ này &amp; giải lại lịch">⊘ Chặn bận</button>
        <button type="button" class="cp-slot-btn is-swap" id="cpBtnSlotSwapCourse" title="Chọn môn DKMH khác học giờ này">★ Môn khác</button>
        <button type="button" class="cp-slot-btn is-custom" id="cpBtnSlotCustom" title="Thêm khối tự tạo vào khung giờ này">+ Tự tạo</button>
      `;
      $("cpBtnSlotBusy")?.addEventListener("click", () => {
        const busyBlock = sanitizeCustomBlock({
          id: generateCustomBlockId(),
          title: "Giờ bận",
          code: "",
          room: "",
          note: "",
          day: slotDay,
          start_period: slotStart,
          end_period: slotEnd,
          color: "slate",
          kind: "busy",
          avoid_conflict: true,
          include_in_calendar: false,
        });
        if (!busyBlock) return;
        if (state.lockedGroups[slot.code]) {
          delete state.lockedGroups[slot.code];
        }
        state.customBlocks.push(busyBlock);
        saveCustomBlocks();
        closeCoursePopover();
        renderPinChips();
        sfx()?.playPop("in");
        showToast(
          `Đã chặn bận (${formatSlotRangeLabel(slotDay, slotStart, slotEnd)}) — đang giải lại lịch!`
        );
        syncAfterCustomBlocksChange({ warnBlock: busyBlock, excludeCodes: [slot.code] });
      });
      $("cpBtnSlotSwapCourse")?.addEventListener("click", () => {
        closeCoursePopover();
        openCustomBlockModal({
          tab: "dkmh",
          day: slotDay,
          startPeriod: slotStart,
          endPeriod: slotEnd,
          sourceGrid: "timetable",
          replacingCourse: {
            code: String(slot.code || "").trim().toUpperCase(),
            group: String(slot.group || "").trim(),
            isD1,
          },
        });
      });
      $("cpBtnSlotCustom")?.addEventListener("click", () => {
        closeCoursePopover();
        openCustomBlockModal({
          tab: "custom",
          day: slotDay,
          startPeriod: slotStart,
          endPeriod: slotEnd,
          sourceGrid: "timetable",
          replacingCourse: {
            code: String(slot.code || "").trim().toUpperCase(),
            group: String(slot.group || "").trim(),
            isD1,
          },
        });
      });
    }

    const seatLossFooterBtn = slot.group
      ? `<button type="button" class="btn btn-secondary btn-sm cp-btn-seatloss" id="cpBtnSeatLoss" title="Nhóm ${escapeHtml(slot.group)} hết chỗ? Tìm Phương án B ít xáo trộn nhất">Hết chỗ → Tìm phương án B</button>`
      : "";
    if (isD1) {
      const unlockFooterBtn = lockedGrp
        ? `<button type="button" class="btn btn-secondary btn-sm" id="cpBtnUnlockFooter">Mở khóa</button>`
        : "";
      $("cpActions").innerHTML = `
        <div class="cp-actions-d1">
          ${unlockFooterBtn}
          <button type="button" class="btn btn-danger-ghost btn-sm" id="cpBtnDropD1">✕ Hủy môn Đ1</button>
        </div>
        ${seatLossFooterBtn}
      `;
      $("cpBtnUnlockFooter")?.addEventListener("click", () => {
        captureEditStabilityAnchor({ excludeCodes: [slot.code] });
        delete state.lockedGroups[slot.code];
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        sfx()?.playPop("out");
        showToast(`Đã mở khóa nhóm ${slot.code}`);
        runSolve();
      });
      $("cpBtnDropD1")?.addEventListener("click", () => {
        captureEditStabilityAnchor({ excludeCodes: [slot.code] });
        state.excludedCodes.add(slot.code);
        state.pinnedCodes.delete(slot.code);
        delete state.lockedGroups[slot.code];
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        sfx()?.playPop("out");
        showToast(`Đã hủy môn Đ1 ${slot.code} — đang giải lại lịch!`);
        runSolve();
      });
    } else {
      const isPinned = state.pinnedCodes.has(slot.code);
      $("cpActions").innerHTML = `
        <button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-sm" id="cpBtnPin">
          ${isPinned ? "★ Bỏ ghim" : "★ Ghim"}
        </button>
        <button type="button" class="btn btn-danger-ghost btn-sm" id="cpBtnExclude">✕ Xóa môn</button>
        ${seatLossFooterBtn}
      `;
      $("cpBtnPin")?.addEventListener("click", () => {
        if (state.pinnedCodes.has(slot.code)) {
          captureEditStabilityAnchor({ excludeCodes: [slot.code] });
          state.pinnedCodes.delete(slot.code);
          sfx()?.playPop("out");
          showToast(`Đã bỏ ghim ${slot.code}`);
        } else {
          captureEditStabilityAnchor();
          state.pinnedCodes.add(slot.code);
          state.excludedCodes.delete(slot.code);
          sfx()?.playPop("in");
          showToast(`Đã ghim ${slot.code}`);
        }
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        runSolve();
      });
      $("cpBtnExclude")?.addEventListener("click", () => {
        captureEditStabilityAnchor({ excludeCodes: [slot.code] });
        state.excludedCodes.add(slot.code);
        state.pinnedCodes.delete(slot.code);
        state.forceIncludeCodes.delete(slot.code);
        delete state.lockedGroups[slot.code];
        sfx()?.playPop("out");
        showToast(`Đã xóa ${slot.code} — đang giải lại lịch!`);
        closeCoursePopover();
        resetVariantState();
        renderPinChips();
        runSolve();
      });
    }
    $("cpBtnSeatLoss")?.addEventListener("click", () => {
      triggerSeatLossBackup(slot.code, slot.group, slot.name);
    });

    const rect = anchorEl.getBoundingClientRect();
    const isMobile = window.innerWidth <= 768;
    if (isMobile) {
      pop.dataset.placement = "bottom";
      pop.style.left = "";
      pop.style.top = "";
      pop.style.setProperty("--transform-origin", "bottom center");
      pop.hidden = false;
      return;
    }
    const estAbove = rect.bottom + 240 > window.innerHeight - 14 && rect.top > 180;
    pop.dataset.placement = estAbove ? "top" : "bottom";
    pop.hidden = false;
    const popW = pop.offsetWidth || 328;
    const popH = pop.offsetHeight || 220;
    const left = Math.min(window.innerWidth - popW - 14, Math.max(14, rect.left));
    let top = rect.bottom + 8;
    let placedAbove = false;
    if (top + popH > window.innerHeight - 14 && rect.top - popH - 8 >= 14) {
      top = Math.max(14, rect.top - popH - 8);
      placedAbove = true;
    } else {
      top = Math.max(14, Math.min(window.innerHeight - popH - 14, top));
    }
    const anchorCenterX = rect.left + rect.width / 2;
    const originX = Math.max(14, Math.min(popW - 14, Math.round(anchorCenterX - left)));
    pop.dataset.placement = placedAbove ? "top" : "bottom";
    pop.style.setProperty("--transform-origin", `${originX}px ${placedAbove ? "100%" : "0%"}`);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function closeCoursePopover() {
    $("coursePopover").hidden = true;
  }

  /* ---- API Flows ---- */
  function handleSessionExpired(onlyCodes = [], tkbOnly = false) {
    const retryCodes = Array.isArray(onlyCodes) ? [...onlyCodes] : [];
    const loginModal = $("loginModal");
    const alreadyOpenForExpiry =
      Boolean(loginModal && !loginModal.hidden && state.loginContext === "session_expired");
    state.hasMybkSession = false;
    state.mybkSessionAgeSeconds = null;
    state.studentName = "";
    state.forceAccountSwitch = true;
    state.loginContext = "session_expired";
    updateHeaderStudentGreeting();
    if ($("scanBanner")) {
      $("scanBanner").hidden = true;
      $("scanBanner").classList.remove("is-error");
    }
    applyDeploymentModeUi();
    if (!alreadyOpenForExpiry) {
      showToast("Phiên MyBK đã hết hạn — vui lòng đăng nhập lại (dữ liệu cục bộ vẫn được giữ nguyên).", "error");
    }
    if (tkbOnly) {
      state.tkbOnlyScan = true;
      state.quickRefreshCodes = [];
      const bannerEl = $("quickRefreshBanner");
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.textContent = "Chỉ quét TKB kỳ này cho BKalendar sau khi đăng nhập.";
      }
    } else if (retryCodes.length) {
      state.tkbOnlyScan = false;
      state.quickRefreshCodes = retryCodes;
      const bannerEl = $("quickRefreshBanner");
      if (bannerEl) {
        bannerEl.hidden = false;
        bannerEl.textContent = `Tự quét lại sĩ số cho ${retryCodes.length} môn sau khi đăng nhập.`;
      }
      if ($("inpDotHint") && !($("inpDotHint").value || "").trim() && state.workspaceMeta?.dot_dk_name) {
        $("inpDotHint").value = state.workspaceMeta.dot_dk_name;
      }
    }
    if ($("loginFormError")) $("loginFormError").hidden = true;
    if (loginModal) {
      if (loginModal.hidden) {
        openModal(loginModal, document.activeElement, $("inpMybkUser"));
      } else {
        $("inpMybkUser")?.focus();
      }
    }
  }

  function isScanStreamActive() {
    return Boolean(state.scanEventSource || state.scanPollTimer || state.scanPollInFlight);
  }

  async function pingMybkSessionIfActive(forceCheck = false) {
    if (document.visibilityState !== "visible") return;
    if (!state.hasMybkSession || state.publicDemo) return;
    if (isScanStreamActive() || state.isPingingSession) return;
    const now = Date.now();
    if (!forceCheck && state.lastSessionPingAt && now - state.lastSessionPingAt < SESSION_KEEPALIVE_MS) {
      return;
    }
    state.isPingingSession = true;
    state.lastSessionPingAt = now;
    try {
      const data = await apiPost("/api/session/ping", {});
      state.hasMybkSession = Boolean(data.has_mybk_session);
      state.mybkSessionAgeSeconds =
        data.mybk_session_age_seconds != null ? Number(data.mybk_session_age_seconds) : null;
      applyDeploymentModeUi();
    } catch {
      // Ignore transient network errors during background keep-alive.
    } finally {
      state.isPingingSession = false;
    }
  }

  function applyStatePayload(data, { applyHash = true } = {}) {
    if (!data || typeof data !== "object") return;
    if (data.has_workspace !== undefined) state.hasWorkspace = Boolean(data.has_workspace);
    if (data.has_cache !== undefined) state.hasCache = Boolean(data.has_cache);
    if (data.has_mybk_session !== undefined) {
      state.hasMybkSession = Boolean(data.has_mybk_session);
    }
    if (data.mybk_session_age_seconds !== undefined) {
      state.mybkSessionAgeSeconds =
        data.mybk_session_age_seconds != null ? Number(data.mybk_session_age_seconds) : null;
    }
    if (data.student_name !== undefined) {
      state.studentName = String(data.student_name || "").trim();
    } else if (data.scan && data.scan.student_name) {
      state.studentName = String(data.scan.student_name || "").trim();
    }
    if (state.hasMybkSession && !state.lastSessionPingAt) {
      state.lastSessionPingAt = Date.now();
    }
    if (data.public_demo !== undefined) state.publicDemo = Boolean(data.public_demo);
    if (data.cloud_mode !== undefined) state.cloudMode = Boolean(data.cloud_mode);
    if (data.allow_interactive_browser !== undefined) {
      state.allowInteractiveBrowser = data.allow_interactive_browser !== false;
    }
    if (data.allow_local_dkmh_browser !== undefined) {
      state.allowLocalDkmhBrowser = Boolean(data.allow_local_dkmh_browser);
    }
    if (data.has_current_tkb !== undefined) state.hasCurrentTkb = Boolean(data.has_current_tkb);
    if (data.current_tkb_count !== undefined) {
      state.currentTkbCount = Math.max(0, Number(data.current_tkb_count) || 0);
    }
    if (data.active_term !== undefined) state.activeTerm = String(data.active_term || "").trim();
    if (data.google_client_id !== undefined) {
      state.googleClientId = String(data.google_client_id || "").trim();
    }
    if (data.dkmh_google_url !== undefined) {
      state.dkmhGoogleUrl = String(data.dkmh_google_url || "").trim();
    }
    const rawMeta = data.workspace_meta ? { ...data.workspace_meta } : null;
    if (rawMeta) {
      if (data.program_id && !rawMeta.program_id) rawMeta.program_id = data.program_id;
      if (data.program_code && !rawMeta.program_code) rawMeta.program_code = data.program_code;
      if (data.faculty_name && !rawMeta.faculty_name) rawMeta.faculty_name = data.faculty_name;
      if (data.cohort_year != null && rawMeta.cohort_year == null) rawMeta.cohort_year = data.cohort_year;
      if (data.program_name && !rawMeta.program_name) rawMeta.program_name = data.program_name;
      if (data.total_credits_required != null && rawMeta.total_credits_required == null) {
        rawMeta.total_credits_required = data.total_credits_required;
      }
      if (data.manual_program_override !== undefined && rawMeta.manual_program_override === undefined) {
        rawMeta.manual_program_override = Boolean(data.manual_program_override);
      }
      if (data.source_mode && !rawMeta.source_mode) rawMeta.source_mode = data.source_mode;
    }
    if (data.workspace_meta !== undefined) state.workspaceMeta = rawMeta;
    if (data.is_demo !== undefined) {
      state.isDemoWorkspace = Boolean(data.is_demo);
    } else if (rawMeta) {
      const srcMode = String(rawMeta?.source_mode || rawMeta?.scan_audit?.source_mode || "").toLowerCase();
      state.isDemoWorkspace = srcMode === "demo" || srcMode.startsWith("catalog_demo:");
    }
    if (data.result !== undefined) {
      state.result = data.result;
      resetVariantState();
    }
    if (data.filter !== undefined) state.filter = data.filter;
    if (state.filter) applyFilterToControls(state.filter);
    if (applyHash) applyHashToState();
    renderApp();
    if (state.hasWorkspace) {
      if (typeof refreshRadarState === "function") {
        refreshRadarState();
      }
    } else if (typeof resetRadarClientState === "function") {
      resetRadarClientState();
    }
    if (state.hasWorkspace && state.stageView === "bkalendar") {
      initBkalendarViewState();
    }
    if (data.scan && data.scan.status === "running") {
      if (!isScanStreamActive()) {
        state.scanRunToken += 1;
        state.scanInlineMode = false;
        renderScanProgressUi("running", data.scan);
        startScanProgressStream(state.scanRunToken);
      }
    }
  }

  async function refreshState() {
    const data = await apiGet("/api/state");
    applyStatePayload(data, { applyHash: true });
  }

  async function runSolve() {
    if (state.isSolving) {
      state.pendingSolve = true;
      return;
    }
    state.isSolving = true;
    state.pendingSolve = false;
    const reqSeq = state.solveSeq;
    $("solvingPill").hidden = false;
    $("stageScroll").classList.add("is-busy");
    updateDrawerLiveStatus();
    try {
      const flt = readFilterFromControls();
      const data = await apiPost("/api/solve", flt);
      if (
        state.solveSeq === reqSeq &&
        state.hasWorkspace &&
        !state.pendingSolve &&
        !state.solveDebounceTimer
      ) {
        state.filter = data.filter;
        state.result = data.result;
        resetVariantState();
        state.creditFilter = "ALL";
        applyFilterToControls(data.filter);
        renderApp();
        syncSelectedPlanReminders({ refreshPreview: true });
        if (
          typeof refreshRadarState === "function" &&
          (radarState.data?.smart_config?.enabled ||
            (radarState.data?.opportunities && radarState.data.opportunities.length > 0) ||
            ($("radarDrawer") && !$("radarDrawer").hidden))
        ) {
          refreshRadarState();
        }
        pulsePlanRank();
      }
    } catch (err) {
      if (state.solveSeq === reqSeq && state.hasWorkspace) {
        $("solveErrorBanner").hidden = false;
        $("solveErrorBanner").textContent = `Lỗi xếp lịch: ${err.message}`;
        showToast(`Lỗi xếp lịch: ${err.message}`, "error");
      }
    } finally {
      state.isSolving = false;
      $("solvingPill").hidden = true;
      $("stageScroll").classList.remove("is-busy");
      updateDrawerLiveStatus();
      if (state.pendingSolve && state.hasWorkspace && state.solveSeq === reqSeq) {
        state.pendingSolve = false;
        runSolve();
      } else {
        state.pendingSolve = false;
      }
    }
  }

  async function loadWorkspace(source) {
    try {
      const data = await apiPost("/api/workspace/load", { source });
      state.creditFilter = "ALL";
      state.clusterQuery = "";
      state.selectedRank = 1;
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      state.forceIncludeCodes.clear();
      state.lockedGroups = {};
      state.blockedSections = [];
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      state.friendTargets = [];
      state.friendMatchMode = "off";
      resetVariantState();
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      closeModal($("loginModal"), false);
      if (data && data.filter && data.result) {
        const hasFullMeta =
          data.workspace_meta !== undefined || data.result?.workspace_meta !== undefined;
        applyStatePayload(
          {
            ...data,
            has_workspace: true,
            ...(data.workspace_meta === undefined && data.result?.workspace_meta !== undefined
              ? { workspace_meta: data.result.workspace_meta }
              : {}),
          },
          { applyHash: false }
        );
        if (!hasFullMeta) {
          await refreshState();
        }
      } else {
        await refreshState();
      }
      applyBkalAutoDefaults(true);
      showToast(source === "demo" ? "Đã nạp dữ liệu" : "Đã nạp bản quét gần nhất");
    } catch (err) {
      showToast(`Không thể nạp dữ liệu: ${err.message}`, "error");
    }
  }

  function computeScanStepsState(mode, scan, meta) {
    const isTkbOnly = Boolean(meta?.tkbOnly);
    const isQuickOnly = Array.isArray(meta?.onlyCodes) && meta.onlyCodes.length > 0;
    const states = { auth: "", profile: "", tkb: "", dkmh: "" };

    if (mode === "done") {
      states.auth = "is-done";
      states.profile = isQuickOnly ? "is-skipped" : "is-done";
      states.tkb = isQuickOnly ? "is-skipped" : "is-done";
      states.dkmh = isTkbOnly ? "is-skipped" : "is-done";
      return states;
    }

    const stage = String(scan?.stage || "").toLowerCase();
    const pct = Math.max(0, Math.min(100, Number(scan?.percent || 0)));
    let idx = 0;
    if (/dkmh|dot|course|search|quick|solve|save|seat/.test(stage)) {
      idx = 3;
    } else if (/tkb|schedule|calendar/.test(stage)) {
      idx = 2;
    } else if (/profile|ctdt|grade|curriculum|app|info/.test(stage)) {
      idx = 1;
    } else if (/login|auth|sso|start|init/.test(stage)) {
      idx = 0;
    } else if (pct >= 65) {
      idx = 3;
    } else if (pct >= 48) {
      idx = 2;
    } else if (pct >= 24) {
      idx = 1;
    } else {
      idx = 0;
    }

    if (isTkbOnly && idx > 2) idx = 2;
    if (isQuickOnly && idx > 0) idx = 3;

    const activeClass = mode === "error" ? "is-error" : "is-active";
    const order = ["auth", "profile", "tkb", "dkmh"];
    order.forEach((key, i) => {
      if (isTkbOnly && key === "dkmh") {
        states[key] = "is-skipped";
      } else if (isQuickOnly && (key === "profile" || key === "tkb")) {
        states[key] = "is-skipped";
      } else if (i < idx) {
        states[key] = "is-done";
      } else if (i === idx) {
        states[key] = activeClass;
      }
    });
    return states;
  }

  function formatScanAuditText(scan) {
    const allowed = Math.max(0, Number(scan?.allowed_requests || 0));
    const blockedCount = Math.max(0, Number(scan?.blocked_requests || 0));
    const blockedUrls = Array.isArray(scan?.blocked_urls) ? scan.blocked_urls.filter(Boolean) : [];
    const blockedPreview =
      blockedCount > 0 && blockedUrls.length
        ? ` (${blockedUrls.slice(0, 2).join(", ")}${blockedUrls.length > 2 ? ` +${blockedUrls.length - 2}` : ""})`
        : "";
    return `Chỉ đọc 100% · ${allowed} yêu cầu cho phép · ${blockedCount} bị chặn${blockedPreview}`;
  }

  function renderScanScreen(mode, scan = null) {
    const screen = $("scanScreen");
    if (!screen) return;

    const prevMode = state.scanScreenMode;
    if (mode !== "done" && state.scanAutoEnterTimer) {
      clearTimeout(state.scanAutoEnterTimer);
      state.scanAutoEnterTimer = null;
    }

    state.scanScreenMode = mode;
    if (mode === "done" && prevMode !== "done") {
      sfx()?.playSuccess();
    } else if (mode === "error" && prevMode !== "error") {
      sfx()?.playError();
    }
    const isVisible = mode !== "hidden";
    document.body.classList.toggle("is-scanning", isVisible);
    screen.hidden = !isVisible;
    if ($("scanBanner")) {
      $("scanBanner").hidden = true;
      $("scanBanner").classList.remove("is-error");
    }

    if (!isVisible) {
      screen.removeAttribute("data-scan-queued");
      if ($("scanScreenQueuePill")) $("scanScreenQueuePill").hidden = true;
      state.scanScreenRenderedName = "";
      updateHeaderStudentGreeting();
      return;
    }

    const incomingName = String(scan?.student_name || "").trim();
    if (incomingName) {
      state.studentName = incomingName;
    }
    const displayName = String(incomingName || state.studentName || "").trim();
    const meta = state.lastScanMeta || {
      tkbOnly: Boolean(state.activeScanTkbOnly),
      onlyCodes: state.activeScanOnlyCodes || [],
    };
    const rawErr = String(scan?.error || "").trim();
    const errCode = String(scan?.code || "").trim();
    const isSessionExpired = rawErr.includes("SESSION_EXPIRED");
    const isQueueFull = errCode === "QUEUE_FULL" || rawErr.includes("QUEUE_FULL");
    if (mode === "error") {
      state.lastScanError = rawErr;
    } else if (mode === "running") {
      state.lastScanError = "";
    }

    screen.dataset.scanState = mode;

    const queuePos = Number(scan?.queue_position) || 0;
    const queueTotal = Number(scan?.queue_total) || 0;
    const queueEta = Number(scan?.queue_eta_seconds) || 0;
    const isQueued = mode === "running" && scan?.stage === "queued" && queuePos > 0;

    if (isQueued) {
      screen.setAttribute("data-scan-queued", "true");
    } else {
      screen.removeAttribute("data-scan-queued");
    }

    // 1. Badge
    const badgeEl = $("scanScreenBadge");
    if (badgeEl) {
      badgeEl.textContent = isQueued
        ? "Đang xếp hàng quét MyBK"
        : mode === "done"
          ? "Hoàn tất đồng bộ"
          : mode === "error"
            ? "Quét MyBK gặp sự cố"
            : "Đang đồng bộ MyBK";
    }

    // Queue position & ETA pill (strict .textContent only)
    const queuePillEl = $("scanScreenQueuePill");
    const queueTextEl = $("scanScreenQueueText");
    if (queuePillEl && queueTextEl) {
      if (isQueued) {
        queueTextEl.textContent =
          "Lượt chờ #" +
          queuePos +
          (queueTotal > 0 ? " / " + queueTotal : "") +
          (queueEta > 0 ? " · Dự kiến ~" + queueEta + " giây" : "");
        queuePillEl.hidden = false;
      } else {
        queuePillEl.hidden = true;
        queueTextEl.textContent = "";
      }
    }

    // 2. Primary Headline (strict .textContent only + smooth 200ms blur crossfade when name arrives)
    const titleEl = $("scanScreenTitle");
    const prefixEl = $("scanScreenTitlePrefix");
    const nameEl = $("scanScreenTitleName");
    const suffixEl = $("scanScreenTitleSuffix");
    if (titleEl && prefixEl && nameEl && suffixEl) {
      const nameJustArrived =
        mode === "running" && displayName && displayName !== state.scanScreenRenderedName;
      if (nameJustArrived) {
        if (state.scanNameBlurTimer) clearTimeout(state.scanNameBlurTimer);
        titleEl.classList.add("is-name-updating");
        state.scanNameBlurTimer = setTimeout(() => {
          titleEl.classList.remove("is-name-updating");
          state.scanNameBlurTimer = null;
        }, 200);
      }
      state.scanScreenRenderedName = displayName;

      if (mode === "done") {
        prefixEl.textContent = displayName ? "Hoàn tất rồi, " : "Quét MyBK hoàn tất!";
        nameEl.textContent = displayName;
        suffixEl.textContent = displayName ? "!" : "";
      } else if (mode === "error") {
        prefixEl.textContent = displayName ? "Rất tiếc, " : "Không thể hoàn tất quét MyBK";
        nameEl.textContent = displayName;
        suffixEl.textContent = displayName ? " — chưa thể hoàn tất" : "";
      } else {
        prefixEl.textContent = displayName ? "Đợi một chút nhé, " : "Đợi một chút nhé…";
        nameEl.textContent = displayName;
        suffixEl.textContent = "";
      }
    }

    // 3. Subtitle (.textContent only)
    const subtitleEl = $("scanScreenSubtitle");
    if (subtitleEl) {
      if (mode === "done") {
        subtitleEl.textContent = meta.tkbOnly
          ? "Thời khóa biểu hiện tại đã sẵn sàng trong BKalendar."
          : Array.isArray(meta.onlyCodes) && meta.onlyCodes.length
            ? "Đã cập nhật sĩ số lớp mở mới nhất từ MyBK."
            : "CTĐT, điểm tích lũy và lớp mở đã sẵn sàng để xếp lịch.";
      } else if (mode === "error") {
        subtitleEl.textContent = isSessionExpired
          ? "Phiên MyBK đã hết hạn — hãy đăng nhập lại để tiếp tục quét."
          : isQueueFull
            ? "Hàng đợi quét MyBK đang đông — hãy chờ vài giây rồi thử lại."
            : "Quá trình đồng bộ tạm dừng. Bạn có thể thử quét lại hoặc quay về màn hình trước.";
      } else {
        subtitleEl.textContent = scan?.message || "Đang kết nối an toàn tới cổng MyBK...";
      }
    }

    // 4. GPU-only progress bar (scaleX, hidden in error state)
    const progWrap = $("scanScreenProgressWrap");
    const progFill = $("scanScreenProgressFill");
    const progPct = $("scanScreenPct");
    const pct = mode === "done" ? 100 : Math.max(0, Math.min(100, Number(scan?.percent || 5)));
    if (progWrap) progWrap.hidden = mode === "error";
    if (progFill) progFill.style.transform = `scaleX(${(pct / 100).toFixed(4)})`;
    if (progPct) progPct.textContent = `${Math.round(pct)}%`;

    // 5. 4-step pipeline tracker
    const stepsWrap = $("scanScreenSteps");
    if (stepsWrap) {
      const stepStates = computeScanStepsState(mode, scan, meta);
      stepsWrap.querySelectorAll(".scan-step[data-scan-step]").forEach((li) => {
        const key = li.dataset.scanStep;
        li.classList.remove("is-active", "is-done", "is-error", "is-skipped");
        if (stepStates[key]) li.classList.add(stepStates[key]);
      });
    }

    // 6. Recessed error callout (strict .textContent only)
    const http5xxMatch = /^HTTP Error (5\d\d)\b/i.exec(rawErr);
    const displayErr = isSessionExpired
      ? "Phiên đăng nhập MyBK đã hết hạn hoặc bị đóng từ cổng trường (SESSION_EXPIRED)."
      : http5xxMatch
        ? `Cổng MyBK ĐKMH vừa trả về lỗi máy chủ tạm thời (HTTP ${http5xxMatch[1]}). Hãy bấm Thử quét lại sau vài giây.`
        : rawErr || "Không thể kết nối tới cổng MyBK. Vui lòng thử lại sau ít giây.";
    const errBox = $("scanScreenErrorBox");
    if (errBox) {
      errBox.hidden = mode !== "error";
      errBox.textContent = mode === "error" ? displayErr : "";
    }

    // 7. Read-only security telemetry strip
    const auditEl = $("scanScreenAudit");
    if (auditEl) {
      auditEl.textContent = formatScanAuditText(scan);
    }

    // 8. Action footer
    if ($("scanScreenDoneActions")) $("scanScreenDoneActions").hidden = mode !== "done";
    if ($("scanScreenErrorActions")) $("scanScreenErrorActions").hidden = mode !== "error";

    if ($("btnScanEnterNow")) {
      $("btnScanEnterNow").textContent = meta.tkbOnly
        ? "Mở BKalendar →"
        : "Xem lịch →";
    }
    if ($("btnScanRetry")) {
      const needsRelogin = isSessionExpired || !state.hasMybkSession || state.publicDemo;
      $("btnScanRetry").textContent = needsRelogin ? "Đăng nhập lại" : "Quét lại";
    }
    if ($("btnScanRetryEdge")) {
      const canUseEdge = Boolean(state.allowInteractiveBrowser) && !state.publicDemo;
      $("btnScanRetryEdge").hidden = mode !== "error" || !canUseEdge;
    }

    updateHeaderStudentGreeting();
  }

  function renderInlineScanBanner(mode, scan = null) {
    const banner = $("scanBanner");
    if (!banner) return;
    if (state.scanScreenMode !== "hidden") {
      renderScanScreen("hidden");
    }
    if (mode === "hidden") {
      banner.hidden = true;
      banner.classList.remove("is-error");
      return;
    }
    banner.hidden = false;
    banner.classList.toggle("is-error", mode === "error");

    const spinner = $("scanSpinner");
    if (spinner) spinner.hidden = mode !== "running";

    const queuePos = Number(scan?.queue_position) || 0;
    const queueTotal = Number(scan?.queue_total) || 0;
    const queueEta = Number(scan?.queue_eta_seconds) || 0;
    const isQueued = mode === "running" && scan?.stage === "queued" && queuePos > 0;

    const msgEl = $("scanMessage");
    if (msgEl) {
      if (mode === "error") {
        msgEl.textContent = String(scan?.error || "Không thể kiểm tra sĩ số từ MyBK.");
      } else if (mode === "done") {
        msgEl.textContent = "Đã cập nhật sĩ số lớp mở mới nhất!";
      } else if (isQueued) {
        const qSuffix =
          (queueTotal > 0 ? `/${queueTotal}` : "") + (queueEta > 0 ? ` · ~${queueEta}s` : "");
        msgEl.textContent = `Lượt chờ #${queuePos}${qSuffix} · ${scan?.message || "Đang xếp hàng..."}`;
      } else {
        msgEl.textContent = String(scan?.message || "Đang kiểm tra nhanh sĩ số từ MyBK...");
      }
    }

    const auditEl = $("scanAuditMeta");
    if (auditEl) {
      auditEl.textContent = formatScanAuditText(scan);
    }

    const pct = mode === "done" ? 100 : Math.max(0, Math.min(100, Number(scan?.percent || 8)));
    const bar = $("scanProgressBar");
    if (bar) bar.style.width = `${Math.round(pct)}%`;
    const pctEl = $("scanPct");
    if (pctEl) pctEl.textContent = `${Math.round(pct)}%`;
  }

  function renderScanProgressUi(mode, scan = null) {
    if (state.scanInlineMode && state.hasWorkspace && state.result) {
      renderInlineScanBanner(mode, scan);
      return;
    }
    renderScanScreen(mode, scan);
  }

  function enterWorkspaceFromScanScreen(wasTkbOnly = false, { alreadyRendered = false } = {}) {
    if (state.scanAutoEnterTimer) {
      clearTimeout(state.scanAutoEnterTimer);
      state.scanAutoEnterTimer = null;
    }
    renderScanScreen("hidden");
    const partialFailed = Array.isArray(state.lastScanPartialFailed)
      ? state.lastScanPartialFailed.filter(Boolean)
      : [];
    state.lastScanPartialFailed = [];
    if (wasTkbOnly) {
      state.stageView = "bkalendar";
      state.mobileTab = "bkalendar";
      state.calExport.source = "current_tkb";
      state.calExport.pasteExpanded = false;
      renderApp();
      applyBkalAutoDefaults(true);
      syncCalendarModalUi();
      showToast("Đã quét xong TKB hiện tại từ MyBK");
      return;
    }
    if (!alreadyRendered) {
      renderApp();
    }
    if (state.hasWorkspace) {
      if (partialFailed.length > 0) {
        showToast(
          `Đã hoàn tất quét · bỏ qua ${partialFailed.length} môn MyBK phản hồi chậm`,
          "warn"
        );
      } else {
        showToast("Quét MyBK hoàn tất");
      }
    }
  }

  function showScanBanner(scan) {
    const mode =
      scan?.status === "error"
        ? "error"
        : scan?.status === "done"
          ? "done"
          : "running";
    renderScanProgressUi(mode, scan);
  }

  function stopScanProgressStream() {
    if (state.scanEventSource) {
      try {
        state.scanEventSource.close();
      } catch {
        // Ignore close errors.
      }
      state.scanEventSource = null;
    }
    if (state.scanPollTimer) {
      clearTimeout(state.scanPollTimer);
      state.scanPollTimer = null;
    }
    state.scanPollInFlight = false;
    state.scanPollErrors = 0;
  }

  async function handleScanStatusUpdate(scan, runToken) {
    if (!scan || typeof scan !== "object") return;
    if (runToken !== state.scanRunToken) return;
    if (scan.student_name) {
      state.studentName = String(scan.student_name).trim();
    }
    if (typeof scan.has_mybk_session === "boolean") {
      state.hasMybkSession = scan.has_mybk_session;
      if (scan.mybk_session_age_seconds !== undefined) {
        state.mybkSessionAgeSeconds = scan.mybk_session_age_seconds;
      }
      applyDeploymentModeUi();
    }

    if (scan.status === "done") {
      if (state.handledDoneScanToken === runToken) return;
      state.handledDoneScanToken = runToken;
      stopScanProgressStream();

      const wasTkbOnly = Boolean(state.activeScanTkbOnly);
      const wasInline = Boolean(state.scanInlineMode);
      const partialFailed = Array.isArray(scan.partial_failed_codes)
        ? scan.partial_failed_codes.filter(Boolean)
        : [];
      state.activeScanOnlyCodes = [];
      state.quickRefreshCodes = [];
      state.activeScanTkbOnly = false;
      state.tkbOnlyScan = false;
      state.scanInlineMode = false;
      state.loginContext = "default";
      state.lastSessionPingAt = Date.now();
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      state.lastScanPartialFailed = partialFailed;

      if (wasInline) {
        renderInlineScanBanner("done", { ...scan, percent: 100 });
        try {
          await refreshState();
          applyBkalAutoDefaults(true);
          renderInlineScanBanner("hidden");
          sfx()?.playSuccess();
          state.lastScanPartialFailed = [];
          if (partialFailed.length > 0) {
            showToast(
              `Đã cập nhật sĩ số · bỏ qua ${partialFailed.length} môn MyBK phản hồi chậm`,
              "warn"
            );
          } else {
            showToast("Đã cập nhật sĩ số mới nhất");
          }
        } catch (err) {
          const msg = err?.message || "Quét xong nhưng không tải được dữ liệu mới từ máy chủ.";
          renderInlineScanBanner("error", { ...scan, status: "error", stage: "error", error: msg });
          showToast(msg, "error");
          setTimeout(() => {
            if (!isScanStreamActive()) renderInlineScanBanner("hidden");
          }, 4500);
        }
        return;
      }

      renderScanScreen("done", { ...scan, percent: 100 });
      try {
        await refreshState();
        applyBkalAutoDefaults(true);
        if (wasTkbOnly) {
          state.stageView = "bkalendar";
          state.mobileTab = "bkalendar";
          state.calExport.source = "current_tkb";
          state.calExport.pasteExpanded = false;
          syncCalendarModalUi();
          await refreshCalendarPreview("current_tkb");
        }
        if (state.scanScreenMode === "done") {
          renderScanScreen("done", {
            ...scan,
            percent: 100,
            student_name: state.studentName || scan.student_name || "",
          });
          state.scanAutoEnterTimer = setTimeout(() => {
            enterWorkspaceFromScanScreen(wasTkbOnly, { alreadyRendered: true });
          }, 260);
        }
      } catch (err) {
        const msg = err?.message || "Quét xong nhưng không tải được dữ liệu mới từ máy chủ.";
        renderScanScreen("error", { ...scan, status: "error", stage: "error", error: msg });
      }
      return;
    }

    if (scan.status === "error") {
      if (state.handledDoneScanToken === runToken) return;
      state.handledDoneScanToken = runToken;
      stopScanProgressStream();

      const wasInline = Boolean(state.scanInlineMode);
      const retryCodes = [...(state.activeScanOnlyCodes || [])];
      const wasTkbOnly = Boolean(state.activeScanTkbOnly);
      state.activeScanOnlyCodes = [];
      state.activeScanTkbOnly = false;
      state.scanInlineMode = false;

      const isExpired = String(scan.error || "").includes("SESSION_EXPIRED");
      if (isExpired) {
        state.hasMybkSession = false;
        state.mybkSessionAgeSeconds = null;
        state.studentName = "";
        state.forceAccountSwitch = true;
        state.loginContext = "session_expired";
        applyDeploymentModeUi();
        if (wasInline) {
          renderInlineScanBanner("hidden");
          handleSessionExpired(retryCodes, wasTkbOnly);
          return;
        }
      }
      if (wasInline) {
        renderInlineScanBanner("error", scan);
        showToast(scan.error || "Không thể kiểm tra sĩ số từ MyBK.", "error");
        setTimeout(() => {
          if (!isScanStreamActive()) renderInlineScanBanner("hidden");
        }, 4500);
        return;
      }
      renderScanScreen("error", scan);
      return;
    }

    if (scan.status === "idle") {
      stopScanProgressStream();
      if (state.scanInlineMode) {
        state.scanInlineMode = false;
        renderInlineScanBanner("hidden");
      } else if (state.scanScreenMode === "running") {
        renderScanScreen("error", {
          ...scan,
          status: "error",
          stage: "error",
          error:
            scan.error ||
            "Phiên quét MyBK đã dừng hoặc hết hạn trước khi hoàn tất. Vui lòng thử quét lại.",
        });
        state.activeScanOnlyCodes = [];
        state.activeScanTkbOnly = false;
      }
      return;
    }

    renderScanProgressUi("running", scan);
  }

  function scheduleScanFallbackPoll(runToken, delayMs) {
    if (runToken !== state.scanRunToken || state.handledDoneScanToken === runToken) return;
    if (state.scanEventSource) return;
    if (state.scanPollTimer) clearTimeout(state.scanPollTimer);
    state.scanPollTimer = setTimeout(async () => {
      state.scanPollTimer = null;
      if (runToken !== state.scanRunToken || state.handledDoneScanToken === runToken) return;
      if (state.scanPollInFlight) return;
      state.scanPollInFlight = true;
      let nextDelay = 450;
      let shouldContinue = false;
      try {
        const scan = await apiGet("/api/scan/status");
        state.scanPollErrors = 0;
        const st = String(scan?.status || "");
        nextDelay = scan?.stage === "queued" ? 1000 : 450;
        shouldContinue = st === "running" || st === "queued";
        await handleScanStatusUpdate(scan, runToken);
      } catch (err) {
        state.scanPollErrors += 1;
        if (state.scanPollErrors <= 3) {
          shouldContinue = true;
          nextDelay = 500 * state.scanPollErrors;
        } else {
          await handleScanStatusUpdate(
            {
              status: "error",
              stage: "error",
              error: err?.message || "Mất kết nối tới máy chủ khi đang đồng bộ MyBK.",
              allowed_requests: 0,
              blocked_requests: 0,
              blocked_urls: [],
            },
            runToken
          );
        }
      } finally {
        state.scanPollInFlight = false;
        if (
          shouldContinue &&
          runToken === state.scanRunToken &&
          state.handledDoneScanToken !== runToken &&
          !state.scanEventSource
        ) {
          scheduleScanFallbackPoll(runToken, nextDelay);
        }
      }
    }, Math.max(0, Number(delayMs) || 0));
  }

  function startScanProgressStream(runToken = state.scanRunToken) {
    stopScanProgressStream();
    if (typeof EventSource === "function") {
      try {
        const es = new EventSource("/api/scan/events");
        state.scanEventSource = es;
        const onPayload = (evt) => {
          if (runToken !== state.scanRunToken || state.handledDoneScanToken === runToken) {
            stopScanProgressStream();
            return;
          }
          try {
            const parsed = JSON.parse(evt.data);
            const scan = parsed?.scan && typeof parsed.scan === "object" ? parsed.scan : parsed;
            state.scanPollErrors = 0;
            Promise.resolve(handleScanStatusUpdate(scan, runToken)).catch((err) => {
              const msg = err?.message || "Lỗi cập nhật tiến trình quét MyBK.";
              if (state.scanInlineMode) {
                renderInlineScanBanner("error", { status: "error", stage: "error", error: msg });
                showToast(msg, "error");
              } else if (state.scanScreenMode !== "hidden") {
                renderScanScreen("error", { status: "error", stage: "error", error: msg });
              }
            });
          } catch {
            // Ignore malformed keep-alive or partial SSE frames.
          }
        };
        es.addEventListener("status", onPayload);
        es.addEventListener("message", onPayload);
        es.onerror = () => {
          if (state.scanEventSource === es) {
            try {
              es.close();
            } catch {
              // Ignore close errors.
            }
            state.scanEventSource = null;
          }
          if (runToken === state.scanRunToken && state.handledDoneScanToken !== runToken) {
            scheduleScanFallbackPoll(runToken, 250);
          }
        };
        return;
      } catch {
        state.scanEventSource = null;
      }
    }
    scheduleScanFallbackPoll(runToken, 250);
  }

  function startScanPolling() {
    state.scanRunToken += 1;
    startScanProgressStream(state.scanRunToken);
  }

  /* ---- Accessible Modals & Drawer ---- */
  function getFocusable(container) {
    return Array.from(
      container.querySelectorAll(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    ).filter((el) => el.offsetParent !== null);
  }

  function openModal(modalEl, triggerEl, initialFocusEl) {
    closeThemePopover(false);
    closeUpdatesPopover();
    closeInlineHelpPopover();
    if (state.activeModal && state.activeModal !== modalEl) {
      closeModal(state.activeModal, false);
    }
    state.modalTrigger = triggerEl || document.activeElement;
    state.activeModal = modalEl;
    modalEl.hidden = false;
    const focusTarget = initialFocusEl || getFocusable(modalEl)[0];
    if (focusTarget) focusTarget.focus();
  }

  function closeRubricPopover() {
    if ($("rubricPopover")) $("rubricPopover").hidden = true;
    $("btnRubric")?.setAttribute("aria-expanded", "false");
  }

  function closeModal(modalEl, restoreFocus = true) {
    if (!modalEl || modalEl.hidden) return;
    modalEl.hidden = true;
    closeInlineHelpPopover();
    if (modalEl === $("settingsDrawer")) {
      closeRubricPopover();
    }
    if (modalEl === $("loginModal")) {
      $("inpMybkPass").value = "";
      resetPassVisibility("btnToggleMybkPass", "inpMybkPass");
      if ($("loginUserHint")) {
        $("loginUserHint").hidden = true;
        $("loginUserHint").textContent = "";
      }
      state.forceAccountSwitch = false;
      state.loginContext = "default";
      state.quickRefreshCodes = [];
      state.tkbOnlyScan = false;
      if ($("quickRefreshBanner")) $("quickRefreshBanner").hidden = true;
      if ($("loginContextBanner")) $("loginContextBanner").hidden = true;
    }
    if (modalEl === $("shareScheduleModal")) {
      if (state.shareModal.openedFromHash || extractShareCodeFromUrl()) {
        clearShareHashFromUrl();
        state.shareModal.openedFromHash = false;
      }
    }
    if (modalEl === $("tctdPickerModal")) {
      if (state.tctdModal.debounceTimer) {
        clearTimeout(state.tctdModal.debounceTimer);
        state.tctdModal.debounceTimer = null;
      }
    }
    if (state.activeModal === modalEl) state.activeModal = null;
    if (restoreFocus && state.modalTrigger && typeof state.modalTrigger.focus === "function") {
      state.modalTrigger.focus();
      state.modalTrigger = null;
    }
  }

  function stepSelectedPlan(delta) {
    const clusters = state.result?.clusters || [];
    if (!clusters.length) return;
    closeVariantPopover();
    const idx = clusters.findIndex((c) => c.rank === state.selectedRank);
    const nextIdx = Math.max(0, Math.min(clusters.length - 1, (idx < 0 ? 0 : idx) + delta));
    const nextRank = clusters[nextIdx].rank;
    const changed = nextRank !== state.selectedRank;
    state.selectedRank = nextRank;
    renderPlansRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: true });
    if (changed) pulsePlanRank();
    syncUrlHash();
    document.querySelector(`[data-select-rank="${state.selectedRank}"]`)?.scrollIntoView({ block: "nearest" });
  }

  function resetToDefaultFilter() {
    const defaultPrefs = getDefaultPrefixes();
    const d1Credits = Number(state.result?.summary?.d1_credits || 0);
    const defaultMaxTc = Math.min(30, Math.max(18, Number.isFinite(d1Credits) ? d1Credits : 18));
    applyFilterToControls({
      focus_track: getDefaultFocusTrack(),
      rank_mode: "balanced",
      min_credits: 14,
      max_credits: defaultMaxTc,
      allowed_prefixes: defaultPrefs,
      max_workload: DEFAULT_MAX_WORKLOAD,
      max_d1_edits: 2,
      min_gap_periods: 2,
      exclude_projects: true,
      tier2_mode: DEFAULT_TIER2_MODE,
      retake_min_grade: "C+",
      max_retakes: null,
      allow_retake: true,
      prefer_retake_over_hard_specialty: false,
      allow_d1_edits: true,
      exclude_full: true,
      assume_current_term_passed: true,
      enforce_tctl_gate: true,
      exclude_unmet_kn_specialty: true,
      exclude_political_skip: true,
      enforce_dhnb_japanese_groups: true,
      zero_credit_mode: "auto",
      zero_credit_buckets: [],
      forbid_same_day_switch: false,
      pinned_codes: [],
      excluded_codes: [],
      force_include_codes: [],
      locked_groups: {},
      blocked_sections: [],
      anchor_plan_courses: [],
      anchor_mode: "none",
      friend_targets: [],
      friend_match_mode: "off",
    });
    runSolve();
  }

  function closeThemePopover(restoreFocus = false) {
    const pop = $("themePopover");
    const btn = $("btnThemeToggle");
    if (!pop || pop.hidden) return;
    pop.hidden = true;
    btn?.setAttribute("aria-expanded", "false");
    if (restoreFocus) btn?.focus();
  }

  function openThemePopover(focusActive = false) {
    const pop = $("themePopover");
    const btn = $("btnThemeToggle");
    if (!pop || !btn) return;
    if ($("profilePopover") && !$("profilePopover").hidden) {
      $("profilePopover").hidden = true;
      $("btnProfile")?.setAttribute("aria-expanded", "false");
    }
    if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
      $("mybkMonitorPopover").hidden = true;
      $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
    }
    if ($("alertsPopover") && !$("alertsPopover").hidden) {
      $("alertsPopover").hidden = true;
      $("btnPlanAlerts")?.setAttribute("aria-expanded", "false");
    }
    if ($("scorePopover") && !$("scorePopover").hidden) {
      $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
    }
    if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
      $("exportMenuPopover").hidden = true;
      $("btnExportMenu")?.setAttribute("aria-expanded", "false");
    }
    if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
      $("stepsMorePopover").hidden = true;
      $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
    }
    if ($("rubricPopover") && !$("rubricPopover").hidden) {
      closeRubricPopover();
    }
    if ($("variantPopover") && !$("variantPopover").hidden) {
      closeVariantPopover();
    }
    if ($("slotContextMenu") && !$("slotContextMenu").hidden) {
      closeSlotContextMenu();
    }
    if ($("coursePopover") && !$("coursePopover").hidden) {
      closeCoursePopover();
    }
    if ($("updatesPopover") && !$("updatesPopover").hidden) {
      closeUpdatesPopover();
    }
    if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
      closeInlineHelpPopover();
    }
    pop.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    syncSfxToggleUi();
    syncCustomStudioUi();
    const isCustom = getActiveThemeId() === CUSTOM_THEME_ID;
    setThemePopoverTab(isCustom ? "custom" : "presets", false);
    if (focusActive) {
      if (isCustom) {
        $("tabThemeCustom")?.focus();
      } else {
        const activeOpt =
          pop.querySelector('#themeRadioGroup [role="radio"][aria-checked="true"]') ||
          pop.querySelector('#themeRadioGroup [role="radio"]');
        activeOpt?.focus();
      }
    }
  }

  /* ---- Global Event Bindings ---- */
  document.addEventListener("click", (e) => {
    const helpBtn = e.target.closest(".inline-help-btn");
    if (helpBtn) {
      e.preventDefault();
      e.stopPropagation();
      closeThemePopover(false);
      closeUpdatesPopover();
      if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
        $("mybkMonitorPopover").hidden = true;
        $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
      }
      toggleInlineHelpForTrigger(helpBtn);
      return;
    }
    if ($("themePopover") && !$("themePopover").hidden && !e.target.closest("#themeAnchor")) {
      closeThemePopover(false);
    }
    if (
      $("inlineHelpPopover") &&
      !$("inlineHelpPopover").hidden &&
      !e.target.closest("#inlineHelpPopover")
    ) {
      closeInlineHelpPopover();
    }
    if (
      $("updatesPopover") &&
      !$("updatesPopover").hidden &&
      !e.target.closest("#updatesAnchor") &&
      !e.target.closest("[data-open-updates-pop]")
    ) {
      closeUpdatesPopover();
    }
    if (!$("profilePopover").hidden && !e.target.closest("#profileAnchor")) {
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
    }
    if (
      $("mybkMonitorPopover") &&
      !$("mybkMonitorPopover").hidden &&
      !e.target.closest("#mybkMonitorAnchor")
    ) {
      $("mybkMonitorPopover").hidden = true;
      $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
    }
    if (!$("alertsPopover").hidden && !e.target.closest("#alertsAnchor")) {
      $("alertsPopover").hidden = true;
      $("btnPlanAlerts").setAttribute("aria-expanded", "false");
    }
    if ($("scorePopover") && !$("scorePopover").hidden && !e.target.closest("#scoreAnchor")) {
      $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
    }
    if ($("exportMenuPopover") && !$("exportMenuPopover").hidden && !e.target.closest("#exportMenuAnchor")) {
      $("exportMenuPopover").hidden = true;
      $("btnExportMenu")?.setAttribute("aria-expanded", "false");
    }
    if ($("stepsMorePopover") && !$("stepsMorePopover").hidden && !e.target.closest("#stepsMoreAnchor")) {
      $("stepsMorePopover").hidden = true;
      $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
    }
    if (
      $("rubricPopover") &&
      !$("rubricPopover").hidden &&
      !e.target.closest("#rubricPopover") &&
      !e.target.closest("#btnRubric")
    ) {
      closeRubricPopover();
    }
    if (
      $("variantPopover") &&
      !$("variantPopover").hidden &&
      !e.target.closest("#variantPopover") &&
      !e.target.closest("#btnVariantLabel")
    ) {
      closeVariantPopover();
    }
    if (
      $("slotContextMenu") &&
      !$("slotContextMenu").hidden &&
      !e.target.closest("#slotContextMenu") &&
      Date.now() - (state.slotCtxOpenedAt || 0) > 260
    ) {
      closeSlotContextMenu();
    }
    if (
      !$("coursePopover").hidden &&
      !e.target.closest("#coursePopover") &&
      !e.target.closest("[data-slot]") &&
      Date.now() - (state.coursePopOpenedAt || 0) > 260
    ) {
      closeCoursePopover();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (appErrorOverlayOpen) {
      const overlay = $("appErrorOverlay");
      if (e.key === "Escape") {
        e.preventDefault();
        const confirmBox = $("appErrorResetConfirm");
        if (confirmBox && !confirmBox.hidden) {
          hideStorageResetConfirm(true);
          return;
        }
        if (errRecovery.overlayDismissible) {
          hideAppErrorOverlay(true);
        }
        return;
      }
      if (e.key === "Tab" && overlay) {
        const focusables = getFocusable(overlay);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
      return;
    }

    if (state.activeModal) {
      if (e.key === "Escape") {
        e.preventDefault();
        if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
          closeInlineHelpPopover(true);
          return;
        }
        if (
          state.activeModal === $("settingsDrawer") &&
          $("rubricPopover") &&
          !$("rubricPopover").hidden
        ) {
          closeRubricPopover();
          $("btnRubric")?.focus();
          return;
        }
        closeModal(state.activeModal, true);
        return;
      }
      if (e.key === "Tab") {
        const rubricPop = $("rubricPopover");
        const trapRoot =
          state.activeModal === $("settingsDrawer") &&
          rubricPop &&
          !rubricPop.hidden &&
          rubricPop.contains(document.activeElement)
            ? rubricPop
            : state.activeModal;
        const focusables = getFocusable(trapRoot);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
      return;
    }

    if (e.key === "Escape") {
      if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
        closeInlineHelpPopover(true);
        return;
      }
      if ($("themePopover") && !$("themePopover").hidden) {
        closeThemePopover(true);
      }
      if ($("updatesPopover") && !$("updatesPopover").hidden) {
        closeUpdatesPopover();
      }
      if (!$("coursePopover").hidden) closeCoursePopover();
      if (!$("profilePopover").hidden) {
        $("profilePopover").hidden = true;
        $("btnProfile").setAttribute("aria-expanded", "false");
      }
      if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
        $("mybkMonitorPopover").hidden = true;
        $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
      }
      if (!$("alertsPopover").hidden) {
        $("alertsPopover").hidden = true;
        $("btnPlanAlerts").setAttribute("aria-expanded", "false");
      }
      if ($("scorePopover") && !$("scorePopover").hidden) {
        $("scorePopover").hidden = true;
        $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      }
      if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
        $("exportMenuPopover").hidden = true;
        $("btnExportMenu")?.setAttribute("aria-expanded", "false");
      }
      if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
        $("stepsMorePopover").hidden = true;
        $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
      }
      if ($("rubricPopover") && !$("rubricPopover").hidden) {
        closeRubricPopover();
      }
      if ($("variantPopover") && !$("variantPopover").hidden) {
        closeVariantPopover();
      }
      if ($("slotContextMenu") && !$("slotContextMenu").hidden) {
        closeSlotContextMenu();
      }
      return;
    }

    const active = document.activeElement;
    if (active && (["INPUT", "SELECT", "TEXTAREA"].includes(active.tagName) || active.isContentEditable)) {
      return;
    }
    const anyPopoverOpen =
      ($("themePopover") && !$("themePopover").hidden) ||
      ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) ||
      ($("updatesPopover") && !$("updatesPopover").hidden) ||
      ($("profilePopover") && !$("profilePopover").hidden) ||
      ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) ||
      ($("alertsPopover") && !$("alertsPopover").hidden) ||
      ($("scorePopover") && !$("scorePopover").hidden) ||
      ($("exportMenuPopover") && !$("exportMenuPopover").hidden) ||
      ($("stepsMorePopover") && !$("stepsMorePopover").hidden) ||
      ($("rubricPopover") && !$("rubricPopover").hidden) ||
      ($("variantPopover") && !$("variantPopover").hidden) ||
      ($("slotContextMenu") && !$("slotContextMenu").hidden) ||
      ($("coursePopover") && !$("coursePopover").hidden);
    if (anyPopoverOpen) return;
    if (
      !state.hasWorkspace ||
      state.scanScreenMode !== "hidden" ||
      state.stageView === "gpa" ||
      state.stageView === "bkalendar" ||
      e.ctrlKey ||
      e.metaKey ||
      e.altKey
    ) {
      return;
    }

    if (e.key === "/") {
      e.preventDefault();
      if (state.railCollapsed && state.stageView === "calendar") {
        state.railCollapsed = false;
        applyRailCollapsedState(true);
      }
      (state.railMode === "courses" ? $("inpCandidateSearch") : $("inpClusterSearch"))?.focus();
    } else if ((e.key === "b" || e.key === "B") && state.stageView === "calendar") {
      e.preventDefault();
      state.railCollapsed = !state.railCollapsed;
      applyRailCollapsedState(true);
      sfx()?.playToggle(!state.railCollapsed);
    } else if (e.key === "f" || e.key === "F") {
      e.preventDefault();
      $("btnOpenSettings")?.click();
    } else if (e.key === "ArrowLeft" || e.key === "[" || e.key === "ArrowUp") {
      e.preventDefault();
      state.skipNextCascade = true;
      stepSelectedPlan(-1);
      state.skipNextCascade = false;
    } else if (e.key === "ArrowRight" || e.key === "]" || e.key === "ArrowDown") {
      e.preventDefault();
      state.skipNextCascade = true;
      stepSelectedPlan(1);
      state.skipNextCascade = false;
    }
  });

  window.addEventListener("hashchange", () => {
    const shareCode = extractShareCodeFromUrl();
    if (shareCode) {
      openShareModal("import", { prefillCode: shareCode, autoDecode: true, fromHash: true });
      return;
    }
    if (!state.hasWorkspace) return;
    applyHashToState();
    renderApp();
    if (state.stageView === "bkalendar") {
      initBkalendarViewState();
    }
  });

  // Sonic UX Mute/Unmute Toggle & Volume Control
  $("btnSfxToggle")?.addEventListener("click", () => {
    const engine = sfx();
    if (!engine) return;
    engine.setMuted(!engine.isMuted());
    syncSfxToggleUi();
  });
  $("inpSfxVolume")?.addEventListener("input", (e) => {
    const engine = sfx();
    if (!engine?.setVolume) return;
    const pct = Math.max(0, Math.min(100, Number(e.target.value) || 0));
    engine.setVolume(pct / 100, { preview: false });
    syncSfxToggleUi();
  });
  $("inpSfxVolume")?.addEventListener("change", (e) => {
    const engine = sfx();
    if (!engine?.setVolume) return;
    const pct = Math.max(0, Math.min(100, Number(e.target.value) || 0));
    engine.setVolume(pct / 100, { preview: pct > 0 });
    syncSfxToggleUi();
  });

  // Multi-Theme Switcher Popover & Accessible Radiogroup
  $("btnThemeToggle")?.addEventListener("click", (e) => {
    const pop = $("themePopover");
    if (!pop) return;
    if (pop.hidden) {
      openThemePopover(e.detail === 0);
    } else {
      closeThemePopover(false);
    }
  });
  $("btnThemeToggle")?.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      openThemePopover(true);
    }
  });
  $("btnCloseTheme")?.addEventListener("click", () => {
    closeThemePopover(true);
  });
  $("themeRadioGroup")?.addEventListener("click", (e) => {
    const opt = e.target.closest("[data-theme-choice]");
    if (!opt) return;
    const next = applyTheme(opt.dataset.themeChoice, true);
    sfx()?.playToggle(THEME_MAP[next]?.scheme === "dark");
  });
  $("themeRadioGroup")?.addEventListener("keydown", (e) => {
    const group = $("themeRadioGroup");
    if (!group) return;
    const opts = Array.from(group.querySelectorAll('[role="radio"][data-theme-choice]'));
    if (!opts.length) return;
    const current = e.target.closest('[role="radio"][data-theme-choice]');
    const idx = Math.max(0, opts.indexOf(current));

    let nextIdx = -1;
    if (e.key === "ArrowDown" || e.key === "ArrowRight") {
      nextIdx = (idx + 1) % opts.length;
    } else if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
      nextIdx = (idx - 1 + opts.length) % opts.length;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = opts.length - 1;
    }

    if (nextIdx >= 0) {
      e.preventDefault();
      const target = opts[nextIdx];
      target.focus();
      applyTheme(target.dataset.themeChoice, true);
      return;
    }

    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (current) {
        const next = applyTheme(current.dataset.themeChoice, true);
        sfx()?.playToggle(THEME_MAP[next]?.scheme === "dark");
      }
      closeThemePopover(true);
      return;
    }

    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeThemePopover(true);
    }
  });

  // Custom Theme Studio Tabs & Controls
  $("themeModeTabs")?.addEventListener("click", (e) => {
    const tab = e.target.closest("[data-theme-tab]");
    if (!tab) return;
    setThemePopoverTab(tab.dataset.themeTab, false);
    sfx()?.playTap();
  });
  $("themeModeTabs")?.addEventListener("keydown", (e) => {
    const tabs = Array.from(document.querySelectorAll('#themeModeTabs [role="tab"]'));
    if (!tabs.length) return;
    const current = e.target.closest('[role="tab"]');
    const idx = Math.max(0, tabs.indexOf(current));
    let nextIdx = -1;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      nextIdx = (idx + 1) % tabs.length;
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      nextIdx = (idx - 1 + tabs.length) % tabs.length;
    } else if (e.key === "Home") {
      nextIdx = 0;
    } else if (e.key === "End") {
      nextIdx = tabs.length - 1;
    }
    if (nextIdx >= 0) {
      e.preventDefault();
      setThemePopoverTab(tabs[nextIdx].dataset.themeTab, true);
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeThemePopover(true);
    }
  });

  $("btnCustomApply")?.addEventListener("click", () => {
    applyTheme(CUSTOM_THEME_ID, true);
    sfx()?.playTap();
  });

  $("customCanvasPicker")?.addEventListener("input", (e) => {
    setCustomTheme({ canvas: e.target.value }, true);
  });
  $("customSurfacePicker")?.addEventListener("input", (e) => {
    setCustomTheme({ surface: e.target.value, autoSurface: false }, true);
  });
  $("customAccentPicker")?.addEventListener("input", (e) => {
    setCustomTheme({ accent: e.target.value }, true);
  });

  $("customAutoSurface")?.addEventListener("change", (e) => {
    setCustomTheme({ autoSurface: Boolean(e.target.checked) }, true);
  });

  function bindCustomHexInput(inputEl, channel) {
    if (!inputEl) return;
    inputEl.addEventListener("input", () => {
      const valid = normalizeHexInput(inputEl.value);
      if (valid) {
        inputEl.classList.remove("is-invalid");
        inputEl.setAttribute("aria-invalid", "false");
        if (channel === "surface") {
          setCustomTheme({ surface: valid, autoSurface: false }, true);
        } else {
          setCustomTheme({ [channel]: valid }, true);
        }
      } else {
        inputEl.classList.add("is-invalid");
        inputEl.setAttribute("aria-invalid", "true");
      }
    });
    inputEl.addEventListener("blur", () => {
      const valid = normalizeHexInput(inputEl.value);
      if (valid) {
        inputEl.value = valid.toUpperCase();
        inputEl.classList.remove("is-invalid");
        inputEl.setAttribute("aria-invalid", "false");
        if (valid !== customThemeConfig[channel]) {
          if (channel === "surface") {
            setCustomTheme({ surface: valid, autoSurface: false }, true);
          } else {
            setCustomTheme({ [channel]: valid }, true);
          }
        }
      } else {
        inputEl.value = customThemeConfig[channel].toUpperCase();
        inputEl.classList.remove("is-invalid");
        inputEl.setAttribute("aria-invalid", "false");
      }
    });
    inputEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        inputEl.blur();
      }
    });
  }

  bindCustomHexInput($("customCanvasHex"), "canvas");
  bindCustomHexInput($("customSurfaceHex"), "surface");
  bindCustomHexInput($("customAccentHex"), "accent");

  $("customBasePresets")?.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-custom-base]");
    if (!chip) return;
    setCustomTheme({ canvas: chip.dataset.customBase }, true);
    sfx()?.playTap();
  });

  $("customAccentDots")?.addEventListener("click", (e) => {
    const dot = e.target.closest("[data-custom-accent]");
    if (!dot) return;
    setCustomTheme({ accent: dot.dataset.customAccent }, true);
    sfx()?.playTap();
  });

  $("customSurfaceStyleGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-surface-style]");
    if (!btn) return;
    setCustomTheme({ surfaceStyle: btn.dataset.customSurfaceStyle }, true);
    sfx()?.playTap();
  });

  $("customRadiusGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-radius]");
    if (!btn) return;
    setCustomTheme({ radiusPreset: btn.dataset.customRadius }, true);
    sfx()?.playTap();
  });

  $("customSlotPaletteGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-slot-palette]");
    if (!btn) return;
    setCustomTheme({ slotPalette: btn.dataset.customSlotPalette }, true);
    sfx()?.playTap();
  });

  $("customAtmosphereGroup")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-custom-atmosphere]");
    if (!btn) return;
    setCustomTheme({ atmosphere: btn.dataset.customAtmosphere }, true);
    sfx()?.playTap();
  });

  $("customAutoGuard")?.addEventListener("change", (e) => {
    setCustomTheme({ autoGuard: Boolean(e.target.checked) }, true);
  });

  $("btnCustomSavePreset")?.addEventListener("click", () => {
    saveCurrentCustomPreset();
    showToast("Đã lưu bộ phối màu vào máy");
    sfx()?.playTap();
  });

  $("customSavedList")?.addEventListener("click", (e) => {
    const del = e.target.closest("[data-saved-custom-delete]");
    if (del) {
      e.stopPropagation();
      deleteSavedCustomPreset(del.dataset.savedCustomDelete);
      sfx()?.playTap();
      return;
    }
    const apply = e.target.closest("[data-saved-custom-apply]");
    if (!apply) return;
    const found = loadSavedCustomPresets().find((item) => item.id === apply.dataset.savedCustomApply);
    if (!found) return;
    setCustomTheme(found, true);
    sfx()?.playTap();
  });

  $("btnCustomCopyCode")?.addEventListener("click", async () => {
    const code = encodeCustomThemeCode(customThemeConfig);
    try {
      await navigator.clipboard.writeText(code);
      showToast("Đã sao chép mã giao diện");
    } catch {
      const inp = $("inpCustomThemeCode");
      const row = $("customImportRow");
      if (row && inp) {
        row.hidden = false;
        inp.value = code;
        inp.focus();
        inp.select();
      }
      showToast("Đã hiện mã giao diện để sao chép");
    }
    sfx()?.playTap();
  });

  $("btnCustomPasteCode")?.addEventListener("click", () => {
    const row = $("customImportRow");
    const inp = $("inpCustomThemeCode");
    if (!row || !inp) return;
    row.hidden = !row.hidden;
    if (!row.hidden) {
      inp.classList.remove("is-invalid");
      inp.value = "";
      inp.focus();
    }
    sfx()?.playTap();
  });

  function applyCustomImportCodeFromInput() {
    const inp = $("inpCustomThemeCode");
    const row = $("customImportRow");
    if (!inp) return;
    const decoded = decodeCustomThemeCode(inp.value);
    if (!decoded) {
      inp.classList.add("is-invalid");
      showToast("Mã giao diện không hợp lệ (cần bắt đầu bằng BKTHEME1:)", "error");
      return;
    }
    inp.classList.remove("is-invalid");
    setCustomTheme(decoded, true);
    if (row) row.hidden = true;
    showToast("Đã áp dụng mã giao diện");
    sfx()?.playTap();
  }

  $("btnCustomImportApply")?.addEventListener("click", applyCustomImportCodeFromInput);
  $("inpCustomThemeCode")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      applyCustomImportCodeFromInput();
    }
  });

  $("btnCustomSeedFromPreset")?.addEventListener("click", () => {
    seedCustomFromPreset(lastPresetThemeId, true);
    sfx()?.playTap();
  });

  $("btnCustomReset")?.addEventListener("click", () => {
    resetCustomTheme(true);
    sfx()?.playTap();
  });

  // Delegated Toggle Switch & Checklist Sound (only on trusted user toggles)
  document.addEventListener("change", (e) => {
    if (!e.isTrusted) return;
    const t = e.target;
    if (t?.matches?.(".ui-switch-input, .step-check")) {
      sfx()?.playToggle(Boolean(t.checked));
    }
  });

  // Delegated Pointer-Only Deliberate UI Tap Sound (never keyboard/hover/typing)
  document.addEventListener("click", (e) => {
    if (!isPointerTrigger(e)) return;
    const hit = e.target?.closest?.(
      "#btnLandingSubmit, #btnStartScan, #btnScanEnterNow, #btnScanRetry, #btnScanRetryEdge, #btnOpenCatalogLanding, .rail-tab, #quickPresets [data-preset], .plan-card, .slot-block, #btnPrevPlan, #btnNextPlan, .variant-arrow, .variant-label-btn, .credit-chip, .excluded-cat-chip, #btnOpenSettings, #btnThemeToggle, #btnProfile, #btnToggleConflicts, #btnExpandAllConflicts"
    );
    if (hit && !hit.disabled) {
      sfx()?.playTap();
    }
  });

  // Popovers & Modals
  $("btnProfile").addEventListener("click", () => {
    const open = $("profilePopover").hidden;
    if (open) closeThemePopover(false);
    $("profilePopover").hidden = !open;
    $("btnProfile").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseProfile").addEventListener("click", () => {
    $("profilePopover").hidden = true;
    $("btnProfile").setAttribute("aria-expanded", "false");
  });

  $("btnLogoutMybk")?.addEventListener("click", async () => {
    try {
      const data = await apiPost("/api/session/logout_mybk", {});
      state.hasMybkSession = Boolean(data.has_mybk_session);
      state.mybkSessionAgeSeconds = null;
      state.studentName = "";
      state.forceAccountSwitch = false;
      state.loginContext = "default";
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
      updateHeaderStudentGreeting();
      applyDeploymentModeUi();
      showToast("Đã đăng xuất phiên MyBK — lịch hiện tại vẫn được giữ");
    } catch (err) {
      showToast(`Không thể đăng xuất phiên MyBK: ${err.message}`, "error");
    }
  });

  $("btnClearSession")?.addEventListener("click", async () => {
    try {
      const data = await apiPost("/api/session/clear", {});
      if (data.csrf_token) {
        csrfToken = data.csrf_token;
        document.querySelector('meta[name="csrf-token"]')?.setAttribute("content", csrfToken);
      }
      state.studentName = "";
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      state.forceIncludeCodes.clear();
      state.lockedGroups = {};
      state.blockedSections = [];
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      state.friendTargets = [];
      state.friendMatchMode = "off";
      state.scanInlineMode = false;
      stopScanProgressStream();
      resetVariantState();
      state.selectedRank = 1;
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      monitorState.webhook = {
        loaded: false,
        loading: false,
        busy: false,
        configured: false,
        masked: "",
        notify_on: "green",
        expires_at: null,
        last_sent_at: null,
        send_count: 0,
      };
      if ($("inpMonitorWebhookUrl")) $("inpMonitorWebhookUrl").value = "";
      renderMonitorWebhookUi();
      if (typeof resetRadarClientState === "function") resetRadarClientState();
      $("profilePopover").hidden = true;
      $("btnProfile").setAttribute("aria-expanded", "false");
      renderScanScreen("hidden");
      renderInlineScanBanner("hidden");
      await refreshState();
      showToast("Đã xóa sạch dữ liệu phiên khỏi RAM");
    } catch (err) {
      showToast(`Không thể xóa phiên: ${err.message}`, "error");
    }
  });

  $("btnPlanAlerts").addEventListener("click", () => {
    const open = $("alertsPopover").hidden;
    if (open) {
      closeThemePopover(false);
      if ($("scorePopover") && !$("scorePopover").hidden) {
        $("scorePopover").hidden = true;
        $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      }
      if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
        $("exportMenuPopover").hidden = true;
        $("btnExportMenu")?.setAttribute("aria-expanded", "false");
      }
      if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
        $("stepsMorePopover").hidden = true;
        $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
      }
      closeVariantPopover();
    }
    $("alertsPopover").hidden = !open;
    $("btnPlanAlerts").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseAlerts").addEventListener("click", () => {
    $("alertsPopover").hidden = true;
    $("btnPlanAlerts").setAttribute("aria-expanded", "false");
  });

  $("btnPlanScore")?.addEventListener("click", () => {
    const pop = $("scorePopover");
    if (!pop) return;
    const open = pop.hidden;
    if (open) {
      closeThemePopover(false);
      if (!$("alertsPopover").hidden) {
        $("alertsPopover").hidden = true;
        $("btnPlanAlerts").setAttribute("aria-expanded", "false");
      }
      if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
        $("exportMenuPopover").hidden = true;
        $("btnExportMenu")?.setAttribute("aria-expanded", "false");
      }
      if ($("stepsMorePopover") && !$("stepsMorePopover").hidden) {
        $("stepsMorePopover").hidden = true;
        $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
      }
      closeVariantPopover();
    }
    pop.hidden = !open;
    $("btnPlanScore").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseScore")?.addEventListener("click", () => {
    if ($("scorePopover")) $("scorePopover").hidden = true;
    $("btnPlanScore")?.setAttribute("aria-expanded", "false");
  });

  $("btnRubric")?.addEventListener("click", (e) => {
    e.stopPropagation();
    const pop = $("rubricPopover");
    if (!pop) return;
    const open = pop.hidden;
    pop.hidden = !open;
    $("btnRubric").setAttribute("aria-expanded", String(open));
  });
  $("btnCloseRubric")?.addEventListener("click", (e) => {
    e.stopPropagation();
    closeRubricPopover();
    $("btnRubric")?.focus();
  });
  $("rubricPopover")?.addEventListener("click", (e) => {
    const tabBtn = e.target.closest("[data-rubric-tab]");
    if (!tabBtn) return;
    const activeTab = tabBtn.dataset.rubricTab;
    $("rubricPopover").querySelectorAll("[data-rubric-tab]").forEach((btn) => {
      const on = btn.dataset.rubricTab === activeTab;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    if ($("rubricWorkloadPane")) $("rubricWorkloadPane").hidden = activeTab !== "workload";
    if ($("rubricRankingPane")) $("rubricRankingPane").hidden = activeTab !== "ranking";
  });

  /* ---- All-13-Faculties / 68-Majors Program Explorer Modal ---- */
  function getCatalogEntries() {
    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const entries = [];
    for (const fac of faculties) {
      const majors = Array.isArray(fac.majors) ? fac.majors : [];
      for (const maj of majors) {
        const cohorts = Array.isArray(maj.cohorts)
          ? [...maj.cohorts].sort((a, b) => Number(b.cohort_year || 0) - Number(a.cohort_year || 0))
          : [];
        entries.push({
          facultyId: String(fac.id ?? ""),
          facultyName: String(fac.name ?? ""),
          majorId: String(maj.id ?? ""),
          majorKey: `${String(fac.id ?? "")}::${String(maj.id ?? "")}`,
          majorName: String(maj.name ?? ""),
          cohorts,
        });
      }
    }
    return entries;
  }

  function getFilteredCatalogEntries() {
    const all = getCatalogEntries();
    const facFilter = state.catalogFacultyId || "ALL";
    const q = foldVi(state.catalogQuery).trim();
    return all.filter((entry) => {
      if (facFilter !== "ALL" && entry.facultyId !== facFilter) return false;
      if (!q) return true;
      const hay = foldVi(
        `${entry.facultyName} ${entry.majorName} ${entry.majorId} ${entry.cohorts
          .map(
            (c) =>
              `${c.cohort || ""} ${c.cohort_year || ""} ${c.applicable_label || ""} ${c.k_range || ""} ${c.birth_years || ""} ${c.start_term || ""} ${c.program_id || ""}`
          )
          .join(" ")}`
      );
      return hay.includes(q);
    });
  }

  function pickDefaultCatalogCohort(cohorts) {
    if (!Array.isArray(cohorts) || !cohorts.length) return null;
    const exact2024 = cohorts.find((c) => Number(c.cohort_year) === 2024);
    if (exact2024) return exact2024;
    const le2025 = cohorts.filter(
      (c) => Number.isFinite(Number(c.cohort_year)) && Number(c.cohort_year) > 0 && Number(c.cohort_year) <= 2025
    );
    if (le2025.length) {
      le2025.sort((a, b) => Number(b.cohort_year) - Number(a.cohort_year));
      return le2025[0];
    }
    return cohorts[0];
  }

  function suggestedSemesterForCohortYear(cohortYear) {
    const y = Number(cohortYear);
    if (!Number.isFinite(y) || y <= 0) return 4;
    if (y >= 2026) return 2;
    if (y === 2025 || y === 2024) return 4;
    if (y === 2023) return 6;
    return 7;
  }

  function applySuggestedSemesterForCohort(cohortObj) {
    if (state.catalogSemesterTouched) return;
    const semSel = $("selCatalogSemester");
    if (!semSel || !cohortObj) return;
    const suggested = String(suggestedSemesterForCohortYear(cohortObj.cohort_year));
    if (Array.from(semSel.options).some((o) => o.value === suggested)) {
      semSel.value = suggested;
    }
  }

  function updateCatalogSelectionSummary() {
    const sumEl = $("catalogSelectedSummary");
    const cohortSel = $("selCatalogCohort");
    const loadBtn = $("btnLoadProgramDemo");
    const entries = getCatalogEntries();
    const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
    const programId = cohortSel?.value || "";
    const semVal = $("selCatalogSemester")?.value || "4";

    if (!chosen || !programId) {
      if (sumEl) {
        sumEl.textContent = "Chọn một ngành và khóa CTĐT";
        sumEl.title = "";
      }
      if (loadBtn) loadBtn.disabled = true;
      return;
    }
    const cohortObj = chosen.cohorts.find((c) => String(c.program_id) === programId);
    const cohortText = formatCohortLabel(cohortObj?.cohort || cohortObj?.cohort_year || "");
    if (sumEl) {
      let summaryText = "";
      if (cohortObj && (cohortObj.k_range || cohortObj.birth_years || cohortObj.start_term)) {
        const rangeDetail = [
          cohortObj.birth_years ? String(cohortObj.birth_years).trim() : "",
          cohortObj.start_term ? `từ ${String(cohortObj.start_term).trim()}` : "",
        ]
          .filter(Boolean)
          .join(" · ");
        const applyHead = cohortObj.k_range
          ? `Áp dụng: ${cohortObj.k_range}${rangeDetail ? ` (${rangeDetail})` : ""}`
          : `Áp dụng: ${rangeDetail}`;
        const statParts = [applyHead];
        if (cohortObj.courses_count != null) statParts.push(`${cohortObj.courses_count} môn`);
        if (cohortObj.total_credits != null) statParts.push(`${cohortObj.total_credits} TC`);
        summaryText = statParts.join(" · ");
      } else {
        const fallbackParts = [
          chosen.majorName,
          cohortObj?.applicable_label || cohortText,
          cohortObj?.courses_count != null ? `${cohortObj.courses_count} môn` : "",
          cohortObj?.total_credits != null ? `${cohortObj.total_credits} TC` : "",
          `HK ${semVal}`,
        ].filter(Boolean);
        summaryText = fallbackParts.join(" · ");
      }
      sumEl.textContent = summaryText;
      sumEl.title = summaryText;
    }
    if (loadBtn) loadBtn.disabled = false;
  }

  function renderCatalogCohortSelect() {
    const sel = $("selCatalogCohort");
    if (!sel) return;
    const entries = getCatalogEntries();
    const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
    if (!chosen || !chosen.cohorts.length) {
      sel.innerHTML = `<option value="">Chọn ngành trước</option>`;
      sel.disabled = true;
      updateCatalogSelectionSummary();
      return;
    }

    const activeProgId = String(state.workspaceMeta?.program_id || "");
    const prevVal = sel.value;
    sel.disabled = false;
    sel.innerHTML = chosen.cohorts
      .map((c) => {
        const baseLabel =
          String(c.applicable_label || "").trim() ||
          String(c.cohort || "").trim() ||
          formatCohortLabel(c.cohort_year || c.program_id);
        const tcPart = c.total_credits != null ? ` · ${c.total_credits} TC` : "";
        return `<option value="${escapeHtml(String(c.program_id))}">${escapeHtml(baseLabel)}${escapeHtml(tcPart)}</option>`;
      })
      .join("");

    const validIds = new Set(chosen.cohorts.map((c) => String(c.program_id)));
    if (prevVal && validIds.has(prevVal)) {
      sel.value = prevVal;
    } else if (activeProgId && validIds.has(activeProgId)) {
      sel.value = activeProgId;
    } else {
      const defCohort = pickDefaultCatalogCohort(chosen.cohorts);
      sel.value = String((defCohort || chosen.cohorts[0]).program_id);
    }
    const selectedCohort = chosen.cohorts.find((c) => String(c.program_id) === sel.value);
    applySuggestedSemesterForCohort(selectedCohort);
    updateCatalogSelectionSummary();
  }

  function renderCatalogMajorList() {
    const listEl = $("catalogMajorList");
    const countEl = $("catalogMajorCount");
    if (!listEl) return;

    const filtered = getFilteredCatalogEntries();
    const showFacName = (state.catalogFacultyId || "ALL") === "ALL";
    if (countEl) {
      countEl.textContent = `${filtered.length} ngành`;
    }

    if (!filtered.length) {
      state.catalogMajorKey = null;
      listEl.innerHTML = `<div class="empty-state">Không tìm thấy ngành khớp từ khóa.</div>`;
      renderCatalogCohortSelect();
      return;
    }

    if (!filtered.some((e) => e.majorKey === state.catalogMajorKey)) {
      state.catalogMajorKey = filtered[0].majorKey;
    }

    listEl.innerHTML = filtered
      .map((entry) => {
        const isSel = entry.majorKey === state.catalogMajorKey;
        const latest = entry.cohorts[0];
        const metaParts = [];
        if (entry.cohorts.length) metaParts.push(`${entry.cohorts.length} khóa`);
        if (latest?.total_credits != null) metaParts.push(`${latest.total_credits} TC`);
        return `
          <button type="button" class="catalog-major-item${isSel ? " is-selected" : ""}" data-catalog-major="${escapeHtml(entry.majorKey)}" role="option" aria-selected="${isSel ? "true" : "false"}">
            <span class="catalog-major-main">
              <span class="catalog-major-name">${escapeHtml(entry.majorName)}</span>
              ${showFacName && entry.facultyName ? `<span class="catalog-major-fac">${escapeHtml(entry.facultyName)}</span>` : ""}
            </span>
            <span class="catalog-major-meta num">${escapeHtml(metaParts.join(" · "))}</span>
          </button>`;
      })
      .join("");

    renderCatalogCohortSelect();
  }

  function updateCatalogMetaBadge(metaOverride = null) {
    const badgeEl = $("catalogMetaBadge");
    if (!badgeEl) return;
    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const meta = { ...(state.catalogPrograms?.meta || {}), ...(metaOverride || {}) };
    const totalFac = meta.total_faculties ?? meta.faculties_count ?? faculties.length;
    const totalMaj =
      meta.total_majors ??
      meta.majors_count ??
      faculties.reduce((acc, f) => acc + (f.majors?.length || 0), 0);
    const overlayCount = Number(meta.overlay_count ?? 0);
    if (totalFac > 0 && totalMaj > 0) {
      badgeEl.textContent =
        overlayCount > 0
          ? `${totalFac} Khoa · ${totalMaj} ngành (+${overlayCount} mới)`
          : `${totalFac} Khoa · ${totalMaj} ngành`;
    }
  }

  function renderCatalogFacultySelect() {
    const sel = $("selCatalogFaculty");
    if (!sel) return;
    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const meta = state.catalogPrograms?.meta || {};
    const totalFac = meta.total_faculties ?? meta.faculties_count ?? faculties.length;
    const totalMaj =
      meta.total_majors ??
      meta.majors_count ??
      faculties.reduce((acc, f) => acc + (f.majors?.length || 0), 0);

    updateCatalogMetaBadge(meta);

    const opts = [
      `<option value="ALL">Tất cả ${totalFac} Khoa (${totalMaj} ngành)</option>`,
      ...faculties.map(
        (f) =>
          `<option value="${escapeHtml(String(f.id))}">${escapeHtml(String(f.name))} (${Array.isArray(f.majors) ? f.majors.length : 0} ngành)</option>`
      ),
    ];
    sel.innerHTML = opts.join("");
    const validFacIds = new Set(["ALL", ...faculties.map((f) => String(f.id))]);
    if (!validFacIds.has(state.catalogFacultyId)) {
      state.catalogFacultyId = "ALL";
    }
    sel.value = state.catalogFacultyId;
  }

  function catalogUpdateKindBadge(kind) {
    if (kind === "new_major") return `<span class="pill pill-emerald">Ngành mới</span>`;
    if (kind === "new_cohort") return `<span class="pill pill-blue">Khóa mới</span>`;
    return `<span class="pill pill-amber">Cập nhật PDF</span>`;
  }

  function renderCatalogUpdatesPanel() {
    const panel = $("catalogUpdatesPanel");
    if (!panel) return;
    panel.classList.remove("is-uptodate", "is-error");

    if (state.catalogUpdatesChecking) {
      panel.hidden = false;
      panel.innerHTML = `
        <div class="catalog-updates-head">
          <span class="catalog-updates-status">
            <span class="spinner spinner-sm" aria-hidden="true"></span>
            <span>Đang kiểm tra CTĐT mới trên hcmut.edu.vn...</span>
          </span>
        </div>`;
      return;
    }

    if (state.catalogUpdatesError) {
      panel.hidden = false;
      panel.classList.add("is-error");
      panel.innerHTML = `
        <div class="catalog-updates-head">
          <span class="catalog-updates-status">Không thể kiểm tra hcmut.edu.vn: ${escapeHtml(state.catalogUpdatesError)}</span>
          <button type="button" class="icon-btn" data-close-updates aria-label="Đóng thông báo cập nhật">×</button>
        </div>`;
      return;
    }

    const res = state.catalogUpdatesResult;
    if (!res) {
      panel.hidden = true;
      panel.innerHTML = "";
      return;
    }

    const updates = Array.isArray(res.updates) ? res.updates : [];
    const upToDate = Number(res.up_to_date_count ?? 0);

    if (!updates.length) {
      panel.hidden = false;
      panel.classList.add("is-uptodate");
      panel.innerHTML = `
        <div class="catalog-updates-head">
          <span class="catalog-updates-status num">✓ Đã khớp mới nhất với hcmut.edu.vn (${upToDate} CTĐT)</span>
          <button type="button" class="icon-btn" data-close-updates aria-label="Đóng thông báo cập nhật">×</button>
        </div>`;
      return;
    }

    const isDemo = Boolean(state.publicDemo);
    const demoTip = "Chế độ Demo chỉ cho kiểm tra danh sách, chạy cục bộ để tải thêm CTĐT";
    const anyFetching = state.catalogUpdatesFetchingKeys.size > 0;
    const fetchAllLabel = anyFetching
      ? "Đang tải..."
      : updates.length > 8
        ? "Tải tất cả mới (8 đầu)"
        : "Tải tất cả mới";

    const itemsHtml = updates
      .map((item) => {
        const key = String(item.key || "");
        const fetchingItem = state.catalogUpdatesFetchingKeys.has(key);
        const labelParts = [item.faculty, item.major, item.cohort].filter(Boolean);
        return `
          <div class="catalog-update-item">
            <div class="catalog-update-info">
              ${catalogUpdateKindBadge(item.kind)}
              <span class="catalog-update-label">${escapeHtml(labelParts.join(" · "))}</span>
            </div>
            <button type="button" class="btn btn-secondary btn-xs" data-fetch-key="${escapeHtml(key)}"${isDemo || fetchingItem || anyFetching ? " disabled" : ""}${isDemo ? ` title="${escapeHtml(demoTip)}"` : ""}>
              ${fetchingItem ? "Đang tải..." : "Tải ngay"}
            </button>
          </div>`;
      })
      .join("");

    panel.hidden = false;
    panel.innerHTML = `
      <div class="catalog-updates-head">
        <span class="catalog-updates-status num">Phát hiện ${updates.length} CTĐT mới / cập nhật trên hcmut.edu.vn</span>
        <div class="catalog-updates-head-actions">
          <button type="button" class="btn btn-primary btn-xs" id="btnFetchAllUpdates"${isDemo || anyFetching ? " disabled" : ""}${isDemo ? ` title="${escapeHtml(demoTip)}"` : ""}>${escapeHtml(fetchAllLabel)}</button>
          <button type="button" class="icon-btn" data-close-updates aria-label="Đóng danh sách cập nhật">×</button>
        </div>
      </div>
      ${isDemo ? `<div class="catalog-updates-demo-note">${escapeHtml(demoTip)}.</div>` : ""}
      <div class="catalog-updates-list">${itemsHtml}</div>`;
  }

  async function checkCatalogUpdatesFromHcmut() {
    if (state.catalogUpdatesChecking) return;
    const btn = $("btnCheckCatalogUpdates");
    state.catalogUpdatesChecking = true;
    state.catalogUpdatesError = null;
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Đang kiểm tra...";
    }
    renderCatalogUpdatesPanel();

    try {
      const data = await apiPost("/api/catalog/check_updates", {});
      state.catalogUpdatesResult = data;
    } catch (err) {
      state.catalogUpdatesError = err.message || "Lỗi kết nối";
    } finally {
      state.catalogUpdatesChecking = false;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Cập nhật CTĐT";
      }
      renderCatalogUpdatesPanel();
    }
  }

  async function fetchCatalogUpdateKeys(rawKeys) {
    if (state.publicDemo) {
      showToast("Chế độ Demo chỉ cho kiểm tra danh sách, chạy cục bộ để tải thêm CTĐT");
      return;
    }
    const keys = (Array.isArray(rawKeys) ? rawKeys : [])
      .map((k) => String(k || "").trim())
      .filter(Boolean)
      .slice(0, 8);
    if (!keys.length || state.catalogUpdatesFetchingKeys.size > 0) return;

    keys.forEach((k) => state.catalogUpdatesFetchingKeys.add(k));
    renderCatalogUpdatesPanel();

    try {
      const data = await apiPost("/api/catalog/fetch_updates", { keys });
      const ingested = Array.isArray(data.ingested) ? data.ingested : [];
      const skipped = Array.isArray(data.skipped) ? data.skipped : [];

      if (state.catalogUpdatesResult && Array.isArray(state.catalogUpdatesResult.updates)) {
        const fetchedSet = new Set(keys);
        const skippedKeys = new Set(
          skipped.map((s) => (typeof s === "string" ? s : String(s?.key || "")))
        );
        const removedCount = state.catalogUpdatesResult.updates.filter(
          (u) => fetchedSet.has(String(u.key)) && !skippedKeys.has(String(u.key))
        ).length;
        state.catalogUpdatesResult.updates = state.catalogUpdatesResult.updates.filter(
          (u) => !fetchedSet.has(String(u.key)) || skippedKeys.has(String(u.key))
        );
        state.catalogUpdatesResult.up_to_date_count =
          Number(state.catalogUpdatesResult.up_to_date_count ?? 0) + removedCount;
      }

      state.catalogPrograms = null;
      if (ingested.length > 0) {
        state.catalogFacultyId = "ALL";
        state.catalogQuery = "";
        if ($("inpCatalogSearch")) $("inpCatalogSearch").value = "";
      }
      await ensureCatalogLoaded();
      if (data.meta) updateCatalogMetaBadge(data.meta);

      if (ingested.length > 0) {
        const firstNewId = String(ingested[0].program_id || "");
        if (firstNewId) {
          const match = getCatalogEntries().find((e) =>
            e.cohorts.some((c) => String(c.program_id) === firstNewId)
          );
          if (match) {
            state.catalogMajorKey = match.majorKey;
            renderCatalogMajorList();
            if ($("selCatalogCohort")) {
              $("selCatalogCohort").value = firstNewId;
              const cohortObj = match.cohorts.find((c) => String(c.program_id) === firstNewId);
              applySuggestedSemesterForCohort(cohortObj);
              updateCatalogSelectionSummary();
            }
            $("catalogMajorList")
              ?.querySelector(".catalog-major-item.is-selected")
              ?.scrollIntoView({ block: "nearest" });
          }
        }
        showToast(`Đã tải ${ingested.length} CTĐT mới từ HCMUT`);
      } else if (skipped.length > 0) {
        showToast(`Không tải được CTĐT mới (${skipped.length} mục bỏ qua)`, "error");
      }
    } catch (err) {
      showToast(`Lỗi tải CTĐT từ HCMUT: ${err.message}`, "error");
    } finally {
      state.catalogUpdatesFetchingKeys.clear();
      renderCatalogUpdatesPanel();
    }
  }

  async function ensureCatalogLoaded() {
    const errEl = $("catalogError");
    if (errEl) errEl.hidden = true;

    if (state.catalogPrograms) {
      renderCatalogFacultySelect();
      renderCatalogMajorList();
      return;
    }
    if (state.catalogLoading) return;
    state.catalogLoading = true;
    if ($("catalogMajorList")) {
      $("catalogMajorList").innerHTML = `<div class="empty-state">Đang tải danh mục ngành Bách Khoa...</div>`;
    }
    if ($("catalogMajorCount")) $("catalogMajorCount").textContent = "Đang tải...";
    if ($("btnLoadProgramDemo")) $("btnLoadProgramDemo").disabled = true;

    try {
      const data = await apiGet("/api/catalog/programs");
      if (!data || !Array.isArray(data.faculties)) {
        throw new Error("Danh mục CTĐT không hợp lệ.");
      }
      state.catalogPrograms = data;

      // Preselect active workspace program if present
      const activeProgId = String(state.workspaceMeta?.program_id || "");
      if (activeProgId) {
        const match = getCatalogEntries().find((e) =>
          e.cohorts.some((c) => String(c.program_id) === activeProgId)
        );
        if (match) {
          state.catalogMajorKey = match.majorKey;
        }
      }

      renderCatalogFacultySelect();
      renderCatalogMajorList();
    } catch (err) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = `Không thể tải danh mục ngành: ${err.message}`;
      }
      if ($("catalogMajorList")) {
        $("catalogMajorList").innerHTML = `<div class="empty-state">Không tải được danh mục ngành. Vui lòng thử lại.</div>`;
      }
      if ($("catalogMajorCount")) $("catalogMajorCount").textContent = "0 ngành";
    } finally {
      state.catalogLoading = false;
    }
  }

  function openProgramCatalogModal(triggerEl) {
    if ($("profilePopover") && !$("profilePopover").hidden) {
      $("profilePopover").hidden = true;
      $("btnProfile")?.setAttribute("aria-expanded", "false");
    }
    if ($("mybkMonitorPopover") && !$("mybkMonitorPopover").hidden) {
      $("mybkMonitorPopover").hidden = true;
      $("btnMybkHealthPill")?.setAttribute("aria-expanded", "false");
    }
    state.catalogSemesterTouched = false;
    if ($("catalogError")) $("catalogError").hidden = true;
    openModal($("programCatalogModal"), triggerEl, $("inpCatalogSearch"));
    ensureCatalogLoaded();
  }

  async function loadSelectedProgramDemo() {
    const programId = $("selCatalogCohort")?.value || "";
    const targetSemester = Number($("selCatalogSemester")?.value) || 4;
    const errEl = $("catalogError");
    const loadBtn = $("btnLoadProgramDemo");
    if (!programId) return;

    if (errEl) errEl.hidden = true;
    if (loadBtn) {
      loadBtn.disabled = true;
      loadBtn.textContent = "Đang tải...";
    }

    try {
      const data = await apiPost("/api/workspace/load", {
        source: "program_demo",
        program_id: programId,
        target_semester: targetSemester,
      });

      const entries = getCatalogEntries();
      const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
      const cohortObj = chosen?.cohorts.find((c) => String(c.program_id) === programId);
      const majorLabel = chosen?.majorName || data?.state?.program_name || "ngành đã chọn";
      const cohortLabel = formatCohortLabel(
        cohortObj?.cohort || cohortObj?.cohort_year || data?.state?.cohort_year || ""
      );

      state.creditFilter = "ALL";
      state.clusterQuery = "";
      if ($("inpClusterSearch")) $("inpClusterSearch").value = "";
      state.selectedRank = 1;
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      state.forceIncludeCodes.clear();
      state.lockedGroups = {};
      state.blockedSections = [];
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      resetVariantState();
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      state.stageView = "calendar";
      state.lastPlannerView = "calendar";
      state.mobileTab = "calendar";

      closeModal($("programCatalogModal"), false);

      if (data && data.state && typeof data.state === "object" && data.state.workspace_meta) {
        const mergedState = {
          ...data.state,
          result: data.result ?? data.state.result,
          filter: data.state.filter ?? data.filter,
          has_workspace: data.state.has_workspace ?? true,
        };
        applyStatePayload(mergedState, { applyHash: false });
      } else {
        await refreshState();
      }
      applyBkalAutoDefaults(true);

      const detailParts = [cohortLabel, `HK ${targetSemester}`].filter(Boolean);
      showToast(`Đã tải lịch mẫu ${majorLabel} (${detailParts.join(" · ")})`);
    } catch (err) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = `Không thể tải lịch mẫu: ${err.message}`;
      } else {
        showToast(`Không thể tải lịch mẫu: ${err.message}`, "error");
      }
    } finally {
      if (loadBtn) {
        loadBtn.textContent = "Dùng thử";
        updateCatalogSelectionSummary();
      }
    }
  }

  $("btnOpenCatalogLanding")?.addEventListener("click", (e) => {
    openProgramCatalogModal(e.currentTarget);
  });
  $("btnOpenCatalogPop")?.addEventListener("click", (e) => {
    openProgramCatalogModal(e.currentTarget);
  });
  $("btnCloseCatalogModal")?.addEventListener("click", () => {
    closeModal($("programCatalogModal"), true);
  });
  $("btnCancelCatalogModal")?.addEventListener("click", () => {
    closeModal($("programCatalogModal"), true);
  });
  $("programCatalogModal")?.addEventListener("click", (e) => {
    if (e.target === $("programCatalogModal")) {
      closeModal($("programCatalogModal"), true);
    }
  });
  $("inpCatalogSearch")?.addEventListener("input", (e) => {
    state.catalogQuery = e.target.value || "";
    renderCatalogMajorList();
  });
  $("selCatalogFaculty")?.addEventListener("change", (e) => {
    state.catalogFacultyId = e.target.value || "ALL";
    renderCatalogMajorList();
  });
  $("catalogMajorList")?.addEventListener("click", (e) => {
    const item = e.target.closest("[data-catalog-major]");
    if (!item) return;
    const nextKey = item.dataset.catalogMajor;
    if (!nextKey) return;
    state.catalogMajorKey = nextKey;
    $("catalogMajorList")
      .querySelectorAll("[data-catalog-major]")
      .forEach((btn) => {
        const on = btn.dataset.catalogMajor === nextKey;
        btn.classList.toggle("is-selected", on);
        btn.setAttribute("aria-selected", String(on));
      });
    renderCatalogCohortSelect();
  });
  $("selCatalogCohort")?.addEventListener("change", () => {
    const entries = getCatalogEntries();
    const chosen = entries.find((e) => e.majorKey === state.catalogMajorKey);
    const progId = $("selCatalogCohort")?.value || "";
    const cohortObj = chosen?.cohorts.find((c) => String(c.program_id) === progId);
    applySuggestedSemesterForCohort(cohortObj);
    updateCatalogSelectionSummary();
  });
  $("selCatalogSemester")?.addEventListener("change", () => {
    state.catalogSemesterTouched = true;
    updateCatalogSelectionSummary();
  });
  $("btnLoadProgramDemo")?.addEventListener("click", loadSelectedProgramDemo);

  $("btnCheckCatalogUpdates")?.addEventListener("click", () => {
    checkCatalogUpdatesFromHcmut();
  });
  $("catalogUpdatesPanel")?.addEventListener("click", (e) => {
    if (e.target.closest("[data-close-updates]")) {
      state.catalogUpdatesResult = null;
      state.catalogUpdatesError = null;
      renderCatalogUpdatesPanel();
      return;
    }
    const fetchAllBtn = e.target.closest("#btnFetchAllUpdates");
    if (fetchAllBtn) {
      const updates = Array.isArray(state.catalogUpdatesResult?.updates)
        ? state.catalogUpdatesResult.updates
        : [];
      fetchCatalogUpdateKeys(updates.slice(0, 8).map((u) => u.key));
      return;
    }
    const itemBtn = e.target.closest("[data-fetch-key]");
    if (itemBtn) {
      const key = itemBtn.dataset.fetchKey;
      if (key) fetchCatalogUpdateKeys([key]);
    }
  });

  /* ---- Official Catalog Free Elective (TCTD) Picker Modal ---- */
  const TCTD_MAX_SELECT = 10;

  function renderTctdAuditAndCombos() {
    const tm = state.tctdModal;
    const isAuxMode = tm.mode === "aux";
    const fe = tm.audit || state.result?.free_elective_summary || null;
    const quotaBadge = $("tctdQuotaBadge");
    const stripEl = $("tctdAuditStrip");
    const comboEl = $("tctdComboBar");
    const ineligWrap = $("chkTctdIncludeIneligible")?.closest(".tctd-ineligible-toggle");
    if (ineligWrap) ineligWrap.hidden = isAuxMode;

    if (isAuxMode) {
      if (quotaBadge) {
        quotaBadge.hidden = false;
        quotaBadge.textContent = "Môn phụ / 0 TC";
        quotaBadge.classList.remove("pill-amber", "pill-emerald");
      }
      if (stripEl) {
        stripEl.hidden = true;
        stripEl.innerHTML = "";
      }
      if (comboEl) {
        comboEl.hidden = true;
        comboEl.innerHTML = "";
      }
      if ($("btnTctdQuickPick")) $("btnTctdQuickPick").hidden = true;
      return;
    }

    const quota = Number(fe?.quota || 0);
    const done = Number(fe?.done || 0);
    const rem = Number(fe?.remaining || 0);
    const status = String(
      fe?.status || (quota <= 0 ? "not_required" : rem > 0 ? "needs_plan" : "satisfied")
    );

    if (quotaBadge) {
      if (quota > 0) {
        quotaBadge.hidden = false;
        quotaBadge.textContent = rem > 0 ? `Thiếu ${rem}/${quota} TC` : `Đủ ${done}/${quota} TC ✓`;
        quotaBadge.classList.toggle("pill-amber", rem > 0);
        quotaBadge.classList.toggle("pill-emerald", rem <= 0);
      } else if (fe) {
        quotaBadge.hidden = false;
        quotaBadge.textContent = "Không yêu cầu TCTD";
        quotaBadge.classList.remove("pill-amber", "pill-emerald");
      } else {
        quotaBadge.hidden = true;
      }
    }

    if (stripEl) {
      if (!fe) {
        stripEl.hidden = true;
        stripEl.innerHTML = "";
      } else if (status === "not_required") {
        stripEl.hidden = false;
        stripEl.innerHTML = `<div class="tctd-audit-metrics"><span>CTĐT hiện tại không tách khối Tự chọn tự do riêng (0 TC). Bạn vẫn có thể tra cứu môn ngoài ngành nếu cần.</span></div>`;
      } else {
        const bd = fe.breakdown || {};
        const earned = Number(bd.earned_total ?? done);
        const pending = Number(bd.active || 0) + Number(bd.d1 || 0);
        const pct = quota > 0 ? Math.min(100, Math.round((done / quota) * 100)) : 100;
        const counted = Array.isArray(fe.counted_courses) ? fe.counted_courses : [];
        const inelig = Array.isArray(fe.ineligible_outside_courses)
          ? fe.ineligible_outside_courses
          : [];
        const srcLabels = {
          grade: "Bảng điểm",
          overflow: "Tràn TCCN",
          overflow_pending: "Tràn TCCN (dự kiến)",
          active: "Đang học",
          d1: "Đợt 1",
          plan: "Phương án",
        };
        let detailsHtml = "";
        if (counted.length || inelig.length) {
          const rows = [
            ...counted.map(
              (c) =>
                `<div class="tctd-audit-course-row"><span><strong class="mono">${escapeHtml(c.code)}</strong> · ${escapeHtml(c.name || c.code)}</span><span class="num">+${Number(c.credits || 0)} TC · ${escapeHtml(srcLabels[c.source] || "TCTD")}</span></div>`
            ),
            ...inelig.map(
              (c) =>
                `<div class="tctd-audit-course-row is-ineligible" title="${escapeHtml(c.reason || "")}"><span><strong class="mono">${escapeHtml(c.code)}</strong> · ${escapeHtml(c.name || c.code)}</span><span>⚠ Không tính TCTD</span></div>`
            ),
          ].join("");
          detailsHtml = `<details class="tctd-audit-details"><summary>Chi tiết nguồn tín chỉ (${counted.length} đã tính${inelig.length ? ` · ${inelig.length} chưa tính` : ""}) ▾</summary><div class="tctd-audit-course-list">${rows}</div></details>`;
        }
        stripEl.hidden = false;
        stripEl.innerHTML = `
          <div class="tctd-audit-top">
            <div class="tctd-audit-metrics num">
              <span class="tctd-audit-pill ${earned > 0 ? "is-done" : ""}">Đã đạt ${earned} TC</span>
              ${pending > 0 ? `<span class="tctd-audit-pill">Đang học / Đ1: ${pending} TC</span>` : ""}
              <span class="tctd-audit-pill ${rem > 0 ? "is-need" : "is-done"}">${rem > 0 ? `Còn thiếu ${rem}/${quota} TC` : `Đã đủ ${done}/${quota} TC ✓`}</span>
            </div>
          </div>
          <div class="tctd-audit-bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="Tiến độ tín chỉ tự chọn tự do">
            <div class="tctd-audit-fill ${rem <= 0 ? "is-complete" : ""}" style="width:${pct}%"></div>
          </div>
          ${detailsHtml}`;
      }
    }

    if (comboEl) {
      const combos = Array.isArray(fe?.combos) ? fe.combos : [];
      if (rem > 0 && combos.length) {
        comboEl.hidden = false;
        comboEl.innerHTML = combos
          .map((cb) => {
            const isActive = tm.activeCombo && tm.activeCombo === cb.id;
            const isZero = cb.risk_level === "zero";
            return `<button type="button" class="tctd-combo-chip ${isZero ? "is-zero-risk" : ""} ${isActive ? "is-active" : ""}" data-tctd-combo-action="${escapeHtml(cb.action || "")}" data-tctd-combo-id="${escapeHtml(cb.id || "")}" title="${escapeHtml(cb.hint || cb.title || "")}">${escapeHtml(cb.title || "")}</button>`;
          })
          .join("");
      } else {
        comboEl.hidden = true;
        comboEl.innerHTML = "";
      }
    }

    const quickBtn = $("btnTctdQuickPick");
    if (quickBtn) {
      const picks = Array.isArray(tm.quickPicks) ? tm.quickPicks : [];
      const blockedByPublicDemo = Boolean(state.publicDemo && !tm.isDemo);
      if (rem > 0 && picks.length && !blockedByPublicDemo) {
        const codesTip = picks.map((p) => p.code).join(", ");
        quickBtn.hidden = false;
        quickBtn.disabled = Boolean(tm.submitting || tm.loading);
        quickBtn.textContent = tm.isDemo
          ? `⚡ Xếp nhanh ${picks.length} môn`
          : `⚡ Quét & xếp ${picks.length} môn`;
        quickBtn.title = `Tự chọn top ${picks.length} môn ưu tiên (${codesTip}) để quét lớp mở và đẩy môn khớp giờ vào xếp lịch`;
      } else {
        quickBtn.hidden = true;
      }
    }
  }

  function renderTctdModeTabs() {
    const tm = state.tctdModal;
    const isAux = tm.mode === "aux";
    document.querySelectorAll("#tctdModeTabs [data-tctd-mode]").forEach((btn) => {
      const on = btn.dataset.tctdMode === tm.mode;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    const facWrap = $("tctdFacultyChips");
    if (facWrap) {
      facWrap.hidden = !isAux && tm.mode === "recommended" && !tm.faculty;
    }
    const searchInp = $("inpTctdSearch");
    if (searchInp) {
      searchInp.placeholder = isAux
        ? "Tìm SK1001, SA0004, LA0017, PE1003, Tiếng Nhật hoặc nhập mã..."
        : "Tìm mã hoặc tên môn (IM1021, GE1013, ME4625...)";
    }
  }

  function renderTctdFacultyChips() {
    const container = $("tctdFacultyChips");
    if (!container) return;
    const isAux = state.tctdModal.mode === "aux";
    const active = isAux
      ? String(state.tctdModal.faculty || "").toLowerCase()
      : String(state.tctdModal.faculty || "").toUpperCase();
    const facs = Array.isArray(state.tctdModal.faculties) ? state.tctdModal.faculties : [];
    const allChip = `<button type="button" class="credit-chip tctd-fac-chip ${active === "" ? "is-active" : ""}" data-tctd-faculty="" role="tab" aria-selected="${active === ""}">Tất cả</button>`;
    const facChips = facs
      .map((f) => {
        const rawCode = String(f.code || f.id || f.prefix || "").trim();
        const code = isAux ? rawCode.toLowerCase() : rawCode.toUpperCase();
        if (!code) return "";
        const label = String(f.label || f.name || `${code}*`).trim();
        const cnt = Number(f.count ?? 0);
        const on = active === code;
        const cntHtml = cnt > 0 ? `<span class="tctd-fac-chip-count num">${cnt}</span>` : "";
        return `<button type="button" class="credit-chip tctd-fac-chip ${on ? "is-active" : ""}" data-tctd-faculty="${escapeHtml(code)}" role="tab" aria-selected="${on}">${escapeHtml(label)}${cntHtml}</button>`;
      })
      .join("");
    container.innerHTML = allChip + facChips;
    renderTctdModeTabs();
  }

  function renderTctdSelectedTray() {
    const tray = $("tctdSelectedTray");
    const countEl = $("tctdSelectedCount");
    const chipsEl = $("tctdSelectedChips");
    const submitBtn = $("btnTctdSubmit");
    const footHint = $("tctdFootHint");
    const tm = state.tctdModal;
    const selList = Array.from(tm.selected.values());
    const selCount = selList.length;

    if (tray) tray.hidden = selCount === 0;
    if (countEl) countEl.textContent = `Đã chọn ${selCount}/${TCTD_MAX_SELECT} môn`;
    if (chipsEl) {
      chipsEl.innerHTML = selList
        .map(
          (item) =>
            `<button type="button" class="tctd-sel-chip num" data-tctd-remove="${escapeHtml(item.code)}" title="Bỏ chọn ${escapeHtml(item.code)} — ${escapeHtml(item.name || "")}"><span class="mono">${escapeHtml(item.code)}</span>${item.credits ? ` · ${item.credits} TC` : ""} <span aria-hidden="true">×</span></button>`
        )
        .join("");
    }

    const isDemo = Boolean(tm.isDemo);
    const blockedByPublicDemo = Boolean(state.publicDemo && !isDemo);
    const hasLive = Boolean(tm.hasLiveSession || (!isDemo && !state.publicDemo && state.hasMybkSession));
    if (submitBtn) {
      submitBtn.disabled = blockedByPublicDemo || selCount === 0 || tm.submitting;
      if (blockedByPublicDemo) {
        submitBtn.textContent = "Chỉ xem";
        submitBtn.title = "Demo công khai chỉ đọc không quét lớp mở MyBK";
      } else if (tm.submitting) {
        submitBtn.textContent = isDemo ? "Đang thêm..." : "Đang quét...";
      } else if (isDemo) {
        submitBtn.textContent = selCount > 0 ? `Thêm ${selCount} môn` : "Thêm thử";
        submitBtn.title = "Thêm thử các môn mẫu đã chọn vào lịch";
      } else {
        submitBtn.textContent = selCount > 0 ? `Quét ${selCount} môn` : "Quét thêm";
        submitBtn.title = "Quét lớp mở trên MyBK và thêm các môn đã chọn vào lịch";
      }
    }
    if (footHint) {
      if (blockedByPublicDemo) {
        footHint.textContent = "Demo chỉ đọc — không quét MyBK cho file tải lên.";
      } else if (isDemo) {
        footHint.textContent = "Chế độ Demo · tạo lớp mẫu để xếp lịch ngay.";
      } else if (hasLive) {
        footHint.textContent = "Đang giữ phiên MyBK · chỉ quét lớp mở cho môn đã chọn.";
      } else {
        footHint.textContent = "Chưa đăng nhập MyBK · sẽ mở khung đăng nhập sẵn mã môn.";
      }
    }
  }

  function renderTctdResultsList() {
    const listEl = $("tctdResultsList");
    const countEl = $("tctdResultCount");
    const modeNoteEl = $("tctdModeNote");
    const errEl = $("tctdError");
    const tm = state.tctdModal;
    if (!listEl) return;

    if (errEl) {
      errEl.hidden = !tm.error;
      errEl.textContent = tm.error || "";
    }

    if (modeNoteEl) {
      modeNoteEl.textContent = tm.isQlcnStudent ? "SV Khoa QLCN · ưu tiên TCCN khoa khác" : "";
    }

    if (tm.loading && !tm.items.length) {
      if (countEl) countEl.textContent = "Đang tìm...";
      listEl.innerHTML = `<div class="empty-state">Đang tải...</div>`;
      return;
    }

    const items = Array.isArray(tm.items) ? tm.items : [];
    const customCand =
      tm.customCodeCandidate && typeof tm.customCodeCandidate === "object"
        ? tm.customCodeCandidate
        : null;
    const total = Number(tm.totalMatched || items.length);
    if (countEl) {
      if (!items.length && customCand) {
        countEl.textContent = "1 mã ngoài danh mục";
      } else {
        countEl.textContent =
          total > items.length ? `${items.length}/${total} môn` : `${total} môn`;
      }
    }

    if (!items.length && !customCand) {
      const emptyMsg =
        tm.mode === "aux"
          ? "Không có môn phụ/0 TC khớp. Nhập trực tiếp mã 6 ký tự (VD: SK1001, SA0004, LA2015) để quét trên MyBK."
          : "Không có môn khớp. Thử tab “Tất cả theo Khoa” hoặc bật “Môn không hợp lệ”.";
      listEl.innerHTML = `<div class="empty-state">${emptyMsg}</div>`;
      return;
    }

    const atLimit = tm.selected.size >= TCTD_MAX_SELECT;
    const renderCard = (it, isCustom = false) => {
      const code = String(it.code || "").trim().toUpperCase();
      const name = String(it.name || code).trim();
      const credits = Number(it.credits ?? 0);
      const status = String(it.tctd_status || "needs_approval");
      const kind = String(it.eligibility_kind || "");
      const isAuxItem = kind === "aux_zero_credit" || kind === "aux_custom" || tm.mode === "aux";
      const isWarn = !isAuxItem && (status === "warning" || kind === "conflict" || kind === "blocked");
      const isCautionFound = !isAuxItem && kind === "caution_foundation";
      const gateWarn = String(it.gate_warning || "").trim();
      const conflictWith = String(it.conflict_with || "").trim();
      const note = String(it.tctd_note || it.note || "").trim();
      const fitTags = Array.isArray(it.fit_tags) ? it.fit_tags : [];
      const isSel = tm.selected.has(code);

      let badgeHtml = `<span class="pill pill-neutral tctd-status-badge">Ngoài CTĐT</span>`;
      if (isCustom) {
        badgeHtml = `<span class="pill pill-blue tctd-status-badge">Quét MyBK</span>`;
      } else if (isAuxItem) {
        const auxLbl = String(it.bucket_label || it.eligibility_tag || "Môn phụ").trim();
        badgeHtml = `<span class="pill pill-blue tctd-status-badge">${escapeHtml(auxLbl)}</span>`;
      } else if (kind === "conflict") {
        badgeHtml = `<span class="pill pill-amber tctd-status-badge">⚠ Trùng ${escapeHtml(conflictWith || "CTĐT")}</span>`;
      } else if (isWarn) {
        badgeHtml = `<span class="pill pill-amber tctd-status-badge">⚠ Không hợp lệ</span>`;
      } else if (kind === "exempt") {
        badgeHtml = `<span class="pill pill-emerald tctd-status-badge">Đặc cách</span>`;
      } else if (kind === "qlcn" || String(it.recommended_group || "") === "qlcn_im") {
        const qlcnLabel = tm.programKnown && !tm.isQlcnStudent ? "QLCN · Hợp lệ" : "QLCN";
        badgeHtml = `<span class="pill pill-emerald tctd-status-badge">${qlcnLabel}</span>`;
      } else if (isCautionFound) {
        badgeHtml = `<span class="pill pill-amber tctd-status-badge">⚠ CSN khoa khác</span>`;
      } else if (kind === "major_elective") {
        badgeHtml = `<span class="pill pill-neutral tctd-status-badge">TCCN khoa khác</span>`;
      }

      const gateBadgeHtml = gateWarn
        ? `<span class="pill pill-amber tctd-status-badge">⚠ ${escapeHtml(gateWarn)}</span>`
        : "";
      const inlineTagsHtml = fitTags
        .filter((t) => t && t !== gateWarn)
        .slice(0, 2)
        .map((t) => {
          const low = String(t).toLowerCase();
          const cls =
            low.includes("vừa khít") || low.includes("khớp giờ")
              ? "is-good"
              : low.includes("dư +") ||
                  low.includes("nặng") ||
                  low.includes("csn") ||
                  low.includes("có phí") ||
                  low.includes("cần ") ||
                  low.includes("trùng")
                ? "is-caution"
                : "";
          return `<span class="tctd-fit-tag ${cls}">${escapeHtml(t)}</span>`;
        })
        .join("");

      const demoBlocksCustom = isCustom && Boolean(tm.isDemo);
      const disablePick = (!isSel && atLimit) || demoBlocksCustom;
      const btnTitle = demoBlocksCustom
        ? "Chế độ Demo chỉ hỗ trợ môn trong danh mục; đăng nhập MyBK để quét mã ngoài danh mục."
        : !isSel && atLimit
          ? `Đã đạt giới hạn ${TCTD_MAX_SELECT} môn mỗi lượt`
          : "";
      const creditText =
        credits > 0
          ? `<span class="tctd-item-credits num">${credits} TC</span>`
          : isAuxItem
            ? `<span class="tctd-item-credits num">0 TC</span>`
            : "";
      const inWsTag =
        isAuxItem && it.in_workspace
          ? `<span class="tctd-fit-tag is-good">Đã có trong CTĐT</span>`
          : "";
      const showInlineNote = Boolean(note && (isWarn || isCautionFound || isCustom || isAuxItem));

      return `
          <div class="tctd-item ${isSel ? "is-selected" : ""} ${isWarn || isCautionFound ? "is-warning" : ""} ${isCustom ? "is-custom" : ""}" title="${escapeHtml(note || name)}">
            <div class="tctd-item-main">
              <div class="tctd-item-top">
                <span class="tctd-item-code mono">${escapeHtml(code)}</span>
                ${creditText}
                ${badgeHtml}
                ${inWsTag}
                ${gateBadgeHtml}
                ${inlineTagsHtml}
              </div>
              <div class="tctd-item-name">${escapeHtml(name)}</div>
              ${showInlineNote ? `<div class="tctd-item-note ${isWarn ? "is-warning" : ""}">${escapeHtml(note)}</div>` : ""}
            </div>
            <button
              type="button"
              class="btn btn-sm ${isSel ? "btn-primary" : "btn-secondary"} tctd-pick-btn"
              data-tctd-toggle="${escapeHtml(code)}"
              ${disablePick ? `disabled title="${escapeHtml(btnTitle)}"` : ""}
            >${isSel ? "✓ Đã chọn" : isCustom ? "+ Quét" : "+ Chọn"}</button>
          </div>`;
    };

    const htmlParts = items.map((it) => renderCard(it, false));
    if (customCand) {
      htmlParts.push(renderCard(customCand, true));
    }
    listEl.innerHTML = htmlParts.join("");
  }

  async function fetchTctdCatalogSearch() {
    const tm = state.tctdModal;
    tm.reqSeq += 1;
    const mySeq = tm.reqSeq;
    tm.loading = true;
    tm.error = "";
    renderTctdResultsList();

    const params = new URLSearchParams();
    const effMode = tm.mode || "recommended";
    params.set("mode", effMode);
    if (tm.query) params.set("q", tm.query);
    if (tm.faculty) {
      params.set(effMode === "aux" ? "bucket" : "faculty", tm.faculty);
    }
    params.set("include_ineligible", tm.includeIneligible ? "1" : "0");
    params.set("limit", effMode === "aux" ? "60" : "40");

    try {
      const data = await apiGet(`/api/catalog/tctd-search?${params.toString()}`);
      if (mySeq !== tm.reqSeq) return;
      tm.items = Array.isArray(data?.items) ? data.items : [];
      tm.faculties = Array.isArray(data?.faculties)
        ? data.faculties
        : Array.isArray(data?.buckets)
          ? data.buckets
          : [];
      tm.audit = data?.audit && typeof data.audit === "object" ? data.audit : state.result?.free_elective_summary || null;
      if (Array.isArray(data?.quick_picks) && !tm.query && !tm.faculty) {
        tm.quickPicks = data.quick_picks;
      }
      tm.customCodeCandidate =
        data?.custom_code_candidate && typeof data.custom_code_candidate === "object"
          ? data.custom_code_candidate
          : null;
      tm.totalMatched = Number(data?.total_matched ?? data?.total_matches ?? tm.items.length);
      tm.isQlcnStudent = Boolean(data?.is_qlcn_student);
      tm.programKnown = Boolean(data?.program_known);
      tm.isDemo = Boolean(data?.is_demo);
      if (data?.public_demo !== undefined) state.publicDemo = Boolean(data.public_demo);
      tm.hasLiveSession = Boolean(data?.has_live_session && !state.publicDemo);
      tm.loading = false;
      renderTctdAuditAndCombos();
      renderTctdFacultyChips();
      renderTctdResultsList();
      renderTctdSelectedTray();
    } catch (err) {
      if (mySeq !== tm.reqSeq) return;
      tm.loading = false;
      tm.error = `Không thể tải danh mục TCTD: ${err.message}`;
      renderTctdResultsList();
      renderTctdSelectedTray();
    }
  }

  function openTctdPickerModal(triggerEl) {
    const tm = state.tctdModal;
    if (tm.debounceTimer) {
      clearTimeout(tm.debounceTimer);
      tm.debounceTimer = null;
    }
    tm.mode = "recommended";
    tm.query = "";
    tm.faculty = "";
    tm.includeIneligible = false;
    tm.activeCombo = "";
    tm.quickPicks = [];
    tm.customCodeCandidate = null;
    tm.audit = state.result?.free_elective_summary || null;
    tm.error = "";
    tm.submitting = false;
    tm.selected.clear();
    tm.isDemo = Boolean(state.isDemoWorkspace);
    tm.hasLiveSession = Boolean(!tm.isDemo && !state.publicDemo && state.hasMybkSession);

    if ($("inpTctdSearch")) $("inpTctdSearch").value = "";
    if ($("chkTctdIncludeIneligible")) $("chkTctdIncludeIneligible").checked = false;
    if ($("tctdError")) $("tctdError").hidden = true;

    renderTctdAuditAndCombos();
    renderTctdModeTabs();
    renderTctdSelectedTray();
    openModal($("tctdPickerModal"), triggerEl, $("inpTctdSearch"));
    fetchTctdCatalogSearch();
  }

  function openLoginModalWithExtraCodes(codes, message) {
    if (state.publicDemo) {
      const msg =
        message ||
        "Chế độ Demo công khai chỉ đọc không hỗ trợ quét lớp mở MyBK cho file JSON tải lên. Hãy chuyển sang dữ liệu mẫu (Demo) hoặc chạy ứng dụng cục bộ.";
      state.tctdModal.error = msg;
      renderTctdResultsList();
      renderTctdSelectedTray();
      showToast(msg, "error");
      return;
    }
    const cleanCodes = parseExtraCourseCodesInput(
      Array.isArray(codes) ? codes.join(", ") : String(codes || "")
    );
    closeModal($("tctdPickerModal"), false);
    const extraInput = $("inpScanExtraCodes");
    if (extraInput && cleanCodes.length) {
      const merged = parseExtraCourseCodesInput(`${extraInput.value || ""}, ${cleanCodes.join(", ")}`);
      extraInput.value = merged.join(", ");
    }
    state.forceAccountSwitch = false;
    state.loginContext = "default";
    state.quickRefreshCodes = [];
    state.tkbOnlyScan = false;
    const qrBanner = $("quickRefreshBanner");
    if (qrBanner) {
      qrBanner.hidden = false;
      qrBanner.textContent =
        message ||
        `Đã điền sẵn ${cleanCodes.length} mã môn TCTD (${cleanCodes.join(", ")}). Đăng nhập MyBK để quét lớp mở.`;
    }
    if ($("loginFormError")) $("loginFormError").hidden = true;
    applyDeploymentModeUi();
    openModal(
      $("loginModal"),
      $("btnOpenTctdPicker"),
      state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
    );
    showToast(message || "Cần đăng nhập MyBK để quét lớp mở cho các mã môn vừa chọn.");
  }

  async function submitTctdSelectedCourses() {
    const tm = state.tctdModal;
    const codes = Array.from(tm.selected.keys());
    if (!codes.length || tm.submitting) return;
    if (state.publicDemo && !tm.isDemo) {
      tm.error =
        "Chế độ Demo công khai chỉ đọc không hỗ trợ quét lớp mở MyBK cho file JSON tải lên. Hãy chuyển sang dữ liệu mẫu (Demo) hoặc chạy ứng dụng cục bộ.";
      renderTctdResultsList();
      renderTctdSelectedTray();
      showToast(tm.error, "error");
      return;
    }

    tm.submitting = true;
    tm.error = "";
    renderTctdSelectedTray();
    if ($("tctdError")) $("tctdError").hidden = true;

    try {
      const data = await apiPost("/api/workspace/fetch-extra-courses", {
        codes,
        force_include: false,
      });

      if (data && data.needs_login) {
        tm.submitting = false;
        openLoginModalWithExtraCodes(data.codes || codes, data.message);
        return;
      }

      if (!data || !data.ok) {
        throw new Error(data?.message || data?.error || "Không thể thêm môn TCTD.");
      }

      tm.selected.clear();
      closeModal($("tctdPickerModal"), false);
      if (data.state && typeof data.state === "object") {
        applyStatePayload(data.state, { applyHash: false });
      } else {
        await refreshState();
      }
      sfx()?.playPop("in");

      const added = Array.isArray(data.added_codes) ? data.added_codes : [];
      const unhidden = Array.isArray(data.unhidden_codes) ? data.unhidden_codes : [];
      const missing = Array.isArray(data.not_found_codes) ? data.not_found_codes : [];
      const excludedByCode = new Map(
        (state.result?.excluded || []).map((ex) => [String(ex?.code || "").toUpperCase(), ex])
      );
      const prefixBlockedCodes = [];
      const prefixBlockedReasons = [];
      const usableAdded = [];
      for (const code of added) {
        const cu = String(code || "").toUpperCase();
        const exItem = excludedByCode.get(cu);
        if (exItem && exItem.reason_tag === "Ngoài khoa / nhóm") {
          prefixBlockedCodes.push(cu);
          if (exItem.reason) prefixBlockedReasons.push(String(exItem.reason));
        } else {
          usableAdded.push(cu);
        }
      }
      const recSet = new Set(
        (state.result?.candidates || [])
          .filter((c) => c && c.tctd_recommended)
          .map((c) => String(c.code || "").toUpperCase())
      );
      const recAdded = usableAdded.filter((code) => recSet.has(code));
      const tctdPlanCount = (state.result?.clusters || []).filter(
        (cl) => Number(cl.tctd_count || 0) > 0
      ).length;
      const planSuffix = tctdPlanCount > 0 ? ` · đã xếp vào ${tctdPlanCount} phương án` : "";
      const recSuffix = recAdded.length
        ? ` · đã ưu tiên xếp ${recAdded.join(", ")}${planSuffix}`
        : planSuffix;
      const prefixSuffix = prefixBlockedCodes.length
        ? ` · ${prefixBlockedCodes.join(", ")} không mở đúng hệ lớp`
        : "";
      if (usableAdded.length && missing.length) {
        showToast(
          `Đã thêm ${usableAdded.join(", ")}${recSuffix}${prefixSuffix} (${missing.join(", ")} chưa có lớp mở).`
        );
      } else if (usableAdded.length) {
        showToast(
          data.mode === "demo"
            ? `Đã thêm ${usableAdded.join(", ")} (Demo)${recSuffix}${prefixSuffix}`
            : `Đã quét & thêm ${usableAdded.join(", ")}${recSuffix}${prefixSuffix}`
        );
      } else if (prefixBlockedCodes.length) {
        const detail = prefixBlockedReasons[0] || "Ngoài khoa / nhóm";
        showToast(
          `${prefixBlockedCodes.join(", ")}: ${detail} — xem chi tiết ở mục Môn bị loại.${
            missing.length ? ` (${missing.join(", ")} chưa mở lớp)` : ""
          }`,
          "warn"
        );
      } else if (unhidden.length && !missing.length) {
        showToast(`Đã bỏ ẩn và khôi phục ${unhidden.join(", ")} vào danh sách môn.`);
      } else if (unhidden.length && missing.length) {
        showToast(`Đã khôi phục ${unhidden.join(", ")} (${missing.join(", ")} chưa có lớp mở).`);
      } else if (missing.length) {
        showToast(`Chưa tìm thấy lớp mở cho: ${missing.join(", ")}`, "error");
      } else {
        showToast("Các môn đã chọn đã có sẵn trong danh sách môn.");
      }
    } catch (err) {
      if (err?.status === 409 && err?.data?.needs_login) {
        tm.submitting = false;
        openLoginModalWithExtraCodes(err.data.codes || codes, err.data.message);
        return;
      }
      if (err?.status === 403 && err?.data?.code === "PUBLIC_DEMO") {
        state.publicDemo = true;
        tm.isDemo = false;
      }
      tm.error = err.message || "Không thể thêm môn TCTD.";
      renderTctdResultsList();
      showToast(tm.error, "error");
    } finally {
      tm.submitting = false;
      renderTctdSelectedTray();
    }
  }

  $("btnOpenTctdPicker")?.addEventListener("click", (e) => {
    openTctdPickerModal(e.currentTarget);
  });
  $("btnCloseTctdModal")?.addEventListener("click", () => {
    closeModal($("tctdPickerModal"), true);
  });
  $("btnCancelTctdModal")?.addEventListener("click", () => {
    closeModal($("tctdPickerModal"), true);
  });
  $("tctdPickerModal")?.addEventListener("click", (e) => {
    if (e.target === $("tctdPickerModal")) {
      closeModal($("tctdPickerModal"), true);
    }
  });
  $("inpTctdSearch")?.addEventListener("input", (e) => {
    const tm = state.tctdModal;
    tm.query = String(e.target.value || "").trim();
    if (tm.debounceTimer) clearTimeout(tm.debounceTimer);
    tm.debounceTimer = setTimeout(() => {
      tm.debounceTimer = null;
      fetchTctdCatalogSearch();
    }, 220);
  });
  $("tctdModeTabs")?.addEventListener("click", (e) => {
    const tab = e.target.closest("[data-tctd-mode]");
    if (!tab) return;
    const rawMode = String(tab.dataset.tctdMode || "recommended");
    const nextMode = rawMode === "all" || rawMode === "aux" ? rawMode : "recommended";
    if (state.tctdModal.mode === nextMode) return;
    state.tctdModal.mode = nextMode;
    state.tctdModal.faculty = "";
    renderTctdAuditAndCombos();
    renderTctdModeTabs();
    fetchTctdCatalogSearch();
  });
  $("tctdComboBar")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tctd-combo-action]");
    if (!btn) return;
    const action = String(btn.dataset.tctdComboAction || "");
    const comboId = String(btn.dataset.tctdComboId || "");
    const tm = state.tctdModal;
    if (action === "filter_major_elective") {
      closeModal($("tctdPickerModal"), false);
      state.candidateRoleFilter = "elective";
      state.candidateQuery = "";
      if ($("inpCandidateSearch")) $("inpCandidateSearch").value = "";
      if (window.innerWidth <= 768) {
        state.mobileTab = "courses";
        applyMobileTabUi?.();
      } else if ($("btnTabCourses")) {
        $("btnTabCourses").click();
      }
      renderCoursePickerRail();
      showToast("Đã lọc các môn Tự chọn chuyên ngành đang mở của ngành bạn.");
      return;
    }
    tm.activeCombo = comboId;
    if (action === "focus_ge1013") {
      tm.mode = "all";
      tm.faculty = "";
      tm.query = "GE1013";
      if ($("inpTctdSearch")) $("inpTctdSearch").value = "GE1013";
    } else if (action === "filter_3tc") {
      tm.mode = "recommended";
      tm.faculty = "";
      tm.query = "";
      if ($("inpTctdSearch")) $("inpTctdSearch").value = "";
    }
    renderTctdAuditAndCombos();
    renderTctdModeTabs();
    fetchTctdCatalogSearch();
  });
  $("chkTctdIncludeIneligible")?.addEventListener("change", (e) => {
    state.tctdModal.includeIneligible = Boolean(e.target.checked);
    fetchTctdCatalogSearch();
  });
  $("tctdFacultyChips")?.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-tctd-faculty]");
    if (!chip) return;
    const isAux = state.tctdModal.mode === "aux";
    const nextFac = isAux
      ? String(chip.dataset.tctdFaculty || "").toLowerCase()
      : String(chip.dataset.tctdFaculty || "").toUpperCase();
    if (state.tctdModal.faculty === nextFac && (isAux || state.tctdModal.mode === "all")) return;
    state.tctdModal.faculty = nextFac;
    if (!isAux) state.tctdModal.mode = "all";
    renderTctdFacultyChips();
    fetchTctdCatalogSearch();
  });
  $("tctdResultsList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tctd-toggle]");
    if (!btn) return;
    const code = String(btn.dataset.tctdToggle || "").trim().toUpperCase();
    if (!code) return;
    const tm = state.tctdModal;
    if (tm.selected.has(code)) {
      tm.selected.delete(code);
      sfx()?.playPop("out");
    } else {
      if (tm.selected.size >= TCTD_MAX_SELECT) {
        showToast(`Chỉ chọn tối đa ${TCTD_MAX_SELECT} môn mỗi lượt.`);
        return;
      }
      const match =
        tm.items.find((it) => String(it.code || "").trim().toUpperCase() === code) ||
        (tm.customCodeCandidate && String(tm.customCodeCandidate.code || "").toUpperCase() === code
          ? tm.customCodeCandidate
          : null);
      tm.selected.set(code, {
        code,
        name: match?.name || code,
        credits: Number(match?.credits ?? 0),
      });
      sfx()?.playPop("in");
    }
    renderTctdResultsList();
    renderTctdSelectedTray();
  });
  $("tctdSelectedChips")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tctd-remove]");
    if (!btn) return;
    const code = String(btn.dataset.tctdRemove || "").trim().toUpperCase();
    if (!code) return;
    state.tctdModal.selected.delete(code);
    sfx()?.playPop("out");
    renderTctdResultsList();
    renderTctdSelectedTray();
  });
  $("btnClearTctdSelected")?.addEventListener("click", () => {
    state.tctdModal.selected.clear();
    sfx()?.playPop("out");
    renderTctdResultsList();
    renderTctdSelectedTray();
  });
  $("btnTctdSubmit")?.addEventListener("click", () => {
    submitTctdSelectedCourses();
  });
  $("btnTctdQuickPick")?.addEventListener("click", () => {
    const tm = state.tctdModal;
    const picks = Array.isArray(tm.quickPicks) ? tm.quickPicks : [];
    if (!picks.length || tm.submitting) return;
    tm.selected.clear();
    for (const p of picks.slice(0, TCTD_MAX_SELECT)) {
      const code = String(p.code || "").trim().toUpperCase();
      if (!code) continue;
      tm.selected.set(code, {
        code,
        name: String(p.name || code),
        credits: Number(p.credits ?? 3),
      });
    }
    renderTctdSelectedTray();
    submitTctdSelectedCourses();
  });

  $("smartProfileStrip")?.addEventListener("click", (e) => {
    const whyBtn = e.target.closest("[data-smart-why]");
    if (whyBtn) {
      const body = whyBtn.closest(".smart-strip-rationale")?.querySelector("[data-smart-why-body]");
      if (body) {
        const willOpen = body.hidden;
        body.hidden = !willOpen;
        whyBtn.setAttribute("aria-expanded", String(willOpen));
        whyBtn.textContent = willOpen ? "Ẩn" : "Vì sao?";
      }
      return;
    }
    if (e.target.closest("#btnApplySmartPreset")) {
      const rec = state.result?.student_profile?.recommended_preset;
      if (rec) applySmartPreset(rec);
      return;
    }
    const altBtn = e.target.closest("[data-smart-preset]");
    if (altBtn) {
      const presetId = altBtn.dataset.smartPreset;
      const sp = state.result?.student_profile;
      const allPresets = [
        ...(sp?.recommended_preset ? [sp.recommended_preset] : []),
        ...(Array.isArray(sp?.alternative_presets) ? sp.alternative_presets : []),
      ];
      const match = allPresets.find((p) => String(p.id) === String(presetId));
      if (match) applySmartPreset(match);
    }
  });

  $("btnOpenSettings").addEventListener("click", (e) => {
    openModal($("settingsDrawer"), e.currentTarget, $("btnCloseSettings"));
  });
  $("btnCloseSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("btnDoneSettings").addEventListener("click", () => closeModal($("settingsDrawer"), true));
  $("settingsDrawer").addEventListener("click", (e) => {
    if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
      if (!e.target.closest(".inline-help-btn") && !e.target.closest("#inlineHelpPopover")) {
        closeInlineHelpPopover();
      }
      if (e.target === $("settingsDrawer")) return;
    }
    if ($("rubricPopover") && !$("rubricPopover").hidden) {
      if (!e.target.closest("#btnRubric")) {
        closeRubricPopover();
      }
      return;
    }
    if (e.target === $("settingsDrawer")) closeModal($("settingsDrawer"), true);
  });

  $("btnOpenLogin").addEventListener("click", (e) => {
    state.forceAccountSwitch = false;
    state.loginContext = "default";
    state.quickRefreshCodes = [];
    state.tkbOnlyScan = false;
    if ($("quickRefreshBanner")) $("quickRefreshBanner").hidden = true;
    $("loginFormError").hidden = true;
    applyDeploymentModeUi();
    openModal(
      $("loginModal"),
      e.currentTarget,
      state.hasMybkSession && !state.publicDemo
        ? $("btnRescanWithSession")
        : state.loginMode === "credentials"
          ? $("inpMybkUser")
          : $("btnCloseModal")
    );
  });

  $("btnRescanWithSession")?.addEventListener("click", async () => {
    await submitMybkScan({
      mode: "session",
      username: "",
      password: "",
      headless: true,
      targetDotHint: $("inpDotHint").value,
      onlyCodes: state.quickRefreshCodes,
      extraCodes: parseExtraCourseCodesInput($("inpScanExtraCodes")?.value || ""),
      tkbOnly: state.tkbOnlyScan,
      errorEl: $("loginFormError"),
      submitBtnEl: $("btnRescanWithSession"),
      closeLoginModal: true,
    });
  });

  $("btnSwitchAccount")?.addEventListener("click", () => {
    state.forceAccountSwitch = true;
    applyDeploymentModeUi();
    $("inpMybkUser")?.focus();
  });

  $("headerDotWindow")?.addEventListener("click", () => {
    state.stageView = "steps";
    state.lastPlannerView = "steps";
    state.mobileTab = "steps";
    renderApp();
  });
  $("btnCloseModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("btnCancelModal").addEventListener("click", () => closeModal($("loginModal"), true));
  $("loginModal").addEventListener("click", (e) => {
    if (e.target === $("loginModal")) closeModal($("loginModal"), true);
  });

  function normalizeHcmutUsernameClient(raw) {
    return String(raw || "")
      .trim()
      .replace(/@hcmut\.edu\.vn$/i, "");
  }

  function resetPassVisibility(btnId, inputId) {
    const inp = $(inputId);
    const btn = $(btnId);
    if (inp) inp.type = "password";
    if (btn) {
      btn.setAttribute("aria-pressed", "false");
      btn.setAttribute("aria-label", "Hiện mật khẩu");
      const lbl = btn.querySelector(".pass-toggle-label");
      if (lbl) lbl.textContent = "Hiện";
      else btn.textContent = "Hiện";
    }
  }

  function wirePassToggle(btnId, inputId) {
    const btn = $(btnId);
    btn?.addEventListener("click", () => {
      const inp = $(inputId);
      if (!inp) return;
      const showPlain = inp.type === "password";
      inp.type = showPlain ? "text" : "password";
      btn.setAttribute("aria-pressed", String(showPlain));
      btn.setAttribute("aria-label", showPlain ? "Ẩn mật khẩu" : "Hiện mật khẩu");
      const lbl = btn.querySelector(".pass-toggle-label");
      if (lbl) lbl.textContent = showPlain ? "Ẩn" : "Hiện";
      else btn.textContent = showPlain ? "Ẩn" : "Hiện";
      sfx()?.playToggle(showPlain);
    });
  }
  wirePassToggle("btnToggleMybkPass", "inpMybkPass");
  wirePassToggle("btnToggleLandingPass", "inpLandingPass");

  function updateUsernameInlineHint(inputEl, hintEl) {
    if (!inputEl || !hintEl) return;
    const raw = String(inputEl.value || "").trim();
    hintEl.classList.remove("is-warn", "is-info");
    if (!raw) {
      hintEl.hidden = true;
      hintEl.textContent = "";
      return;
    }
    if (/^\d{6,9}$/.test(raw)) {
      hintEl.hidden = false;
      hintEl.classList.add("is-warn");
      hintEl.textContent = "Lưu ý: MyBK SSO dùng BKNetID (vd: ten.nguyen123), không dùng MSSV.";
      return;
    }
    if (/@hcmut\.edu\.vn$/i.test(raw)) {
      hintEl.hidden = false;
      hintEl.classList.add("is-info");
      hintEl.textContent = "Sẽ tự bỏ đuôi @hcmut.edu.vn khi đăng nhập.";
      return;
    }
    if (raw.includes("@")) {
      hintEl.hidden = false;
      hintEl.classList.add("is-warn");
      hintEl.textContent = "Không dùng email ngoài — hãy nhập BKNetID của trường.";
      return;
    }
    hintEl.hidden = true;
    hintEl.textContent = "";
  }

  function wireUsernameInlineHint(inputId, hintId) {
    const inp = $(inputId);
    const hint = $(hintId);
    if (!inp || !hint) return;
    const sync = () => updateUsernameInlineHint(inp, hint);
    inp.addEventListener("input", sync);
    inp.addEventListener("blur", sync);
  }
  wireUsernameInlineHint("inpLandingUser", "landingUserHint");
  wireUsernameInlineHint("inpMybkUser", "loginUserHint");

  document.querySelectorAll("#loginModal .mode-btn").forEach((b) => {
    b.addEventListener("click", () => {
      state.loginMode = b.dataset.mode;
      document.querySelectorAll("#loginModal .mode-btn").forEach((m) => {
        const on = m.dataset.mode === state.loginMode;
        m.classList.toggle("is-active", on);
        m.setAttribute("aria-selected", String(on));
      });
      $("credFields").hidden = state.loginMode !== "credentials";
      $("interactiveNote").hidden = state.loginMode !== "interactive";
      syncAuthSubmitLabels();
    });
  });

  document.querySelectorAll("#landingModeSwitch [data-landing-mode]").forEach((b) => {
    b.addEventListener("click", () => {
      state.landingLoginMode = b.dataset.landingMode;
      document.querySelectorAll("#landingModeSwitch [data-landing-mode]").forEach((m) => {
        const on = m.dataset.landingMode === state.landingLoginMode;
        m.classList.toggle("is-active", on);
        m.setAttribute("aria-selected", String(on));
      });
      $("landingCredFields").hidden = state.landingLoginMode !== "credentials";
      $("landingInteractiveNote").hidden = state.landingLoginMode !== "interactive";
      syncAuthSubmitLabels();
    });
  });

  async function submitMybkScan({
    mode,
    username,
    password,
    headless,
    targetDotHint,
    onlyCodes,
    extraCodes = [],
    tkbOnly = false,
    errorEl,
    passInputEl,
    submitBtnEl,
    closeLoginModal,
  }) {
    if (errorEl) errorEl.hidden = true;
    const resolvedMode =
      mode === "session" ? "session" : state.allowInteractiveBrowser ? mode : "credentials";
    const normalizedOnlyCodes = Array.isArray(onlyCodes) ? [...onlyCodes] : [];
    const normalizedExtraCodes = parseExtraCourseCodesInput(extraCodes);
    const busySlots = getCustomBusySlotsPayload();
    const payload = {
      mode: resolvedMode,
      username: normalizeHcmutUsernameClient(username),
      password: password || "",
      headless: state.allowInteractiveBrowser ? Boolean(headless) : true,
      target_dot_hint: (targetDotHint || "").trim(),
      tkb_only: Boolean(tkbOnly),
    };
    if (normalizedOnlyCodes.length) {
      payload.only_codes = normalizedOnlyCodes;
    }
    if (normalizedExtraCodes.length) {
      payload.extra_codes = normalizedExtraCodes;
    }
    if (busySlots.length) {
      payload.custom_busy_slots = busySlots;
    }
    if (payload.mode === "credentials" && (!payload.username || !payload.password)) {
      if (errorEl) {
        errorEl.hidden = false;
        errorEl.textContent = "Vui lòng nhập đầy đủ tài khoản và mật khẩu MyBK.";
      }
      return;
    }
    let submitLabelTarget = null;
    let submitOrigLabel = "";
    if (submitBtnEl) {
      submitBtnEl.disabled = true;
      submitLabelTarget =
        submitBtnEl.querySelector?.("#quickSeatLabel, span:not(.session-live-dot)") || submitBtnEl;
      submitOrigLabel = submitLabelTarget.textContent || "";
      submitLabelTarget.textContent = resolvedMode === "interactive" ? "Đang mở Edge..." : "Đang quét...";
    }
    const useInlineBanner =
      normalizedOnlyCodes.length > 0 && !tkbOnly && Boolean(state.hasWorkspace && state.result);
    state.scanInlineMode = useInlineBanner;
    state.scanRunToken += 1;
    const runToken = state.scanRunToken;
    state.activeScanOnlyCodes = normalizedOnlyCodes;
    state.activeScanTkbOnly = Boolean(tkbOnly);
    state.lastScanMeta = {
      mode: resolvedMode,
      targetDotHint: payload.target_dot_hint,
      onlyCodes: normalizedOnlyCodes,
      extraCodes: normalizedExtraCodes,
      tkbOnly: Boolean(tkbOnly),
    };
    if (closeLoginModal) closeModal($("loginModal"), false);
    renderScanProgressUi("running", {
      status: "running",
      stage: "login",
      percent: 5,
      message: tkbOnly
        ? "Đang khởi chạy quét nhanh TKB hiện tại từ MyBK..."
        : normalizedOnlyCodes.length
          ? `Đang kiểm tra nhanh sĩ số cho ${normalizedOnlyCodes.length} môn...`
          : "Đang khởi chạy phiên quét MyBK chỉ đọc...",
      allowed_requests: 0,
      blocked_requests: 0,
      blocked_urls: [],
      student_name: state.studentName,
    });
    try {
      const startRes = await apiPost("/api/scan/start", payload);
      if (passInputEl) {
        passInputEl.value = "";
        resetPassVisibility(
          passInputEl.id === "inpLandingPass" ? "btnToggleLandingPass" : "btnToggleMybkPass",
          passInputEl.id
        );
      }
      if (startRes && startRes.stage === "queued" && Number(startRes.queue_position) > 0) {
        renderScanProgressUi("running", {
          status: "running",
          stage: "queued",
          percent: Number(startRes.percent || 5),
          message: startRes.message || "Đang chờ tới lượt quét MyBK...",
          queue_position: Number(startRes.queue_position || 0),
          queue_total: Number(startRes.queue_total || 0),
          queue_eta_seconds: Number(startRes.queue_eta_seconds || 0),
          allowed_requests: 0,
          blocked_requests: 0,
          blocked_urls: [],
          student_name: state.studentName,
        });
      }
      startScanProgressStream(runToken);
    } catch (err) {
      if (passInputEl) {
        passInputEl.value = "";
        resetPassVisibility(
          passInputEl.id === "inpLandingPass" ? "btnToggleLandingPass" : "btnToggleMybkPass",
          passInputEl.id
        );
      }
      state.activeScanOnlyCodes = [];
      state.activeScanTkbOnly = false;
      state.scanInlineMode = false;
      const isQueueFull = err?.status === 503 || err?.code === "QUEUE_FULL";
      const errMsg = String(
        err?.message ||
          (isQueueFull
            ? "Hàng đợi quét MyBK đang đầy — vui lòng đợi ít giây rồi thử lại."
            : "Không thể khởi chạy phiên quét MyBK.")
      );
      if (errMsg.includes("SESSION_EXPIRED") || err?.code === "SESSION_EXPIRED" || err?.status === 401) {
        state.hasMybkSession = false;
        state.mybkSessionAgeSeconds = null;
        state.studentName = "";
        state.forceAccountSwitch = true;
        state.loginContext = "session_expired";
        applyDeploymentModeUi();
        if (useInlineBanner) {
          renderInlineScanBanner("hidden");
          handleSessionExpired(normalizedOnlyCodes, Boolean(tkbOnly));
          return;
        }
      }
      if (useInlineBanner) {
        renderInlineScanBanner("error", { error: errMsg });
        showToast(errMsg, "error");
        setTimeout(() => {
          if (!isScanStreamActive()) renderInlineScanBanner("hidden");
        }, 4500);
        return;
      }
      renderScanScreen("error", {
        status: "error",
        stage: isQueueFull ? "queued" : "login",
        code: isQueueFull ? "QUEUE_FULL" : String(err?.code || ""),
        error: errMsg,
        allowed_requests: 0,
        blocked_requests: 0,
        blocked_urls: [],
      });
    } finally {
      if (submitBtnEl) {
        submitBtnEl.disabled = false;
        if (submitLabelTarget && submitOrigLabel) {
          submitLabelTarget.textContent = submitOrigLabel;
        }
        syncAuthSubmitLabels();
      }
    }
  }

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const extraCodes = parseExtraCourseCodesInput($("inpScanExtraCodes")?.value || "");
    if (state.hasMybkSession && !state.forceAccountSwitch && !state.publicDemo) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: $("inpDotHint").value,
        onlyCodes: state.quickRefreshCodes,
        extraCodes,
        tkbOnly: state.tkbOnlyScan,
        errorEl: $("loginFormError"),
        submitBtnEl: $("btnRescanWithSession"),
        closeLoginModal: true,
      });
      return;
    }
    await submitMybkScan({
      mode: state.loginMode,
      username: $("inpMybkUser").value,
      password: $("inpMybkPass").value,
      headless: $("chkHeadless").checked,
      targetDotHint: $("inpDotHint").value,
      onlyCodes: state.quickRefreshCodes,
      extraCodes,
      tkbOnly: state.tkbOnlyScan,
      errorEl: $("loginFormError"),
      passInputEl: $("inpMybkPass"),
      submitBtnEl: $("btnStartScan"),
      closeLoginModal: true,
    });
  });

  $("landingLoginForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    await submitMybkScan({
      mode: state.landingLoginMode,
      username: $("inpLandingUser").value,
      password: $("inpLandingPass").value,
      headless: $("chkLandingHeadless")?.checked,
      targetDotHint: $("inpLandingDotHint")?.value || "",
      extraCodes: parseExtraCourseCodesInput($("inpLandingExtraCodes")?.value || ""),
      errorEl: $("landingFormError"),
      passInputEl: $("inpLandingPass"),
      submitBtnEl: $("btnLandingSubmit"),
      closeLoginModal: false,
    });
  });

  $("btnLoadCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingCache").addEventListener("click", () => loadWorkspace("cache"));
  $("btnLandingUploadJson")?.addEventListener("click", () => $("inpJsonUpload")?.click());

  $("btnScanEnterNow")?.addEventListener("click", () => {
    enterWorkspaceFromScanScreen(Boolean(state.lastScanMeta?.tkbOnly), {
      alreadyRendered: state.handledDoneScanToken === state.scanRunToken,
    });
  });

  $("btnScanRetryEdge")?.addEventListener("click", async () => {
    if (!state.allowInteractiveBrowser || state.publicDemo) return;
    const meta = state.lastScanMeta || {};
    await submitMybkScan({
      mode: "interactive",
      username: "",
      password: "",
      headless: false,
      targetDotHint: meta.targetDotHint || state.workspaceMeta?.dot_dk_name || "",
      onlyCodes: Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
      extraCodes: Array.isArray(meta.extraCodes) ? meta.extraCodes : [],
      tkbOnly: Boolean(meta.tkbOnly),
      submitBtnEl: $("btnScanRetryEdge"),
      closeLoginModal: false,
    });
  });

  $("btnScanRetry")?.addEventListener("click", async () => {
    const meta = state.lastScanMeta || {};
    const lastErr = String(state.lastScanError || "");
    const needsRelogin =
      lastErr.includes("SESSION_EXPIRED") || !state.hasMybkSession || state.publicDemo;
    if (!needsRelogin) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: meta.targetDotHint || state.workspaceMeta?.dot_dk_name || "",
        onlyCodes: Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
        extraCodes: Array.isArray(meta.extraCodes) ? meta.extraCodes : [],
        tkbOnly: Boolean(meta.tkbOnly),
        submitBtnEl: $("btnScanRetry"),
        closeLoginModal: false,
      });
      return;
    }
    renderScanScreen("hidden");
    if (state.hasWorkspace && state.result) {
      handleSessionExpired(
        Array.isArray(meta.onlyCodes) ? meta.onlyCodes : [],
        Boolean(meta.tkbOnly)
      );
    } else {
      renderApp();
      if ($("landingFormError")) $("landingFormError").hidden = true;
      const userVal = String($("inpLandingUser")?.value || "").trim();
      if (userVal) {
        $("inpLandingPass")?.focus();
      } else {
        $("inpLandingUser")?.focus();
      }
    }
  });

  $("btnScanBack")?.addEventListener("click", () => {
    renderScanScreen("hidden");
    renderApp();
  });

  // Filter Bar & Drawer Auto-Solve
  $("quickPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-preset]");
    if (!btn) return;
    const preset = QUICK_PRESETS[btn.dataset.preset];
    if (!preset) return;
    const cur = readFilterFromControls();
    const nextFlt = {
      ...cur,
      max_workload: preset.max_workload,
      tier2_mode: preset.tier2_mode,
      rank_mode: preset.rank_mode || "balanced",
      min_credits: preset.min_credits,
      max_credits: preset.max_credits,
      forbid_same_day_switch: preset.forbid_same_day_switch,
      allow_retake: preset.tier2_mode !== "new_only",
      prefer_retake_over_hard_specialty: preset.tier2_mode === "prefer_retake",
    };
    if (preset.retake_min_grade) {
      nextFlt.retake_min_grade = preset.retake_min_grade;
    }
    applyFilterToControls(nextFlt);
    scheduleAutoSolve(0);
    showToast("Đã chọn chế độ: " + preset.label);
  });

  $("selFocus").addEventListener("change", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("selRankMode")?.addEventListener("change", () => {
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("selMaxWorkload").addEventListener("change", () => {
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    updateFilterSummary();
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("selPrefix").addEventListener("change", () => {
    renderPrefixMultiChips(parsePrefixListValue($("selPrefix")?.value));
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(0);
  });
  $("inpMinTc").addEventListener("input", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("inpMaxTc").addEventListener("input", () => {
    updateFilterSummary();
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });

  $("advancedForm").addEventListener("click", (e) => {
    const segBtn = e.target.closest("[data-sync-select] .seg-btn");
    if (segBtn) {
      const group = segBtn.closest("[data-sync-select]");
      const selEl = group ? $(group.dataset.syncSelect) : null;
      if (!selEl) return;
      const nextVal = segBtn.dataset.val ?? "";
      if (selEl.value !== nextVal) {
        selEl.value = nextVal;
        selEl.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        syncDrawerUi(readFilterFromControls());
      }
      return;
    }

    const prefChip = e.target.closest("#prefixMultiChips [data-prefix-toggle]");
    if (prefChip) {
      const code = String(prefChip.dataset.prefixToggle || "").trim().toUpperCase();
      if (!code) return;
      const curList = parsePrefixListValue($("selPrefix")?.value);
      const nextList = curList.includes(code)
        ? curList.filter((c) => c !== code)
        : [...curList, code].slice(0, 8);
      renderPrefixOptions(nextList);
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      updateFilterSummary();
      syncDrawerUi(flt);
      scheduleAutoSolve(0);
      return;
    }

    const zcChip = e.target.closest("#zeroCreditBucketChips [data-zc-bucket]");
    if (zcChip) {
      const bid = String(zcChip.dataset.zcBucket || "").trim().toLowerCase();
      if (!bid) return;
      if (state.zeroCreditBuckets.has(bid)) {
        state.zeroCreditBuckets.delete(bid);
      } else {
        state.zeroCreditBuckets.add(bid);
      }
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      updateFilterSummary();
      syncDrawerUi(flt);
      scheduleAutoSolve(0);
      return;
    }

    const stepBtn = e.target.closest("[data-stepper-for] .stepper-btn");
    if (stepBtn && !stepBtn.disabled) {
      const wrap = stepBtn.closest("[data-stepper-for]");
      const inp = wrap ? $(wrap.dataset.stepperFor) : null;
      if (!inp || inp.disabled) return;
      const delta = Number(stepBtn.dataset.step) || 0;
      const minVal = inp.min !== "" ? Number(inp.min) : 0;
      const maxVal = inp.max !== "" ? Number(inp.max) : 99;
      const curVal = Number.isFinite(Number(inp.value)) ? Number(inp.value) : minVal;
      const nextVal = Math.max(minVal, Math.min(maxVal, Math.round(curVal + delta)));
      inp.value = String(nextVal);
      if (inp.id === "inpMaxD1Edits" && nextVal === 0) {
        $("chkKeepD1").checked = true;
      }
      const flt = readFilterFromControls();
      syncPresetChips(flt);
      syncDrawerUi(flt);
      scheduleAutoSolve(120);
    }
  });

  $("advancedForm").addEventListener("change", (e) => {
    if (["selFocus", "selRankMode", "selMaxWorkload", "selPrefix"].includes(e.target.id)) {
      return;
    }
    if (e.target.id === "chkKeepD1") {
      $("inpMaxD1Edits").value = e.target.checked ? "0" : "2";
    }
    if (e.target.id === "selTier2Mode") {
      syncRetakeSubRow();
    }
    const flt = readFilterFromControls();
    syncPresetChips(flt);
    updateFilterSummary();
    syncDrawerUi(flt);
    scheduleAutoSolve(0);
  });
  $("inpMaxD1Edits").addEventListener("input", () => {
    $("chkKeepD1").checked = Number($("inpMaxD1Edits").value) === 0;
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("inpMinGap").addEventListener("input", () => {
    syncDrawerUi(readFilterFromControls());
    scheduleAutoSolve(300);
  });
  $("btnDrawerRelax")?.addEventListener("click", (e) => {
    const action = e.currentTarget.dataset.relax || "reset";
    if (action === "reset") {
      resetToDefaultFilter();
      showToast("Đã đặt lại bộ lọc mặc định");
      return;
    }
    const cur = readFilterFromControls();
    clearEditStabilityAnchor();
    cur.anchor_mode = state.anchorMode;
    cur.anchor_plan_courses = state.anchorMode === "none" ? [] : state.anchorPlanCourses;
    if (action === "raise_max_credits") {
      const d1Credits = Number(state.result?.summary?.d1_credits || 0);
      cur.max_credits = Math.min(
        30,
        Math.max(Number(cur.max_credits) || 18, Number.isFinite(d1Credits) ? d1Credits : 18)
      );
    } else if (action === "allow_d1") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = 2;
    } else if (action === "allow_switch") {
      cur.forbid_same_day_switch = false;
    } else if (action === "gap0") {
      cur.forbid_same_day_switch = false;
      cur.min_gap_periods = 0;
    } else if (action === "workload4") {
      cur.max_workload = Math.max(Number(cur.max_workload) || 0, 4);
    } else if (action === "workload5") {
      cur.max_workload = 5;
    }
    applyFilterToControls(cur);
    runSolve();
  });
  $("btnResetFilters").addEventListener("click", () => {
    resetToDefaultFilter();
    showToast("Đã đặt lại bộ lọc mặc định");
  });

  // Left Rail Controls
  document.querySelectorAll(".rail-tab").forEach((b) => {
    b.addEventListener("click", () => {
      state.railMode = b.dataset.rail;
      renderApp();
    });
  });

  $("creditFilterChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-tc]");
    if (!btn) return;
    state.creditFilter = btn.dataset.tc;
    renderCreditChips();
    renderPlansRail();
    syncUrlHash();
  });

  $("inpClusterSearch").addEventListener("input", (e) => {
    state.clusterQuery = e.target.value;
    renderPlansRail();
    syncUrlHash();
  });

  $("clusterList").addEventListener("click", (e) => {
    const cmpBtn = e.target.closest("[data-compare-rank]");
    if (cmpBtn) {
      e.stopPropagation();
      const targetRank = Number(cmpBtn.dataset.compareRank);
      if (Number.isFinite(targetRank)) {
        openComparePlansModal(state.selectedRank, targetRank, cmpBtn);
      }
      return;
    }
    const card = e.target.closest("[data-select-rank]");
    if (!card) return;
    closeVariantPopover();
    state.selectedRank = Number(card.dataset.selectRank);
    if (window.innerWidth <= 768) {
      state.mobileTab = "calendar";
      state.stageView = "calendar";
      renderApp();
      syncSelectedPlanReminders({ refreshPreview: true });
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    renderPlansRail();
    renderSelectedPlanStage();
    syncSelectedPlanReminders({ refreshPreview: true });
    syncUrlHash();
  });

  // Mobile Bottom Nav, Filter Strip, Day Agenda & JSON File Upload
  $("mobileBottomNav")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mobile-tab]");
    if (!btn) return;
    const tab = btn.dataset.mobileTab;
    if (tab === "bkalendar") {
      closeCoursePopover();
      openBkalendarView();
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    state.mobileTab = tab;
    if (tab === "plans") {
      state.railMode = "plans";
      if (state.stageView !== "calendar") {
        state.stageView = "calendar";
      }
    } else if (tab === "courses") {
      state.railMode = "courses";
      if (state.stageView !== "calendar") {
        state.stageView = "calendar";
      }
    } else if (tab === "calendar") {
      state.stageView = "calendar";
      state.lastPlannerView = "calendar";
    } else if (tab === "steps") {
      state.stageView = "steps";
      state.lastPlannerView = "calendar";
    } else if (tab === "gpa") {
      state.stageView = "gpa";
    }
    closeCoursePopover();
    renderApp();
    window.scrollTo({ top: 0, behavior: "auto" });
  });

  $("mobileDayTabs")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mob-day]");
    if (!btn) return;
    const val = btn.dataset.mobDay;
    if (val === "GRID") {
      state.mobileCalendarGrid = !state.mobileCalendarGrid;
    } else {
      state.mobileCalendarGrid = false;
      state.mobileDay = val;
    }
    renderSelectedPlanStage();
  });

  $("mobileAgendaList")?.addEventListener("click", (e) => {
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
    } catch {
      // Ignore parse errors.
    }
  });

  $("btnUploadJson")?.addEventListener("click", () => {
    $("inpJsonUpload")?.click();
  });

  $("inpJsonUpload")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      await apiPost("/api/workspace/load", { source: "json", workspace: parsed });
      state.selectedRank = 1;
      state.pinnedCodes.clear();
      state.excludedCodes.clear();
      state.forceIncludeCodes.clear();
      state.lockedGroups = {};
      state.blockedSections = [];
      state.anchorPlanCourses = [];
      state.anchorMode = "none";
      resetVariantState();
      state.gpa.initializedKey = null;
      state.smartProfileDismissed = false;
      closeModal($("loginModal"), false);
      await refreshState();
      applyBkalAutoDefaults(true);
      showToast(`Đã nạp dữ liệu từ ${file.name}`);
    } catch (err) {
      showToast(err.message || "File JSON không đúng định dạng WorkspaceData", "error");
    } finally {
      e.target.value = "";
    }
  });

  $("candidateRoleChips").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cand-role]");
    if (!btn) return;
    state.candidateRoleFilter = btn.dataset.candRole;
    renderCoursePickerRail();
  });

  $("inpCandidateSearch").addEventListener("input", (e) => {
    state.candidateQuery = e.target.value;
    renderCoursePickerRail();
  });

  $("courseCardsList").addEventListener("click", (e) => {
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const pinBtn = e.target.closest("[data-toggle-pin]");
    if (pinBtn) {
      const code = pinBtn.dataset.togglePin;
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
        showToast(`Đã ghim ${code}`);
      }
      resetVariantState();
      renderPinChips();
      runSolve();
      return;
    }
    const excBtn = e.target.closest("[data-add-exclude]");
    if (excBtn) {
      const code = excBtn.dataset.addExclude;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.excludedCodes.add(code);
      state.pinnedCodes.delete(code);
      state.forceIncludeCodes.delete(code);
      delete state.lockedGroups[code];
      resetVariantState();
      sfx()?.playPop("out");
      showToast(`Đã bỏ ${code}`);
      renderPinChips();
      runSolve();
    }
  });

  $("pinChips").addEventListener("click", (e) => {
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const unlockBtn = e.target.closest("[data-unlock-group]");
    if (unlockBtn) {
      const code = unlockBtn.dataset.unlockGroup;
      if (code && state.lockedGroups[code]) {
        captureEditStabilityAnchor({ excludeCodes: [code] });
        delete state.lockedGroups[code];
        resetVariantState();
        sfx()?.playPop("out");
        showToast(`Đã bỏ khóa nhóm ${code}`);
        renderPinChips();
        runSolve();
      }
      return;
    }
    const unpin = e.target.closest("[data-unpin]");
    if (unpin) {
      const code = unpin.dataset.unpin;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.pinnedCodes.delete(code);
      resetVariantState();
      sfx()?.playPop("out");
      renderPinChips();
      runSolve();
      return;
    }
    const unex = e.target.closest("[data-unexclude]");
    if (unex) {
      const code = unex.dataset.unexclude;
      const wasD1 = isKnownD1CourseCode(code);
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.excludedCodes.delete(code);
      resetVariantState();
      sfx()?.playPop("in");
      renderPinChips();
      if (wasD1) showToast(`Đã khôi phục môn Đ1 ${code} — đang giải lại lịch!`);
      runSolve();
    }
  });

  $("btnClearPins").addEventListener("click", () => {
    state.pinnedCodes.clear();
    state.excludedCodes.clear();
    state.forceIncludeCodes.clear();
    state.lockedGroups = {};
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    resetVariantState();
    renderPinChips();
    runSolve();
  });

  // Topbar Primary Mode Switcher & Stage Sub-Views
  $("btnToggleSidebar")?.addEventListener("click", (e) => {
    if (isPointerTrigger(e)) sfx()?.playToggle(state.railCollapsed);
    state.railCollapsed = !state.railCollapsed;
    applyRailCollapsedState(true);
  });

  $("btnStepsPrevPlan")?.addEventListener("click", () => {
    $("btnPrevPlan")?.click();
  });

  $("btnStepsNextPlan")?.addEventListener("click", () => {
    $("btnNextPlan")?.click();
  });

  $("btnStepsMoreMenu")?.addEventListener("click", (e) => {
    const pop = $("stepsMorePopover");
    if (!pop) return;
    const willOpen = pop.hidden;
    if (willOpen) {
      closeThemePopover(false);
      closeUpdatesPopover();
      closeInlineHelpPopover();
    }
    pop.hidden = !willOpen;
    e.currentTarget.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) sfx()?.playTap();
  });

  $("stepsMorePopover")?.addEventListener("click", (e) => {
    if (e.target.closest("button")) {
      $("stepsMorePopover").hidden = true;
      $("btnStepsMoreMenu")?.setAttribute("aria-expanded", "false");
    }
  });

  $("btnToggleTmSettings")?.addEventListener("click", (e) => {
    const adv = $("tmAdvancedActions");
    if (!adv) return;
    const willOpen = adv.hidden;
    adv.hidden = !willOpen;
    e.currentTarget.setAttribute("aria-expanded", String(willOpen));
    e.currentTarget.classList.toggle("is-active", willOpen);
    sfx()?.playToggle(willOpen);
  });

  $("btnExcludedOpenFilter")?.addEventListener("click", () => {
    $("btnOpenSettings")?.click();
  });

  $("btnAddCustomBlockMobile")?.addEventListener("click", () => {
    $("btnAddCustomBlock")?.click();
  });

  $("conflictsSection")?.querySelector(".conflicts-head-left")?.addEventListener("click", () => {
    state.conflictsCollapsed = !state.conflictsCollapsed;
    renderExcludedView();
  });

  let lastStageSwitchAt = 0;

  function markStageSwitchSpeed(isInstant) {
    // Keep body.is-instant-stage-switch active until the next slow switch to a different view.
    // Removing it via a timer while the view is visible causes animation-name none -> stageViewEnter
    // and replays the entrance keyframe late.
    document.body.classList.toggle("is-instant-stage-switch", Boolean(isInstant));
  }

  document.querySelectorAll(".view-btn").forEach((b) => {
    b.addEventListener("click", (e) => {
      const nextView = b.dataset.view;
      if (!nextView) return;
      const pointer = isPointerTrigger(e);
      if (pointer) sfx()?.playTap();
      const isAlreadyActive = state.stageView === nextView;
      const now = performance.now();
      const isHighFreq = lastStageSwitchAt > 0 && now - lastStageSwitchAt < 900;
      const isInstantSwitch = !pointer || isHighFreq;
      lastStageSwitchAt = now;
      if (!isAlreadyActive) {
        markStageSwitchSpeed(isInstantSwitch);
      }

      const isTopModeSwitch = b.classList.contains("workspace-mode-btn");
      const useViewTransition = isTopModeSwitch && !isInstantSwitch && !isAlreadyActive;
      if (nextView === "bkalendar") {
        if (useViewTransition) {
          runWithViewTransition(() => openBkalendarView());
        } else {
          openBkalendarView();
        }
        return;
      }
      const applyView = () => {
        state.stageView = nextView;
        if (state.stageView === "calendar") {
          state.lastPlannerView = "calendar";
        }
        if (state.stageView === "gpa") state.mobileTab = "gpa";
        else if (state.stageView === "calendar") state.mobileTab = "calendar";
        else if (state.stageView === "steps" || state.stageView === "excluded" || state.stageView === "roadmap") state.mobileTab = "steps";
        renderApp();
      };
      if (useViewTransition) {
        runWithViewTransition(applyView);
      } else {
        applyView();
      }
    });
  });

  $("gpaScaleTrackBand")?.addEventListener("click", (e) => {
    const milestoneBtn = e.target.closest("[data-track-target]");
    if (milestoneBtn) {
      const val = Number(milestoneBtn.dataset.trackTarget);
      if (!Number.isFinite(val)) return;
      state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, val));
      if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }
    if (e.target.closest("#gpaTrackTargetPin")) {
      const cycle = [3.0, 3.2, 3.6];
      const cur = Number(state.gpa.targetCumGpa4) || 3.2;
      const idx = cycle.findIndex((v) => Math.abs(v - cur) < 0.01);
      const nextVal = cycle[(idx + 1) % cycle.length];
      state.gpa.targetCumGpa4 = nextVal;
      if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = nextVal.toFixed(2);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  // GPA Studio Interactive Bindings (Focus-Preserving In-Place Updates)
  $("inpGpaTargetCum")?.addEventListener("input", (e) => {
    const raw = e.target.value;
    if (raw === "") return;
    const num = Number(raw);
    if (!Number.isFinite(num)) return;
    state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, num));
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaTargetPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-target]");
    if (!btn) return;
    const val = Number(btn.dataset.gpaTarget);
    if (!Number.isFinite(val)) return;
    state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, val));
    if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnAutoAssignTargets")?.addEventListener("click", () => {
    autoAssignCourseTargets();
  });

  $("btnGpaChangeProgram")?.addEventListener("click", () => {
    if (state.gpa.programPickerOpen) {
      closeGpaProgramPicker();
    } else {
      openGpaProgramPicker();
    }
  });

  $("btnGpaCancelProgram")?.addEventListener("click", () => {
    closeGpaProgramPicker();
    $("btnGpaChangeProgram")?.focus();
  });

  $("inpGpaProgSearch")?.addEventListener("input", (e) => {
    state.gpa.programPickerQuery = e.target.value || "";
    renderGpaProgramPickerOptions();
  });

  $("selGpaProgFaculty")?.addEventListener("change", (e) => {
    state.gpa.programPickerFacultyId = e.target.value || "ALL";
    renderGpaProgramPickerOptions();
  });

  $("selGpaProgMajor")?.addEventListener("change", (e) => {
    state.gpa.programPickerMajorKey = e.target.value || null;
    renderGpaProgramPickerCohorts();
  });

  $("selGpaProgCohort")?.addEventListener("change", () => {
    if ($("btnGpaApplyProgram")) {
      $("btnGpaApplyProgram").disabled = !$("selGpaProgCohort")?.value || state.gpa.programPickerSaving;
    }
  });

  $("btnGpaApplyProgram")?.addEventListener("click", () => {
    const pid = String($("selGpaProgCohort")?.value || "").trim();
    if (!pid) return;
    applyGpaProgramOverride(pid);
  });

  $("btnGpaResetProgram")?.addEventListener("click", () => {
    applyGpaProgramOverride("");
  });

  $("btnGpaImportPlan")?.addEventListener("click", () => {
    importSelectedPlanCoursesToGpa();
  });

  $("gpaAuditFilters")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-audit-filter]");
    if (!btn) return;
    const nextFilter = btn.dataset.gpaAuditFilter || "all";
    if (state.gpa.auditFilter === nextFilter) return;
    state.gpa.auditFilter = nextFilter;
    renderGpaAuditTable();
  });

  $("btnAddSelectedGpaCourse")?.addEventListener("click", () => {
    const sel = $("selAddGpaCourse");
    const code = String(sel?.value || "").trim().toUpperCase();
    if (!code) {
      showToast("Hãy chọn một môn từ danh sách trước khi thêm.");
      return;
    }
    if (state.gpa.activeCourses.some((c) => String(c.code || "").toUpperCase() === code)) {
      showToast(`Môn ${code} đã có trong bảng tính GPA.`);
      return;
    }
    const summary = getFallbackGpaSummary();
    const d1Match = (summary.d1_extra_courses || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const planMatch = (summary.planned_courses || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const candMatch = (state.result?.candidates || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const retakeMatch = (summary.retake_candidates || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const src = d1Match || planMatch || candMatch || retakeMatch;
    if (!src) return;

    const rawCredits = Number(src.credits);
    if (!Number.isFinite(rawCredits) || rawCredits <= 0 || isNonGpaCourseClient(src)) {
      showToast(`Môn ${code} có 0 TC hoặc không tính GPA nên không thể thêm vào bảng tính.`, "warn");
      return;
    }

    const gradedMatch = (summary.graded_courses || []).find(
      (g) => String(g.code || "").toUpperCase() === code
    );
    const isRetake = Boolean(
      src.is_retake || retakeMatch || (gradedMatch && gradedMatch.counted_in_gpa)
    );
    const priorGpa4 =
      src.prior_gpa4 != null
        ? Number(src.prior_gpa4)
        : retakeMatch?.current_gpa4 != null
          ? Number(retakeMatch.current_gpa4)
          : gradedMatch?.gpa4 != null
            ? Number(gradedMatch.gpa4)
            : null;
    const priorScore =
      src.prior_score != null
        ? Number(src.prior_score)
        : retakeMatch?.current_score != null
          ? Number(retakeMatch.current_score)
          : gradedMatch?.score != null
            ? Number(gradedMatch.score)
            : null;

    state.gpa.activeCourses.push({
      id: nextGpaUid("crs"),
      code,
      name: String(src.name || code),
      credits: rawCredits,
      catalog: String(src.catalog || ""),
      source: src.source || (d1Match ? "d1" : planMatch ? "plan" : "catalog"),
      is_custom: false,
      is_user_added: true,
      is_retake: isRetake,
      prior_gpa4: priorGpa4,
      prior_score: priorScore,
      included: true,
      targetLetter: "B+",
      manualScore: null,
      components: cloneDefaultComponents(src.default_components),
    });

    renderGpaAddCourseSelect();
    renderGpaActiveCoursesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
    showToast(`Đã thêm ${src.name || code} (${code}) vào bảng tính GPA`);
  });

  let gpaCustomPresetKey = "20/30/50";

  function syncGpaCustomModalUi() {
    const crVal = Math.max(1, Math.min(12, Math.round(Number($("inpGpaCustomCredits")?.value) || 3)));
    document.querySelectorAll("#gpaCustomCourseModal [data-custom-tc]").forEach((btn) => {
      const match = Number(btn.dataset.customTc) === crVal;
      btn.classList.toggle("is-active", match);
      btn.setAttribute("aria-pressed", String(match));
    });
    document.querySelectorAll("#gpaCustomWeightPresets [data-custom-preset]").forEach((btn) => {
      const match = btn.dataset.customPreset === gpaCustomPresetKey;
      btn.classList.toggle("is-active", match);
      btn.setAttribute("aria-pressed", String(match));
    });
    const isRetake = Boolean($("chkGpaCustomRetake")?.checked);
    if ($("gpaCustomPriorRow")) $("gpaCustomPriorRow").hidden = !isRetake;
  }

  function openGpaCustomCourseModal(triggerEl = null) {
    const modal = $("gpaCustomCourseModal");
    if (!modal) return;
    const customNum = state.gpa.activeCourses.filter((c) => c.is_custom).length + 1;
    gpaCustomPresetKey = "20/30/50";
    if ($("inpGpaCustomName")) {
      $("inpGpaCustomName").value = "";
      $("inpGpaCustomName").placeholder = `vd: Môn tùy chỉnh ${customNum}`;
    }
    if ($("inpGpaCustomCode")) $("inpGpaCustomCode").value = "";
    if ($("inpGpaCustomCredits")) $("inpGpaCustomCredits").value = "3";
    if ($("selGpaCustomTarget")) $("selGpaCustomTarget").value = "B+";
    if ($("inpGpaCustomScore10")) $("inpGpaCustomScore10").value = "";
    if ($("chkGpaCustomRetake")) $("chkGpaCustomRetake").checked = false;
    if ($("selGpaCustomPrior")) $("selGpaCustomPrior").value = "C";
    if ($("gpaCustomModalErr")) {
      $("gpaCustomModalErr").hidden = true;
      $("gpaCustomModalErr").textContent = "";
    }
    syncGpaCustomModalUi();
    openModal(modal, triggerEl, $("inpGpaCustomName"));
  }

  $("btnAddCustomGpaCourse")?.addEventListener("click", (e) => {
    openGpaCustomCourseModal(e.currentTarget);
  });

  $("btnCloseGpaCustomModal")?.addEventListener("click", () => closeModal($("gpaCustomCourseModal"), true));
  $("btnCancelGpaCustomModal")?.addEventListener("click", () => closeModal($("gpaCustomCourseModal"), true));
  $("gpaCustomCourseModal")?.addEventListener("click", (e) => {
    if (e.target === $("gpaCustomCourseModal")) closeModal($("gpaCustomCourseModal"), true);
    const tcBtn = e.target.closest("[data-custom-tc]");
    if (tcBtn) {
      if ($("inpGpaCustomCredits")) $("inpGpaCustomCredits").value = String(tcBtn.dataset.customTc || 3);
      sfx()?.playTap();
      syncGpaCustomModalUi();
      return;
    }
    const presetBtn = e.target.closest("[data-custom-preset]");
    if (presetBtn) {
      gpaCustomPresetKey = String(presetBtn.dataset.customPreset || "20/30/50");
      sfx()?.playTap();
      syncGpaCustomModalUi();
    }
  });
  $("inpGpaCustomCredits")?.addEventListener("input", syncGpaCustomModalUi);
  $("chkGpaCustomRetake")?.addEventListener("change", () => {
    sfx()?.playToggle(Boolean($("chkGpaCustomRetake")?.checked));
    syncGpaCustomModalUi();
  });

  $("gpaCustomCourseForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const errEl = $("gpaCustomModalErr");
    const showErr = (msg) => {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = msg;
      }
    };
    if (errEl) errEl.hidden = true;

    const customNum = state.gpa.activeCourses.filter((c) => c.is_custom).length + 1;
    const rawName = String($("inpGpaCustomName")?.value || "").trim();
    const name = rawName || `Môn tùy chỉnh ${customNum}`;
    const code = String($("inpGpaCustomCode")?.value || "").trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "");
    const credits = Math.round(Number($("inpGpaCustomCredits")?.value));
    if (!Number.isFinite(credits) || credits < 1 || credits > 12) {
      showErr("Số tín chỉ phải nằm trong khoảng 1 – 12 TC.");
      $("inpGpaCustomCredits")?.focus();
      return;
    }
    const targetLetter = String($("selGpaCustomTarget")?.value || "B+").trim();
    const rawScore = String($("inpGpaCustomScore10")?.value || "").trim();
    let manualScore = null;
    if (rawScore !== "") {
      const parsed = Number(rawScore);
      if (!Number.isFinite(parsed) || parsed < 0 || parsed > 10) {
        showErr("Điểm hệ 10 phải nằm trong khoảng 0 – 10.");
        $("inpGpaCustomScore10")?.focus();
        return;
      }
      manualScore = Math.round(parsed * 100) / 100;
    }
    const isRetake = Boolean($("chkGpaCustomRetake")?.checked);
    const priorLetter = String($("selGpaCustomPrior")?.value || "C").trim();
    const priorGpa4 = isRetake ? (GPA_LETTER_4[priorLetter] ?? 2.0) : null;
    const priorScore = isRetake ? (GPA_LETTER_REP10[priorLetter] ?? 6.0) : null;
    const presetDefs = GPA_WEIGHT_PRESETS[gpaCustomPresetKey] || GPA_WEIGHT_PRESETS["20/30/50"];

    const newCourse = {
      id: nextGpaUid("crs"),
      code,
      name,
      credits,
      catalog: "Tùy chỉnh",
      source: "custom",
      is_custom: true,
      is_user_added: true,
      is_retake: isRetake,
      prior_gpa4: priorGpa4,
      prior_score: priorScore,
      included: true,
      targetLetter,
      manualScore,
      components: cloneDefaultComponents(presetDefs),
    };
    state.gpa.activeCourses.push(newCourse);
    if (manualScore !== null && state.gpa.calcMode !== "manual") {
      state.gpa.calcMode = "manual";
      syncGpaCalcModeUi();
    }
    closeModal($("gpaCustomCourseModal"), false);
    renderGpaActiveCoursesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
    sfx()?.playPop("in");
    showToast(`Đã thêm ${name}${code ? ` (${code})` : ""} · ${credits} TC vào bảng tính GPA`);
    const insertedCard = document.querySelector(`[data-gpa-course-id="${newCourse.id}"]`);
    insertedCard?.scrollIntoView?.({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
  });

  $("btnResetGpaState")?.addEventListener("click", () => {
    const summary = getFallbackGpaSummary();
    const key = getGpaStorageKey(summary);
    try {
      localStorage.removeItem(key);
    } catch {
      // Ignore storage errors.
    }
    initGpaStateForWorkspace(key, summary, true);
    renderGpaFull();
    showToast("Đã đặt lại Công cụ Tính GPA về mặc định");
  });

  $("gpaCalcModeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-calc-mode]");
    if (!btn) return;
    const nextMode = btn.dataset.gpaCalcMode === "manual" ? "manual" : "components";
    if (state.gpa.calcMode === nextMode) return;
    state.gpa.calcMode = nextMode;
    syncGpaCalcModeUi();
    for (const c of state.gpa.activeCourses) {
      updateGpaCourseCardInPlace(c.id);
    }
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnGpaCompactToggle")?.addEventListener("click", () => {
    state.gpa.compactCards = !state.gpa.compactCards;
    if (!(state.gpa.expandedCardIds instanceof Set)) {
      state.gpa.expandedCardIds = new Set();
    } else {
      state.gpa.expandedCardIds.clear();
    }
    syncGpaCalcModeUi();
    renderGpaActiveCoursesList();
    saveGpaStateToStorage();
    sfx()?.playToggle(state.gpa.compactCards);
  });

  $("gpaActiveList")?.addEventListener("input", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-manual-score]")) {
      const raw = e.target.value.trim();
      const parsed = raw === "" ? null : Number(raw);
      course.manualScore = parsed !== null && Number.isFinite(parsed) ? parsed : null;
      if (course.manualScore !== null && course.manualScore >= 0 && course.manualScore <= 10) {
        course.targetLetter = scoreToHcmutGrade(course.manualScore).letter;
      }
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const customField = e.target.dataset.customField;
    if (customField === "name") {
      course.name = e.target.value;
      saveGpaStateToStorage();
      return;
    }
    if (customField === "credits") {
      const n = Number(e.target.value);
      course.credits = Number.isFinite(n) && n >= 0 ? Math.min(12, n) : 0;
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const compField = e.target.dataset.compField;
    if (!compField) return;
    const row = e.target.closest("[data-comp-id]");
    if (!row) return;
    const comp = course.components.find((cm) => cm.id === row.dataset.compId);
    if (!comp) return;

    if (compField === "name") {
      comp.name = e.target.value;
    } else if (compField === "weight") {
      const raw = e.target.value;
      comp.weight = raw === "" ? 0 : Number.isFinite(Number(raw)) ? Math.max(0, Number(raw)) : 0;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
    } else if (compField === "score") {
      const raw = e.target.value.trim();
      comp.score = raw === "" ? null : Number.isFinite(Number(raw)) ? Number(raw) : null;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
    }

    // Focus-safe in-place update: NEVER rebuild <input> DOM nodes here!
    updateGpaCourseCardInPlace(courseId);
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaActiveList")?.addEventListener("change", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-course-include]")) {
      course.included = Boolean(e.target.checked);
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }
    if (e.target.matches("[data-course-target]")) {
      course.targetLetter = e.target.value;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("gpaActiveList")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    const expandBtn = e.target.closest("[data-toggle-course-expand]");
    if (expandBtn) {
      if (!(state.gpa.expandedCardIds instanceof Set)) {
        state.gpa.expandedCardIds = new Set();
      }
      const nextExpanded = !state.gpa.expandedCardIds.has(courseId);
      if (nextExpanded) state.gpa.expandedCardIds.add(courseId);
      else state.gpa.expandedCardIds.delete(courseId);
      card.classList.toggle("is-card-expanded", nextExpanded);
      expandBtn.setAttribute("aria-expanded", String(nextExpanded));
      expandBtn.title = getGpaExpandTooltip(nextExpanded);
      expandBtn.setAttribute(
        "aria-label",
        `${nextExpanded ? "Thu gọn" : "Mở rộng"} chi tiết điểm môn ${course.name}`
      );
      sfx()?.playTap();
      return;
    }

    const bumpBtn = e.target.closest("[data-bump-grade]");
    if (bumpBtn && !bumpBtn.disabled) {
      const nextLetter = String(bumpBtn.dataset.bumpGrade || "").trim();
      if (nextLetter && GPA_TARGET_LETTERS.includes(nextLetter)) {
        course.targetLetter = nextLetter;
        const targetSel = card.querySelector("[data-course-target]");
        if (targetSel) targetSel.value = nextLetter;
        updateGpaCourseCardInPlace(courseId);
        updateGpaSummaryInPlace();
        saveGpaStateToStorage();
        sfx()?.playTap();
      }
      return;
    }

    const removeCourseBtn = e.target.closest("[data-remove-course]");
    if (removeCourseBtn) {
      state.gpa.activeCourses = state.gpa.activeCourses.filter((c) => c.id !== courseId);
      renderGpaAddCourseSelect();
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const presetBtn = e.target.closest("[data-weight-preset]");
    if (presetBtn) {
      const preset = GPA_WEIGHT_PRESETS[presetBtn.dataset.weightPreset];
      if (!preset) return;
      const oldScores = course.components.map((cm) => cm.score);
      course.components = preset.map((pItem, idx) => ({
        id: nextGpaUid("cmp"),
        name: pItem.name,
        weight: pItem.weight,
        score: idx < oldScores.length ? oldScores[idx] : null,
      }));
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const autoFillBtn = e.target.closest("[data-auto-fill-weight]");
    if (autoFillBtn) {
      const comps = course.components;
      if (!comps.length) return;
      const getW = (cm) => (Number.isFinite(Number(cm.weight)) ? Math.max(0, Number(cm.weight)) : 0);
      const lastIdx = comps.length - 1;
      const lastWeight = getW(comps[lastIdx]);
      const sumBeforeLast = comps.slice(0, lastIdx).reduce((acc, cm) => acc + getW(cm), 0);
      const total = sumBeforeLast + lastWeight;
      if (sumBeforeLast < 100) {
        comps[lastIdx].weight = Math.round((100 - sumBeforeLast) * 100) / 100;
      } else if (lastWeight > 0 && total > 100 && lastIdx > 0) {
        const excess = Math.round((total - 100) * 100) / 100;
        let largestIdx = 0;
        for (let i = 1; i < lastIdx; i++) {
          if (getW(comps[i]) > getW(comps[largestIdx])) largestIdx = i;
        }
        if (getW(comps[largestIdx]) >= excess) {
          comps[largestIdx].weight = Math.round((getW(comps[largestIdx]) - excess) * 100) / 100;
        } else if (total > 0) {
          let running = 0;
          for (let i = 0; i < lastIdx; i++) {
            const scaled = Math.round((getW(comps[i]) / total) * 100);
            comps[i].weight = scaled;
            running += scaled;
          }
          comps[lastIdx].weight = Math.max(0, 100 - running);
        }
      } else if (total > 0) {
        let running = 0;
        for (let i = 0; i < lastIdx; i++) {
          const scaled = Math.round((getW(comps[i]) / total) * 100);
          comps[i].weight = scaled;
          running += scaled;
        }
        comps[lastIdx].weight = Math.max(0, 100 - running);
      }
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const addCompBtn = e.target.closest("[data-add-comp]");
    if (addCompBtn) {
      if (course.components.length >= 10) return;
      const newComp = {
        id: nextGpaUid("cmp"),
        name: `Thành phần ${course.components.length + 1}`,
        weight: 0,
        score: null,
      };
      if (course.components.length >= 2) {
        course.components.splice(course.components.length - 1, 0, newComp);
      } else {
        course.components.push(newComp);
      }
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const removeCompBtn = e.target.closest("[data-remove-comp]");
    if (removeCompBtn) {
      if (course.components.length <= 1) return;
      const compId = removeCompBtn.dataset.removeComp;
      course.components = course.components.filter((cm) => cm.id !== compId);
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const clearManualBtn = e.target.closest("[data-clear-manual]");
    if (clearManualBtn) {
      course.manualScore = null;
      const mInp = card.querySelector("[data-manual-score]");
      if (mInp) mInp.value = "";
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("chkGpaShowB")?.addEventListener("change", (e) => {
    state.gpa.showBRetakes = Boolean(e.target.checked);
    renderGpaRetakesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnClearGpaRetakes")?.addEventListener("click", () => {
    for (const sel of Object.values(state.gpa.retakeSelections)) {
      sel.selected = false;
    }
    renderGpaRetakesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaRetakeList")?.addEventListener("change", (e) => {
    const toggleCb = e.target.closest("[data-retake-toggle]");
    if (toggleCb) {
      const code = toggleCb.dataset.retakeToggle;
      const summary = getFallbackGpaSummary();
      const cand = (summary.retake_candidates || []).find(
        (c) => String(c.code || "").toUpperCase() === code
      );
      if (!state.gpa.retakeSelections[code]) {
        state.gpa.retakeSelections[code] = {
          selected: false,
          targetLetter: defaultRetakeTarget(cand?.current_letter),
        };
      }
      state.gpa.retakeSelections[code].selected = Boolean(toggleCb.checked);
      toggleCb.closest("[data-retake-code]")?.classList.toggle("is-selected", Boolean(toggleCb.checked));
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const targetSel = e.target.closest("[data-retake-target]");
    if (targetSel) {
      const code = targetSel.dataset.retakeTarget;
      const summary = getFallbackGpaSummary();
      const cand = (summary.retake_candidates || []).find(
        (c) => String(c.code || "").toUpperCase() === code
      );
      if (!state.gpa.retakeSelections[code]) {
        state.gpa.retakeSelections[code] = {
          selected: false,
          targetLetter: targetSel.value,
        };
      } else {
        state.gpa.retakeSelections[code].targetLetter = targetSel.value;
      }
      const p = computeGpaProjection();
      const rowEl = targetSel.closest("[data-retake-code]");
      const impactEl = rowEl?.querySelector("[data-retake-impact]");
      if (impactEl && cand) {
        const info = formatRetakeImpactInfo(cand, targetSel.value, p.baseGpaCredits, p.curGpa4);
        impactEl.textContent = info.text;
        const helpBtn = rowEl?.querySelector(".inline-help-btn");
        if (helpBtn) {
          const termTag = state.workspaceMeta?.term || state.workspaceMeta?.dot_dk_name || "kỳ này";
          helpBtn.dataset.helpBody = [
            cand.priority_label || "",
            cand.catalog ? `Khối ${cand.catalog}` : "",
            cand.workload != null ? `Độ nặng ${cand.workload}/5` : "",
            cand.open_in_term ? `Đang mở lớp ${termTag}` : "",
            info.title || "",
          ]
            .filter(Boolean)
            .join(" · ");
        }
      }
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("gpaRetakeList")?.addEventListener("click", (e) => {
    const pinBtn = e.target.closest("[data-pin-retake]");
    if (!pinBtn) return;
    const code = pinBtn.dataset.pinRetake;
    if (!code) return;
    const wasPinned = state.pinnedCodes.has(code);
    if (wasPinned) {
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.pinnedCodes.delete(code);
      sfx()?.playPop("out");
      showToast(`Đã bỏ ghim ${code}`);
    } else {
      captureEditStabilityAnchor();
      state.pinnedCodes.add(code);
      state.excludedCodes.delete(code);
      sfx()?.playPop("in");
      showToast(`Đã ghim ${code} vào lịch ĐKMH`);
    }
    resetVariantState();
    renderPinChips();
    syncGpaRetakeRowsInPlace(computeGpaProjection().activeCodeSet);
    runSolve();
  });

  $("btnPrevPlan").addEventListener("click", () => stepSelectedPlan(-1));
  $("btnNextPlan").addEventListener("click", () => stepSelectedPlan(1));

  $("btnVariantLabel")?.addEventListener("click", async () => {
    const pop = $("variantPopover");
    if (!pop) return;
    const open = pop.hidden;
    if (!open) {
      closeVariantPopover();
      return;
    }
    closeThemePopover(false);
    if ($("alertsPopover") && !$("alertsPopover").hidden) {
      $("alertsPopover").hidden = true;
      $("btnPlanAlerts")?.setAttribute("aria-expanded", "false");
    }
    if ($("scorePopover") && !$("scorePopover").hidden) {
      $("scorePopover").hidden = true;
      $("btnPlanScore")?.setAttribute("aria-expanded", "false");
    }
    if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
      $("exportMenuPopover").hidden = true;
      $("btnExportMenu")?.setAttribute("aria-expanded", "false");
    }
    closeCoursePopover();

    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const reqRank = baseCluster.rank;
    const reqSeq = state.solveSeq;
    const cacheKey = `${reqSeq}:${reqRank}`;

    pop.hidden = false;
    $("btnVariantLabel").setAttribute("aria-expanded", "true");

    if (state.variantsCache.has(cacheKey)) {
      renderVariantPopoverList(reqRank, state.variantsCache.get(cacheKey));
      return;
    }

    if ($("variantList")) {
      $("variantList").innerHTML = `<div class="variant-loading-row"><span class="spinner spinner-sm"></span> Đang tải các cách xếp...</div>`;
    }
    try {
      const variants = await fetchVariantsForRank(reqRank);
      if (state.solveSeq !== reqSeq || state.selectedRank !== reqRank || pop.hidden) return;
      renderVariantPopoverList(reqRank, variants);
    } catch (err) {
      if (state.solveSeq !== reqSeq || pop.hidden) return;
      if ($("variantList")) {
        $("variantList").innerHTML = `<div class="variant-loading-row">Không thể tải cách xếp: ${escapeHtml(err.message || "Lỗi kết nối")}</div>`;
      }
    }
  });

  $("btnCloseVariant")?.addEventListener("click", () => {
    closeVariantPopover();
  });

  $("btnPrevVariant")?.addEventListener("click", () => {
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const active = getSelectedPlan();
    const curIdx = Number(active?.variant_index || 1);
    if (curIdx <= 1) return;
    selectVariantByIndex(baseCluster.rank, curIdx - 1);
  });

  $("btnNextVariant")?.addEventListener("click", () => {
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    const active = getSelectedPlan();
    const curIdx = Number(active?.variant_index || 1);
    const total = Math.max(1, Number(active?.variant_total || baseCluster.variant_count || 1));
    if (curIdx >= total) return;
    selectVariantByIndex(baseCluster.rank, curIdx + 1);
  });

  $("variantList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-select-variant-idx]");
    if (!btn) return;
    const targetIdx = Number(btn.dataset.selectVariantIdx);
    if (!Number.isFinite(targetIdx) || targetIdx < 1) return;
    const clusters = state.result?.clusters || [];
    const baseCluster = clusters.find((c) => c.rank === state.selectedRank) || clusters[0];
    if (!baseCluster) return;
    sfx()?.playTap();
    closeVariantPopover();
    selectVariantByIndex(baseCluster.rank, targetIdx);
  });

  $("timetableGrid").addEventListener("click", (e) => {
    if (
      Date.now() - (state.slotCtxOpenedAt || 0) <= 280 ||
      Date.now() - (state.coursePopOpenedAt || 0) <= 280
    ) {
      return;
    }
    const customBtn = e.target.closest("[data-custom-block-id]");
    if (customBtn) {
      closeSlotContextMenu();
      closeCoursePopover();
      openCustomBlockModal({
        tab: "custom",
        editId: customBtn.dataset.customBlockId,
        sourceGrid: "timetable",
        triggerEl: customBtn,
      });
      return;
    }
    const block = e.target.closest("[data-slot]");
    if (!block) return;
    closeSlotContextMenu();
    try {
      openCoursePopover(JSON.parse(block.dataset.slot), block);
    } catch {
      // Ignore parse errors.
    }
  });

  $("btnDockOpenSteps")?.addEventListener("click", () => {
    state.stageView = "steps";
    state.lastPlannerView = "steps";
    state.mobileTab = "steps";
    renderApp();
  });

  // Tampermonkey live detection (DOM attribute observer + same-origin postMessage ack)
  if (typeof MutationObserver !== "undefined" && document.documentElement) {
    const tmAttrObserver = new MutationObserver(() => {
      syncTampermonkeyInstallBadge();
    });
    tmAttrObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-bkplan-tm-version"],
    });
  }

  window.addEventListener("message", (ev) => {
    if (ev.source !== window || ev.origin !== window.location.origin) return;
    const msg = ev.data;
    if (!msg || typeof msg !== "object" || msg.type !== "bkplan-tm-ack") return;
    if (msg.version && document.documentElement) {
      document.documentElement.dataset.bkplanTmVersion = String(msg.version).trim();
    }
    syncTampermonkeyInstallBadge();
  });

  syncTampermonkeyInstallBadge();

  $("btnOpenMybkDkmh")?.addEventListener("click", () => {
    const payload = buildTampermonkeyPayload(getSelectedPlan());
    if (payload && payload.targets.length) {
      pushPayloadToTampermonkey(payload);
    }
  });

  $("btnLaunchMybkHighlight")?.addEventListener("click", () => {
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để gửi sang MyBK ĐKMH.", "error");
      return;
    }
    pushPayloadToTampermonkey(payload);
    const hashB64 = encodePayloadToBase64Url(payload);
    const targetUrl = hashB64 ? `${MYBK_DKMH_URL}#bkplan=${hashB64}` : MYBK_DKMH_URL;
    window.open(targetUrl, "_blank", "noopener,noreferrer");
    sfx()?.playSuccess();
    const installedVer = detectInstalledTampermonkeyVersion();
    showToast(
      installedVer
        ? `Đã đồng bộ ${payload.targets.length} môn sang trợ lý Tampermonkey & mở MyBK ĐKMH!`
        : `Đã mở MyBK ĐKMH kèm cấu hình ${payload.targets.length} môn — bấm "Cài trợ lý" để tự tô sáng!`
    );
  });

  $("btnOpenLocalCachedDkmh")?.addEventListener("click", async (e) => {
    if (!state.allowLocalDkmhBrowser || state.publicDemo || state.cloudMode) return;
    const btn = e.currentTarget;
    if (!state.hasMybkSession) {
      state.loginContext = "local_cache_quick";
      if ($("quickRefreshBanner")) {
        $("quickRefreshBanner").hidden = false;
        $("quickRefreshBanner").textContent =
          "Đăng nhập MyBK 1 lần để mở Edge mang sẵn phiên + tự tô sáng.";
      }
      if ($("loginFormError")) $("loginFormError").hidden = true;
      applyDeploymentModeUi();
      showToast("Cần đăng nhập MyBK 1 lần trong app để mở Edge đã đăng nhập sẵn.");
      openModal(
        $("loginModal"),
        btn,
        state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
      );
      return;
    }
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để nạp vào cửa sổ Edge MyBK.", "error");
      return;
    }
    const origLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Đang mở Edge...";
    try {
      const res = await apiPost("/api/local/open-dkmh-highlighter", { payload });
      sfx()?.playSuccess();
      const count = Number(res?.targets_count || payload.targets.length);
      showToast(
        res?.reused
          ? `Đã đồng bộ trực tiếp ${count} môn vào cửa sổ Edge MyBK đang mở!`
          : `Đã mở Edge mang sẵn phiên MyBK + tự tô sáng ${count} môn (chỉ đọc 100%)!`
      );
    } catch (err) {
      const msg = String(err?.message || "Không thể mở cửa sổ Edge MyBK.");
      showToast(msg, "error");
      if (/NO_MYBK_SESSION|SESSION_EXPIRED|chưa có phiên/i.test(msg)) {
        state.loginContext = "local_cache_quick";
        applyDeploymentModeUi();
        openModal($("loginModal"), btn);
      }
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
      syncTampermonkeyHelper(getSelectedPlan());
    }
  });

  const extCopyBtnTimers = new WeakMap();
  const handleCopyExtUrlClick = async (btn) => {
    const extTarget = detectBrowserExtensionsTarget(
      typeof navigator !== "undefined" ? navigator.userAgent : ""
    );
    const copied = await copyTextToClipboard(extTarget.url);
    if (copied) {
      sfx()?.playPop("in");
      if (btn) {
        const prevTimer = extCopyBtnTimers.get(btn);
        if (prevTimer) clearTimeout(prevTimer);
        btn.classList.add("is-copied");
        btn.textContent = "Đã copy";
        const tid = setTimeout(() => {
          btn.classList.remove("is-copied");
          btn.textContent = "Copy";
          extCopyBtnTimers.delete(btn);
        }, 1800);
        extCopyBtnTimers.set(btn, tid);
      }
      showToast(
        `Đã copy ${extTarget.url} — dán lên thanh địa chỉ → Chi tiết Tampermonkey → bật Allow User Scripts!`
      );
    } else {
      showToast(
        `Không tự copy được — hãy mở ${extTarget.url} trên thanh địa chỉ rồi bật Allow User Scripts.`,
        "error"
      );
    }
  };
  $("btnCopyExtUrl")?.addEventListener("click", (e) => {
    handleCopyExtUrlClick(e.currentTarget);
  });
  $("btnShareCopyExtUrl")?.addEventListener("click", (e) => {
    handleCopyExtUrlClick(e.currentTarget);
  });

  const handleInstallTmExtensionClick = () => {
    sfx()?.playPop("in");
    const extTarget = detectBrowserExtensionsTarget(
      typeof navigator !== "undefined" ? navigator.userAgent : ""
    );
    if (extTarget.needsAllowUserScripts) {
      showToast(
        `Sau khi cài Tampermonkey xong, mở ${extTarget.url} → Chi tiết Tampermonkey → bật Allow User Scripts rồi quay lại bấm 'Cài trợ lý'.`
      );
    } else {
      showToast("Sau khi cài Tampermonkey xong, quay lại đây bấm 'Cài trợ lý'.");
    }
  };

  $("btnInstallTmExtension")?.addEventListener("click", handleInstallTmExtensionClick);

  const handleInstallTmClick = () => {
    sfx()?.playPop("in");
    showToast('Đang mở trang cài trợ lý Tampermonkey — bấm "Install / Update" trong tab mới.');
  };
  $("btnInstallTampermonkey")?.addEventListener("click", handleInstallTmClick);
  $("btnTmMoreUpdate")?.addEventListener("click", handleInstallTmClick);

  $("btnCopyTampermonkey")?.addEventListener("click", async () => {
    const plan = getSelectedPlan();
    const payload = buildTampermonkeyPayload(plan);
    if (!payload || !payload.targets.length) {
      showToast("Chưa có phương án nào để sao chép cấu hình tô sáng.", "error");
      return;
    }
    const jsonText = JSON.stringify(payload, null, 2);
    const copied = await copyTextToClipboard(jsonText);
    if (copied) {
      sfx()?.playPop("in");
      showToast(`Đã copy cấu hình tô sáng (${payload.targets.length} môn) — dán vào hộp BK Plan trên MyBK ĐKMH`);
    } else {
      showToast("Trình duyệt chặn tự động copy — hãy cấp quyền clipboard rồi thử lại.", "error");
    }
  });

  $("btnDownloadTampermonkey")?.addEventListener("click", () => {
    sfx()?.playSuccess();
    showToast("Đang tải bkplan-dkmh-highlighter.user.js (chỉ đọc 100%)");
  });

  $("btnToggleTmGuide")?.addEventListener("click", () => {
    const guide = $("tmHelperGuide");
    const btn = $("btnToggleTmGuide");
    if (!guide || !btn) return;
    const willOpen = guide.hidden;
    guide.hidden = !willOpen;
    btn.setAttribute("aria-expanded", String(willOpen));
    sfx()?.playToggle(willOpen);
  });

  $("btnCloseCoursePop").addEventListener("click", closeCoursePopover);

  $("solveErrorBanner").addEventListener("click", (e) => {
    const recBtn = e.target.closest("[data-recover]");
    if (!recBtn) return;
    const action = recBtn.dataset.recover;
    if (action === "reset") {
      resetToDefaultFilter();
      return;
    }
    const cur = readFilterFromControls();
    clearEditStabilityAnchor();
    cur.anchor_mode = state.anchorMode;
    cur.anchor_plan_courses = state.anchorMode === "none" ? [] : state.anchorPlanCourses;
    if (action === "raise_max_credits") {
      const targetMax = Number(recBtn.dataset.targetMax || state.result?.summary?.d1_credits || 18);
      cur.max_credits = Math.min(
        30,
        Math.max(Number(cur.max_credits) || 18, Number.isFinite(targetMax) ? targetMax : 18)
      );
    } else if (action === "workload4") {
      cur.max_workload = Math.max(Number(cur.max_workload) || 0, 4);
    } else if (action === "workload5") {
      cur.max_workload = 5;
    } else if (action === "allow_switch") {
      cur.forbid_same_day_switch = false;
    } else if (action === "gap0") {
      cur.forbid_same_day_switch = false;
      cur.min_gap_periods = 0;
    } else if (action === "d1edits3") {
      cur.allow_d1_edits = true;
      cur.max_d1_edits = Math.max(Number(cur.max_d1_edits) || 0, 3);
    } else if (action === "notctl") {
      cur.enforce_tctl_gate = false;
      cur.exclude_unmet_kn_specialty = false;
      cur.exclude_political_skip = false;
      cur.enforce_dhnb_japanese_groups = false;
    } else if (action === "include_full") {
      cur.exclude_full = false;
    } else if (action === "clearpins") {
      cur.pinned_codes = [];
      cur.locked_groups = {};
    }
    applyFilterToControls(cur);
    runSolve();
  });

  $("inpExcludedSearch").addEventListener("input", (e) => {
    state.excludedQuery = e.target.value;
    renderExcludedView();
  });

  $("btnClearExcludedSearch")?.addEventListener("click", () => {
    state.excludedQuery = "";
    if ($("inpExcludedSearch")) {
      $("inpExcludedSearch").value = "";
      $("inpExcludedSearch").focus();
    }
    renderExcludedView();
  });

  $("btnToggleConflicts")?.addEventListener("click", () => {
    state.conflictsCollapsed = !state.conflictsCollapsed;
    renderExcludedView();
  });

  $("btnExpandAllConflicts")?.addEventListener("click", () => {
    state.conflictsExpandedAll = !state.conflictsExpandedAll;
    renderExcludedView();
  });

  $("excludedCategoryChips")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-excl-cat]");
    if (!btn) return;
    state.excludedCategory = btn.dataset.exclCat || "all";
    renderExcludedView();
  });

  $("excludedCrossMatchList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-jump-candidate]");
    if (!btn) return;
    const code = btn.dataset.jumpCandidate || "";
    if (!code) return;
    state.stageView = "calendar";
    state.railCollapsed = false;
    applyRailCollapsedState(true);
    state.railMode = "courses";
    state.candidateRoleFilter = "all";
    state.candidateQuery = code;
    if (window.innerWidth <= 768) {
      state.mobileTab = "courses";
    }
    if ($("inpCandidateSearch")) {
      $("inpCandidateSearch").value = code;
    }
    renderApp();
    $("inpCandidateSearch")?.focus();
    $("railCoursesPane")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });

  $("excludedTableBody")?.addEventListener("click", (e) => {
    const forceBtn = e.target.closest("[data-force-include-code]");
    if (forceBtn) {
      const code = String(forceBtn.dataset.forceIncludeCode || "").trim().toUpperCase();
      if (!code) return;
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.forceIncludeCodes.add(code);
      state.excludedCodes.delete(code);
      resetVariantState();
      renderPinChips();
      sfx()?.playPop("in");
      showToast(`Đã đưa ${code} vào danh sách ứng viên & xếp lại lịch!`);
      runSolve();
      return;
    }
    const unforceBtn = e.target.closest("[data-unforce-include-code]");
    if (unforceBtn) {
      unforceIncludeCourse(unforceBtn.dataset.unforceIncludeCode);
      return;
    }
    const btn = e.target.closest("[data-unhide-code]");
    if (!btn) return;
    const code = btn.dataset.unhideCode || "";
    if (!code) return;
    const wasD1 = isKnownD1CourseCode(code);
    captureEditStabilityAnchor({ excludeCodes: [code] });
    state.excludedCodes.delete(code);
    resetVariantState();
    renderPinChips();
    sfx()?.playPop("in");
    showToast(wasD1 ? `Đã khôi phục môn Đ1 ${code} — đang giải lại lịch!` : `Đã bỏ ẩn môn ${code}`);
    runSolve();
  });

  $("btnResetExcludedFilters")?.addEventListener("click", () => {
    state.excludedQuery = "";
    state.excludedCategory = "all";
    if ($("inpExcludedSearch")) $("inpExcludedSearch").value = "";
    renderExcludedView();
  });

  async function handleExportPlan() {
    try {
      const plan = getSelectedPlan();
      const rank = Number(plan?.rank || state.selectedRank || 1);
      const variantIndex = getSelectedVariantIndex(rank);
      const { blob, disposition } = await apiPost("/api/export/plan.csv", {
        rank,
        variant_index: variantIndex,
      });
      const fallbackName =
        variantIndex > 1
          ? `hcmut_plan_${rank}_v${variantIndex}.csv`
          : `hcmut_plan_${rank}.csv`;
      downloadCsvBlob(blob, fallbackName, disposition);
    } catch (err) {
      showToast(`Không thể xuất CSV phương án: ${err?.message || "Lỗi kết nối"}`, "error");
    }
  }

  $("btnExportPlanCsv2")?.addEventListener("click", handleExportPlan);
  $("btnExportAllCsv").addEventListener("click", async () => {
    try {
      const { blob, disposition } = await apiPost("/api/export/clusters.csv", {});
      downloadCsvBlob(blob, "hcmut_clusters.csv", disposition);
    } catch (err) {
      showToast(`Không thể xuất CSV tất cả phương án: ${err?.message || "Lỗi kết nối"}`, "error");
    }
  });

  /* ---- BKalendar Timetable & Google Calendar Export Modal ---- */
  function getEffectiveGcalClientId() {
    return String(state.googleClientId || "").trim();
  }

  function setCalGapiStatus(message, tone = "info", techDetail = "") {
    const el = $("calGapiStatus");
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.textContent = "";
      el.className = "cal-gapi-status";
      return;
    }
    el.hidden = false;
    el.className =
      tone === "done"
        ? "cal-gapi-status is-done"
        : tone === "error"
          ? "cal-gapi-status is-error"
          : "cal-gapi-status";
    if (techDetail) {
      el.innerHTML = `<div>${escapeHtml(message)}</div><details class="bkal-err-details"><summary>Chi tiết kỹ thuật</summary><div class="mono">${escapeHtml(techDetail)}</div></details>`;
    } else {
      el.textContent = message;
    }
  }

  function buildCalendarExportPayload(overrides = {}) {
    const uiSource = overrides.source ?? state.calExport.source;
    const rawPaste = String($("inpCalPaste")?.value || "");
    const effectiveSource =
      uiSource === "paste"
        ? "paste"
        : uiSource === "current_tkb" && state.calExport.pasteExpanded && rawPaste.trim()
          ? "paste"
          : uiSource;
    const reminderVal = Number(overrides.reminder_minutes ?? $("selCalReminder")?.value ?? 15);
    const safeReminder = Number.isFinite(reminderVal)
      ? Math.max(0, Math.min(1440, Math.round(reminderVal)))
      : 15;
    const rankVal = Number(overrides.rank ?? state.selectedRank ?? 1);
    const safeRank = Number.isFinite(rankVal) ? Math.max(1, Math.min(200, Math.round(rankVal))) : 1;
    const varVal = Number(overrides.variant_index ?? getSelectedVariantIndex(safeRank));
    const safeVariantIndex = Number.isFinite(varVal)
      ? Math.max(1, Math.min(30, Math.round(varVal)))
      : 1;

    return {
      source: effectiveSource,
      plan_scope: overrides.plan_scope || state.calExport.planScope || "current_week",
      rank: safeRank,
      variant_index: safeVariantIndex,
      raw_paste: effectiveSource === "paste" ? rawPaste.slice(0, 120000) : "",
      semester: String(overrides.semester ?? $("inpCalSemester")?.value ?? "").trim().slice(0, 32),
      include_dkmh_window:
        overrides.include_dkmh_window !== undefined
          ? Boolean(overrides.include_dkmh_window)
          : effectiveSource === "dkmh_window"
            ? true
            : Boolean($("chkCalIncludeDkmh")?.checked),
      reminder_minutes: safeReminder,
      color_mode: state.calExport.colorMode === "mono" ? "mono" : "rainbow",
      calendar_name: String(overrides.calendar_name ?? $("inpCalName")?.value ?? "").trim().slice(0, 120),
      custom_dkmh_start: String(overrides.custom_dkmh_start ?? $("inpDkmhStart")?.value ?? "").trim().slice(0, 40),
      custom_dkmh_end: String(overrides.custom_dkmh_end ?? $("inpDkmhEnd")?.value ?? "").trim().slice(0, 40),
      custom_blocks: getCustomCalendarBlocksPayload(),
    };
  }

  function computeCalPayloadKey(overrides = {}) {
    const payload = buildCalendarExportPayload(overrides);
    const clusters = state.result?.clusters || [];
    const selectedPlan = getSelectedPlan();
    const activeForRank = state.activeVariantByRank?.[payload.rank] || null;
    const plan =
      selectedPlan &&
      Number(selectedPlan.rank) === payload.rank &&
      Number(selectedPlan.variant_index || 1) === payload.variant_index
        ? selectedPlan
        : activeForRank && Number(activeForRank.variant_index || 1) === payload.variant_index
          ? activeForRank
          : clusters.find((c) => c.rank === payload.rank) || selectedPlan;
    const stepsSig = (plan?.steps || [])
      .map((s) => `${s.code || ""}:${s.group || s.to_group || ""}:${s.action_label || s.action || ""}`)
      .join("|");
    return JSON.stringify({
      payload,
      planRank: plan?.rank ?? null,
      planVariant: Number(plan?.variant_index || payload.variant_index || 1),
      planCredits: plan?.total_credits ?? null,
      stepsSig,
    });
  }

  function syncSelectedPlanReminders({ refreshPreview = true } = {}) {
    state.calExport.preview = null;
    state.calExport.previewKey = "";

    const meta = state.workspaceMeta;
    const plan = getSelectedPlan();

    const quickGcal = $("btnDkmhGcalQuick");
    if (quickGcal && meta && (meta.dot_start || "").trim()) {
      quickGcal.href = buildDkmhGcalUrlForPlan(meta, plan);
    }

    if ($("exportMenuPopover") && !$("exportMenuPopover").hidden) {
      syncExportMenuPopover();
    } else if ($("btnQuickExportDkmhGcal") && meta && (meta.dot_start || "").trim()) {
      $("btnQuickExportDkmhGcal").href = buildDkmhGcalUrlForPlan(meta, plan);
    }

    if (state.calExport.source === "plan") {
      applyBkalAutoDefaults(false);
    }
    syncCalendarModalUi();

    if (
      refreshPreview &&
      state.stageView === "bkalendar" &&
      (state.calExport.source === "plan" ||
        state.calExport.source === "dkmh_window" ||
        Boolean($("chkCalIncludeDkmh")?.checked))
    ) {
      scheduleCalendarPreview(80);
    }
  }

  function formatCalEventTimeRange(startIso, endIso) {
    if (!startIso) return "";
    const s = new Date(startIso);
    const e = endIso ? new Date(endIso) : null;
    if (Number.isNaN(s.getTime())) return String(startIso);
    const dayNames = ["CN", "T2", "T3", "T4", "T5", "T6", "T7"];
    const pad = (n) => String(n).padStart(2, "0");
    // Render in GMT+7 (Vietnam / HCMUT) regardless of host timezone
    const sVn = new Date(s.getTime() + 7 * 3600 * 1000);
    const dayLbl = dayNames[sVn.getUTCDay()] || "";
    const dateStr = `${pad(sVn.getUTCDate())}/${pad(sVn.getUTCMonth() + 1)}/${sVn.getUTCFullYear()}`;
    const t1 = `${pad(sVn.getUTCHours())}:${pad(sVn.getUTCMinutes())}`;
    if (e && !Number.isNaN(e.getTime())) {
      const eVn = new Date(e.getTime() + 7 * 3600 * 1000);
      const t2 = `${pad(eVn.getUTCHours())}:${pad(eVn.getUTCMinutes())}`;
      return `${dayLbl} · ${t1}–${t2} (${dateStr})`;
    }
    return `${dayLbl} · ${t1} (${dateStr})`;
  }

  function formatTermShort(raw) {
    const clean = String(raw || "").trim().toUpperCase();
    if (!clean) return "";
    if (/^HK\d{3}$/.test(clean)) return clean;
    const m4 = /^20(\d{2})([123])$/.exec(clean);
    if (m4) return `HK${m4[1]}${m4[2]}`;
    const m3 = /^(\d{2})([123])$/.exec(clean);
    if (m3) return `HK${m3[1]}${m3[2]}`;
    return clean;
  }

  function applyBkalAutoDefaults(force = false) {
    if (force) {
      state.calExport.userEditedName = false;
      state.calExport.userEditedSemester = false;
      state.calExport.userEditedDkmhStart = false;
      state.calExport.userEditedDkmhEnd = false;
    }
    const src = state.calExport.source;
    const meta = state.workspaceMeta;
    const plan = getSelectedPlan();

    let defaultName = "TKB Bách Khoa";
    let defaultSem = state.activeTerm || meta?.term || "";
    if (src === "current_tkb") {
      const termShort = formatTermShort(state.activeTerm || meta?.term);
      defaultName = termShort ? `TKB Bách Khoa ${termShort}` : "TKB Bách Khoa";
      defaultSem = state.activeTerm || meta?.term || "";
    } else if (src === "plan") {
      const termShort = formatTermShort(meta?.term);
      const varIdx = Number(plan?.variant_index || 1);
      const varPart = varIdx > 1 ? ` (Cách ${varIdx})` : "";
      defaultName = `TKB Phương án #${plan?.rank || 1}${varPart}${termShort ? ` · ${termShort}` : ""}`;
      defaultSem = meta?.term || "";
    } else if (src === "dkmh_window") {
      const dotName = (meta?.dot_dk_name || meta?.term || "").trim();
      defaultName = dotName ? `Mở ĐKMH ${dotName}` : "Mở ĐKMH";
      defaultSem = meta?.term || "";
    }

    if ($("inpCalName") && (force || !state.calExport.userEditedName)) {
      $("inpCalName").value = defaultName;
    }
    if ($("inpCalSemester") && (force || !state.calExport.userEditedSemester)) {
      $("inpCalSemester").value = defaultSem;
    }
    if ($("inpDkmhStart") && (force || !state.calExport.userEditedDkmhStart)) {
      $("inpDkmhStart").value = (meta?.dot_start || "").trim();
    }
    if ($("inpDkmhEnd") && (force || !state.calExport.userEditedDkmhEnd)) {
      $("inpDkmhEnd").value = (meta?.dot_end || "").trim();
    }
  }

  async function triggerCurrentTkbScan(triggerBtn = null) {
    if (state.publicDemo) {
      showToast("Bản demo công khai chỉ hỗ trợ dán tay hoặc xem Phương án.");
      state.calExport.pasteExpanded = true;
      syncCalendarModalUi();
      $("inpCalPaste")?.focus();
      return;
    }
    if (state.hasMybkSession && !state.publicDemo) {
      await submitMybkScan({
        mode: "session",
        username: "",
        password: "",
        headless: true,
        targetDotHint: state.workspaceMeta?.dot_dk_name || "",
        onlyCodes: [],
        tkbOnly: true,
        submitBtnEl: triggerBtn,
        closeLoginModal: false,
      });
      return;
    }
    state.tkbOnlyScan = true;
    state.quickRefreshCodes = [];
    const bannerEl = $("quickRefreshBanner");
    if (bannerEl) {
      bannerEl.hidden = false;
      bannerEl.textContent = "Chỉ quét TKB kỳ này cho BKalendar.";
    }
    if ($("loginFormError")) $("loginFormError").hidden = true;
    applyDeploymentModeUi();
    openModal(
      $("loginModal"),
      triggerBtn || $("btnScanCurrentTkb"),
      state.loginMode === "credentials" ? $("inpMybkUser") : $("btnCloseModal")
    );
  }

  function syncCalendarModalUi() {
    const src = state.calExport.source;
    const plan = getSelectedPlan();

    document.querySelectorAll("#calSourceTabs [data-cal-source]").forEach((btn) => {
      const on = btn.dataset.calSource === src;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-selected", String(on));
    });
    const planVarIdx = Number(plan?.variant_index || 1);
    const planVarTag = planVarIdx > 1 ? ` · C${planVarIdx}` : "";
    if ($("tabCalPlan")) {
      $("tabCalPlan").textContent = plan ? `Phương án #${plan.rank}${planVarTag}` : "Phương án";
    }

    if ($("calPaneCurrentTkb")) $("calPaneCurrentTkb").hidden = src !== "current_tkb";
    if ($("calPanePlan")) $("calPanePlan").hidden = src !== "plan";
    if ($("calPaneDkmh")) $("calPaneDkmh").hidden = src !== "dkmh_window";
    if ($("bkalTimetableControls")) $("bkalTimetableControls").hidden = src === "dkmh_window";
    if ($("calPlanScopeWrap")) $("calPlanScopeWrap").hidden = src !== "plan";
    document.querySelectorAll("#calPlanScopeSwitch [data-cal-scope]").forEach((btn) => {
      const on = btn.dataset.calScope === (state.calExport.planScope || "current_week");
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
    if ($("calIncludeDkmhWrap")) $("calIncludeDkmhWrap").hidden = src === "dkmh_window";

    const showPaste = Boolean(state.calExport.pasteExpanded);
    if ($("calPasteWrap")) $("calPasteWrap").hidden = !showPaste;
    if ($("btnToggleCalPaste")) {
      $("btnToggleCalPaste").setAttribute("aria-expanded", String(showPaste));
      $("btnToggleCalPaste").textContent = showPaste ? "Ẩn dán tay" : "Dán tay";
    }

    if ($("calCurrentTkbStatus")) {
      const termShort = formatTermShort(state.activeTerm || state.workspaceMeta?.term);
      $("calCurrentTkbStatus").textContent =
        state.currentTkbCount > 0
          ? `${termShort || "MyBK"} · ${state.currentTkbCount} buổi`
          : "Chưa quét TKB kỳ này";
    }
    if ($("btnScanCurrentTkb")) {
      $("btnScanCurrentTkb").textContent = state.currentTkbCount > 0 ? "Quét lại" : "Quét TKB";
    }

    if ($("calPlanStatus")) {
      if (plan) {
        const courseCount = Array.isArray(plan.steps) ? plan.steps.length : 0;
        $("calPlanStatus").textContent = `${plan.total_credits} TC · ${courseCount} môn`;
      } else {
        $("calPlanStatus").textContent = "Chưa có phương án";
      }
    }

    const meta = state.workspaceMeta;
    const dotName = meta?.dot_dk_name || meta?.term || "ĐKMH";
    if ($("calDkmhTitle")) $("calDkmhTitle").textContent = dotName;
    if ($("calDkmhPlanBadge")) {
      $("calDkmhPlanBadge").textContent = plan
        ? `Kèm PA #${plan.rank}${planVarTag} (${plan.total_credits} TC · ${plan.steps?.length || 0} môn)`
        : "Chỉ nhắc giờ mở";
    }

    const curKey = computeCalPayloadKey();
    const freshPreviewDkmhUrl =
      state.calExport.previewKey === curKey
        ? state.calExport.preview?.dkmh_reminder?.google_url
        : "";
    const gcalHref =
      freshPreviewDkmhUrl ||
      buildDkmhGcalUrlForPlan(meta, plan, $("inpDkmhStart")?.value || "", $("inpDkmhEnd")?.value || "");
    if ($("btnCalDkmhGcal")) {
      $("btnCalDkmhGcal").href = gcalHref;
    }

    document.querySelectorAll("#calColorModeSwitch [data-cal-color]").forEach((btn) => {
      const on = btn.dataset.calColor === state.calExport.colorMode;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });

    const isDkmh = src === "dkmh_window";
    if ($("bkalPreviewViewSwitch")) {
      $("bkalPreviewViewSwitch").hidden = isDkmh;
      document.querySelectorAll("#bkalPreviewViewSwitch [data-bkal-view]").forEach((btn) => {
        const on = btn.dataset.bkalView === state.calExport.previewView;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-selected", String(on));
      });
    }
    const showGrid = !isDkmh && state.calExport.previewView === "grid";
    if ($("bkalWeekGridWrap")) $("bkalWeekGridWrap").hidden = !showGrid;
    if ($("calPreviewList")) $("calPreviewList").hidden = showGrid;
  }

  function buildBkalEmptyScanHtml() {
    const hasPlans = Boolean(state.result?.clusters?.length);
    return `
      <div class="bkal-empty-scan">
        <p class="muted">Chưa có TKB hiện tại từ MyBK</p>
        <button type="button" class="btn btn-primary btn-sm" id="btnScanCurrentTkbEmpty" title="Quét nhanh thời khóa biểu hiện tại từ MyBK">Quét TKB</button>
        ${hasPlans ? `<button type="button" class="text-btn" data-bkal-switch-plan="1">Xem lịch Phương án →</button>` : ""}
      </div>`;
  }

  function renderBkalWeekGrid(preview) {
    const wrap = $("bkalWeekGridWrap");
    if (!wrap) return;

    if (!preview && state.calExport.source === "current_tkb" && state.currentTkbCount <= 0) {
      wrap.innerHTML = buildBkalEmptyScanHtml();
      return;
    }
    if (!preview) {
      wrap.innerHTML = `<div class="empty-state">Chưa có dữ liệu xem trước.</div>`;
      return;
    }

    const courseEvents = (Array.isArray(preview.events) ? preview.events : []).filter(
      (ev) =>
        !ev.is_dkmh_reminder &&
        Number(ev.weekday) >= 2 &&
        Number(ev.weekday) <= 8 &&
        Number(ev.start_period) >= 1 &&
        Number(ev.end_period) >= 1
    );
    if (!courseEvents.length) {
      wrap.innerHTML = `<div class="empty-state">Chưa có buổi học nào để hiển thị trên lưới tuần.</div>`;
      return;
    }

    const days = [2, 3, 4, 5, 6];
    if (courseEvents.some((ev) => Number(ev.weekday) === 7)) days.push(7);
    if (courseEvents.some((ev) => Number(ev.weekday) === 8)) days.push(8);

    let minStart = 16;
    let maxEnd = 1;
    const byDayStart = new Map();
    const byDayPeriod = new Map();
    for (const ev of courseEvents) {
      const d = Number(ev.weekday);
      const s = Math.max(1, Math.min(16, Number(ev.start_period)));
      const e = Math.max(s, Math.min(16, Number(ev.end_period)));
      if (s < minStart) minStart = s;
      if (e > maxEnd) maxEnd = e;
      const sKey = `${d}_${s}`;
      if (!byDayStart.has(sKey)) byDayStart.set(sKey, []);
      byDayStart.get(sKey).push(ev);
      for (let p = s; p <= e; p++) {
        const pKey = `${d}_${p}`;
        if (!byDayPeriod.has(pKey)) byDayPeriod.set(pKey, []);
        byDayPeriod.get(pKey).push(ev);
      }
    }

    const startP = Math.max(1, Math.min(2, minStart));
    const endP = Math.min(16, Math.max(12, maxEnd));
    const covered = new Set();

    const renderGridCard = (ev, gridStyle = "") => {
      const styleAttr = gridStyle ? ` style="${gridStyle}"` : "";
      const colorNum = Math.max(1, Math.min(11, Number(ev.colorId) || 9));
      const titleText = ev.name || ev.summary || ev.code || "Môn học";
      const codeGroup = [ev.code, ev.group].filter(Boolean).join(" · ");
      const roomLoc = ev.room || ev.campus || ev.location || "";
      const pLabel =
        Number(ev.start_period) === Number(ev.end_period)
          ? `Tiết ${ev.start_period}`
          : `Tiết ${ev.start_period}–${ev.end_period}`;
      const timeTip = formatCalEventTimeRange(ev.start_iso, ev.end_iso);
      const weeksTip = ev.weeks_count ? `${ev.weeks_count} tuần` : "";
      if (ev.is_custom_block) {
        const customId = String(ev.custom_block_id || "");
        const kindTag = ev.custom_kind === "busy" ? "Bận" : "Tự tạo";
        const tip = [
          `${titleText}${codeGroup ? ` (${codeGroup})` : ""}`,
          `${pLabel}${roomLoc ? ` · ${roomLoc}` : ""}`,
          timeTip,
          "Nhấn để sửa hoặc xóa khối tự tạo",
        ]
          .filter(Boolean)
          .join(" · ");
        return `
          <button type="button" class="bkal-grid-card is-gcal-${colorNum} is-custom-block" data-custom-block-id="${escapeHtml(customId)}"${styleAttr} title="${escapeHtml(tip)}">
            <span class="bkal-grid-head">
              <span class="cal-color-dot is-gcal-${colorNum}" aria-hidden="true"></span>
              <span class="bkal-grid-name">${escapeHtml(titleText)}</span>
            </span>
            <span class="bkal-grid-meta">${escapeHtml(kindTag)}${roomLoc ? ` · ${escapeHtml(roomLoc)}` : ""}</span>
          </button>`;
      }
      const tip = [
        `${titleText}${codeGroup ? ` (${codeGroup})` : ""}`,
        `${pLabel}${roomLoc ? ` · ${roomLoc}` : ""}`,
        timeTip,
        weeksTip,
        "Nhấn để mở trên Google Calendar",
      ]
        .filter(Boolean)
        .join(" · ");
      return `
        <a class="bkal-grid-card is-gcal-${colorNum}" href="${escapeHtml(ev.google_url || "#")}" target="_blank" rel="noopener noreferrer" data-day="${Number(ev.weekday)}" data-start-period="${Number(ev.start_period)}" data-end-period="${Number(ev.end_period)}"${styleAttr} title="${escapeHtml(tip)}">
          <span class="bkal-grid-head">
            <span class="cal-color-dot is-gcal-${colorNum}" aria-hidden="true"></span>
            <span class="bkal-grid-name">${escapeHtml(titleText)}</span>
          </span>
          ${codeGroup ? `<span class="bkal-grid-meta mono">${escapeHtml(codeGroup)}</span>` : ""}
          ${roomLoc ? `<span class="bkal-grid-meta">${escapeHtml(roomLoc)}</span>` : ""}
        </a>`;
    };

    const headerCells = days.map((d) => `<th>${d === 8 ? "CN" : `Thứ ${d}`}</th>`).join("");
    let rowsHtml = `<thead><tr><th class="col-period">Tiết</th>${headerCells}</tr></thead><tbody>`;
    for (let p = startP; p <= endP; p++) {
      rowsHtml += `<tr class="${p === 6 ? "is-lunch-after" : ""}"><td class="col-period mono">T${p}</td>`;
      for (const d of days) {
        if (covered.has(`${d}_${p}`)) continue;
        const starters = byDayStart.get(`${d}_${p}`) || [];
        const allAtP = byDayPeriod.get(`${d}_${p}`) || [];
        if (starters.length === 1 && allAtP.length === 1) {
          const ev = starters[0];
          const s = Math.max(startP, Number(ev.start_period));
          const e = Math.min(endP, Number(ev.end_period));
          const span = Math.max(1, e - s + 1);
          let cleanSpan = true;
          for (let q = p + 1; q <= e; q++) {
            const atQ = byDayPeriod.get(`${d}_${q}`) || [];
            if (atQ.length > 1 || (byDayStart.get(`${d}_${q}`) || []).length > 0) {
              cleanSpan = false;
              break;
            }
          }
          if (cleanSpan) {
            for (let q = p; q <= e; q++) covered.add(`${d}_${q}`);
            rowsHtml += `<td rowspan="${span}" data-day="${d}" data-period="${p}" class="${span > 1 ? "bkal-cell-merged" : ""}">${renderGridCard(ev)}</td>`;
            continue;
          }
        }
        if (allAtP.length === 0) {
          rowsHtml += `<td class="bkal-cell-empty" data-day="${d}" data-period="${p}" title="Kéo / chuột phải để thêm khối"></td>`;
        } else {
          let clusterEnd = p;
          const uniqueEvents = [];
          const seenEvents = new Set();
          for (let q = p; q <= clusterEnd; q++) {
            for (const ev of byDayPeriod.get(`${d}_${q}`) || []) {
              if (!seenEvents.has(ev)) {
                seenEvents.add(ev);
                uniqueEvents.push(ev);
                const iEnd = Math.min(endP, Math.max(q, Number(ev.end_period) || q));
                if (iEnd > clusterEnd) clusterEnd = iEnd;
              }
            }
          }
          for (let q = p; q <= clusterEnd; q++) covered.add(`${d}_${q}`);
          const clusterSpan = Math.max(1, clusterEnd - p + 1);
          const tdCls = [clusterSpan > 1 ? "bkal-cell-merged" : "", uniqueEvents.length > 1 ? "is-overlap-cell" : ""]
            .filter(Boolean)
            .join(" ");
          let cellHtml;
          if (uniqueEvents.length > 1) {
            const { laneCount, placed } = assignOverlapLanes(
              uniqueEvents,
              p,
              clusterEnd,
              (ev) => ev.start_period,
              (ev) => ev.end_period
            );
            const gridStyle = `--cluster-span: ${clusterSpan}; grid-template-columns: repeat(${laneCount}, minmax(0, 1fr)); grid-template-rows: repeat(${clusterSpan}, minmax(0, 1fr));`;
            const inner = placed
              .map(({ item, lane, rowStart, rowSpan }) =>
                renderGridCard(
                  item,
                  `grid-column: ${lane + 1}; grid-row: ${rowStart} / span ${rowSpan};`
                )
              )
              .join("");
            cellHtml = `<div class="bkal-cell-overlap-grid" style="${gridStyle}">${inner}</div>`;
          } else {
            cellHtml = uniqueEvents.map((ev) => renderGridCard(ev)).join("");
          }
          rowsHtml += `<td rowspan="${clusterSpan}" data-day="${d}" data-period="${p}"${tdCls ? ` class="${tdCls}"` : ""}>${cellHtml}</td>`;
        }
      }
      rowsHtml += `</tr>`;
    }
    rowsHtml += `</tbody>`;
    wrap.innerHTML = `<table class="bkal-week-grid" id="bkalWeekGrid">${rowsHtml}</table>`;
  }

  function renderCalendarPreview(preview) {
    const sumEl = $("calPreviewSummary");
    const listEl = $("calPreviewList");
    if (!sumEl || !listEl) return;

    const src = state.calExport.source;
    const isDkmh = src === "dkmh_window";
    const showGrid = !isDkmh && state.calExport.previewView === "grid";
    if ($("bkalWeekGridWrap")) $("bkalWeekGridWrap").hidden = !showGrid;
    listEl.hidden = showGrid;

    renderBkalWeekGrid(preview);

    if (!preview) {
      sumEl.textContent = "";
      if (src === "current_tkb" && state.currentTkbCount <= 0) {
        listEl.innerHTML = buildBkalEmptyScanHtml();
      } else {
        listEl.innerHTML = `<div class="empty-state">Chưa có dữ liệu xem trước.</div>`;
      }
      return;
    }

    const events = Array.isArray(preview.events) ? preview.events : [];
    const courseEvents = events.filter((ev) => !ev.is_dkmh_reminder);
    const courseCount = courseEvents.length || Number(preview.event_count ?? events.length);
    const holidays = Number(preview.excluded_holiday_weeks || 0);
    const parts = [];
    if (isDkmh) {
      parts.push(`${events.length} nhắc nhở`);
    } else if (preview.single_week_current) {
      const rangeLbl = preview.week_range_label || preview.start_monday || "";
      parts.push(`${courseCount} buổi`);
      parts.push(rangeLbl ? `Tuần này (${rangeLbl})` : "Tuần này");
    } else {
      parts.push(`${courseCount} buổi`);
      if (holidays > 0) parts.push(`Lọc ${holidays} tuần nghỉ`);
    }
    sumEl.textContent = parts.join(" · ");

    if ($("btnCalDkmhGcal") && preview.dkmh_reminder?.google_url) {
      $("btnCalDkmhGcal").href = preview.dkmh_reminder.google_url;
    }

    if (!events.length) {
      listEl.innerHTML = `<div class="empty-state">Chưa tìm thấy sự kiện nào.</div>`;
      return;
    }

    listEl.innerHTML = events
      .map((ev) => {
        const colorNum = Math.max(1, Math.min(11, Number(ev.colorId) || 9));
        const isDkmhEv = Boolean(ev.is_dkmh_reminder);
        const recArr = Array.isArray(ev.recurrence) ? ev.recurrence : [];
        const exdateCount = recArr
          .filter((r) => String(r).toUpperCase().startsWith("EXDATE"))
          .reduce((acc, line) => {
            const raw = String(line);
            const colonIdx = raw.indexOf(":");
            const datesPart = colonIdx >= 0 ? raw.slice(colonIdx + 1) : "";
            const dates = datesPart
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean);
            return acc + (dates.length || 1);
          }, 0);
        const badges = [];
        if (isDkmhEv) {
          badges.push(`<span class="cal-ev-badge is-dkmh">Nhắc ĐKMH</span>`);
        } else if (exdateCount > 0) {
          badges.push(`<span class="cal-ev-badge is-holiday">Trừ ${exdateCount} tuần nghỉ</span>`);
        }
        const timeStr = formatCalEventTimeRange(ev.start_iso, ev.end_iso);
        const locStr = ev.location ? ` · ${ev.location}` : "";
        const ggBtn = ev.google_url
          ? `<a class="btn btn-ghost btn-xs cal-ev-gg-btn" href="${escapeHtml(ev.google_url)}" target="_blank" rel="noopener noreferrer" title="Thêm nhanh sự kiện này vào Google Calendar">GG ↗</a>`
          : "";
        return `
          <div class="cal-ev-row${isDkmhEv ? " is-dkmh" : ""}">
            <div class="cal-ev-main">
              <span class="cal-color-dot is-gcal-${colorNum}" aria-hidden="true"></span>
              <div class="cal-ev-copy">
                <div class="cal-ev-title-line">
                  <span class="cal-ev-summary">${escapeHtml(ev.summary || "Sự kiện")}</span>
                  ${badges.join("")}
                </div>
                <div class="cal-ev-meta num">${escapeHtml(`${timeStr}${locStr}`)}</div>
              </div>
            </div>
            ${ggBtn}
          </div>`;
      })
      .join("");
  }

  async function refreshCalendarPreview(sourceOverride = null) {
    const errEl = $("calPreviewError");
    const sumEl = $("calPreviewSummary");
    if (errEl) errEl.hidden = true;
    const overrides = sourceOverride ? { source: sourceOverride } : {};
    const payload = buildCalendarExportPayload(overrides);
    const reqKey = computeCalPayloadKey(overrides);
    if (
      (payload.source === "current_tkb" && state.currentTkbCount <= 0) ||
      (payload.source === "paste" && !payload.raw_paste.trim())
    ) {
      state.calExport.preview = null;
      state.calExport.previewKey = "";
      renderCalendarPreview(null);
      return null;
    }
    if (sumEl) sumEl.textContent = "Đang phân tích lịch...";
    state.calExport.loading = true;
    try {
      const data = await apiPost("/api/calendar/preview", payload);
      if (computeCalPayloadKey(overrides) !== reqKey) {
        return null;
      }
      state.calExport.preview = data;
      state.calExport.previewKey = reqKey;
      renderCalendarPreview(data);
      syncCalendarModalUi();
      return data;
    } catch (err) {
      state.calExport.preview = null;
      state.calExport.previewKey = "";
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = err.message || "Không thể tạo xem trước lịch.";
      }
      if (sumEl) sumEl.textContent = "";
      if ($("bkalWeekGridWrap")) {
        $("bkalWeekGridWrap").innerHTML = "";
      }
      if ($("calPreviewList")) {
        $("calPreviewList").innerHTML = "";
      }
      return null;
    } finally {
      state.calExport.loading = false;
    }
  }

  function scheduleCalendarPreview(delayMs = 240) {
    if (state.calExport.previewTimer) clearTimeout(state.calExport.previewTimer);
    state.calExport.previewTimer = setTimeout(() => {
      state.calExport.previewTimer = null;
      refreshCalendarPreview();
    }, delayMs);
  }

  async function downloadCalendarIcs(overrides = {}, triggerBtn = null) {
    const payload = buildCalendarExportPayload(overrides);
    if (triggerBtn) triggerBtn.disabled = true;
    try {
      const { blob, disposition } = await apiPost("/api/export/calendar.ics", payload);
      downloadCsvBlob(blob, "BKPlan_TKB.ics", disposition);
    } catch (err) {
      showToast(`Không thể xuất file .ics: ${err.message}`, "error");
    } finally {
      if (triggerBtn) triggerBtn.disabled = false;
    }
  }

  function loadGoogleGsiScript() {
    if (window.google?.accounts?.oauth2?.initTokenClient) {
      return Promise.resolve();
    }
    if (state.calExport.gsiLoadPromise) {
      return state.calExport.gsiLoadPromise;
    }
    state.calExport.gsiLoadPromise = new Promise((resolve, reject) => {
      const existing = document.querySelector(`script[src="${GCAL_GSI_SCRIPT_URL}"]`);
      if (existing) {
        existing.addEventListener("load", () => resolve(), { once: true });
        existing.addEventListener("error", () => reject(new Error("Không thể tải Google Identity Services.")), {
          once: true,
        });
        return;
      }
      const script = document.createElement("script");
      script.src = GCAL_GSI_SCRIPT_URL;
      script.async = true;
      script.defer = true;
      script.onload = () => {
        if (window.google?.accounts?.oauth2?.initTokenClient) resolve();
        else reject(new Error("Google Identity Services chưa sẵn sàng."));
      };
      script.onerror = () => {
        state.calExport.gsiLoadPromise = null;
        reject(new Error("Không thể tải thư viện Google OAuth (kiểm tra kết nối mạng)."));
      };
      document.head.appendChild(script);
    });
    return state.calExport.gsiLoadPromise;
  }

  async function fetchGcalWithRetry(url, init) {
    const res = await fetch(url, init);
    if (res.status === 429 || res.status === 503) {
      await new Promise((resolve) => setTimeout(resolve, 700));
      return fetch(url, init);
    }
    return res;
  }

  async function pushToGoogleCalendarApi() {
    if (state.calExport.pushing) return;
    const clientId = getEffectiveGcalClientId();
    if (!clientId) {
      setCalGapiStatus(
        "Chưa kết nối được Google Calendar — bạn có thể dùng Tải .ics hoặc GG ↗.",
        "info"
      );
      return;
    }

    const pushBtn = $("btnPushGcalApi");
    state.calExport.pushing = true;
    if (pushBtn) pushBtn.disabled = true;
    try {
      const wantKey = computeCalPayloadKey();
      let preview = state.calExport.preview;
      if (
        !preview ||
        state.calExport.previewKey !== wantKey ||
        !Array.isArray(preview.events) ||
        !preview.events.length
      ) {
        preview = await refreshCalendarPreview();
      }
      const events = Array.isArray(preview?.events) ? preview.events : [];
      if (!events.length) {
        setCalGapiStatus("Chưa có sự kiện nào để đẩy lên Google Calendar.", "error");
        return;
      }

      setCalGapiStatus("Đang tải Google OAuth...", "info");
      await loadGoogleGsiScript();

      setCalGapiStatus("Đang yêu cầu quyền ghi Google Calendar...", "info");
      const accessToken = await new Promise((resolve, reject) => {
        const tokenClient = window.google.accounts.oauth2.initTokenClient({
          client_id: clientId,
          scope: "https://www.googleapis.com/auth/calendar",
          callback: (resp) => {
            if (resp && resp.access_token) resolve(resp.access_token);
            else {
              reject(
                new Error(
                  resp?.error_description || resp?.error || "Không nhận được token từ Google Calendar."
                )
              );
            }
          },
          error_callback: (err) => {
            reject(new Error(err?.message || "Cửa sổ đăng nhập Google bị đóng hoặc bị trình duyệt chặn."));
          },
        });
        tokenClient.requestAccessToken({ prompt: "select_account" });
      });

      const isSingleDkmhReminder = events.length === 1 && Boolean(events[0]?.is_dkmh_reminder);
      const calSummary = preview.calendar_name || "BK Plan — Thời khóa biểu";
      let targetCalendarId = "primary";

      if (!isSingleDkmhReminder) {
        setCalGapiStatus(`Đang tạo lịch "${calSummary}" trên Google Calendar...`, "info");
        const createRes = await fetchGcalWithRetry("https://www.googleapis.com/calendar/v3/calendars", {
          method: "POST",
          headers: {
            Authorization: `Bearer ${accessToken}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            summary: calSummary,
            timeZone: "Asia/Ho_Chi_Minh",
          }),
        });
        const calData = await createRes.json().catch(() => ({}));
        if (!createRes.ok || !calData.id) {
          throw new Error(calData?.error?.message || `Không thể tạo lịch (HTTP ${createRes.status})`);
        }
        targetCalendarId = calData.id;
      }

      let inserted = 0;
      for (let i = 0; i < events.length; i++) {
        const ev = events[i];
        setCalGapiStatus(
          isSingleDkmhReminder
            ? `Đang thêm lời nhắc mở ĐKMH vào lịch chính (Primary)...`
            : `Đang đẩy sự kiện ${i + 1}/${events.length}: ${ev.summary || ""}...`,
          "info"
        );
        const evBody = ev.gapi_event || {
          summary: ev.summary,
          location: ev.location || "",
          description: ev.description || "",
          start: { dateTime: ev.start_iso, timeZone: "Asia/Ho_Chi_Minh" },
          end: { dateTime: ev.end_iso, timeZone: "Asia/Ho_Chi_Minh" },
        };
        const insRes = await fetchGcalWithRetry(
          `https://www.googleapis.com/calendar/v3/calendars/${encodeURIComponent(targetCalendarId)}/events`,
          {
            method: "POST",
            headers: {
              Authorization: `Bearer ${accessToken}`,
              "Content-Type": "application/json",
            },
            body: JSON.stringify(evBody),
          }
        );
        if (!insRes.ok) {
          const insErr = await insRes.json().catch(() => ({}));
          throw new Error(
            insErr?.error?.message || `Lỗi thêm sự kiện #${i + 1} (HTTP ${insRes.status})`
          );
        }
        inserted += 1;
        if (events.length > 3 && i + 1 < events.length) {
          await new Promise((resolve) => setTimeout(resolve, 120));
        }
      }

      const doneMsg = isSingleDkmhReminder
        ? "Đã thêm lời nhắc mở ĐKMH vào lịch chính (Primary) trên Google Calendar!"
        : `Đã đẩy thành công ${inserted} sự kiện vào lịch "${calSummary}" trên Google Calendar!`;
      sfx()?.playSuccess();
      setCalGapiStatus(doneMsg, "done");
      showToast(doneMsg);
    } catch (err) {
      const msg = err?.message || "Không thể đẩy lên Google Calendar.";
      setCalGapiStatus(
        "Chưa kết nối được Google Calendar — bạn có thể dùng Tải .ics hoặc GG ↗.",
        "error",
        msg
      );
    } finally {
      state.calExport.pushing = false;
      if (pushBtn) pushBtn.disabled = false;
    }
  }

  function initBkalendarViewState(preferredSource = null) {
    const hasPlans = Boolean(state.result?.clusters?.length);
    const defaultSrc =
      preferredSource ||
      (state.currentTkbCount > 0 ? "current_tkb" : hasPlans ? "plan" : "current_tkb");
    state.calExport.source = defaultSrc;
    state.calExport.pasteExpanded = false;
    applyBkalAutoDefaults(false);
    if ($("calPreviewError")) $("calPreviewError").hidden = true;
    setCalGapiStatus("");
    syncCalendarModalUi();
    refreshCalendarPreview();
  }

  function openBkalendarView(preferredSource = null) {
    state.stageView = "bkalendar";
    state.mobileTab = "bkalendar";
    syncUrlHash();
    renderApp();
    initBkalendarViewState(preferredSource);
    const stageScroll = $("stageScroll");
    if (stageScroll) {
      stageScroll.scrollTop = 0;
    }
  }

  function closeExportMenuPopover() {
    if ($("exportMenuPopover")) $("exportMenuPopover").hidden = true;
    $("btnExportMenu")?.setAttribute("aria-expanded", "false");
  }

  function syncExportMenuPopover() {
    const plan = getSelectedPlan();
    const planLabelEl = $("exportMenuPlanLabel");
    if (planLabelEl) {
      const varIdx = Number(plan?.variant_index || 1);
      const varTotal = Math.max(1, Number(plan?.variant_total || plan?.variant_count || 1));
      const varPart = varIdx > 1 && varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
      planLabelEl.textContent = plan
        ? `Phương án #${plan.rank}${varPart} · ${plan.total_credits} TC`
        : "Phương án đang chọn";
    }
    const dkmhLink = $("btnQuickExportDkmhGcal");
    if (dkmhLink) {
      const dotStart = (state.workspaceMeta?.dot_start || "").trim();
      if (dotStart) {
        dkmhLink.hidden = false;
        dkmhLink.href = buildDkmhGcalUrlForPlan(state.workspaceMeta, plan);
        if ($("exportMenuDkmhSub")) {
          $("exportMenuDkmhSub").textContent = dotStart;
        }
      } else {
        dkmhLink.hidden = true;
      }
    }
  }

  $("btnExportMenu")?.addEventListener("click", () => {
    const pop = $("exportMenuPopover");
    if (!pop) return;
    const open = pop.hidden;
    if (open) {
      closeThemePopover(false);
      if ($("scorePopover") && !$("scorePopover").hidden) {
        $("scorePopover").hidden = true;
        $("btnPlanScore")?.setAttribute("aria-expanded", "false");
      }
      if ($("alertsPopover") && !$("alertsPopover").hidden) {
        $("alertsPopover").hidden = true;
        $("btnPlanAlerts")?.setAttribute("aria-expanded", "false");
      }
      if ($("profilePopover") && !$("profilePopover").hidden) {
        $("profilePopover").hidden = true;
        $("btnProfile")?.setAttribute("aria-expanded", "false");
      }
      if ($("rubricPopover") && !$("rubricPopover").hidden) {
        closeRubricPopover();
      }
      if ($("coursePopover") && !$("coursePopover").hidden) {
        closeCoursePopover();
      }
      closeVariantPopover();
      syncExportMenuPopover();
    }
    pop.hidden = !open;
    $("btnExportMenu").setAttribute("aria-expanded", String(open));
  });

  $("btnQuickExportIcs")?.addEventListener("click", () => {
    closeExportMenuPopover();
    const hasPlan = Boolean(state.result?.clusters?.length);
    if (!hasPlan) {
      showToast("Chưa có phương án xếp lịch nào để xuất.", "error");
      return;
    }
    downloadCalendarIcs({ source: "plan" }, $("btnExportMenu"));
  });

  $("btnQuickExportGcal")?.addEventListener("click", async () => {
    closeExportMenuPopover();
    const hasPlan = Boolean(state.result?.clusters?.length);
    if (!hasPlan) {
      showToast("Chưa có phương án xếp lịch nào để xuất.", "error");
      return;
    }
    const clientId = getEffectiveGcalClientId();
    if (clientId) {
      state.calExport.source = "plan";
      state.calExport.pasteExpanded = false;
      showToast("Đang kết nối Google Calendar...");
      const preview = await refreshCalendarPreview("plan");
      if (preview && Array.isArray(preview.events) && preview.events.length) {
        await pushToGoogleCalendarApi();
      }
      return;
    }
    openBkalendarView("plan");
    $("btnImportGcalLink")?.focus();
  });

  $("btnOpenCalendarModal")?.addEventListener("click", () => {
    closeExportMenuPopover();
    openBkalendarView();
  });

  $("regWindowBanner")?.addEventListener("click", (e) => {
    const icsBtn = e.target.closest("#btnDkmhIcsQuick");
    if (!icsBtn) return;
    downloadCalendarIcs(
      { source: "dkmh_window", include_dkmh_window: true, rank: state.selectedRank },
      icsBtn
    );
  });

  $("calSourceTabs")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cal-source]");
    if (!btn) return;
    const nextSrc = btn.dataset.calSource;
    if (!nextSrc || state.calExport.source === nextSrc) return;
    state.calExport.source = nextSrc;
    applyBkalAutoDefaults(false);
    syncCalendarModalUi();
    refreshCalendarPreview();
  });

  $("btnScanCurrentTkb")?.addEventListener("click", (e) => {
    triggerCurrentTkbScan(e.currentTarget);
  });

  function handleBkalEmptyPreviewAction(e) {
    if (Date.now() - (state.slotCtxOpenedAt || 0) <= 280) {
      e.preventDefault();
      return;
    }
    const customBtn = e.target.closest("[data-custom-block-id]");
    if (customBtn && customBtn.dataset.customBlockId) {
      closeSlotContextMenu();
      openCustomBlockModal({
        tab: "custom",
        editId: customBtn.dataset.customBlockId,
        sourceGrid: "bkalendar",
        triggerEl: customBtn,
      });
      return;
    }
    const scanBtn = e.target.closest("#btnScanCurrentTkbEmpty");
    if (scanBtn) {
      triggerCurrentTkbScan(scanBtn);
      return;
    }
    const switchPlanBtn = e.target.closest("[data-bkal-switch-plan]");
    if (switchPlanBtn) {
      state.calExport.source = "plan";
      applyBkalAutoDefaults(false);
      syncCalendarModalUi();
      refreshCalendarPreview();
    }
  }
  $("bkalWeekGridWrap")?.addEventListener("click", handleBkalEmptyPreviewAction);
  $("calPreviewList")?.addEventListener("click", handleBkalEmptyPreviewAction);

  $("bkalPreviewViewSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-bkal-view]");
    if (!btn) return;
    const nextView = btn.dataset.bkalView === "list" ? "list" : "grid";
    if (state.calExport.previewView === nextView) return;
    state.calExport.previewView = nextView;
    syncCalendarModalUi();
    renderCalendarPreview(state.calExport.preview);
  });

  $("btnToggleCalPaste")?.addEventListener("click", () => {
    state.calExport.pasteExpanded = !state.calExport.pasteExpanded;
    syncCalendarModalUi();
    if (state.calExport.pasteExpanded) $("inpCalPaste")?.focus();
  });

  $("btnParseCalPaste")?.addEventListener("click", () => {
    const raw = String($("inpCalPaste")?.value || "").trim();
    if (!raw) {
      if ($("calPreviewError")) {
        $("calPreviewError").hidden = false;
        $("calPreviewError").textContent = "Hãy dán bảng Thời khóa biểu từ MyBK (Ctrl+A → Ctrl+V) vào ô trên trước.";
      }
      $("inpCalPaste")?.focus();
      return;
    }
    state.calExport.pasteExpanded = true;
    refreshCalendarPreview("paste");
  });

  $("btnClearCalPaste")?.addEventListener("click", () => {
    if ($("inpCalPaste")) $("inpCalPaste").value = "";
    refreshCalendarPreview();
  });

  $("btnCalDkmhIcs")?.addEventListener("click", (e) => {
    downloadCalendarIcs({ source: "dkmh_window", include_dkmh_window: true }, e.currentTarget);
  });

  $("inpCalName")?.addEventListener("input", (e) => {
    state.calExport.userEditedName = Boolean(e.target.value.trim());
    scheduleCalendarPreview(260);
  });
  $("inpCalSemester")?.addEventListener("input", (e) => {
    state.calExport.userEditedSemester = Boolean(e.target.value.trim());
    scheduleCalendarPreview(260);
  });
  $("inpDkmhStart")?.addEventListener("input", (e) => {
    state.calExport.userEditedDkmhStart = Boolean(e.target.value.trim());
    state.calExport.previewKey = "";
    syncCalendarModalUi();
    scheduleCalendarPreview(300);
  });
  $("inpDkmhEnd")?.addEventListener("input", (e) => {
    state.calExport.userEditedDkmhEnd = Boolean(e.target.value.trim());
    state.calExport.previewKey = "";
    syncCalendarModalUi();
    scheduleCalendarPreview(300);
  });
  $("selCalReminder")?.addEventListener("change", () => refreshCalendarPreview());
  $("chkCalIncludeDkmh")?.addEventListener("change", () => refreshCalendarPreview());

  $("calPlanScopeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cal-scope]");
    if (!btn) return;
    const nextScope = btn.dataset.calScope === "full_semester" ? "full_semester" : "current_week";
    if (state.calExport.planScope === nextScope) return;
    state.calExport.planScope = nextScope;
    syncCalendarModalUi();
    refreshCalendarPreview();
  });

  $("calColorModeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cal-color]");
    if (!btn) return;
    const nextMode = btn.dataset.calColor === "mono" ? "mono" : "rainbow";
    if (state.calExport.colorMode === nextMode) return;
    state.calExport.colorMode = nextMode;
    syncCalendarModalUi();
    refreshCalendarPreview();
  });

  $("btnDownloadCalIcs")?.addEventListener("click", (e) => {
    downloadCalendarIcs({}, e.currentTarget);
  });

  $("btnPushGcalApi")?.addEventListener("click", () => {
    pushToGoogleCalendarApi();
  });

  // Throttled 8-min MyBK session keep-alive (only when tab visible & session live & idle)
  state.sessionKeepAliveTimer = setInterval(() => {
    pingMybkSessionIfActive(false);
  }, SESSION_KEEPALIVE_MS);

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      if (state.scanPollTimer && !state.scanPollInFlight && !state.scanEventSource) {
        scheduleScanFallbackPoll(state.scanRunToken, 0);
      }
      if (monitorState.pollTimer && !monitorState.pollInFlight && !monitorState.eventSource) {
        scheduleMonitorFallbackPoll(0);
      }
      pingMybkSessionIfActive(false);
    }
  });

  window.addEventListener("beforeunload", () => {
    stopScanProgressStream();
    stopMybkMonitorStream();
  });

  /* ========================================================================
     Interactive Custom Timetable Blocks, Slot Context Menu & DKMH Slot Picker
     ======================================================================== */
  const CUSTOM_BLOCKS_STORAGE_KEY = "bkplan_custom_blocks_v1";
  const CUSTOM_BLOCK_COLORS = new Set(["violet", "emerald", "amber", "rose", "cobalt", "slate"]);

  function generateCustomBlockId() {
    return `cb_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
  }

  function sanitizeCustomBlock(raw) {
    if (!raw || typeof raw !== "object") return null;
    const title = String(raw.title || "").trim().slice(0, 120);
    if (!title) return null;
    const day = Math.max(2, Math.min(8, Math.round(Number(raw.day) || 2)));
    const startPeriod = Math.max(1, Math.min(14, Math.round(Number(raw.start_period) || 2)));
    const endPeriod = Math.max(startPeriod, Math.min(14, Math.round(Number(raw.end_period) || startPeriod)));
    const rawColor = String(raw.color || "violet").trim().toLowerCase();
    const color = CUSTOM_BLOCK_COLORS.has(rawColor) ? rawColor : "violet";
    const kind = raw.kind === "busy" ? "busy" : "custom";
    return {
      id: String(raw.id || generateCustomBlockId()).trim().slice(0, 64),
      title,
      code: String(raw.code || "").trim().slice(0, 24),
      room: String(raw.room || "").trim().slice(0, 80),
      note: String(raw.note || "").trim().slice(0, 300),
      day,
      start_period: startPeriod,
      end_period: endPeriod,
      color,
      kind,
      avoid_conflict: Boolean(raw.avoid_conflict),
      include_in_calendar: Boolean(raw.include_in_calendar),
    };
  }

  function loadCustomBlocks() {
    try {
      const raw = localStorage.getItem(CUSTOM_BLOCKS_STORAGE_KEY);
      if (!raw) return [];
      const arr = JSON.parse(raw);
      if (!Array.isArray(arr)) return [];
      return arr.map(sanitizeCustomBlock).filter(Boolean).slice(0, 60);
    } catch {
      return [];
    }
  }

  function saveCustomBlocks() {
    try {
      localStorage.setItem(
        CUSTOM_BLOCKS_STORAGE_KEY,
        JSON.stringify((state.customBlocks || []).slice(0, 60))
      );
    } catch {
      // Ignore storage quota/private mode errors.
    }
  }

  function getCustomBusySlotsPayload() {
    return (state.customBlocks || [])
      .filter((b) => Boolean(b.avoid_conflict))
      .slice(0, 60)
      .map((b) => ({
        day: Number(b.day),
        start_period: Number(b.start_period),
        end_period: Number(b.end_period),
      }));
  }

  function getCustomCalendarBlocksPayload() {
    return (state.customBlocks || [])
      .filter((b) => Boolean(b.include_in_calendar))
      .slice(0, 60)
      .map((b) => ({
        id: b.id,
        title: b.title,
        code: b.code || "",
        day: Number(b.day),
        start_period: Number(b.start_period),
        end_period: Number(b.end_period),
        room: b.room || "",
        note: b.note || "",
        color: b.color || "violet",
        kind: b.kind === "busy" ? "busy" : "custom",
      }));
  }

  function formatSlotRangeLabel(day, startP, endP) {
    const dLabel = Number(day) === 8 ? "CN" : `T${day}`;
    const pLabel = Number(startP) === Number(endP) ? `Tiết ${startP}` : `Tiết ${startP}–${endP}`;
    const t1 = PERIOD_TIMES[startP]?.[0] || "";
    const t2 = PERIOD_TIMES[endP]?.[1] || "";
    const clock = t1 && t2 ? ` · ${t1}–${t2}` : "";
    return `${dLabel} · ${pLabel}${clock}`;
  }

  function getCourseMetaLookup() {
    const byCode = new Map();
    const curPlan = getSelectedPlan();
    const normCode = (raw) => String(raw || "").trim().toUpperCase();
    for (const d of state.result?.d1_courses || []) {
      const k = normCode(d?.code);
      if (k) {
        byCode.set(k, {
          ...d,
          code: k,
          name: d.name || k,
          credits: Number(d.credits || 0),
          isD1: true,
        });
      }
    }
    for (const c of state.result?.candidates || []) {
      const k = normCode(c?.code);
      if (!k) continue;
      const prev = byCode.get(k);
      byCode.set(k, {
        ...c,
        code: k,
        name: c.name || prev?.name || k,
        credits: Number(c.credits ?? prev?.credits ?? 0),
        isD1: Boolean(prev?.isD1),
      });
    }
    for (const c of curPlan?.added_courses || []) {
      const k = normCode(c?.code);
      if (k && !byCode.has(k)) {
        byCode.set(k, {
          ...c,
          code: k,
          name: c.name || k,
          credits: Number(c.credits || 0),
          isD1: false,
        });
      }
    }
    for (const st of curPlan?.steps || []) {
      const k = normCode(st?.code);
      if (k && !byCode.has(k)) {
        const act = String(st.action || "").trim().toUpperCase();
        byCode.set(k, {
          code: k,
          name: st.name || k,
          credits: Number(st.credits || 0),
          isD1: act === "GIỮ NGUYÊN Đ1" || act === "GIỮ Đ1" || act === "ĐỔI NHÓM Đ1",
        });
      }
    }
    for (const ex of state.result?.excluded || []) {
      const k = normCode(ex?.code);
      if (k && !byCode.has(k)) {
        byCode.set(k, {
          code: k,
          name: ex.name || k,
          credits: Number(ex.credits || 0),
          isD1: false,
          excludedCategory: ex.category || "",
          excludedReason: ex.reason_tag || ex.reason || "",
        });
      }
    }
    for (const d of state.result?.d1_dropped || []) {
      const k = normCode(d?.code);
      if (k && !byCode.has(k)) {
        byCode.set(k, {
          code: k,
          name: d.name || k,
          credits: Number(d.credits || 0),
          isD1: true,
        });
      }
    }
    return byCode;
  }

  function findMatchingDkmhSectionsForSlot(
    day,
    startP,
    endP,
    { query = "", noClashOnly = false, ignoreCodes = [] } = {}
  ) {
    const allSecs = state.result?.course_sections || {};
    const metaMap = getCourseMetaLookup();
    const curPlan = getSelectedPlan();
    const qNorm = String(query || "").trim();
    const out = [];

    for (const [rawCode, secList] of Object.entries(allSecs)) {
      if (!Array.isArray(secList) || !secList.length) continue;
      const code = String(rawCode || "").trim().toUpperCase();
      if (!code) continue;
      const meta = metaMap.get(code) || {};
      const courseName = String(meta.name || code);
      const credits = Number(meta.credits || 0);
      const isD1Course = Boolean(meta.isD1 || secList.some((s) => s.is_d1_original));

      for (const sec of secList) {
        const slots = Array.isArray(sec?.slots) ? sec.slots : [];
        const matchesSlot = slots.some(
          (s) =>
            Number(s.day) === Number(day) &&
            Number(s.start) <= Number(endP) &&
            Number(s.end) >= Number(startP)
        );
        if (!matchesSlot) continue;

        let searchScore = 1;
        if (qNorm) {
          const extra = [sec.group, sec.room, sec.campus].filter(Boolean).join(" ");
          searchScore = matchesCourseSearch(qNorm, {
            code,
            name: courseName,
            extra,
          });
          if (!searchScore) continue;
        }

        const clashes = findSectionClashes(sec, code, curPlan, { ignoreCodes });
        if (noClashOnly && clashes.length > 0) continue;

        out.push({
          code,
          name: courseName,
          credits,
          isD1Course,
          sec,
          clashes,
          searchScore,
        });
      }
    }

    out.sort((a, b) => {
      const ca = a.clashes.length > 0 ? 1 : 0;
      const cb = b.clashes.length > 0 ? 1 : 0;
      if (ca !== cb) return ca - cb;
      if (qNorm && a.searchScore !== b.searchScore) return b.searchScore - a.searchScore;
      const remA = Number(a.sec.remaining ?? 0);
      const remB = Number(b.sec.remaining ?? 0);
      if (remA !== remB) return remB - remA;
      return a.code.localeCompare(b.code) || String(a.sec.group || "").localeCompare(String(b.sec.group || ""));
    });

    return out;
  }

  function clearSlotSelectionVisuals() {
    document
      .querySelectorAll(".tt-cell-empty.is-slot-selecting, .bkal-cell-empty.is-slot-selecting")
      .forEach((el) => el.classList.remove("is-slot-selecting"));
  }

  function closeSlotContextMenu() {
    const menu = $("slotContextMenu");
    if (menu) menu.hidden = true;
    state.slotCtx = null;
    clearSlotSelectionVisuals();
  }

  function openSlotContextMenu({ x, y, day, startPeriod, endPeriod, sourceGrid = "timetable" }) {
    const menu = $("slotContextMenu");
    if (!menu) return;
    closeCoursePopover();
    closeVariantPopover();

    const sP = Math.max(1, Math.min(14, Number(startPeriod) || 2));
    const eP = Math.max(sP, Math.min(14, Number(endPeriod) || sP));
    const safeDay = Math.max(2, Math.min(8, Number(day) || 2));
    state.slotCtx = { day: safeDay, startPeriod: sP, endPeriod: eP, sourceGrid };
    state.slotCtxOpenedAt = Date.now();

    if ($("scmSlotLabel")) {
      $("scmSlotLabel").textContent = formatSlotRangeLabel(safeDay, sP, eP);
    }

    const matches = findMatchingDkmhSectionsForSlot(safeDay, sP, eP);
    const countEl = $("scmDkmhCount");
    if (countEl) {
      countEl.hidden = false;
      countEl.textContent = String(matches.length);
    }

    menu.hidden = false;
    const rect = menu.getBoundingClientRect();
    const pad = 10;
    const left = Math.max(pad, Math.min(window.innerWidth - rect.width - pad, Number(x) || pad));
    const top = Math.max(pad, Math.min(window.innerHeight - rect.height - pad, Number(y) || pad));
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
  }

  function applyCbSlotRange(day, startP, endP, { rerenderDkmh = false } = {}) {
    const safeDay = Math.max(2, Math.min(8, Math.round(Number(day) || 2)));
    const safeStart = Math.max(1, Math.min(14, Math.round(Number(startP) || 2)));
    const safeEnd = Math.max(safeStart, Math.min(14, Math.round(Number(endP) || safeStart)));

    if ($("cbDay")) $("cbDay").value = String(safeDay);
    if ($("cbStartPeriod")) $("cbStartPeriod").value = String(safeStart);
    if ($("cbEndPeriod")) $("cbEndPeriod").value = String(safeEnd);
    if ($("cbDkmhDay")) $("cbDkmhDay").value = String(safeDay);
    if ($("cbDkmhStartPeriod")) $("cbDkmhStartPeriod").value = String(safeStart);
    if ($("cbDkmhEndPeriod")) $("cbDkmhEndPeriod").value = String(safeEnd);

    state.cbModal.day = safeDay;
    state.cbModal.startPeriod = safeStart;
    state.cbModal.endPeriod = safeEnd;

    const label = formatSlotRangeLabel(safeDay, safeStart, safeEnd);
    if ($("cbTimePreview")) $("cbTimePreview").textContent = label;
    if ($("cbDkmhSlotInfo")) $("cbDkmhSlotInfo").textContent = label;

    const rangeKey = `${safeStart}-${safeEnd}`;
    document.querySelectorAll("#cbDkmhRangePresets [data-cb-range]").forEach((btn) => {
      const on = btn.dataset.cbRange === rangeKey;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });

    const replacing = state.cbModal.replacingCourse || null;
    const ignoreCodes = replacing?.code ? [replacing.code] : [];
    const totalCount = findMatchingDkmhSectionsForSlot(safeDay, safeStart, safeEnd, { ignoreCodes }).length;
    if ($("cbTabDkmhCount")) $("cbTabDkmhCount").textContent = String(totalCount);

    if (rerenderDkmh && state.cbModal.tab === "dkmh") {
      renderCbDkmhList();
    }
  }

  function syncCbTimePreview(source = "custom") {
    const dayEl = source === "dkmh" ? $("cbDkmhDay") : $("cbDay");
    const startEl = source === "dkmh" ? $("cbDkmhStartPeriod") : $("cbStartPeriod");
    const endEl = source === "dkmh" ? $("cbDkmhEndPeriod") : $("cbEndPeriod");
    const day = Number(dayEl?.value || state.cbModal.day || 2);
    const sP = Number(startEl?.value || state.cbModal.startPeriod || 2);
    const eP = Number(endEl?.value || sP);
    applyCbSlotRange(day, sP, eP, { rerenderDkmh: state.cbModal.tab === "dkmh" });
  }

  function syncCbColorSwatches(color) {
    const chosen = CUSTOM_BLOCK_COLORS.has(color) ? color : "violet";
    state.cbModal.color = chosen;
    document.querySelectorAll("#cbColorSwatches [data-cb-color]").forEach((btn) => {
      const on = btn.dataset.cbColor === chosen;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-checked", String(on));
    });
  }

  function setCustomBlockModalTab(tab) {
    const nextTab = tab === "dkmh" ? "dkmh" : "custom";
    state.cbModal.tab = nextTab;
    const isCustom = nextTab === "custom";
    $("cbTabBtnCustom")?.classList.toggle("is-active", isCustom);
    $("cbTabBtnCustom")?.setAttribute("aria-selected", String(isCustom));
    $("cbTabBtnDkmh")?.classList.toggle("is-active", !isCustom);
    $("cbTabBtnDkmh")?.setAttribute("aria-selected", String(!isCustom));
    if ($("cbTabCustom")) $("cbTabCustom").hidden = !isCustom;
    if ($("cbTabDkmh")) $("cbTabDkmh").hidden = isCustom;
    if (!isCustom) {
      renderCbDkmhList();
    }
  }

  function renderCbDkmhList() {
    const listEl = $("cbDkmhList");
    if (!listEl) return;
    const { day, startPeriod, endPeriod } = state.cbModal;
    const query = $("cbDkmhSearch")?.value || "";
    const noClashOnly = Boolean($("cbDkmhNoClashOnly")?.checked);
    const replacing = state.cbModal.replacingCourse || null;
    const ignoreCodes = replacing?.code ? [replacing.code] : [];
    const items = findMatchingDkmhSectionsForSlot(day, startPeriod, endPeriod, {
      query,
      noClashOnly,
      ignoreCodes,
    });

    if (!items.length) {
      const emptyMsg = !state.result?.course_sections || !Object.keys(state.result.course_sections).length
        ? "Chưa có dữ liệu nhóm lớp DKMH trong phiên hiện tại."
        : "Không có nhóm lớp DKMH nào khớp khung giờ và bộ lọc này.";
      listEl.innerHTML = `
        <div class="cb-dkmh-empty">
          <span>${escapeHtml(emptyMsg)}</span>
          <button type="button" class="btn btn-secondary btn-sm" id="btnCbSwitchToCustom">Chuyển sang Tự tạo khối</button>
        </div>`;
      $("btnCbSwitchToCustom")?.addEventListener("click", () => {
        setCustomBlockModalTab("custom");
        $("cbTitle")?.focus();
      });
      return;
    }

    const sortedItems = replacing
      ? [...items].sort((a, b) => {
          const aSame =
            a.code === replacing.code &&
            String(a.sec.group || "").trim().toUpperCase() === String(replacing.group || "").toUpperCase()
              ? 1
              : 0;
          const bSame =
            b.code === replacing.code &&
            String(b.sec.group || "").trim().toUpperCase() === String(replacing.group || "").toUpperCase()
              ? 1
              : 0;
          return aSame - bSame;
        })
      : items;

    listEl.innerHTML = sortedItems
      .map(({ code, name, credits, sec, clashes }) => {
        const grp = String(sec.group || "").trim();
        const isCurrentReplacing = Boolean(
          replacing &&
            code === replacing.code &&
            grp.toUpperCase() === String(replacing.group || "").toUpperCase()
        );
        const hasClash = clashes.length > 0 && !isCurrentReplacing;
        const daysText =
          typeof sec.day_labels === "string" && sec.day_labels.trim()
            ? sec.day_labels.trim()
            : Array.isArray(sec.day_labels) && sec.day_labels.length
              ? sec.day_labels.join(", ")
              : "";
        const sched = [daysText, sec.periods_label].filter(Boolean).join(" · ");
        const loc = [sec.room, sec.campus].filter(Boolean).join(" · ");
        const seatHtml = renderSectionSeatTag(sec);
        const clashHtml = isCurrentReplacing
          ? `<span class="cp-sec-badge is-current">Đang học</span>`
          : hasClash
            ? `<span class="cp-sec-badge is-clash">Trùng ${escapeHtml(clashes.slice(0, 2).join(", "))}</span>`
            : `<span class="cp-sec-badge is-fit">Khớp lịch</span>`;
        const isLockedHere =
          String(state.lockedGroups?.[code] || "").toUpperCase() === grp.toUpperCase();
        return `
          <div class="cb-dkmh-card${hasClash ? " is-clash" : ""}${isCurrentReplacing ? " is-current" : ""}">
            <div class="cb-dkmh-card-top">
              <div class="cb-dkmh-title">
                <span class="mono">${escapeHtml(code)}</span> · ${escapeHtml(name)}${credits ? ` <span class="muted num">(${credits} TC)</span>` : ""}
              </div>
              <span class="pill pill-blue mono">${escapeHtml(grp)}</span>
            </div>
            <div class="cb-dkmh-sub">
              ${sched ? `<span class="num">${escapeHtml(sched)}</span>` : ""}
              ${loc ? `<span class="mono muted">· ${escapeHtml(loc)}</span>` : ""}
            </div>
            <div class="cb-dkmh-foot">
              <div class="cp-sec-badges">${clashHtml}${seatHtml}</div>
              <button type="button" class="btn ${isCurrentReplacing || isLockedHere ? "btn-secondary" : "btn-primary"} btn-xs" data-cb-pin-code="${escapeHtml(code)}" data-cb-pin-group="${escapeHtml(grp)}"${isCurrentReplacing ? " disabled" : ""}>
                ${isCurrentReplacing ? "Đang học" : isLockedHere ? "Đã ghim nhóm này" : "Ghim vào lịch"}
              </button>
            </div>
          </div>`;
      })
      .join("");
  }

  function openCustomBlockModal({
    tab = "custom",
    editId = null,
    day = 2,
    startPeriod = 2,
    endPeriod = 3,
    sourceGrid = "timetable",
    replacingCourse = null,
    triggerEl = null,
  } = {}) {
    const modal = $("customBlockModal");
    if (!modal) return;
    closeSlotContextMenu();
    closeCoursePopover();
    closeVariantPopover();

    const existing = editId ? state.customBlocks.find((b) => b.id === editId) : null;
    state.cbModal.editId = existing ? existing.id : null;
    state.cbModal.sourceGrid = sourceGrid;
    state.cbModal.replacingCourse = existing ? null : replacingCourse || null;

    if ($("cbFormError")) $("cbFormError").hidden = true;
    if ($("cbModalTitle")) {
      $("cbModalTitle").textContent = existing ? "Chỉnh sửa khối" : "Thêm khối mới";
    }

    if ($("cbTitle")) $("cbTitle").value = existing ? existing.title : "";
    if ($("cbCode")) $("cbCode").value = existing ? existing.code : "";
    if ($("cbRoom")) $("cbRoom").value = existing ? existing.room : "";
    if ($("cbNote")) $("cbNote").value = existing ? existing.note : "";
    const initDay = existing ? existing.day : Math.max(2, Math.min(8, Number(day) || 2));
    const initStart = existing ? existing.start_period : Math.max(1, Math.min(14, Number(startPeriod) || 2));
    const initEnd = existing ? existing.end_period : Math.max(initStart, Math.min(14, Number(endPeriod) || initStart));
    if ($("cbAvoidConflict")) $("cbAvoidConflict").checked = existing ? Boolean(existing.avoid_conflict) : true;
    if ($("cbIncludeCalendar")) $("cbIncludeCalendar").checked = existing ? Boolean(existing.include_in_calendar) : true;
    if ($("btnCbDelete")) $("btnCbDelete").hidden = !Boolean(existing);
    if ($("btnCbSave")) $("btnCbSave").textContent = existing ? "Lưu thay đổi" : "Lưu khối";
    if ($("cbDkmhSearch")) $("cbDkmhSearch").value = "";
    if ($("cbDkmhNoClashOnly")) $("cbDkmhNoClashOnly").checked = false;

    syncCbColorSwatches(existing ? existing.color : "violet");
    applyCbSlotRange(initDay, initStart, initEnd);
    setCustomBlockModalTab(existing ? "custom" : tab);

    openModal(modal, triggerEl, existing || tab === "custom" ? $("cbTitle") : $("cbDkmhSearch"));
  }

  function findOverlappingD1CodesForBlock(block, plan) {
    if (!block || !plan?.day_schedule) return [];
    const items = plan.day_schedule[String(block.day)] || [];
    const seen = new Set();
    const out = [];
    for (const it of items) {
      if (!it || (it.role !== "d1_keep" && it.role !== "d1_swap")) continue;
      if (Number(it.start) <= Number(block.end_period) && Number(block.start_period) <= Number(it.end)) {
        const code = String(it.code || "").trim();
        if (code && !seen.has(code)) {
          seen.add(code);
          out.push(code);
        }
      }
    }
    return out;
  }

  async function syncAfterCustomBlocksChange({ warnBlock = null, excludeCodes = [] } = {}) {
    if (state.hasWorkspace) {
      captureEditStabilityAnchor({ excludeCodes });
    }
    resetVariantState();
    const plan = getSelectedPlan();
    if (plan) {
      renderMergedTimetable(plan);
    }
    state.calExport.previewKey = "";
    if (state.hasWorkspace) {
      await runSolve();
    }
    if (state.stageView === "bkalendar") {
      await refreshCalendarPreview();
    }
    if (warnBlock && warnBlock.avoid_conflict) {
      const clashCodes = findOverlappingD1CodesForBlock(warnBlock, getSelectedPlan());
      if (clashCodes.length > 0) {
        showToast(
          `Khối "${warnBlock.title}" trùng môn Đ1 ${clashCodes.join(", ")} (mọi nhóm mở đều học giờ này — bấm vào môn Đ1 để Hủy Đ1 nếu muốn bỏ).`,
          "warn"
        );
      }
    }
  }

  function wireInteractiveSlotGrid(containerEl, cellSelector) {
    if (!containerEl) return;
    let dragState = null;
    let lpTimer = null;
    let lpOrigin = null;

    const cancelLongPress = () => {
      if (lpTimer) {
        clearTimeout(lpTimer);
        lpTimer = null;
      }
      lpOrigin = null;
    };

    const parseCourseSlotFromEl = (el) => {
      if (!el?.dataset?.slot) return null;
      try {
        return JSON.parse(el.dataset.slot);
      } catch {
        return null;
      }
    };

    const highlightDragRange = (day, p1, p2) => {
      clearSlotSelectionVisuals();
      const lo = Math.min(p1, p2);
      const hi = Math.max(p1, p2);
      containerEl.querySelectorAll(`${cellSelector}[data-day="${day}"]`).forEach((td) => {
        const p = Number(td.dataset.period);
        if (p >= lo && p <= hi) td.classList.add("is-slot-selecting");
      });
    };

    containerEl.addEventListener("contextmenu", (e) => {
      const sourceGrid = containerEl.id === "timetableGrid" ? "timetable" : "bkalendar";
      const customEl = e.target.closest("[data-custom-block-id]");
      if (customEl && customEl.dataset.customBlockId) {
        e.preventDefault();
        openCustomBlockModal({
          tab: "custom",
          editId: customEl.dataset.customBlockId,
          sourceGrid,
          triggerEl: customEl,
        });
        return;
      }
      const courseEl = e.target.closest(".slot-block[data-course-code]");
      if (courseEl) {
        const slotObj = parseCourseSlotFromEl(courseEl);
        if (slotObj) {
          e.preventDefault();
          openCoursePopover(slotObj, courseEl);
          return;
        }
      }
      const bkalCard = e.target.closest(".bkal-grid-card[data-day]:not([data-custom-block-id])");
      if (bkalCard) {
        const bDay = Number(bkalCard.dataset.day);
        const bStart = Number(bkalCard.dataset.startPeriod);
        const bEnd = Number(bkalCard.dataset.endPeriod) || bStart;
        if (bDay && bStart) {
          e.preventDefault();
          openSlotContextMenu({
            x: e.clientX,
            y: e.clientY,
            day: bDay,
            startPeriod: bStart,
            endPeriod: bEnd,
            sourceGrid: "bkalendar",
          });
          return;
        }
      }
      const cell = e.target.closest(cellSelector);
      if (!cell) return;
      e.preventDefault();
      const day = Number(cell.dataset.day);
      const period = Number(cell.dataset.period);
      if (!day || !period) return;
      clearSlotSelectionVisuals();
      cell.classList.add("is-slot-selecting");
      openSlotContextMenu({
        x: e.clientX,
        y: e.clientY,
        day,
        startPeriod: period,
        endPeriod: period,
        sourceGrid,
      });
    });

    containerEl.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      const sourceGrid = containerEl.id === "timetableGrid" ? "timetable" : "bkalendar";

      const customEl = e.target.closest("[data-custom-block-id]");
      if (customEl && customEl.dataset.customBlockId) {
        cancelLongPress();
        lpOrigin = {
          x: e.clientX,
          y: e.clientY,
          blockId: customEl.dataset.customBlockId,
          customEl,
          sourceGrid,
        };
        lpTimer = setTimeout(() => {
          if (!lpOrigin) return;
          const orig = lpOrigin;
          lpTimer = null;
          lpOrigin = null;
          sfx()?.playTap();
          openCustomBlockModal({
            tab: "custom",
            editId: orig.blockId,
            sourceGrid: orig.sourceGrid,
            triggerEl: orig.customEl,
          });
        }, 420);
        return;
      }

      const courseEl = e.target.closest(".slot-block[data-course-code]");
      if (courseEl) {
        const slotObj = parseCourseSlotFromEl(courseEl);
        if (slotObj) {
          cancelLongPress();
          lpOrigin = {
            x: e.clientX,
            y: e.clientY,
            courseSlot: slotObj,
            courseEl,
            sourceGrid,
          };
          lpTimer = setTimeout(() => {
            if (!lpOrigin) return;
            const orig = lpOrigin;
            lpTimer = null;
            lpOrigin = null;
            if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
              try {
                navigator.vibrate(12);
              } catch {
                // Ignore vibrate failure.
              }
            }
            sfx()?.playTap();
            openCoursePopover(orig.courseSlot, orig.courseEl);
          }, 420);
        }
        return;
      }

      const bkalCard = e.target.closest(".bkal-grid-card[data-day]:not([data-custom-block-id])");
      if (bkalCard) {
        const bDay = Number(bkalCard.dataset.day);
        const bStart = Number(bkalCard.dataset.startPeriod);
        const bEnd = Number(bkalCard.dataset.endPeriod) || bStart;
        if (bDay && bStart) {
          cancelLongPress();
          lpOrigin = { x: e.clientX, y: e.clientY, day: bDay, startPeriod: bStart, endPeriod: bEnd };
          lpTimer = setTimeout(() => {
            if (!lpOrigin) return;
            const orig = lpOrigin;
            lpTimer = null;
            lpOrigin = null;
            if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
              try {
                navigator.vibrate(12);
              } catch {
                // Ignore vibrate failure.
              }
            }
            sfx()?.playTap();
            openSlotContextMenu({
              x: orig.x,
              y: orig.y,
              day: orig.day,
              startPeriod: orig.startPeriod,
              endPeriod: orig.endPeriod,
              sourceGrid: "bkalendar",
            });
          }, 420);
        }
        return;
      }

      const cell = e.target.closest(cellSelector);
      if (!cell) return;
      const day = Number(cell.dataset.day);
      const period = Number(cell.dataset.period);
      if (!day || !period) return;

      if (e.pointerType === "mouse") {
        dragState = { day, startPeriod: period, curPeriod: period, moved: false, sourceGrid };
      }

      cancelLongPress();
      lpOrigin = { x: e.clientX, y: e.clientY, day, period, cell, sourceGrid };
      lpTimer = setTimeout(() => {
        if (!lpOrigin) return;
        const orig = lpOrigin;
        dragState = null;
        lpTimer = null;
        lpOrigin = null;
        clearSlotSelectionVisuals();
        orig.cell.classList.add("is-slot-selecting");
        if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
          try {
            navigator.vibrate(12);
          } catch {
            // Ignore vibrate failure.
          }
        }
        sfx()?.playTap();
        openSlotContextMenu({
          x: orig.x,
          y: orig.y,
          day: orig.day,
          startPeriod: orig.period,
          endPeriod: orig.period,
          sourceGrid: orig.sourceGrid,
        });
      }, 420);
    });

    containerEl.addEventListener("pointermove", (e) => {
      if (lpOrigin) {
        const dx = Math.abs(e.clientX - lpOrigin.x);
        const dy = Math.abs(e.clientY - lpOrigin.y);
        if (dx > 10 || dy > 10) cancelLongPress();
      }
      if (!dragState || e.pointerType !== "mouse") return;
      const hitEl = document.elementFromPoint(e.clientX, e.clientY);
      const cell = hitEl?.closest?.(cellSelector);
      if (!cell) return;
      const hitDay = Number(cell.dataset.day);
      const hitPeriod = Number(cell.dataset.period);
      if (hitDay !== dragState.day || !hitPeriod) return;
      if (hitPeriod !== dragState.curPeriod) {
        dragState.curPeriod = hitPeriod;
        dragState.moved = true;
        cancelLongPress();
        highlightDragRange(dragState.day, dragState.startPeriod, dragState.curPeriod);
      }
    });

    const finishPointer = (e) => {
      cancelLongPress();
      if (!dragState) return;
      const d = dragState;
      dragState = null;
      const lo = Math.min(d.startPeriod, d.curPeriod);
      const hi = Math.max(d.startPeriod, d.curPeriod);
      if (d.moved && hi > lo) {
        highlightDragRange(d.day, lo, hi);
        sfx()?.playTap();
        openSlotContextMenu({
          x: e.clientX,
          y: e.clientY,
          day: d.day,
          startPeriod: lo,
          endPeriod: hi,
          sourceGrid: d.sourceGrid,
        });
      }
    };

    window.addEventListener("pointerup", finishPointer);
    window.addEventListener("pointercancel", () => {
      cancelLongPress();
      if (dragState) {
        dragState = null;
        clearSlotSelectionVisuals();
      }
    });
  }

  // Wire interactive triggers on BOTH Timetable & BKalendar grids
  wireInteractiveSlotGrid($("timetableGrid"), ".tt-cell-empty");
  wireInteractiveSlotGrid($("bkalWeekGridWrap"), ".bkal-cell-empty");

  // Context Menu button listeners
  $("scmBtnAddCustom")?.addEventListener("click", () => {
    const ctx = state.slotCtx;
    if (!ctx) return;
    openCustomBlockModal({
      tab: "custom",
      day: ctx.day,
      startPeriod: ctx.startPeriod,
      endPeriod: ctx.endPeriod,
      sourceGrid: ctx.sourceGrid,
    });
  });

  $("scmBtnInsertDkmh")?.addEventListener("click", () => {
    const ctx = state.slotCtx;
    if (!ctx) return;
    openCustomBlockModal({
      tab: "dkmh",
      day: ctx.day,
      startPeriod: ctx.startPeriod,
      endPeriod: ctx.endPeriod,
      sourceGrid: ctx.sourceGrid,
    });
  });

  $("scmBtnMarkBusy")?.addEventListener("click", () => {
    const ctx = state.slotCtx;
    if (!ctx) return;
    const busyBlock = sanitizeCustomBlock({
      id: generateCustomBlockId(),
      title: "Giờ bận",
      code: "",
      room: "",
      note: "",
      day: ctx.day,
      start_period: ctx.startPeriod,
      end_period: ctx.endPeriod,
      color: "slate",
      kind: "busy",
      avoid_conflict: true,
      include_in_calendar: false,
    });
    closeSlotContextMenu();
    if (!busyBlock) return;
    state.customBlocks.push(busyBlock);
    saveCustomBlocks();
    sfx()?.playPop("in");
    showToast(`Đã đánh dấu giờ bận (${formatSlotRangeLabel(busyBlock.day, busyBlock.start_period, busyBlock.end_period)}) — đang giải lại lịch.`);
    syncAfterCustomBlocksChange({ warnBlock: busyBlock });
  });

  // Discoverable toolbar "+ Thêm khối" buttons
  $("btnAddCustomBlock")?.addEventListener("click", (e) => {
    openCustomBlockModal({ tab: "custom", day: 2, startPeriod: 2, endPeriod: 3, sourceGrid: "timetable", triggerEl: e.currentTarget });
  });

  $("btnBkalAddCustomBlock")?.addEventListener("click", (e) => {
    openCustomBlockModal({ tab: "custom", day: 2, startPeriod: 2, endPeriod: 3, sourceGrid: "bkalendar", triggerEl: e.currentTarget });
  });

  // Modal controls
  $("btnCloseCbModal")?.addEventListener("click", () => closeModal($("customBlockModal"), true));
  $("btnCbCancel")?.addEventListener("click", () => closeModal($("customBlockModal"), true));
  $("customBlockModal")?.addEventListener("click", (e) => {
    if (e.target === $("customBlockModal")) closeModal($("customBlockModal"), true);
  });

  $("cbTabBtnCustom")?.addEventListener("click", () => setCustomBlockModalTab("custom"));
  $("cbTabBtnDkmh")?.addEventListener("click", () => setCustomBlockModalTab("dkmh"));

  ["cbDay", "cbStartPeriod", "cbEndPeriod"].forEach((id) => {
    $(id)?.addEventListener("change", () => {
      syncCbTimePreview("custom");
    });
  });

  ["cbDkmhDay", "cbDkmhStartPeriod", "cbDkmhEndPeriod"].forEach((id) => {
    $(id)?.addEventListener("change", () => {
      syncCbTimePreview("dkmh");
    });
  });

  $("cbDkmhRangePresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cb-range]");
    if (!btn) return;
    const parts = String(btn.dataset.cbRange || "").split("-").map(Number);
    if (parts.length !== 2 || !Number.isFinite(parts[0]) || !Number.isFinite(parts[1])) return;
    applyCbSlotRange(state.cbModal.day || 2, parts[0], parts[1], { rerenderDkmh: true });
    sfx()?.playTap();
  });

  $("cbColorSwatches")?.addEventListener("click", (e) => {
    const sw = e.target.closest("[data-cb-color]");
    if (!sw) return;
    syncCbColorSwatches(sw.dataset.cbColor);
    sfx()?.playTap();
  });

  $("cbDkmhSearch")?.addEventListener("input", () => renderCbDkmhList());
  $("cbDkmhNoClashOnly")?.addEventListener("change", () => renderCbDkmhList());

  $("cbDkmhList")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cb-pin-code]");
    if (!btn || btn.disabled) return;
    const code = String(btn.dataset.cbPinCode || "").trim().toUpperCase();
    const grp = String(btn.dataset.cbPinGroup || "").trim();
    if (!code || !grp) return;
    const replacing = state.cbModal.replacingCourse || null;
    captureEditStabilityAnchor({
      excludeCodes: [code, replacing && !replacing.isD1 ? replacing.code : ""].filter(Boolean),
    });
    if (replacing && !replacing.isD1 && code !== replacing.code) {
      delete state.lockedGroups[replacing.code];
      state.pinnedCodes.delete(replacing.code);
    }
    const meta = getCourseMetaLookup().get(code);
    const isD1 = Boolean(meta?.isD1 || (state.result?.course_sections?.[code] || []).some((s) => s.is_d1_original));
    state.lockedGroups[code] = grp;
    state.excludedCodes.delete(code);
    if (!isD1) state.pinnedCodes.add(code);
    state.cbModal.replacingCourse = null;
    closeModal($("customBlockModal"), false);
    resetVariantState();
    renderPinChips();
    sfx()?.playSuccess();
    const d1Hint =
      replacing?.isD1 && code !== replacing.code
        ? ` (nếu trùng môn Đ1 ${replacing.code}, bấm vào ${replacing.code} → Hủy môn Đ1)`
        : "";
    showToast(`Đã ghim ${code} (nhóm ${grp}) vào lịch${d1Hint} — đang giải lại phương án!`);
    runSolve();
  });

  $("btnCbDelete")?.addEventListener("click", () => {
    const editId = state.cbModal.editId;
    if (!editId) return;
    const target = state.customBlocks.find((b) => b.id === editId);
    state.customBlocks = state.customBlocks.filter((b) => b.id !== editId);
    saveCustomBlocks();
    closeModal($("customBlockModal"), true);
    sfx()?.playPop("out");
    syncAfterCustomBlocksChange();
    showToast(`Đã xóa khối "${target?.title || "tự tạo"}" — đang cập nhật phương án mới!`);
  });

  $("cbTabCustom")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const errEl = $("cbFormError");
    if (errEl) errEl.hidden = true;
    const title = String($("cbTitle")?.value || "").trim();
    if (!title) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = "Vui lòng nhập tên môn hoặc hoạt động.";
      }
      $("cbTitle")?.focus();
      return;
    }
    const editId = state.cbModal.editId;
    const prevBlock = editId ? state.customBlocks.find((b) => b.id === editId) : null;
    const isBusyKind = prevBlock?.kind === "busy" && state.cbModal.color === "slate" && title.toLowerCase() === "giờ bận";
    const block = sanitizeCustomBlock({
      id: editId || generateCustomBlockId(),
      title,
      code: $("cbCode")?.value || "",
      room: $("cbRoom")?.value || "",
      note: $("cbNote")?.value || "",
      day: Number($("cbDay")?.value || 2),
      start_period: Number($("cbStartPeriod")?.value || 2),
      end_period: Number($("cbEndPeriod")?.value || 2),
      color: state.cbModal.color,
      kind: isBusyKind ? "busy" : "custom",
      avoid_conflict: Boolean($("cbAvoidConflict")?.checked),
      include_in_calendar: Boolean($("cbIncludeCalendar")?.checked),
    });
    if (!block) return;

    if (prevBlock) {
      const idx = state.customBlocks.findIndex((b) => b.id === prevBlock.id);
      if (idx >= 0) state.customBlocks[idx] = block;
    } else {
      state.customBlocks.push(block);
    }
    const replacing = state.cbModal.replacingCourse || null;
    if (block.avoid_conflict && replacing && !replacing.isD1 && state.lockedGroups[replacing.code]) {
      delete state.lockedGroups[replacing.code];
      renderPinChips();
    }
    state.cbModal.replacingCourse = null;
    saveCustomBlocks();
    closeModal($("customBlockModal"), true);
    sfx()?.playSuccess();

    showToast(
      prevBlock
        ? `Đã cập nhật khối "${block.title}" — đang cập nhật phương án mới!`
        : `Đã thêm khối "${block.title}" (${formatSlotRangeLabel(block.day, block.start_period, block.end_period)}) — đang giải lại lịch!`
    );
    syncAfterCustomBlocksChange({ warnBlock: block });
  });

  /* ==========================================================================
     Privacy-First Schedule Share Codec (BK1Z- / BK1-), Modal & Friend-Match
     ========================================================================== */

  const SHARE_MAX_INPUT_LEN = 16384;
  const SHARE_MAX_DECOMPRESSED_BYTES = 65536;

  function normalizeGroupKey(group) {
    return String(group || "")
      .trim()
      .toUpperCase()
      .replace(/[\s/_-]+/g, "_")
      .replace(/^_+|_+$/g, "");
  }

  function bytesToBase64Url(bytes) {
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  }

  function base64UrlToBytes(b64url) {
    const clean = String(b64url || "").trim();
    if (!clean || !/^[A-Za-z0-9_-]+$/.test(clean)) {
      throw new Error("Mã chia sẻ chứa ký tự không hợp lệ.");
    }
    const padLen = (4 - (clean.length % 4)) % 4;
    const b64 = clean.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat(padLen);
    let bin = "";
    try {
      bin = atob(b64);
    } catch {
      throw new Error("Không thể giải mã chuỗi base64 của mã lịch.");
    }
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) {
      out[i] = bin.charCodeAt(i);
    }
    return out;
  }

  async function deflateRawBytes(inputBytes) {
    if (typeof CompressionStream !== "function") return null;
    try {
      const cs = new CompressionStream("deflate-raw");
      const writer = cs.writable.getWriter();
      const reader = cs.readable.getReader();
      const writePromise = (async () => {
        await writer.write(inputBytes);
        await writer.close();
      })();
      const chunks = [];
      let total = 0;
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        if (value) {
          chunks.push(value);
          total += value.byteLength;
        }
      }
      await writePromise;
      const out = new Uint8Array(total);
      let offset = 0;
      for (const ch of chunks) {
        out.set(ch, offset);
        offset += ch.byteLength;
      }
      return out;
    } catch {
      return null;
    }
  }

  async function inflateRawBytes(inputBytes, maxBytes = SHARE_MAX_DECOMPRESSED_BYTES) {
    if (typeof DecompressionStream !== "function") {
      throw new Error("Trình duyệt chưa hỗ trợ giải nén BK1Z (cần trình duyệt hiện đại hơn).");
    }
    const ds = new DecompressionStream("deflate-raw");
    const writer = ds.writable.getWriter();
    const reader = ds.readable.getReader();
    let aborted = false;
    const writePromise = (async () => {
      try {
        await writer.write(inputBytes);
        await writer.close();
      } catch {
        // Ignore write abort if reader stopped early on size limit.
      }
    })();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        if (value) {
          total += value.byteLength;
          if (total > maxBytes) {
            aborted = true;
            try {
              await reader.cancel();
            } catch {
              // Ignore cancel errors.
            }
            throw new Error("Mã chia sẻ vượt quá giới hạn dung lượng an toàn (64 KB).");
          }
          chunks.push(value);
        }
      }
    } catch (err) {
      if (aborted) throw err;
      throw new Error("Mã lịch BK1Z bị lỗi hoặc bị cắt cụt — hãy copy lại đầy đủ.");
    } finally {
      await writePromise;
    }
    const out = new Uint8Array(total);
    let offset = 0;
    for (const ch of chunks) {
      out.set(ch, offset);
      offset += ch.byteLength;
    }
    return out;
  }

  function buildShareCourseTuplesFromPlan(plan) {
    if (!plan) return [];
    const metaByCode = new Map();
    for (const c of state.result?.candidates || []) {
      if (c?.code) metaByCode.set(String(c.code).trim().toUpperCase(), c);
    }
    for (const d of state.result?.d1_courses || []) {
      const k = String(d?.code || "").trim().toUpperCase();
      if (k && !metaByCode.has(k)) metaByCode.set(k, d);
    }
    for (const a of plan.added_courses || []) {
      const k = String(a?.code || "").trim().toUpperCase();
      if (k) metaByCode.set(k, { ...(metaByCode.get(k) || {}), ...a });
    }
    for (const st of plan.steps || []) {
      const k = String(st?.code || "").trim().toUpperCase();
      if (k) {
        const prev = metaByCode.get(k) || {};
        metaByCode.set(k, {
          ...prev,
          code: k,
          name: st.name || prev.name || k,
          credits: st.credits ?? prev.credits ?? 0,
          group: st.to_group || st.group || prev.group || "",
        });
      }
    }

    const byCode = new Map();
    const order = [];
    for (const [dayStr, items] of Object.entries(plan.day_schedule || {})) {
      const day = Math.round(Number(dayStr));
      if (!Number.isInteger(day) || day < 2 || day > 8) continue;
      for (const it of items || []) {
        const code = String(it?.code || "").trim().toUpperCase().slice(0, 24);
        if (!code || code.length < 2) continue;
        const start = Math.round(Number(it.start));
        const end = Math.round(Number(it.end));
        if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end > 16 || start > end) {
          continue;
        }
        if (!byCode.has(code)) {
          const meta = metaByCode.get(code) || {};
          byCode.set(code, {
            code,
            group: String(it.group || meta.group || "").trim().toUpperCase().slice(0, 32),
            credits: Number.isFinite(Number(meta.credits)) ? Number(meta.credits) : 0,
            name: String(it.name || meta.name || code).trim().slice(0, 120),
            slots: [],
            slotKeys: new Set(),
          });
          order.push(code);
        }
        const rec = byCode.get(code);
        if (!rec.group && it.group) {
          rec.group = String(it.group).trim().toUpperCase().slice(0, 32);
        }
        const room = String(it.room || "").trim().slice(0, 48);
        const campus = String(it.campus || "").trim().slice(0, 16);
        const rawWeeks = Array.isArray(it.week_list)
          ? it.week_list
          : Array.isArray(it.weeks)
            ? it.weeks
            : [];
        const weekList = Array.from(
          new Set(
            rawWeeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
          )
        ).sort((a, b) => a - b);
        const sk = `${day}:${start}:${end}:${room}:${weekList.join(",")}`;
        if (!rec.slotKeys.has(sk) && rec.slots.length < 16) {
          rec.slotKeys.add(sk);
          rec.slots.push(
            weekList.length ? [day, start, end, room, campus, weekList] : [day, start, end, room, campus]
          );
        }
      }
    }

    return order.slice(0, 30).map((code) => {
      const rec = byCode.get(code);
      return [rec.code, rec.group, rec.credits, rec.name, rec.slots];
    });
  }

  async function encodeShareScheduleCode(plan, { includeCustom = false, includeBusy = false } = {}) {
    if (!plan) return { code: "", prefix: "BK1", courseCount: 0, blockCount: 0 };
    const dotCode = String(
      state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || state.activeTerm || ""
    )
      .trim()
      .slice(0, 32);
    const varIdx = Number(plan.variant_index || 1);
    const varTotal = Math.max(1, Number(plan.variant_total || plan.variant_count || 1));
    const varSuffix = varIdx > 1 && varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
    const planLabel = `Phương án #${Number(plan.rank || 1)}${varSuffix}`.slice(0, 48);
    const courses = buildShareCourseTuplesFromPlan(plan);

    // STRICT PRIVACY DEFAULT: zero PII, zero notes, and omit `b` unless explicitly opted in.
    const payload = {
      v: 1,
      d: dotCode,
      l: planLabel,
      c: courses,
    };

    const optBlocks = [];
    if (includeCustom || includeBusy) {
      for (const b of state.customBlocks || []) {
        if (!b) continue;
        const isBusy = b.kind === "busy";
        if (isBusy && !includeBusy) continue;
        if (!isBusy && !includeCustom) continue;
        const day = Math.round(Number(b.day));
        const start = Math.round(Number(b.start_period));
        const end = Math.round(Number(b.end_period));
        if (day < 2 || day > 8 || start < 1 || end > 16 || start > end) continue;
        const color = CUSTOM_BLOCK_COLORS.has(String(b.color || "").toLowerCase())
          ? String(b.color).toLowerCase()
          : "violet";
        optBlocks.push([
          String(b.title || "").trim().slice(0, 80),
          String(b.code || "").trim().slice(0, 24),
          day,
          start,
          end,
          String(b.room || "").trim().slice(0, 48),
          color,
          isBusy ? "busy" : "custom",
          b.avoid_conflict ? 1 : 0,
        ]);
        if (optBlocks.length >= 40) break;
      }
    }
    if (optBlocks.length > 0) {
      payload.b = optBlocks;
    }

    const jsonText = JSON.stringify(payload);
    const rawBytes = new TextEncoder().encode(jsonText);
    const compressed = await deflateRawBytes(rawBytes);
    const useCompressed = Boolean(compressed && compressed.byteLength < rawBytes.byteLength);
    const prefix = useCompressed ? "BK1Z" : "BK1";
    const encoded = `${prefix}-${bytesToBase64Url(useCompressed ? compressed : rawBytes)}`;
    return {
      code: encoded,
      prefix,
      courseCount: courses.length,
      blockCount: optBlocks.length,
    };
  }

  async function decodeShareScheduleCode(rawInput) {
    let text = String(rawInput ?? "").trim();
    if (!text) {
      throw new Error("Vui lòng dán mã chia sẻ BK1Z-... hoặc link #share=...");
    }
    if (text.length > SHARE_MAX_INPUT_LEN) {
      throw new Error("Mã chia sẻ quá dài (tối đa 16.384 ký tự).");
    }

    // Extract code from full URL, #share=..., or ?share=...
    const shareParamMatch = text.match(/(?:[#?&]|^)share=([^\s&#]+)/i);
    if (shareParamMatch && shareParamMatch[1]) {
      try {
        text = decodeURIComponent(shareParamMatch[1]).trim();
      } catch {
        text = shareParamMatch[1].trim();
      }
    } else {
      const tokenMatch = text.match(/\b(BK1Z?-[A-Za-z0-9_-]+)\b/);
      if (tokenMatch && tokenMatch[1]) {
        text = tokenMatch[1];
      }
    }

    let isCompressed = false;
    let body = "";
    if (text.startsWith("BK1Z-")) {
      isCompressed = true;
      body = text.slice(5);
    } else if (text.startsWith("BK1-")) {
      isCompressed = false;
      body = text.slice(4);
    } else {
      throw new Error("Định dạng mã không hợp lệ (mã hợp lệ phải bắt đầu bằng BK1Z- hoặc BK1-).");
    }

    const bytes = base64UrlToBytes(body);
    let utf8Bytes = bytes;
    if (isCompressed) {
      utf8Bytes = await inflateRawBytes(bytes, SHARE_MAX_DECOMPRESSED_BYTES);
    } else if (bytes.byteLength > SHARE_MAX_DECOMPRESSED_BYTES) {
      throw new Error("Mã chia sẻ vượt quá giới hạn dung lượng an toàn (64 KB).");
    }

    let parsed = null;
    try {
      const jsonStr = new TextDecoder("utf-8", { fatal: true }).decode(utf8Bytes);
      parsed = JSON.parse(jsonStr);
    } catch {
      throw new Error("Không thể đọc nội dung JSON của mã lịch — mã có thể bị sửa hoặc cắt cụt.");
    }

    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("Cấu trúc mã lịch không hợp lệ.");
    }
    if (parsed.v !== 1) {
      throw new Error(`Phiên bản mã lịch (v=${String(parsed.v ?? "?")}) chưa được hỗ trợ.`);
    }

    const dotCode = String(parsed.d ?? "").trim().slice(0, 32);
    const label = String(parsed.l ?? "Lịch bạn bè").trim().slice(0, 60) || "Lịch bạn bè";

    if (!Array.isArray(parsed.c) || parsed.c.length > 30) {
      throw new Error("Danh sách môn học trong mã chia sẻ không hợp lệ.");
    }

    const seenCourses = new Set();
    const courses = [];
    for (const row of parsed.c) {
      if (!Array.isArray(row) || row.length < 5) {
        throw new Error("Dữ liệu một môn học trong mã chia sẻ bị sai định dạng.");
      }
      const code = String(row[0] ?? "").trim().toUpperCase().slice(0, 24);
      if (code.length < 2 || !/^[A-Z0-9._-]+$/.test(code)) {
        throw new Error(`Mã môn học không hợp lệ trong mã chia sẻ (${code || "?"}).`);
      }
      if (seenCourses.has(code)) continue;
      seenCourses.add(code);
      const group = String(row[1] ?? "").trim().toUpperCase().slice(0, 32);
      const rawCredits = Number(row[2]);
      const credits = Number.isFinite(rawCredits) ? Math.max(0, Math.min(20, rawCredits)) : 0;
      const name = String(row[3] ?? code).trim().slice(0, 120) || code;
      const rawSlots = row[4];
      if (!Array.isArray(rawSlots) || rawSlots.length > 16) {
        throw new Error(`Lịch tiết của môn ${code} không hợp lệ.`);
      }
      const slots = [];
      for (const s of rawSlots) {
        if (!Array.isArray(s) || s.length < 3) {
          throw new Error(`Khung giờ học của môn ${code} bị sai định dạng.`);
        }
        const day = Number(s[0]);
        const start = Number(s[1]);
        const end = Number(s[2]);
        if (
          !Number.isInteger(day) ||
          day < 2 ||
          day > 8 ||
          !Number.isInteger(start) ||
          !Number.isInteger(end) ||
          start < 1 ||
          end > 16 ||
          start > end
        ) {
          throw new Error(`Thứ hoặc tiết học ngoài phạm vi hợp lệ ở môn ${code}.`);
        }
        const rawWeeks = Array.isArray(s[5]) ? s[5] : [];
        const weekList = Array.from(
          new Set(
            rawWeeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
          )
        ).sort((a, b) => a - b);
        slots.push({
          day,
          start,
          end,
          room: String(s[3] ?? "").trim().slice(0, 48),
          campus: String(s[4] ?? "").trim().slice(0, 16),
          week_list: weekList,
        });
      }
      courses.push({ code, group, credits, name, slots });
    }

    const blocks = [];
    if (parsed.b !== undefined) {
      if (!Array.isArray(parsed.b) || parsed.b.length > 40) {
        throw new Error("Danh sách khối tùy chỉnh trong mã chia sẻ không hợp lệ.");
      }
      for (const row of parsed.b) {
        if (!Array.isArray(row) || row.length < 5) {
          throw new Error("Dữ liệu khối lịch riêng trong mã chia sẻ bị sai định dạng.");
        }
        const title = String(row[0] ?? "").trim().slice(0, 80);
        if (!title) continue;
        const code = String(row[1] ?? "").trim().slice(0, 24);
        const day = Number(row[2]);
        const start = Number(row[3]);
        const end = Number(row[4]);
        if (
          !Number.isInteger(day) ||
          day < 2 ||
          day > 8 ||
          !Number.isInteger(start) ||
          !Number.isInteger(end) ||
          start < 1 ||
          end > 16 ||
          start > end
        ) {
          throw new Error("Khung giờ của khối lịch riêng nằm ngoài phạm vi hợp lệ.");
        }
        const room = String(row[5] ?? "").trim().slice(0, 48);
        const rawColor = String(row[6] ?? "violet").trim().toLowerCase();
        const color = CUSTOM_BLOCK_COLORS.has(rawColor) ? rawColor : "violet";
        const kind = row[7] === "busy" ? "busy" : "custom";
        const avoidConflict = Boolean(row[8]);
        blocks.push({
          title,
          code,
          day,
          start_period: start,
          end_period: end,
          room,
          color,
          kind,
          avoid_conflict: avoidConflict,
        });
      }
    }

    if (courses.length === 0 && blocks.length === 0) {
      throw new Error("Mã chia sẻ không chứa môn học hay khối lịch nào.");
    }

    return {
      version: 1,
      dotCode,
      label,
      courses,
      blocks,
    };
  }

  function buildFriendMatchSlotLookup(plan) {
    if (state.friendMatchMode === "off" || !(state.friendTargets || []).length) return null;
    const targets = new Map();
    for (const t of state.friendTargets || []) {
      const c = String(t?.code || "").trim().toUpperCase();
      if (!c) continue;
      const g = normalizeGroupKey(t?.group || "");
      if (!targets.has(c) || g) targets.set(c, g);
    }
    const exactCodes = new Set(
      (plan?.friend_match?.exact_group_codes || []).map((c) => String(c || "").trim().toUpperCase())
    );
    const matchedCodes = new Set(
      (plan?.friend_match?.matched_codes || []).map((c) => String(c || "").trim().toUpperCase())
    );
    return { targets, exactCodes, matchedCodes };
  }

  function renderFriendMatchBar(plan) {
    const bar = $("friendMatchBar");
    if (!bar) return;
    const active = state.friendMatchMode !== "off" && (state.friendTargets || []).length > 0;
    bar.hidden = !active;
    if (!active) return;

    const statsEl = $("friendMatchStats");
    if (statsEl) {
      const fm = plan?.friend_match;
      if (fm && Number(fm.total_targets || 0) > 0) {
        statsEl.textContent = `${Number(fm.matched_courses || 0)}/${Number(fm.total_targets || 0)} môn · ${Number(fm.matched_exact_groups || 0)} chung nhóm`;
      } else {
        statsEl.textContent = `${state.friendTargets.length} môn mục tiêu`;
      }
    }

    document.querySelectorAll("#friendMatchModeSwitch [data-fm-mode]").forEach((btn) => {
      const isAct = btn.dataset.fmMode === state.friendMatchMode;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-selected", String(isAct));
    });
  }

  function classifySharedCourses(decoded) {
    const hasWs = Boolean(state.hasWorkspace && state.result);
    if (!hasWs) {
      return {
        hasWorkspace: false,
        counts: { exact: 0, course: 0, none: 0 },
        items: decoded.courses.map((c) => ({
          course: c,
          status: "preview",
          reason: "",
          matchedSection: null,
          isD1: false,
        })),
      };
    }

    const courseSections = state.result?.course_sections || {};
    const excludedMap = new Map();
    for (const ex of state.result?.excluded || []) {
      const k = String(ex?.code || "").trim().toUpperCase();
      if (k) excludedMap.set(k, String(ex.reason || "").trim());
    }
    const d1Codes = new Set(
      (state.result?.d1_courses || []).map((d) => String(d?.code || "").trim().toUpperCase())
    );

    const counts = { exact: 0, course: 0, none: 0 };
    const items = decoded.courses.map((c) => {
      const code = c.code;
      const secs = Array.isArray(courseSections[code]) ? courseSections[code] : [];
      const isD1 = d1Codes.has(code) || secs.some((s) => Boolean(s?.is_d1_original));
      const userExcluded = state.excludedCodes.has(code);

      if (!secs.length || userExcluded) {
        counts.none += 1;
        const rawReason = userExcluded
          ? "Bạn đang ẩn môn này"
          : excludedMap.get(code) || "Không nằm trong môn học được kỳ này";
        return {
          course: c,
          status: "none",
          reason: rawReason,
          matchedSection: null,
          isD1,
        };
      }

      const targetGrpKey = normalizeGroupKey(c.group);
      let matchedSection = null;
      if (targetGrpKey) {
        matchedSection = secs.find((s) => normalizeGroupKey(s?.group) === targetGrpKey) || null;
      }
      const secRemaining = (sec) => {
        if (!sec) return 0;
        if (sec.is_d1_original) return 1;
        if (sec.remaining != null && Number.isFinite(Number(sec.remaining))) {
          return Number(sec.remaining);
        }
        if (sec.capacity != null && sec.registered != null) {
          return Number(sec.capacity) - Number(sec.registered);
        }
        return sec.is_full ? 0 : 1;
      };

      if (matchedSection && secRemaining(matchedSection) > 0) {
        counts.exact += 1;
        return {
          course: c,
          status: "exact",
          reason: `Còn mở nhóm ${matchedSection.group}`,
          matchedSection,
          isD1,
        };
      }

      counts.course += 1;
      const reason = matchedSection
        ? `Nhóm ${matchedSection.group} đã hết chỗ (có ${secs.length} nhóm khác)`
        : `Có ${secs.length} nhóm lớp mở trong học kỳ`;
      return {
        course: c,
        status: "course",
        reason,
        matchedSection: null,
        isD1,
      };
    });

    return { hasWorkspace: true, counts, items };
  }

  function getShareCourseToneClass(code, status, toneByCode) {
    if (status === "exact") return "is-exact";
    if (status === "course") return "is-course";
    if (status === "none") return "is-none";
    const idx = toneByCode.get(code) ?? 0;
    return `is-tone-${idx % 5}`;
  }

  function renderSharePreviewDetail(decoded, compat) {
    const detailEl = $("sharePreviewDetail");
    if (!detailEl) return;
    const focusedCode = state.shareModal.focusedCode;
    if (!decoded || !focusedCode) {
      detailEl.hidden = true;
      detailEl.innerHTML = "";
      return;
    }
    const course = (decoded.courses || []).find((c) => c.code === focusedCode);
    if (!course) {
      detailEl.hidden = true;
      detailEl.innerHTML = "";
      return;
    }
    const item = (compat?.items || []).find((it) => it.course.code === focusedCode);
    const slotStr = (course.slots || [])
      .map((s) => `${Number(s.day) === 8 ? "CN" : `T${s.day}`} (${s.start}–${s.end}${s.room ? ` · ${s.room}` : ""})`)
      .join(", ");
    const subParts = [
      course.code,
      course.group ? `Nhóm ${course.group}` : "",
      course.credits ? `${course.credits} TC` : "",
      slotStr,
      item?.reason || "",
    ].filter(Boolean);
    const isValidTmCode = /^[A-Z]{2}\d{4}$/.test(course.code);
    const isSelected = state.shareModal.selectedCodes.has(course.code);
    const actionBtnHtml = isValidTmCode
      ? `<button type="button" class="btn ${isSelected ? "btn-secondary" : "btn-primary"} btn-xs" data-share-toggle-code="${escapeHtml(course.code)}">${
          isSelected ? "✓ Đang chọn cho Tampermonkey" : "+ Chọn lại cho Tampermonkey"
        }</button>`
      : "";

    detailEl.innerHTML = `
      <div class="share-detail-main">
        <span class="share-detail-title">${escapeHtml(course.name)}</span>
        <span class="share-detail-sub num">${escapeHtml(subParts.join(" · "))}</span>
      </div>
      ${actionBtnHtml}`;
    detailEl.hidden = false;
  }

  function renderSharePreviewGrid(decoded, compat, toneByCode) {
    const grid = $("sharePreviewGrid");
    const metaEl = $("sharePreviewMeta");
    if (!grid) return;

    const statusByCode = new Map();
    for (const item of compat?.items || []) {
      statusByCode.set(item.course.code, item.status);
    }

    let hasDay8 = false;
    let minP = 16;
    let maxP = 1;
    let slotlessCount = 0;
    const cards = [];

    for (const c of decoded.courses || []) {
      const st = statusByCode.get(c.code) || "preview";
      const toneCls = getShareCourseToneClass(c.code, st, toneByCode);
      const isSelected = state.shareModal.selectedCodes.has(c.code);
      const cSlots = Array.isArray(c.slots) ? c.slots : [];
      if (!cSlots.length) slotlessCount += 1;
      for (const s of cSlots) {
        if (s.day < 2 || s.day > 8) continue;
        if (s.day === 8) hasDay8 = true;
        minP = Math.min(minP, s.start);
        maxP = Math.max(maxP, s.end);
        const periodTag = s.start === s.end ? `T${s.start}` : `T${s.start}–${s.end}`;
        const metaLine = [s.room, periodTag].filter(Boolean).join(" · ");
        const dayLbl = s.day === 8 ? "CN" : `T${s.day}`;
        const weekList = Array.isArray(s.week_list)
          ? s.week_list
          : Array.isArray(s.weeks)
            ? s.weeks
            : [];
        const weekCompact =
          weekList.length && typeof formatCompactWeekRange === "function"
            ? formatCompactWeekRange(weekList, weekList[0])
            : "";
        cards.push({
          day: s.day,
          start: s.start,
          end: s.end,
          week_list: weekList,
          weekCompact,
          code: c.code,
          courseCode: c.code,
          group: c.group || "",
          name: c.name || "",
          meta: metaLine,
          tip: `${c.name} (${c.code}${c.group ? ` · Nhóm ${c.group}` : ""}) · ${dayLbl} Tiết ${s.start}–${s.end}${s.room ? ` · ${s.room}` : ""}${weekList.length ? ` · Tuần ${weekList.join(", ")}` : ""}`,
          cls: [
            toneCls,
            !isSelected ? "is-excluded" : "",
            state.shareModal.focusedCode === c.code ? "is-focused" : "",
          ]
            .filter(Boolean)
            .join(" "),
        });
      }
    }

    for (const b of decoded.blocks || []) {
      if (b.day < 2 || b.day > 8) continue;
      if (b.day === 8) hasDay8 = true;
      minP = Math.min(minP, b.start_period);
      maxP = Math.max(maxP, b.end_period);
      const periodTag =
        b.start_period === b.end_period
          ? `Tiết ${b.start_period}`
          : `Tiết ${b.start_period}–${b.end_period}`;
      const dayLbl = b.day === 8 ? "CN" : `T${b.day}`;
      cards.push({
        day: b.day,
        start: b.start_period,
        end: b.end_period,
        code: b.title,
        courseCode: "",
        group: b.kind === "busy" ? "Bận" : "Riêng",
        name: b.room || "",
        meta: periodTag,
        tip: `${b.title} · ${dayLbl} ${periodTag}${b.room ? ` · ${b.room}` : ""}`,
        cls: "is-block",
      });
    }

    const days = hasDay8 ? [2, 3, 4, 5, 6, 7, 8] : [2, 3, 4, 5, 6, 7];

    if (minP > maxP) {
      minP = 2;
      maxP = 10;
    }
    minP = Math.max(1, Math.min(16, minP));
    maxP = Math.max(minP, Math.min(16, maxP));
    const totalRows = maxP - minP + 1;

    if (metaEl) {
      const slotlessSuffix =
        slotlessCount > 0 ? ` · ${slotlessCount} môn chưa có giờ (xem Danh sách)` : "";
      metaEl.textContent = `T2–${hasDay8 ? "CN" : "T7"} · Tiết ${minP}–${maxP}${slotlessSuffix}`;
    }

    grid.style.gridTemplateColumns = `48px repeat(${days.length}, minmax(92px, 1fr))`;
    grid.style.gridTemplateRows = `auto repeat(${totalRows}, 28px)`;

    const parts = [`<div class="spg-head" style="grid-column:1;grid-row:1">Tiết</div>`];
    days.forEach((d, idx) => {
      const lastColCls = idx === days.length - 1 ? " is-last-col" : "";
      parts.push(
        `<div class="spg-head${lastColCls}" style="grid-column:${idx + 2};grid-row:1">${d === 8 ? "CN" : `Thứ ${d}`}</div>`
      );
    });

    for (let p = minP; p <= maxP; p++) {
      const r = p - minP + 2;
      const isLunchAfter = p === 6 && maxP > 6;
      const isLastRow = p === maxP;
      const rowMods = [isLunchAfter ? "is-lunch-after" : "", isLastRow ? "is-last-row" : ""]
        .filter(Boolean)
        .join(" ");
      const clockStart = PERIOD_TIMES[p]?.[0] || "";
      parts.push(
        `<div class="spg-period mono ${rowMods}" style="grid-column:1;grid-row:${r}"><span>${p}</span>${
          clockStart ? `<span class="spg-period-clock">${clockStart}</span>` : ""
        }</div>`
      );
      days.forEach((_, idx) => {
        const cellMods = [rowMods, idx === days.length - 1 ? "is-last-col" : ""]
          .filter(Boolean)
          .join(" ");
        parts.push(
          `<div class="spg-cell-bg ${cellMods}" style="grid-column:${idx + 2};grid-row:${r}"></div>`
        );
      });
    }

    const clusterDayCards = (dayCards) => {
      if (typeof buildDayOverlapClusters === "function") {
        return buildDayOverlapClusters(dayCards, (x) => x.start, (x) => x.end);
      }
      const sorted = [...dayCards].sort((a, b) => a.start - b.start || b.end - a.end);
      const clusters = [];
      for (const item of sorted) {
        const cur = clusters[clusters.length - 1];
        if (!cur || item.start > cur.end) {
          clusters.push({ start: item.start, end: item.end, items: [item] });
        } else {
          cur.items.push(item);
          if (item.end > cur.end) cur.end = item.end;
        }
      }
      return clusters.map((cl) => {
        const laneEnds = [];
        const placed = cl.items.map((item) => {
          let lane = laneEnds.findIndex((endP) => endP < item.start);
          if (lane < 0) {
            lane = laneEnds.length;
            laneEnds.push(item.end);
          } else {
            laneEnds[lane] = item.end;
          }
          return {
            item,
            lane,
            rowStart: item.start - cl.start + 1,
            rowSpan: Math.max(1, item.end - item.start + 1),
          };
        });
        return { ...cl, laneCount: Math.max(1, laneEnds.length), placed };
      });
    };

    const renderSpgCardHtml = (card, styleStr, isDisjointOverlap = false) => {
      const rSpan = Math.max(1, card.end - card.start + 1);
      const spanCls = rSpan >= 3 ? " is-tall" : "";
      const sharedCls = isDisjointOverlap ? " is-week-shared" : "";
      const tag = card.courseCode ? "button" : "div";
      const attrs = card.courseCode
        ? `type="button" data-share-card-code="${escapeHtml(card.courseCode)}"`
        : "";
      const weekBadgeHtml =
        isDisjointOverlap && card.weekCompact
          ? `<span class="spg-card-week num">${escapeHtml(card.weekCompact)}</span>`
          : "";
      const nameHtml =
        rSpan >= 2 && card.name
          ? `<span class="spg-card-name">${escapeHtml(card.name)}</span>`
          : "";
      const metaHtml =
        rSpan >= 3 && card.meta
          ? `<span class="spg-card-meta num">${escapeHtml(card.meta)}</span>`
          : "";
      const tipStr = isDisjointOverlap ? `${card.tip} · Khác tuần — không trùng lịch` : card.tip;
      return `<${tag} ${attrs} class="spg-card ${card.cls}${spanCls}${sharedCls}" style="${styleStr}" title="${escapeHtml(tipStr)}">
          <span class="spg-card-top">
            <span class="spg-card-code mono">${escapeHtml(card.code)}</span>
            ${weekBadgeHtml || (card.group ? `<span class="spg-card-group mono">${escapeHtml(card.group)}</span>` : "")}
          </span>
          ${nameHtml}
          ${metaHtml}
        </${tag}>`;
    };

    for (const d of days) {
      const col = days.indexOf(d) + 2;
      const dayCards = cards.filter((c) => c.day === d);
      for (const cl of clusterDayCards(dayCards)) {
        if (cl.items.length === 1) {
          const card = cl.items[0];
          const rStart = card.start - minP + 2;
          const rSpan = Math.max(1, card.end - card.start + 1);
          parts.push(renderSpgCardHtml(card, `grid-column:${col};grid-row:${rStart} / span ${rSpan}`, false));
        } else {
          const cStart = cl.start - minP + 2;
          const cSpan = Math.max(1, cl.end - cl.start + 1);
          const inner = cl.placed
            .map(({ item, lane, rowStart, rowSpan }) => {
              const isDisjoint =
                typeof slotsAreDisjointWeeks === "function"
                  ? cl.items.some(
                      (other) =>
                        other !== item &&
                        item.start <= other.end &&
                        other.start <= item.end &&
                        slotsAreDisjointWeeks(item, other)
                    )
                  : false;
              return renderSpgCardHtml(
                item,
                `grid-column:${lane + 1};grid-row:${rowStart} / span ${rowSpan}`,
                isDisjoint
              );
            })
            .join("");
          parts.push(
            `<div class="spg-overlap-cell" style="grid-column:${col};grid-row:${cStart} / span ${cSpan};grid-template-columns:repeat(${cl.laneCount}, minmax(0, 1fr));grid-template-rows:repeat(${cSpan}, minmax(0, 1fr))">${inner}</div>`
          );
        }
      }
    }

    grid.innerHTML = parts.join("");
    renderSharePreviewDetail(decoded, compat);
  }

  function syncShareViewModeUi() {
    const mode = state.shareModal.viewMode === "list" ? "list" : "grid";
    const previewWrap = $("sharePreviewWrap");
    const listWrap = $("shareCourseListWrap");
    if (previewWrap) previewWrap.hidden = mode !== "grid";
    if (listWrap) listWrap.hidden = mode !== "list";
    document.querySelectorAll("#shareViewSwitch [data-share-view]").forEach((btn) => {
      const active = btn.dataset.shareView === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
  }

  function syncShareTampermonkeyCard(decoded) {
    const card = $("shareTmCard");
    const noLoginPill = $("shareTmNoLoginPill");
    const launchBtn = $("btnShareLaunchMybkTm");
    const copyBtn = $("btnShareCopyTmJson");
    const toggleAllBtn = $("btnShareToggleAllCourses");
    if (!card) return;

    const validCourses = (decoded?.courses || []).filter((c) =>
      /^[A-Z]{2}\d{4}$/.test(String(c?.code || "").trim().toUpperCase())
    );
    if (!decoded || !validCourses.length) {
      card.hidden = true;
      return;
    }

    syncTampermonkeyInstallBadge();
    const payload = buildTampermonkeyPayloadFromShare(decoded, state.shareModal.selectedCodes);
    const selectedCount = payload ? payload.targets.length : 0;
    const allSelected = selectedCount === validCourses.length;

    card.hidden = false;
    if (noLoginPill) noLoginPill.hidden = Boolean(state.hasWorkspace);
    if (launchBtn) {
      launchBtn.disabled = selectedCount === 0;
      launchBtn.textContent =
        selectedCount > 0 ? `Mở MyBK (${selectedCount} môn) ↗` : "Chọn ≥ 1 môn";
      launchBtn.title =
        selectedCount > 0
          ? `Mở MyBK ĐKMH và tự động tô sáng ${selectedCount} môn đã chọn (không cần đăng nhập)`
          : "Chọn ít nhất 1 môn để mở MyBK và tự tô sáng";
    }
    if (copyBtn) {
      copyBtn.disabled = selectedCount === 0;
    }
    if (toggleAllBtn) {
      toggleAllBtn.textContent = allSelected ? "Bỏ chọn hết" : "Chọn tất cả";
    }
  }

  function renderDecodedShareView(decoded) {
    const wrap = $("shareDecodedWrap");
    const summaryEl = $("shareDecodedSummary");
    const listEl = $("shareCourseList");
    const listCountEl = $("shareViewListCount");
    const blocksWrap = $("shareImportBlocksWrap");
    const blocksChk = $("shareImportBlocks");
    const blocksLbl = $("shareImportBlocksLabel");
    const friendActions = $("shareFriendMatchActions");
    const btnMatch = $("btnApplyFriendMatch");
    const btnPin = $("btnApplyFriendPin");
    if (!wrap || !decoded) return;

    const compat = classifySharedCourses(decoded);
    const toneByCode = new Map();
    decoded.courses.forEach((c, idx) => {
      toneByCode.set(c.code, idx);
    });

    const totalCredits = decoded.courses.reduce((acc, c) => acc + Number(c.credits || 0), 0);
    const dotPart = decoded.dotCode ? ` · ${escapeHtml(decoded.dotCode)}` : "";
    const metaRight = `${decoded.courses.length} môn · ${totalCredits} TC${decoded.blocks.length ? ` · +${decoded.blocks.length} khối` : ""}`;

    let pillsHtml = "";
    if (compat.hasWorkspace) {
      pillsHtml = `
        <div class="share-summary-pills">
          <span class="share-compat-pill is-exact num">🟢 ${compat.counts.exact} chung nhóm</span>
          <span class="share-compat-pill is-course num">🟡 ${compat.counts.course} cùng môn</span>
          <span class="share-compat-pill is-none num">⚪ ${compat.counts.none} không học được</span>
        </div>`;
    }

    if (summaryEl) {
      summaryEl.innerHTML = `
        <div class="share-summary-top">
          <span>${escapeHtml(decoded.label)}${dotPart}</span>
          <span class="share-summary-meta num">${escapeHtml(metaRight)}</span>
        </div>
        ${pillsHtml}`;
    }

    if (listCountEl) {
      listCountEl.textContent = String(decoded.courses.length);
    }

    if (listEl) {
      listEl.innerHTML = compat.items
        .map(({ course, status, reason }) => {
          const toneCls = getShareCourseToneClass(course.code, status, toneByCode);
          const isValidTmCode = /^[A-Z]{2}\d{4}$/.test(course.code);
          const isChecked = isValidTmCode && state.shareModal.selectedCodes.has(course.code);
          const slotStr = (course.slots || [])
            .map((s) => `${Number(s.day) === 8 ? "CN" : `T${s.day}`} (${s.start}–${s.end}${s.room ? ` · ${s.room}` : ""})`)
            .join(", ");
          const subLine = [
            course.code,
            course.group ? `Nhóm ${course.group}` : "",
            course.credits ? `${course.credits} TC` : "",
            slotStr || "Chưa có tiết cố định",
          ]
            .filter(Boolean)
            .join(" · ");
          let statusHtml = "";
          if (status === "exact") {
            statusHtml = `<span class="share-compat-pill is-exact" title="${escapeHtml(reason)}">🟢 Chung nhóm</span>`;
          } else if (status === "course") {
            statusHtml = `<span class="share-compat-pill is-course" title="${escapeHtml(reason)}">🟡 Cùng môn</span>`;
          } else if (status === "none") {
            statusHtml = `<span class="share-compat-pill is-none" title="${escapeHtml(reason)}">⚪ Không học được</span>`;
          }
          const checkHtml = isValidTmCode
            ? `<input type="checkbox" class="share-course-check" data-share-pick-code="${escapeHtml(course.code)}" ${isChecked ? "checked" : ""} aria-label="Chọn ${escapeHtml(course.code)} cho Tampermonkey">`
            : "";
          return `
            <div class="share-course-row${isValidTmCode && !isChecked ? " is-unchecked" : ""}" data-share-row-code="${escapeHtml(course.code)}">
              <label class="share-course-pick">
                ${checkHtml}
                <span class="share-course-dot ${toneCls}" aria-hidden="true"></span>
              </label>
              <div class="share-course-main">
                <span class="share-course-title">${escapeHtml(course.name)}</span>
                <span class="share-course-sub num">${escapeHtml(subLine)}</span>
              </div>
              ${statusHtml ? `<div class="share-course-status">${statusHtml}</div>` : ""}
            </div>`;
        })
        .join("");
    }

    renderSharePreviewGrid(decoded, compat, toneByCode);
    syncShareViewModeUi();
    syncShareTampermonkeyCard(decoded);

    if (blocksWrap && blocksChk && blocksLbl) {
      const bCount = decoded.blocks.length;
      blocksWrap.hidden = !compat.hasWorkspace || bCount === 0;
      blocksChk.checked = false; // Always default OFF for privacy/safety
      blocksLbl.textContent = `Nhập kèm ${bCount} khối lịch riêng từ mã này`;
    }

    const canApply = Boolean(compat.hasWorkspace && decoded.courses.length > 0);
    const eligibleCount = compat.counts.exact + compat.counts.course;
    if (friendActions) {
      friendActions.hidden = !compat.hasWorkspace;
    }
    if (btnMatch) {
      btnMatch.disabled = !canApply;
      btnMatch.title = canApply
        ? "Tối ưu xếp lịch gần giống bạn bè nhất (ưu tiên chung nhóm lớp)"
        : "Hãy quét MyBK hoặc mở ngành mẫu trước để ghép lịch";
    }
    if (btnPin) {
      btnPin.disabled = !canApply || eligibleCount === 0;
      btnPin.title = !canApply
        ? "Hãy quét MyBK hoặc mở ngành mẫu trước để ghim môn"
        : eligibleCount === 0
          ? "Không có môn hợp lệ nào để ghim vào lịch hiện tại"
          : `Ghim cứng tối đa ${eligibleCount} môn hợp lệ không trùng giờ`;
    }

    wrap.hidden = false;
  }

  async function runShareDecode() {
    const inp = $("inpShareCode");
    const errEl = $("shareDecodeError");
    const recoveryEl = $("shareDecodeRecovery");
    const wrap = $("shareDecodedWrap");
    if (!inp) return;
    const reqSeq = (state.shareModal.decodeSeq = (state.shareModal.decodeSeq || 0) + 1);
    if (errEl) {
      errEl.hidden = true;
      errEl.textContent = "";
    }
    if (recoveryEl) recoveryEl.hidden = true;
    try {
      const decoded = await decodeShareScheduleCode(inp.value);
      if (reqSeq !== state.shareModal.decodeSeq) return;
      const courses = Array.isArray(decoded.courses) ? decoded.courses : [];
      const slotlessCount = courses.filter(
        (c) => !Array.isArray(c?.slots) || c.slots.length === 0
      ).length;
      const hasGridItems =
        courses.some((c) => Array.isArray(c?.slots) && c.slots.length > 0) ||
        (Array.isArray(decoded.blocks) && decoded.blocks.length > 0);
      state.shareModal.decoded = decoded;
      state.shareModal.selectedCodes = new Set(
        courses
          .filter((c) => Array.isArray(c?.slots) && c.slots.length > 0)
          .map((c) => String(c?.code || "").trim().toUpperCase())
          .filter((code) => /^[A-Z]{2}\d{4}$/.test(code))
      );
      state.shareModal.focusedCode = "";
      state.shareModal.viewMode = hasGridItems ? "grid" : "list";
      state.shareModal.previewVisible = true;
      renderDecodedShareView(decoded);
      if (slotlessCount > 0) {
        showToast(
          `${slotlessCount} môn chưa có khung tiết cố định — xem hoặc chọn ở tab Danh sách.`,
          "info"
        );
      }
      sfx()?.playPop("in");
    } catch (err) {
      if (reqSeq !== state.shareModal.decodeSeq) return;
      state.shareModal.decoded = null;
      state.shareModal.selectedCodes = new Set();
      state.shareModal.focusedCode = "";
      if (wrap) wrap.hidden = true;
      const reason = String(err?.message || "Mã chia sẻ bị hỏng hoặc thiếu ký tự.").trim();
      if (errEl) {
        errEl.textContent = `${reason} Kiểm tra lại đoạn mã đã sao chép hoặc bấm "Xóa mã chia sẻ lỗi" để dọn ô nhập và đường dẫn.`;
        errEl.hidden = false;
      }
      if (recoveryEl) recoveryEl.hidden = false;
      sfx()?.playError();
    }
  }

  async function refreshShareExportCode() {
    const plan = getSelectedPlan();
    const emptyBox = $("shareExportEmpty");
    const exportBody = $("shareExportBody");
    if (!plan || !state.hasWorkspace) {
      if (emptyBox) emptyBox.hidden = false;
      if (exportBody) exportBody.hidden = true;
      return;
    }
    if (emptyBox) emptyBox.hidden = true;
    if (exportBody) exportBody.hidden = false;

    const allBlocks = state.customBlocks || [];
    const customBlocks = allBlocks.filter((b) => b && b.kind !== "busy");
    const busyBlocks = allBlocks.filter((b) => b && b.kind === "busy");

    const chkCustom = $("shareIncludeCustom");
    const chkBusy = $("shareIncludeBusy");
    if ($("shareCustomCount")) $("shareCustomCount").textContent = String(customBlocks.length);
    if ($("shareBusyCount")) $("shareBusyCount").textContent = String(busyBlocks.length);
    if (chkCustom) {
      chkCustom.disabled = customBlocks.length === 0;
      if (customBlocks.length === 0) chkCustom.checked = false;
    }
    if (chkBusy) {
      chkBusy.disabled = busyBlocks.length === 0;
      if (busyBlocks.length === 0) chkBusy.checked = false;
    }

    const includeCustom = Boolean(chkCustom?.checked && customBlocks.length > 0);
    const includeBusy = Boolean(chkBusy?.checked && busyBlocks.length > 0);

    const res = await encodeShareScheduleCode(plan, { includeCustom, includeBusy });
    state.shareModal.lastRawCode = res.code;

    const dotCode = String(
      state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || state.activeTerm || ""
    ).trim();
    if ($("sharePlanSummary")) {
      const varIdx = Number(plan.variant_index || 1);
      const varTotal = Math.max(1, Number(plan.variant_total || plan.variant_count || 1));
      const varSuffix = varIdx > 1 && varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
      const parts = [
        `Phương án #${Number(plan.rank || 1)}${varSuffix}`,
        `${Number(plan.total_credits || 0)} TC`,
        `${res.courseCount} môn`,
        dotCode,
      ].filter(Boolean);
      $("sharePlanSummary").textContent = parts.join(" · ");
    }

    const privacyEl = $("sharePrivacyBadge");
    if (privacyEl) {
      if (res.blockCount > 0) {
        privacyEl.className = "share-privacy-pill is-shared-private";
        privacyEl.textContent = `Đang kèm ${res.blockCount} khối riêng tư trong mã`;
      } else {
        privacyEl.className = "share-privacy-pill is-private";
        privacyEl.textContent = "Không kèm lịch riêng & thông tin cá nhân";
      }
    }

    if ($("shareCodeOutput")) {
      $("shareCodeOutput").value = res.code;
    }
    if ($("shareCodeMeta")) {
      $("shareCodeMeta").textContent = `${res.code.length} ký tự`;
    }
  }

  function setShareModalTab(tab) {
    const nextTab = tab === "import" ? "import" : "export";
    state.shareModal.tab = nextTab;
    const isExport = nextTab === "export";
    $("shareTabBtnExport")?.classList.toggle("is-active", isExport);
    $("shareTabBtnExport")?.setAttribute("aria-selected", String(isExport));
    $("shareTabBtnImport")?.classList.toggle("is-active", !isExport);
    $("shareTabBtnImport")?.setAttribute("aria-selected", String(!isExport));
    if ($("shareTabExport")) $("shareTabExport").hidden = !isExport;
    if ($("shareTabImport")) $("shareTabImport").hidden = isExport;
    if (isExport) {
      refreshShareExportCode();
    }
  }

  function openShareModal(initialTab = "export", { prefillCode = "", autoDecode = false, fromHash = false, triggerEl = null } = {}) {
    const modal = $("shareScheduleModal");
    if (!modal) return;
    state.shareModal.openedFromHash = Boolean(fromHash);
    // Privacy default: ALWAYS reset opt-in toggles to OFF every time modal opens!
    if ($("shareIncludeCustom")) $("shareIncludeCustom").checked = false;
    if ($("shareIncludeBusy")) $("shareIncludeBusy").checked = false;

    const targetTab = initialTab === "import" || !state.hasWorkspace ? "import" : "export";
    setShareModalTab(targetTab);

    if (prefillCode && $("inpShareCode")) {
      $("inpShareCode").value = prefillCode;
    }
    if ($("shareDecodeError")) {
      $("shareDecodeError").hidden = true;
      $("shareDecodeError").textContent = "";
    }
    if ($("shareDecodeRecovery")) {
      $("shareDecodeRecovery").hidden = true;
    }

    const focusTarget = targetTab === "import" ? $("inpShareCode") : $("btnCopyShareCode");
    syncTampermonkeyInstallBadge();
    openModal(modal, triggerEl, focusTarget);

    if (autoDecode && prefillCode) {
      runShareDecode();
    } else if (state.shareModal.decoded) {
      renderDecodedShareView(state.shareModal.decoded);
    }
  }

  function mergeDecodedBlocksOptIn(decoded) {
    if (!$("shareImportBlocks")?.checked || !decoded?.blocks?.length) return 0;
    const existingKeys = new Set(
      (state.customBlocks || []).map(
        (b) => `${Number(b.day)}:${Number(b.start_period)}:${Number(b.end_period)}:${String(b.title || "").trim().toLowerCase()}`
      )
    );
    let added = 0;
    for (const raw of decoded.blocks) {
      const key = `${Number(raw.day)}:${Number(raw.start_period)}:${Number(raw.end_period)}:${String(raw.title || "").trim().toLowerCase()}`;
      if (existingKeys.has(key)) continue;
      const sanitized = sanitizeCustomBlock({
        ...raw,
        id: generateCustomBlockId(),
        note: "",
        include_in_calendar: raw.kind !== "busy",
      });
      if (!sanitized) continue;
      state.customBlocks.push(sanitized);
      existingKeys.add(key);
      added += 1;
      if (state.customBlocks.length >= 60) break;
    }
    if (added > 0) saveCustomBlocks();
    return added;
  }

  function slotsOverlapRanges(slotsA, slotsB) {
    const shareWeek = (a, b) => {
      if (typeof slotsShareWeekJs === "function") return slotsShareWeekJs(a, b);
      const extract = (obj) => {
        const raw = Array.isArray(obj?.week_list)
          ? obj.week_list
          : Array.isArray(obj?.weeks)
            ? obj.weeks
            : [];
        return raw.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53);
      };
      const wa = extract(a);
      const wb = extract(b);
      if (!wa.length || !wb.length) return true;
      const setB = new Set(wb);
      return wa.some((w) => setB.has(w));
    };
    for (const a of slotsA || []) {
      for (const b of slotsB || []) {
        if (
          Number(a.day) === Number(b.day) &&
          Number(a.start) <= Number(b.end) &&
          Number(a.end) >= Number(b.start) &&
          shareWeek(a, b)
        ) {
          return true;
        }
      }
    }
    return false;
  }

  function applyFriendMatchFromDecoded() {
    const decoded = state.shareModal.decoded;
    if (!decoded || !state.hasWorkspace || !decoded.courses.length) return;

    state.friendTargets = decoded.courses.slice(0, 25).map((c) => ({
      code: c.code,
      group: c.group || "",
    }));
    state.friendMatchMode = "balanced";
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    const blocksAdded = mergeDecodedBlocksOptIn(decoded);
    clearShareHashFromUrl();
    state.shareModal.openedFromHash = false;
    closeModal($("shareScheduleModal"), false);
    resetVariantState();
    renderFriendMatchBar(getSelectedPlan());
    sfx()?.playSuccess();
    const blkMsg = blocksAdded > 0 ? ` (+${blocksAdded} khối lịch riêng)` : "";
    showToast(`Đã bật ghép lịch bạn bè (${state.friendTargets.length} môn${blkMsg}) — đang tìm phương án khớp nhất!`);
    runSolve();
  }

  function applyFriendPinFromDecoded() {
    const decoded = state.shareModal.decoded;
    if (!decoded || !state.hasWorkspace || !decoded.courses.length) return;
    const compat = classifySharedCourses(decoded);

    const occupiedByCode = new Map();
    // Track existing locked groups by course code so friend's section for the same course
    // replaces our own old lock instead of self-clashing (and frees old slots for later courses).
    for (const [rawCode, grp] of Object.entries(state.lockedGroups || {})) {
      const normCode = String(rawCode || "").trim().toUpperCase();
      if (!normCode) continue;
      const secs = state.result?.course_sections?.[normCode] || state.result?.course_sections?.[rawCode] || [];
      const found = secs.find((s) => normalizeGroupKey(s?.group) === normalizeGroupKey(grp));
      if (Array.isArray(found?.slots) && found.slots.length) {
        occupiedByCode.set(normCode, found.slots);
      }
    }

    const ordered = [
      ...compat.items.filter((i) => i.status === "exact"),
      ...compat.items.filter((i) => i.status === "course"),
    ];

    let pinnedExact = 0;
    let pinnedCourse = 0;
    let skippedClash = 0;
    const touchedFriendCodes = [];

    for (const item of ordered) {
      const code = String(item.course.code || "").trim().toUpperCase();
      if (!code) continue;
      if (item.status === "exact" && item.matchedSection) {
        const secSlots = Array.isArray(item.matchedSection.slots) ? item.matchedSection.slots : [];
        const otherOccupied = [];
        for (const [occCode, slots] of occupiedByCode.entries()) {
          if (occCode !== code) otherOccupied.push(...slots);
        }
        if (slotsOverlapRanges(secSlots, otherOccupied)) {
          skippedClash += 1;
          continue;
        }
        state.lockedGroups[code] = item.matchedSection.group;
        state.excludedCodes.delete(code);
        if (!item.isD1) state.pinnedCodes.add(code);
        occupiedByCode.set(code, secSlots);
        touchedFriendCodes.push(code);
        pinnedExact += 1;
      } else if (item.status === "course") {
        state.excludedCodes.delete(code);
        if (!item.isD1) {
          state.pinnedCodes.add(code);
          touchedFriendCodes.push(code);
          pinnedCourse += 1;
        }
      }
    }

    const blocksAdded = mergeDecodedBlocksOptIn(decoded);
    if (touchedFriendCodes.length > 0 || blocksAdded > 0) {
      captureEditStabilityAnchor({ excludeCodes: touchedFriendCodes });
    }
    clearShareHashFromUrl();
    state.shareModal.openedFromHash = false;
    closeModal($("shareScheduleModal"), false);
    resetVariantState();
    renderPinChips();
    sfx()?.playSuccess();

    const parts = [];
    if (pinnedExact) parts.push(`${pinnedExact} môn chung nhóm`);
    if (pinnedCourse) parts.push(`${pinnedCourse} môn cùng mã`);
    if (skippedClash) parts.push(`bỏ qua ${skippedClash} môn trùng giờ`);
    if (blocksAdded) parts.push(`+${blocksAdded} khối`);
    showToast(
      parts.length
        ? `Đã ghim ${parts.join(", ")} — đang xếp lại lịch!`
        : "Không có môn hợp lệ nào mới được ghim."
    );
    runSolve();
  }

  // Share Modal & Friend-Match Event Bindings
  $("btnShareSchedule")?.addEventListener("click", (e) => {
    openShareModal("export", { triggerEl: e.currentTarget });
  });

  $("btnShareScheduleMobile")?.addEventListener("click", (e) => {
    openShareModal("export", { triggerEl: e.currentTarget });
  });

  $("btnOpenShareFromAuth")?.addEventListener("click", (e) => {
    openShareModal("import", { triggerEl: e.currentTarget });
  });

  $("btnCloseShareModal")?.addEventListener("click", () => {
    closeModal($("shareScheduleModal"), true);
  });

  $("shareScheduleModal")?.addEventListener("click", (e) => {
    if (e.target === $("shareScheduleModal")) {
      closeModal($("shareScheduleModal"), true);
    }
  });

  $("shareTabBtnExport")?.addEventListener("click", () => setShareModalTab("export"));
  $("shareTabBtnImport")?.addEventListener("click", () => setShareModalTab("import"));
  $("btnShareGoImport")?.addEventListener("click", () => setShareModalTab("import"));

  $("shareIncludeCustom")?.addEventListener("change", () => refreshShareExportCode());
  $("shareIncludeBusy")?.addEventListener("change", () => refreshShareExportCode());

  $("shareCodeOutput")?.addEventListener("click", (e) => {
    e.currentTarget.select();
  });

  $("btnCopyShareCode")?.addEventListener("click", async () => {
    const code = String($("shareCodeOutput")?.value || state.shareModal.lastRawCode || "").trim();
    if (!code) return;
    const ok = await copyTextToClipboard(code);
    if (ok) {
      sfx()?.playSuccess();
      showToast("Đã copy mã chia sẻ lịch!");
    } else {
      showToast("Không thể copy tự động — hãy chọn và nhấn Ctrl+C.", "warn");
    }
  });

  $("btnCopyShareLink")?.addEventListener("click", async () => {
    const code = String($("shareCodeOutput")?.value || state.shareModal.lastRawCode || "").trim();
    if (!code) return;
    const link = `${window.location.origin}${window.location.pathname}#share=${code}`;
    const ok = await copyTextToClipboard(link);
    if (ok) {
      sfx()?.playSuccess();
      showToast("Đã copy link chia sẻ (#share=...)!");
    } else {
      showToast("Không thể copy link tự động — hãy copy mã lịch.", "warn");
    }
  });

  $("btnDecodeShareCode")?.addEventListener("click", () => runShareDecode());
  $("btnClearCorruptShare")?.addEventListener("click", () => {
    clearShareHashFromUrl();
    if ($("inpShareCode")) $("inpShareCode").value = "";
    state.shareModal.decoded = null;
    state.shareModal.selectedCodes = new Set();
    state.shareModal.focusedCode = "";
    state.shareModal.openedFromHash = false;
    if ($("shareDecodeError")) {
      $("shareDecodeError").hidden = true;
      $("shareDecodeError").textContent = "";
    }
    if ($("shareDecodeRecovery")) $("shareDecodeRecovery").hidden = true;
    if ($("shareDecodedWrap")) $("shareDecodedWrap").hidden = true;
    $("inpShareCode")?.focus();
    sfx()?.playPop("out");
    showToast("Đã xóa mã chia sẻ lỗi khỏi ô nhập và đường dẫn.");
    announceStatus("Đã xóa mã chia sẻ lỗi khỏi ô nhập và đường dẫn.");
  });
  $("inpShareCode")?.addEventListener("paste", () => {
    setTimeout(() => runShareDecode(), 0);
  });

  function toggleShareCourseSelection(code) {
    const normCode = String(code || "").trim().toUpperCase();
    const decoded = state.shareModal.decoded;
    if (!decoded || !/^[A-Z]{2}\d{4}$/.test(normCode)) return;
    if (state.shareModal.selectedCodes.has(normCode)) {
      state.shareModal.selectedCodes.delete(normCode);
    } else {
      state.shareModal.selectedCodes.add(normCode);
    }
    renderDecodedShareView(decoded);
  }

  $("shareViewSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-share-view]");
    if (!btn) return;
    const nextView = btn.dataset.shareView === "list" ? "list" : "grid";
    if (state.shareModal.viewMode === nextView) return;
    state.shareModal.viewMode = nextView;
    state.shareModal.previewVisible = nextView === "grid";
    syncShareViewModeUi();
    sfx()?.playTap();
  });

  $("sharePreviewGrid")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-share-card-code]");
    if (!card || !state.shareModal.decoded) return;
    const code = String(card.dataset.shareCardCode || "").trim().toUpperCase();
    if (!code) return;
    state.shareModal.focusedCode = state.shareModal.focusedCode === code ? "" : code;
    renderDecodedShareView(state.shareModal.decoded);
    sfx()?.playTap();
  });

  $("sharePreviewDetail")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-share-toggle-code]");
    if (!btn) return;
    toggleShareCourseSelection(btn.dataset.shareToggleCode);
    sfx()?.playTap();
  });

  $("shareCourseList")?.addEventListener("change", (e) => {
    const chk = e.target.closest("[data-share-pick-code]");
    if (!chk || !state.shareModal.decoded) return;
    const code = String(chk.dataset.sharePickCode || "").trim().toUpperCase();
    if (!code) return;
    if (chk.checked) {
      state.shareModal.selectedCodes.add(code);
    } else {
      state.shareModal.selectedCodes.delete(code);
    }
    renderDecodedShareView(state.shareModal.decoded);
    sfx()?.playTap();
  });

  $("btnShareToggleAllCourses")?.addEventListener("click", () => {
    const decoded = state.shareModal.decoded;
    if (!decoded) return;
    const validCodes = (decoded.courses || [])
      .map((c) => String(c?.code || "").trim().toUpperCase())
      .filter((code) => /^[A-Z]{2}\d{4}$/.test(code));
    const allSelected = validCodes.length > 0 && validCodes.every((c) => state.shareModal.selectedCodes.has(c));
    state.shareModal.selectedCodes = allSelected ? new Set() : new Set(validCodes);
    renderDecodedShareView(decoded);
    sfx()?.playTap();
  });

  $("btnShareLaunchMybkTm")?.addEventListener("click", () => {
    const decoded = state.shareModal.decoded;
    const payload = buildTampermonkeyPayloadFromShare(decoded, state.shareModal.selectedCodes);
    if (!payload || !payload.targets.length) {
      showToast("Hãy chọn ít nhất 1 môn hợp lệ để gửi sang Tampermonkey.", "error");
      return;
    }
    pushPayloadToTampermonkey(payload);
    const hashB64 = encodePayloadToBase64Url(payload);
    const targetUrl = hashB64 ? `${MYBK_DKMH_URL}#bkplan=${hashB64}` : MYBK_DKMH_URL;
    window.open(targetUrl, "_blank", "noopener,noreferrer");
    sfx()?.playSuccess();
    const installedVer = detectInstalledTampermonkeyVersion();
    showToast(
      installedVer
        ? `Đã đẩy ${payload.targets.length} môn từ mã chia sẻ sang Tampermonkey & mở MyBK ĐKMH!`
        : `Đã mở MyBK ĐKMH kèm cấu hình ${payload.targets.length} môn — bấm "Cài trợ lý" để tự tô sáng!`
    );
  });

  $("btnShareCopyTmJson")?.addEventListener("click", async () => {
    const decoded = state.shareModal.decoded;
    const payload = buildTampermonkeyPayloadFromShare(decoded, state.shareModal.selectedCodes);
    if (!payload || !payload.targets.length) {
      showToast("Hãy chọn ít nhất 1 môn hợp lệ để copy cấu hình Tampermonkey.", "error");
      return;
    }
    const jsonText = JSON.stringify(payload, null, 2);
    const copied = await copyTextToClipboard(jsonText);
    if (copied) {
      sfx()?.playPop("in");
      showToast(
        `Đã copy JSON cấu hình Tampermonkey (${payload.targets.length} môn) — dán vào hộp BK Plan trên MyBK ĐKMH.`
      );
    } else {
      showToast("Trình duyệt chặn tự động copy — hãy cấp quyền clipboard rồi thử lại.", "error");
    }
  });

  $("btnShareInstallTmExt")?.addEventListener("click", handleInstallTmExtensionClick);
  $("btnShareInstallTmScript")?.addEventListener("click", handleInstallTmClick);
  $("btnShareDownloadTmScript")?.addEventListener("click", () => {
    sfx()?.playSuccess();
    showToast("Đang tải bkplan-dkmh-highlighter.user.js (chỉ đọc 100%)");
  });

  $("btnApplyFriendMatch")?.addEventListener("click", () => applyFriendMatchFromDecoded());
  $("btnApplyFriendPin")?.addEventListener("click", () => applyFriendPinFromDecoded());

  $("friendMatchModeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-fm-mode]");
    if (!btn) return;
    const nextMode = btn.dataset.fmMode;
    if (!["important_first", "balanced", "max_match"].includes(nextMode)) return;
    if (state.friendMatchMode === nextMode) return;
    state.friendMatchMode = nextMode;
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    renderFriendMatchBar(getSelectedPlan());
    resetVariantState();
    sfx()?.playTap();
    runSolve();
  });

  $("btnFriendMatchChange")?.addEventListener("click", (e) => {
    openShareModal("import", { triggerEl: e.currentTarget });
  });

  $("btnFriendMatchClear")?.addEventListener("click", () => {
    state.friendTargets = [];
    state.friendMatchMode = "off";
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    renderFriendMatchBar(null);
    resetVariantState();
    sfx()?.playPop("out");
    showToast("Đã tắt chế độ ghép lịch bạn bè — đang xếp lại lịch gốc.");
    runSolve();
  });

  /* ==========================================================================
     Features #1 (Backup Seat-Loss), #2 (Hot-Seat), #4 (Compare),
     #5 (Critical Path Roadmap), #6 (2x Retina PNG Wallpaper Exporter)
     ========================================================================== */

  function extractPlanCourseGroupsList(plan) {
    if (!plan) return [];
    const byCode = new Map();
    for (const items of Object.values(plan.day_schedule || {})) {
      for (const it of items || []) {
        const code = String(it?.code || "").trim().toUpperCase();
        const grp = String(it?.group || "").trim().toUpperCase();
        if (code && !byCode.has(code)) {
          byCode.set(code, { code, group: grp, name: String(it?.name || code).trim() });
        }
      }
    }
    for (const st of plan.steps || []) {
      if (st?.action === "HỦY MÔN Đ1") continue;
      const code = String(st?.code || "").trim().toUpperCase();
      const grp = String(st?.to_group || st?.from_group || "").trim().toUpperCase();
      if (code && !byCode.has(code)) {
        byCode.set(code, { code, group: grp, name: String(st?.name || code).trim() });
      }
    }
    return Array.from(byCode.values());
  }

  function captureEditStabilityAnchor({ excludeCodes = [] } = {}) {
    // Preserve active Seat-Loss Backup mode anchor when blockedSections is active.
    if ((state.blockedSections || []).length > 0) {
      state.anchorMode = "backup";
      return;
    }
    const skip = new Set(
      (excludeCodes || []).map((c) => String(c || "").trim().toUpperCase()).filter(Boolean)
    );
    const curPlan = getSelectedPlan();
    if (!curPlan) {
      if (
        state.anchorMode === "edit" &&
        Array.isArray(state.anchorPlanCourses) &&
        state.anchorPlanCourses.length
      ) {
        state.anchorPlanCourses = state.anchorPlanCourses.filter(
          (a) => a?.code && !skip.has(a.code) && !state.excludedCodes.has(a.code)
        );
        if (!state.anchorPlanCourses.length) {
          state.anchorMode = "none";
        }
        state.selectedRank = 1;
      }
      return;
    }
    const list = extractPlanCourseGroupsList(curPlan)
      .filter((x) => x.code && !skip.has(x.code) && !state.excludedCodes.has(x.code))
      .slice(0, 25)
      .map((x) => ({ code: x.code, group: x.group }));
    if (list.length > 0) {
      state.anchorPlanCourses = list;
      state.anchorMode = "edit";
      state.selectedRank = 1;
    } else {
      clearEditStabilityAnchor();
    }
  }

  function clearEditStabilityAnchor() {
    if ((state.blockedSections || []).length > 0) {
      state.anchorMode = "backup";
      return;
    }
    state.anchorPlanCourses = [];
    state.anchorMode = "none";
  }

  function renderEditStabilityBar(plan) {
    const bar = $("editStabilityBar");
    if (!bar) return;
    const isBackup = (state.blockedSections || []).length > 0;
    const resolvedMode = String(state.result?.anchor_mode || state.anchorMode || "none");
    const ad = plan?.anchor_diff;
    const anchorTotal = Number(ad?.anchor_total || 0);
    const show = !isBackup && resolvedMode === "edit" && Boolean(ad) && anchorTotal > 0;
    bar.hidden = !show;
    if (!show) return;

    const keptExact = Number(ad.kept_exact_groups ?? ad.anchor_matched ?? 0);
    const swaps = Array.isArray(ad.swapped_groups) ? ad.swapped_groups : [];
    const swapCount = Number(ad.section_diff_count ?? swaps.length ?? 0);
    const dropped = Array.isArray(ad.dropped_courses) ? ad.dropped_courses : [];
    const addedReq = Array.isArray(ad.added_requested_courses) ? ad.added_requested_courses : [];

    bar.classList.toggle("is-shifted", swapCount > 0 && dropped.length === 0);
    bar.classList.toggle("is-warn", dropped.length > 0);

    const pillEl = $("editStabilityPill");
    if (pillEl) {
      pillEl.classList.remove("pill-emerald", "pill-blue", "pill-amber");
      if (dropped.length > 0) {
        pillEl.classList.add("pill-amber");
        pillEl.textContent = `Giữ nguyên ${keptExact}/${anchorTotal} môn · Đổi ${swapCount} · Rời ${dropped.length}`;
      } else if (swapCount > 0) {
        pillEl.classList.add(swapCount <= 1 ? "pill-blue" : "pill-amber");
        pillEl.textContent = `Giữ nguyên ${keptExact}/${anchorTotal} môn · Đổi ${swapCount} môn`;
      } else {
        pillEl.classList.add("pill-emerald");
        pillEl.textContent = `Giữ nguyên ${keptExact}/${anchorTotal} môn · Đổi 0 môn`;
      }
    }

    const detailEl = $("editStabilityDetail");
    if (detailEl) {
      const detailParts = [];
      if (swaps.length > 0) {
        const swapText = swaps
          .slice(0, 2)
          .map((s) => `${s.code}: ${s.from_group}→${s.to_group}`)
          .join(", ");
        detailParts.push(swaps.length > 2 ? `${swapText} +${swaps.length - 2}` : swapText);
      } else if (addedReq.length > 0) {
        detailParts.push(`+${addedReq.slice(0, 2).join(", ")}`);
      }
      if (detailParts.length > 0) {
        detailEl.textContent = detailParts.join(" · ");
        detailEl.hidden = false;
      } else {
        detailEl.textContent = "";
        detailEl.hidden = true;
      }
    }
  }

  function triggerSeatLossBackup(code, group, name = "") {
    const codeUp = String(code || "").trim().toUpperCase();
    const grpUp = String(group || "").trim().toUpperCase();
    if (!codeUp || !grpUp) return;

    const curPlan = getSelectedPlan();
    if (
      ((state.blockedSections || []).length === 0 ||
        !state.anchorPlanCourses ||
        state.anchorPlanCourses.length === 0) &&
      curPlan
    ) {
      state.anchorPlanCourses = extractPlanCourseGroupsList(curPlan)
        .slice(0, 25)
        .map((x) => ({ code: x.code, group: x.group }));
    }
    state.anchorMode = "backup";
    state.selectedRank = 1;

    // Protect already checked-off steps from live DKMH checklist!
    if (curPlan) {
      const checksMap = readStepChecks(curPlan);
      const ordered = getOrderedPlanSteps(curPlan);
      let protectedCount = 0;
      for (const item of ordered) {
        if (!item.actionKey || !checksMap[item.actionKey]) continue;
        const st = item.st;
        if (!st || st.action === "HỦY MÔN Đ1") continue;
        const stCode = String(st.code || "").trim().toUpperCase();
        const stGrp = String(st.to_group || st.from_group || "").trim();
        if (!stCode || !stGrp) continue;
        if (stCode === codeUp && normalizeGroupKey(stGrp) === normalizeGroupKey(grpUp)) continue;
        state.lockedGroups[stCode] = stGrp;
        state.excludedCodes.delete(stCode);
        if (!isKnownD1CourseCode(stCode)) state.pinnedCodes.add(stCode);
        protectedCount += 1;
      }
      if (protectedCount > 0) {
        renderPinChips();
      }
    }

    // Clear stale lock on the newly blocked section so solver can pick another group/substitute
    if (
      state.lockedGroups[codeUp] &&
      normalizeGroupKey(state.lockedGroups[codeUp]) === normalizeGroupKey(grpUp)
    ) {
      delete state.lockedGroups[codeUp];
    }

    const blkKey = `${codeUp}::${normalizeGroupKey(grpUp)}`;
    const already = (state.blockedSections || []).some(
      (b) => `${b.code}::${normalizeGroupKey(b.group)}` === blkKey
    );
    if (!already) {
      state.blockedSections.push({
        code: codeUp,
        group: grpUp,
        name: String(name || codeUp).trim(),
      });
    }

    closeCoursePopover();
    resetVariantState();
    renderPinChips();
    renderBackupModeBar(curPlan);
    renderEditStabilityBar(null);
    sfx()?.playPop("in");
    showToast(
      `Đã né ${codeUp} (${grpUp}) hết chỗ — đang tìm Phương án B ít xáo trộn nhất!`
    );
    runSolve();
  }

  function renderBackupModeBar(plan) {
    const bar = $("backupModeBar");
    if (!bar) return;
    const blocked = state.blockedSections || [];
    bar.hidden = blocked.length === 0;
    if (!blocked.length) return;

    const chipsEl = $("backupModeChips");
    if (chipsEl) {
      chipsEl.innerHTML = blocked
        .map(
          (b, idx) =>
            `<button type="button" class="bmb-chip mono" data-unblock-idx="${idx}" title="Bỏ chặn ${escapeHtml(b.name || b.code)} (${escapeHtml(b.group)})">${escapeHtml(b.code)} ${escapeHtml(b.group)} ×</button>`
        )
        .join("");
    }

    const pillEl = $("backupDiffPill");
    if (pillEl) {
      const ad = plan?.anchor_diff;
      if (ad && Number(ad.anchor_total || 0) > 0) {
        const parts = [`Giữ ${Number(ad.kept_courses || 0)}/${Number(ad.anchor_total || 0)} môn`];
        const swaps = Array.isArray(ad.swapped_groups) ? ad.swapped_groups.length : 0;
        const repls = Array.isArray(ad.replaced_courses) ? ad.replaced_courses.length : 0;
        if (swaps > 0) parts.push(`đổi ${swaps} nhóm`);
        if (repls > 0) parts.push(`+${repls} môn thay`);
        if (swaps === 0 && repls === 0 && Number(ad.diff_count || 0) === 0) {
          parts.push("không xáo trộn");
        }
        pillEl.textContent = parts.join(" · ");
      } else {
        pillEl.textContent = `Đang né ${blocked.length} nhóm hết chỗ`;
      }
    }
  }

  function getCourseTransitiveUnlockInfo(code, curPlan = null) {
    const codeUp = String(code || "").trim().toUpperCase();
    if (!codeUp) return { count: 0, codes: [], depth: 0 };
    const sources = [
      ...(state.result?.curriculum_health?.bottlenecks || []),
      ...(state.result?.candidates || []),
      ...(state.result?.d1_courses || []),
      ...(curPlan?.added_courses || []),
    ];
    for (const src of sources) {
      if (String(src?.code || "").trim().toUpperCase() !== codeUp) continue;
      const transCodes = Array.isArray(src.transitive_unlocks_tq_codes)
        ? src.transitive_unlocks_tq_codes
        : Array.isArray(src.unlocks_tq_codes)
          ? src.unlocks_tq_codes
          : Array.isArray(src.unlocks_codes)
            ? src.unlocks_codes
            : [];
      const count = Number(src.transitive_unlocks_tq_count ?? transCodes.length ?? 0);
      const depth = Number(src.chain_depth ?? (count > 0 ? 1 : 0));
      if (count > 0) {
        return { count, codes: transCodes, depth };
      }
    }
    return { count: 0, codes: [], depth: 0 };
  }

  let roadmapExpandedCat = null;
  const roadmapSatCache = new Map();
  const roadmapSatInFlight = new Set();

  function getRoadmapFilterSignature() {
    try {
      const flt = readFilterFromControls();
      return JSON.stringify({
        min: flt.min_credits,
        max: flt.max_credits,
        pre: flt.allowed_prefixes,
        pin: [...state.pinnedCodes].sort(),
        exc: [...state.excludedCodes].sort(),
        d1: flt.allow_d1_edits,
        md1: flt.max_d1_edits,
        ef: flt.exclude_full,
        w: flt.max_workload,
        g: flt.min_gap_periods,
        sd: flt.forbid_same_day_switch,
        zcm: flt.zero_credit_mode,
        zcb: [...(flt.zero_credit_buckets || [])].sort(),
      });
    } catch {
      return `${[...state.pinnedCodes].sort().join(",")}|${[...state.excludedCodes].sort().join(",")}`;
    }
  }

  function renderRoadmapBlockDetailHtml(blk, satSig) {
    const courses = Array.isArray(blk.courses) ? blk.courses : [];
    const gradedMap = new Map();
    for (const gc of state.result?.gpa_summary?.graded_courses || []) {
      const cu = String(gc?.code || "").trim().toUpperCase();
      if (cu) gradedMap.set(cu, gc);
    }
    const excludedMap = new Map();
    for (const ex of state.result?.excluded || []) {
      const cu = String(ex?.code || "").trim().toUpperCase();
      if (cu && !excludedMap.has(cu)) excludedMap.set(cu, ex);
    }

    const earnedList = courses.filter((c) => c.status === "earned");
    const activeList = courses.filter((c) => c.status === "active" || c.status === "planned");
    const eligibleList = courses.filter((c) => c.status === "eligible");
    const lockedList = courses.filter((c) => c.status === "locked");

    const earnedTc = Number(blk.earned || 0);
    const activeTc = Number(blk.active || 0) + Number(blk.planned || 0);
    const reqTc = Number(blk.required || 0);
    const remTc = Math.max(0, reqTc - earnedTc - activeTc);
    const cat = String(blk.category || "");

    const earnedHtml = earnedList.length
      ? earnedList
          .map((c) => {
            const g = gradedMap.get(c.code);
            const gText = g?.letter
              ? `${g.letter}${g.score != null && Number.isFinite(Number(g.score)) ? ` · ${Number(g.score).toFixed(1)}` : ""}`
              : "✓ Đạt";
            return `
              <div class="rm-detail-chip is-earned">
                <span class="rm-detail-code mono">${escapeHtml(c.code)}</span>
                <span class="rm-detail-name">${escapeHtml(c.name)}</span>
                <span class="rm-detail-meta num">${c.credits} TC</span>
                <span class="pill pill-emerald rm-detail-grade num">${escapeHtml(gText)}</span>
              </div>`;
          })
          .join("")
      : `<div class="rm-detail-empty">Chưa có môn hoàn thành trong khối này.</div>`;

    const activeHtml = activeList.length
      ? activeList
          .map((c) => {
            const tag = c.status === "planned" ? "Dự kiến trong lịch" : "Đang học kì này";
            return `
              <div class="rm-detail-chip is-active">
                <span class="rm-detail-code mono">${escapeHtml(c.code)}</span>
                <span class="rm-detail-name">${escapeHtml(c.name)}</span>
                <span class="rm-detail-meta num">${c.credits} TC</span>
                <span class="pill rm-pill-active rm-legend-pill"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>${tag}</span>
              </div>`;
          })
          .join("")
      : "";

    const satCacheKey = `${satSig}::${cat}`;
    const satMap = roadmapSatCache.get(satCacheKey) || null;
    const isCheckingSat = roadmapSatInFlight.has(satCacheKey);

    const eligibleHtml = eligibleList.length
      ? eligibleList
          .map((c) => {
            const code = c.code;
            const isPinned = state.pinnedCodes.has(code);
            const sat = satMap ? satMap[code] : null;
            let satBadgeHtml = isCheckingSat
              ? `<span class="pill pill-neutral rm-sat-pill is-loading">Đang kiểm tra SAT...</span>`
              : `<span class="pill pill-neutral rm-sat-pill">Mở lớp kỳ này</span>`;
            let actionBtnHtml = `<button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-xs" data-roadmap-block-add="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "+ Thêm vào lịch"}</button>`;
            let schedPreviewHtml = "";

            if (sat) {
              if (sat.feasible && !sat.needs_cap_raise) {
                satBadgeHtml = `<span class="pill pill-emerald rm-sat-pill">✓ SAT thỏa</span>`;
                if (sat.group || sat.schedule) {
                  schedPreviewHtml = `<span class="rm-sat-sched num">${escapeHtml([sat.group, sat.schedule].filter(Boolean).join(" · "))}</span>`;
                }
                actionBtnHtml = `<button type="button" class="btn ${isPinned ? "btn-secondary" : "btn-primary"} btn-xs" data-roadmap-block-add="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "+ Thêm vào lịch"}</button>`;
              } else if (sat.feasible && sat.needs_cap_raise) {
                const needCap = Number(sat.needed_max_credits || 21);
                satBadgeHtml = `<span class="pill pill-amber rm-sat-pill num">⚡ SAT thỏa nếu nới trần ${needCap} TC</span>`;
                if (sat.group || sat.schedule) {
                  schedPreviewHtml = `<span class="rm-sat-sched num">${escapeHtml([sat.group, sat.schedule].filter(Boolean).join(" · "))}</span>`;
                }
                actionBtnHtml = `<button type="button" class="btn btn-secondary btn-xs" data-roadmap-block-add="${escapeHtml(code)}" data-roadmap-raise-cap="${needCap}">${isPinned ? "★ Đã ghim" : `+ Nới ${needCap} TC & thêm`}</button>`;
              } else {
                satBadgeHtml = `<span class="pill pill-crimson rm-sat-pill" title="${escapeHtml(sat.reason || "Không thỏa SAT")}">✕ Chưa thỏa SAT</span>`;
                actionBtnHtml = isPinned
                  ? `<button type="button" class="btn btn-secondary btn-xs" data-roadmap-block-add="${escapeHtml(code)}">Bỏ ghim</button>`
                  : "";
              }
            }

            const unlockTag =
              c.unlocks_count > 0
                ? `<span class="pill pill-blue num">🔗 Mở ${c.unlocks_count} môn</span>`
                : "";
            return `
              <div class="rm-detail-row${sat?.feasible ? " is-sat-ok" : ""}">
                <div class="rm-detail-row-main">
                  <div class="rm-detail-row-top">
                    <span class="rm-detail-code mono">${escapeHtml(code)}</span>
                    <strong class="rm-detail-name">${escapeHtml(c.name)}</strong>
                    <span class="rm-detail-meta num">${c.credits} TC</span>
                    ${unlockTag}
                  </div>
                  <div class="rm-detail-row-sub">
                    ${satBadgeHtml}
                    ${schedPreviewHtml}
                  </div>
                </div>
                <div class="rm-detail-row-actions">
                  ${actionBtnHtml}
                </div>
              </div>`;
          })
          .join("")
      : `<div class="rm-detail-empty">${
          remTc <= 0
            ? "Khối kiến thức này đã đủ số tín chỉ yêu cầu."
            : "Không có môn mở lớp phù hợp thêm vào lịch ở kỳ đang quét."
        }</div>`;

    const lockedHtml = lockedList.length
      ? `
        <details class="rm-detail-locked-details">
          <summary class="rm-detail-locked-summary">Chưa mở / chưa đủ điều kiện (${lockedList.length} môn)</summary>
          <div class="rm-detail-chips">
            ${lockedList
              .slice(0, 24)
              .map((c) => {
                const ex = excludedMap.get(c.code);
                const why = String(ex?.reason_tag || ex?.reason || "Chưa mở kỳ này").trim();
                return `
                  <div class="rm-detail-chip is-locked" title="${escapeHtml(why)}">
                    <span class="rm-detail-code mono">${escapeHtml(c.code)}</span>
                    <span class="rm-detail-name">${escapeHtml(c.name)}</span>
                    <span class="rm-detail-meta num">${c.credits} TC</span>
                    <span class="pill pill-neutral rm-detail-reason">${escapeHtml(why)}</span>
                  </div>`;
              })
              .join("")}
            ${lockedList.length > 24 ? `<span class="muted num">+${lockedList.length - 24} môn khác trong CTĐT</span>` : ""}
          </div>
        </details>`
      : "";

    const tctdShortcut =
      cat === "free_elective"
        ? `<button type="button" class="btn btn-primary btn-xs" id="btnRoadmapOpenTctd">+ Chọn TCTD ngoài ngành</button>`
        : "";

    return `
      <section class="rm-block-detail glow-surface" id="rmBlockDetailPanel" data-detail-category="${escapeHtml(cat)}" aria-label="Chi tiết khối ${escapeHtml(blk.label || cat)}">
        <div class="rm-detail-head">
          <div class="rm-detail-title-wrap">
            <h3>${escapeHtml(blk.label || cat)}</h3>
            <span class="pill ${remTc <= 0 ? "pill-emerald" : "pill-neutral"} num">${
              remTc <= 0 ? "✓ Đủ chuẩn khối" : `Còn thiếu ${remTc} TC`
            }</span>
            <span class="muted num">Đã đạt ${earnedTc} TC${activeTc > 0 ? ` · Đang học +${activeTc} TC` : ""} / ${reqTc} TC</span>
          </div>
          <div class="rm-detail-head-actions">
            ${tctdShortcut}
            <button type="button" class="icon-btn rm-detail-close" data-roadmap-close-detail aria-label="Đóng chi tiết khối">✕</button>
          </div>
        </div>

        <div class="rm-detail-sections">
          <div class="rm-detail-group">
            <div class="rm-detail-group-head">
              <strong>✓ Đã hoàn thành (${earnedList.length} môn)</strong>
            </div>
            <div class="rm-detail-chips">${earnedHtml}</div>
          </div>

          ${
            activeHtml
              ? `<div class="rm-detail-group">
                   <div class="rm-detail-group-head">
                     <strong>◐ Đang học kì này (${activeList.length} môn)</strong>
                   </div>
                   <div class="rm-detail-chips">${activeHtml}</div>
                 </div>`
              : ""
          }

          <div class="rm-detail-group">
            <div class="rm-detail-group-head">
              <strong>✦ Gợi ý thêm vào lịch — Kiểm tra CP-SAT (${eligibleList.length} môn mở lớp)</strong>
              ${
                eligibleList.length > 0 && !isCheckingSat
                  ? `<button type="button" class="btn btn-ghost btn-xs" data-roadmap-recheck-sat="${escapeHtml(cat)}">Kiểm tra lại SAT</button>`
                  : ""
              }
            </div>
            <div class="rm-detail-list">${eligibleHtml}</div>
            ${lockedHtml}
          </div>
        </div>
      </section>`;
  }

  async function triggerRoadmapBlockSatCheck(blk, forceRecheck = false) {
    if (!blk) return;
    const cat = String(blk.category || "");
    const courses = Array.isArray(blk.courses) ? blk.courses : [];
    const eligibleCodes = courses
      .filter((c) => c.status === "eligible" && c.code)
      .map((c) => String(c.code).trim().toUpperCase())
      .slice(0, 8);
    if (!eligibleCodes.length) return;

    const satSig = getRoadmapFilterSignature();
    const cacheKey = `${satSig}::${cat}`;
    if (!forceRecheck && roadmapSatCache.has(cacheKey)) return;
    if (roadmapSatInFlight.has(cacheKey)) return;

    roadmapSatInFlight.add(cacheKey);
    if (roadmapExpandedCat === cat) renderRoadmapView();
    try {
      let curFilter = null;
      try {
        curFilter = readFilterFromControls();
      } catch {
        curFilter = null;
      }
      const resp = await apiPost("/api/roadmap/check-sat", {
        codes: eligibleCodes,
        filter: curFilter,
      });
      if (resp && resp.results && typeof resp.results === "object") {
        roadmapSatCache.set(cacheKey, resp.results);
      }
    } catch {
      // Fail gracefully without crashing roadmap view
    } finally {
      roadmapSatInFlight.delete(cacheKey);
      if (roadmapExpandedCat === cat && state.stageView === "roadmap") {
        renderRoadmapView();
      }
    }
  }

  const MILESTONE_CHECKS_STORAGE_KEY = "bkplan_milestone_checks_v1";

  function getMilestoneStorageScopeKey() {
    const meta = state.workspaceMeta || {};
    const prof = state.result?.requirements_audit?.profile || {};
    const raw = [
      state.isDemoWorkspace ? "demo" : "live",
      String(meta.student_id || meta.program_id || meta.program_name || "default"),
      String(prof.track || "CQ"),
      String(prof.cohort_year || prof.cohort_band || "na"),
    ].join("|");
    return `ms_${hashShortHex(raw)}`;
  }

  function loadMilestoneSelfChecks() {
    try {
      const raw = localStorage.getItem(MILESTONE_CHECKS_STORAGE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object") return {};
      const scoped = parsed[getMilestoneStorageScopeKey()];
      return scoped && typeof scoped === "object" ? scoped : {};
    } catch {
      return {};
    }
  }

  function saveMilestoneSelfCheck(milestoneId, checked) {
    const id = String(milestoneId || "").trim();
    if (!id) return;
    try {
      const raw = localStorage.getItem(MILESTONE_CHECKS_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      const root = parsed && typeof parsed === "object" ? parsed : {};
      const scopeKey = getMilestoneStorageScopeKey();
      const scoped =
        root[scopeKey] && typeof root[scopeKey] === "object" ? { ...root[scopeKey] } : {};
      if (checked) {
        scoped[id] = true;
      } else {
        delete scoped[id];
      }
      root[scopeKey] = scoped;
      localStorage.setItem(MILESTONE_CHECKS_STORAGE_KEY, JSON.stringify(root));
    } catch {
      // Ignore storage quota or private-mode restrictions
    }
  }

  function renderRoadmapRequirementsSection(audit) {
    const cardEl = $("roadmapRequirementsCard");
    const badgesEl = $("roadmapReqBadges");
    const floorEl = $("roadmapFloorBanner");
    const gridEl = $("roadmapZeroCreditGrid");
    const msWrapEl = $("roadmapMilestonesWrap");
    const msMetaEl = $("roadmapMilestoneMeta");
    const msListEl = $("roadmapMilestonesList");
    if (!cardEl || !gridEl || !msListEl) return;

    if (!audit || typeof audit !== "object") {
      cardEl.hidden = true;
      return;
    }
    cardEl.hidden = false;

    const prof = audit.profile || {};
    const buckets = (Array.isArray(audit.buckets) ? audit.buckets : []).filter(
      (b) => b && (b.applicable || Number(b.effective_done || 0) > 0)
    );
    const milestones = (Array.isArray(audit.milestones) ? audit.milestones : []).filter(
      (m) => m && m.applicable !== false
    );
    const floor = audit.credit_floor || null;
    const summary = audit.summary || {};

    if (badgesEl) {
      const trackShort = String(prof.track_short || prof.track || "CQ").trim();
      const cohortLbl = prof.cohort_year
        ? `K${String(prof.cohort_year).slice(-2)}`
        : prof.cohort_band === "k25_plus"
          ? "K25+"
          : prof.cohort_band === "k24_or_earlier"
            ? "K≤24"
            : "";
      const trackText = cohortLbl ? `${trackShort} · ${cohortLbl}` : trackShort;
      const trackTip = String(prof.confidence_note || prof.track_label || trackText).trim();
      const doneCnt = Number(summary.buckets_done ?? 0);
      const totalCnt = Number(summary.buckets_total ?? buckets.length);
      const pePref = String(prof.expected_pe_prefix || "L").trim();
      const parts = [
        `<span class="pill pill-blue" id="roadmapTrackBadge" title="${escapeHtml(trackTip)}">${escapeHtml(trackText)}</span>`,
        `<span class="pill ${totalCnt > 0 && doneCnt >= totalCnt ? "pill-emerald" : "pill-neutral"}" title="Số nhóm môn 0 TC bắt buộc đã hoàn thành">${doneCnt}/${totalCnt} nhóm 0 TC</span>`,
        `<span class="pill pill-neutral" title="Tiền tố nhóm lớp Thể chất chuẩn theo hệ">GDTC: ${escapeHtml(pePref)}*</span>`,
      ];
      badgesEl.innerHTML = parts.join("");
    }

    if (floorEl) {
      const warn = floor?.below_floor ? String(floor.warning || "").trim() : "";
      floorEl.hidden = !warn;
      if (warn) {
        floorEl.innerHTML = `<span class="pill pill-amber">Sàn 11 TC</span><span>${escapeHtml(warn)}</span>`;
      } else {
        floorEl.innerHTML = "";
      }
    }

    if (!buckets.length) {
      gridEl.innerHTML = `<div class="empty-state">Chưa phát hiện nhóm môn 0 TC áp dụng cho hồ sơ này.</div>`;
    } else {
      gridEl.innerHTML = buckets
        .map((b) => {
          const done = Number(b.done || 0);
          const effDone = Number(b.effective_done || 0);
          const pending = Math.max(0, effDone - done);
          const quota = Number(b.quota || 0);
          const status = String(b.status || "needed").toLowerCase();
          const stMeta =
            status === "satisfied"
              ? { cls: "pill-emerald", txt: "Đủ" }
              : status === "overdue"
                ? { cls: "pill-amber", txt: "Trễ mốc" }
                : status === "in_progress"
                  ? { cls: "pill-blue", txt: effDone > 0 ? "Đang học" : "Theo lộ trình" }
                  : status === "optional"
                    ? { cls: "pill-neutral", txt: "Khi cần" }
                    : { cls: "pill-amber", txt: "Còn thiếu" };
          const progressStr =
            quota > 0
              ? `${done}${pending > 0 ? `+${pending}` : ""}/${quota}`
              : `${effDone} môn`;
          const denom = Math.max(1, quota || Math.max(1, effDone));
          const earnedPct = Math.max(0, Math.min(100, (done / denom) * 100));
          const pendPct = Math.max(0, Math.min(100 - earnedPct, (pending / denom) * 100));
          const hasEarned = earnedPct > 0;
          const hasActive = pendPct > 0;
          const noteText = String(b.note || "").trim();
          const tipCodes = [
            ...(Array.isArray(b.verified_codes) ? b.verified_codes : []),
            ...(Array.isArray(b.pending_codes) ? b.pending_codes : []),
          ];
          const cardTip = tipCodes.length
            ? `${b.label} · Mã ghi nhận: ${tipCodes.join(", ")}`
            : String(b.label || "");
          return `
            <article class="rm-zc-card is-${escapeHtml(status)}" title="${escapeHtml(cardTip)}">
              <div class="rm-zc-head">
                <span class="rm-zc-name">${escapeHtml(b.label || b.short_label || b.id)}</span>
                <span class="pill ${stMeta.cls}">${stMeta.txt}</span>
              </div>
              <div class="rm-progress-track${hasEarned ? " has-earned" : ""}${hasActive ? " has-active" : ""}" aria-hidden="true">
                <div class="rm-progress-earned${hasEarned ? "" : " is-empty"}" style="width:${earnedPct.toFixed(1)}%"></div>
                <div class="rm-progress-active${hasActive ? "" : " is-empty"}" style="width:${pendPct.toFixed(1)}%"></div>
              </div>
              <div class="rm-zc-foot num">
                <strong>${escapeHtml(progressStr)}</strong>
                ${noteText ? `<span class="rm-zc-note">${escapeHtml(noteText)}</span>` : ""}
              </div>
            </article>`;
        })
        .join("");
    }

    if (msWrapEl) {
      msWrapEl.hidden = milestones.length === 0;
    }
    const selfChecks = loadMilestoneSelfChecks();
    let mybkDoneCount = 0;
    let selfCheckedCount = 0;
    const msRows = milestones
      .map((m) => {
        const id = String(m.id || "").trim();
        const isMybk = m.verification_source === "mybk";
        const isMybkDone = isMybk && m.status === "verified_mybk";
        const isMybkUpcoming = isMybk && m.status === "upcoming";
        const isSelfChecked = !isMybk && Boolean(selfChecks[id]);
        if (isMybkDone) mybkDoneCount += 1;
        if (isSelfChecked) selfCheckedCount += 1;

        const sourceBadge = isMybkDone
          ? `<span class="pill pill-emerald rm-ms-source-pill" title="Đã xác nhận trực tiếp từ dữ liệu bảng điểm / CTĐT MyBK">✓ MyBK</span>`
          : isMybkUpcoming
            ? `<span class="pill pill-blue rm-ms-source-pill" title="Đối chiếu từ MyBK: đang tiến độ, chưa đến hạn mốc này">MyBK · Theo lộ trình</span>`
            : isMybk
              ? `<span class="pill pill-amber rm-ms-source-pill" title="Đối chiếu từ MyBK: chưa hoàn thành mốc này">MyBK · Thiếu</span>`
              : isSelfChecked
                ? `<span class="pill pill-blue rm-ms-source-pill" title="Bạn đã tự đánh dấu trên trình duyệt này (MyBK không cung cấp dữ liệu xác thực tự động)">Đã tự tick</span>`
                : `<span class="pill pill-neutral rm-ms-source-pill" title="Tự kiểm tra trên BKeL / sổ tay (không phải xác nhận từ MyBK)">Tự tick</span>`;

        const controlHtml = isMybk
          ? `<span class="rm-ms-state-dot ${isMybkDone ? "is-done" : isMybkUpcoming ? "is-info" : "is-warn"}" aria-hidden="true">${isMybkDone ? "✓" : isMybkUpcoming ? "•" : "!"}</span>`
          : `<input type="checkbox" class="rm-ms-check" data-milestone-check="${escapeHtml(id)}" ${isSelfChecked ? "checked" : ""} aria-label="Tự đánh dấu ${escapeHtml(m.label || id)}">`;

        const subMeta = [m.target_stage, m.blocks, m.progress_label]
          .map((s) => String(s || "").trim())
          .filter(Boolean)
          .join(" · ");

        const rowTag = isMybk ? "div" : "label";
        const rowCls = [
          "rm-ms-row",
          isMybk ? "is-mybk" : "is-interactive",
          isMybkDone ? "is-verified" : isSelfChecked ? "is-self-checked" : "",
        ]
          .filter(Boolean)
          .join(" ");

        return `
          <${rowTag} class="${rowCls}" title="${escapeHtml(m.detail || m.label || "")}">
            <span class="rm-ms-leading">${controlHtml}</span>
            <span class="rm-ms-body">
              <span class="rm-ms-top">
                <strong class="rm-ms-label">${escapeHtml(m.label || id)}</strong>
                ${m.code ? `<span class="mono rm-ms-code">${escapeHtml(m.code)}</span>` : ""}
              </span>
              ${subMeta ? `<span class="rm-ms-meta num">${escapeHtml(subMeta)}</span>` : ""}
            </span>
            <span class="rm-ms-trail">${sourceBadge}</span>
          </${rowTag}>`;
      })
      .join("");
    msListEl.innerHTML = msRows;

    if (msMetaEl) {
      msMetaEl.textContent = `MyBK: ${mybkDoneCount} · Tự tick: ${selfCheckedCount} / ${milestones.length} mốc`;
    }
  }

  function renderRoadmapView() {
    const totalsEl = $("roadmapTotalsBar");
    const gatesEl = $("roadmapTctlGates");
    const blocksEl = $("roadmapBlocksGrid");
    const bnEl = $("roadmapBottlenecksList");
    const bnCountEl = $("roadmapBottleneckCount");
    renderRoadmapRequirementsSection(state.result?.requirements_audit || null);
    if (!blocksEl || !bnEl) return;

    const ch = state.result?.curriculum_health;
    if (!ch) {
      if (totalsEl) totalsEl.innerHTML = "";
      if (gatesEl) gatesEl.innerHTML = "";
      blocksEl.innerHTML = `<div class="empty-state">Chưa có dữ liệu lộ trình CTĐT cho workspace này.</div>`;
      bnEl.innerHTML = `<div class="empty-state">Chưa có dữ liệu chuỗi tiên quyết.</div>`;
      if (bnCountEl) bnCountEl.textContent = "0 môn";
      return;
    }

    if (totalsEl) {
      const earned = Number(ch.total_earned ?? state.result?.standing?.earned_credits ?? 0);
      const active = Number(ch.total_active ?? state.result?.standing?.active_credits ?? 0);
      const req = Number(ch.total_required ?? 0);
      const parts = [
        `<span class="pill pill-emerald rm-legend-pill num"><span class="rm-legend-swatch is-earned" aria-hidden="true"></span>Đã tích lũy: ${earned} TC</span>`,
        `<span class="pill rm-pill-active rm-legend-pill num"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>Đang học: ${active} TC</span>`,
      ];
      if (req > 0) {
        parts.push(`<span class="pill pill-neutral num">Yêu cầu CTĐT: ${req} TC</span>`);
      }
      totalsEl.innerHTML = parts.join("");
    }

    if (gatesEl) {
      const earned = Number(ch.total_earned ?? state.result?.standing?.earned_credits ?? 0);
      const active = Number(ch.total_active ?? state.result?.standing?.active_credits ?? 0);
      const req = Math.max(0, Number(ch.total_required ?? 0));
      const gates = Array.isArray(ch.tctl_gates) ? ch.tctl_gates : [];
      const parsedGates = gates.map((g, idx) => {
        const ok = Boolean(g.unlocked ?? g.passed ?? g.met);
        const rawLbl = String(g.label || g.name || g.gate || g.code || "").trim();
        const shortLbl = rawLbl.replace(/\s*\([^)]*\)/g, "").trim() || rawLbl;
        const reqTc = Math.max(0, Number(g.required_tc ?? g.required ?? 0));
        const curTc = Math.max(0, Number(g.current_tc ?? g.current ?? earned + active));
        const detail = String(
          g.detail || (reqTc > 0 ? `${curTc}/${reqTc} TC` : "")
        ).trim();
        const shortDetail = reqTc > 0 ? `≥${reqTc} TC` : detail;
        const pct = req > 0 && reqTc > 0 ? Math.max(2, Math.min(98, (reqTc / req) * 100)) : null;
        const fullTip = [rawLbl, detail, ok ? "Đã mở khóa" : reqTc > curTc ? `Còn thiếu ${reqTc - curTc} TC` : ""]
          .filter(Boolean)
          .join(" · ");
        return { idx, ok, rawLbl, shortLbl, reqTc, curTc, detail, shortDetail, pct, fullTip };
      });

      const crowdedIdxSet = new Set();
      let lastLabeledPct = -99;
      parsedGates
        .filter((g) => g.pct !== null)
        .sort((a, b) => a.pct - b.pct || a.idx - b.idx)
        .forEach((g) => {
          if (g.pct - lastLabeledPct < 6.5) {
            crowdedIdxSet.add(g.idx);
          } else {
            lastLabeledPct = g.pct;
          }
        });

      const ticksHtml =
        req > 0
          ? parsedGates
              .filter((g) => g.pct !== null)
              .map((g) => {
                const crowded = crowdedIdxSet.has(g.idx);
                return `<button type="button" class="rm-tctl-tick${g.ok ? " is-unlocked" : ""}${crowded ? " is-label-crowded" : ""}" data-tctl-gate-idx="${g.idx}" aria-pressed="false" style="left:${g.pct.toFixed(2)}%" title="${escapeHtml(g.fullTip)}" aria-label="${escapeHtml(g.fullTip)}"><span class="rm-tctl-tick-stem" aria-hidden="true"></span><span class="rm-tctl-tick-label num">${g.reqTc}</span></button>`;
              })
              .join("")
          : "";

      const overallHtml =
        req > 0
          ? (() => {
              const earnedPct = Math.max(0, Math.min(100, (earned / req) * 100));
              const activePct = Math.max(0, Math.min(100 - earnedPct, (active / req) * 100));
              const totalPct = Math.min(100, Math.round(((earned + active) / req) * 100));
              const hasEarned = earnedPct > 0;
              const hasActive = activePct > 0;
              const overallTip = `Đã tích lũy ${earned} TC${active > 0 ? ` · Đang học kì này +${active} TC` : ""} / ${req} TC`;
              return `
                <div class="roadmap-overall-bar">
                  <div class="roadmap-overall-head num" title="${escapeHtml(overallTip)}">
                    <span>Tiến độ tốt nghiệp toàn khóa</span>
                    <strong>${earned}${active > 0 ? ` <span class="rm-tc-active">+ ${active}</span>` : ""} / ${req} TC (${totalPct}%)</strong>
                  </div>
                  <div class="rm-overall-track-wrap">
                    <div class="rm-progress-track rm-overall-track${hasEarned ? " has-earned" : ""}${hasActive ? " has-active" : ""}" aria-hidden="true">
                      <div class="rm-progress-earned${hasEarned ? "" : " is-empty"}" style="width:${earnedPct.toFixed(1)}%"></div>
                      <div class="rm-progress-active${hasActive ? "" : " is-empty"}" style="width:${activePct.toFixed(1)}%"></div>
                    </div>
                    ${ticksHtml ? `<div class="rm-overall-ticks" role="group" aria-label="Các mốc TCTL trên thanh tiến độ">${ticksHtml}</div>` : ""}
                  </div>
                </div>`;
            })()
          : "";

      const pillsHtml = parsedGates
        .map(
          (g) =>
            `<span class="roadmap-gate-pill ${g.ok ? "is-unlocked" : ""} num" role="button" aria-pressed="false" data-tctl-gate-idx="${g.idx}" tabindex="0" title="${escapeHtml(g.fullTip)}">${g.ok ? "✓" : "🔒"} ${escapeHtml(g.shortLbl)}${g.shortDetail ? ` · ${escapeHtml(g.shortDetail)}` : ""}</span>`
        )
        .join("");
      gatesEl.dataset.pinnedGateIdx = "";
      gatesEl.innerHTML = `${overallHtml}<div class="roadmap-gates-pills">${pillsHtml}</div>`;
      pruneDisconnectedFastTooltip();
    }

    const blocks = Array.isArray(ch.blocks) ? ch.blocks : [];
    if (!blocks.length) {
      blocksEl.innerHTML = `<div class="empty-state">Không có thông tin khối kiến thức.</div>`;
    } else {
      const satSig = getRoadmapFilterSignature();
      const expandedIdx = blocks.findIndex((b) => String(b.category || "") === roadmapExpandedCat);
      if (roadmapExpandedCat && expandedIdx === -1) {
        roadmapExpandedCat = null;
      }
      let cols = 1;
      try {
        const gtc = window.getComputedStyle(blocksEl).gridTemplateColumns || "";
        const trackCount = gtc.trim().split(/\s+/).filter(Boolean).length;
        if (trackCount >= 1) cols = trackCount;
      } catch {
        cols = 1;
      }
      const insertAfterIdx =
        expandedIdx >= 0 ? Math.min(blocks.length - 1, Math.floor(expandedIdx / cols) * cols + cols - 1) : -1;

      const htmlParts = [];
      blocks.forEach((blk, idx) => {
        const cat = String(blk.category || "");
        const isExpanded = cat && cat === roadmapExpandedCat;
        const earned = Number(blk.earned || 0);
        const activePlanned = Number(blk.active || 0) + Number(blk.planned || 0);
        const req = Math.max(1, Number(blk.required || 0));
        const earnedPct = Math.max(0, Math.min(100, (earned / req) * 100));
        const activePct = Math.max(0, Math.min(100 - earnedPct, (activePlanned / req) * 100));
        const hasEarned = earnedPct > 0;
        const hasActive = activePct > 0;
        const totalDone = earned + activePlanned;
        const isComplete = blk.required > 0 && earned >= Number(blk.required);
        const pctLabel =
          blk.required > 0
            ? `${Math.min(100, Math.round((totalDone / Number(blk.required)) * 100))}%`
            : `${earned} TC`;
        const openCount = Array.isArray(blk.courses)
          ? blk.courses.filter((c) => c.status === "eligible").length
          : 0;
        const blockTip = `Bấm để xem danh sách môn · Đã đạt ${earned} TC${activePlanned > 0 ? ` · Đang học/dự kiến +${activePlanned} TC` : ""}${openCount > 0 ? ` · ${openCount} môn mở kỳ này` : ""}`;
        const activeHint =
          activePlanned > 0
            ? `<span class="rm-block-active-hint"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>Đang học +${activePlanned} TC</span>`
            : openCount > 0 && !isComplete
              ? `<span class="rm-block-open-hint">${openCount} môn mở</span>`
              : `<span class="rm-block-open-hint">${isExpanded ? "Thu gọn" : "Xem môn"}</span>`;
        htmlParts.push(`
          <article class="rm-block-card is-interactive${isExpanded ? " is-expanded" : ""}${isComplete ? " is-complete" : ""}" role="button" tabindex="0" aria-expanded="${String(Boolean(isExpanded))}" data-roadmap-block="${escapeHtml(cat)}" title="${escapeHtml(blockTip)}">
            <div class="rm-block-top rm-block-head">
              <span class="rm-block-name">${isComplete ? '<span class="rm-block-check" aria-hidden="true">✓</span>' : ""}${escapeHtml(blk.label || blk.category || "Khối kiến thức")}</span>
              <span class="rm-block-tc num">${earned}${activePlanned > 0 ? `<span class="rm-tc-active">+${activePlanned}</span>` : ""}/${Number(blk.required || 0)} TC</span>
            </div>
            <div class="rm-progress-track${hasEarned ? " has-earned" : ""}${hasActive ? " has-active" : ""}" aria-hidden="true">
              <div class="rm-progress-earned${hasEarned ? "" : " is-empty"}" style="width:${earnedPct.toFixed(1)}%"></div>
              <div class="rm-progress-active${hasActive ? "" : " is-empty"}" style="width:${activePct.toFixed(1)}%"></div>
            </div>
            <div class="rm-block-sub num">
              ${activeHint}
              <span class="rm-block-sub-right">
                <strong class="rm-block-pct">${escapeHtml(pctLabel)}</strong>
                <svg class="rm-block-chevron" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"></polyline></svg>
              </span>
            </div>
          </article>`);

        if (idx === insertAfterIdx && expandedIdx >= 0) {
          htmlParts.push(renderRoadmapBlockDetailHtml(blocks[expandedIdx], satSig));
        }
      });
      blocksEl.innerHTML = htmlParts.join("");
    }

    const courseNameByCode = new Map();
    const registerName = (item) => {
      const c = String(item?.code || "").trim().toUpperCase();
      const n = String(item?.name || "").trim();
      if (c && n && !courseNameByCode.has(c)) courseNameByCode.set(c, n);
    };
    for (const item of state.result?.candidates || []) registerName(item);
    for (const item of state.result?.d1_courses || []) registerName(item);
    for (const item of state.result?.excluded || []) registerName(item);
    for (const item of state.result?.gpa_summary?.graded_courses || []) registerName(item);
    for (const item of ch.bottlenecks || []) registerName(item);

    const bottlenecks = Array.isArray(ch.bottlenecks) ? ch.bottlenecks : [];
    if (bnCountEl) bnCountEl.textContent = `${bottlenecks.length} môn`;
    if (!bottlenecks.length) {
      bnEl.innerHTML = `<div class="empty-state">Không phát hiện môn nút cổ chai tiên quyết chưa hoàn thành.</div>`;
    } else {
      bnEl.innerHTML = bottlenecks
        .map((bn) => {
          const code = String(bn.code || "").trim().toUpperCase();
          const transCodes = Array.isArray(bn.transitive_unlocks_tq_codes)
            ? bn.transitive_unlocks_tq_codes
            : Array.isArray(bn.unlocks_codes)
              ? bn.unlocks_codes
              : [];
          const transCount = Number(bn.transitive_unlocks_tq_count ?? bn.unlocks_tq_count ?? transCodes.length ?? 0);
          const depth = Number(bn.chain_depth || 0);
          const status = String(bn.status || "locked").toLowerCase();
          const statusPill =
            status === "d1"
              ? `<span class="pill pill-blue">Đ1</span>`
              : status === "eligible"
                ? `<span class="pill pill-emerald">Học được</span>`
                : `<span class="pill pill-neutral">Chưa đủ ĐK</span>`;
          const depthPill =
            depth >= 2 ? `<span class="pill pill-amber num">${depth} tầng</span>` : "";
          const chipsHtml = transCodes
            .slice(0, 10)
            .map((c) => {
              const cu = String(c || "").trim().toUpperCase();
              const cname = courseNameByCode.get(cu) || "";
              const tip = cname ? `${cu} — ${cname}` : cu;
              return `<span class="rm-bn-code-chip mono" title="${escapeHtml(tip)}">${escapeHtml(c)}</span>`;
            })
            .join("");
          const moreChip =
            transCodes.length > 10
              ? `<span class="rm-bn-code-chip num">+${transCodes.length - 10}</span>`
              : "";
          const isPinned = state.pinnedCodes.has(code);
          const pinBtn =
            status === "eligible"
              ? `<button type="button" class="btn ${isPinned ? "btn-primary" : "btn-secondary"} btn-xs" data-roadmap-pin="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "★ Ghim môn"}</button>`
              : "";
          return `
            <div class="rm-bn-row">
              <div class="rm-bn-main">
                <div class="rm-bn-title-line">
                  <span class="rm-bn-name">${escapeHtml(bn.name || code)}</span>
                  <span class="mono muted" style="font-size:12px">(${escapeHtml(code)}${bn.credits ? ` · ${bn.credits} TC` : ""})</span>
                  <span class="pill pill-blue num">🔗 Khóa ${transCount} môn sau</span>
                  ${depthPill}
                </div>
                ${chipsHtml ? `<div class="rm-bn-chips">${chipsHtml}${moreChip}</div>` : ""}
              </div>
              <div class="rm-bn-actions">
                ${statusPill}
                ${pinBtn}
              </div>
            </div>`;
        })
        .join("");
    }
  }

  /* ---- Feature #4: Side-by-Side Plan Diff Modal ---- */
  function getPlanByRankOrVariant(rank) {
    const clusters = state.result?.clusters || [];
    const base = clusters.find((c) => Number(c.rank) === Number(rank)) || null;
    if (!base) return null;
    return state.activeVariantByRank[base.rank] || base;
  }

  function countPlanStudyDays(plan) {
    if (!plan) return 0;
    return Object.keys(plan.day_schedule || {}).filter(
      (k) => Array.isArray(plan.day_schedule[k]) && plan.day_schedule[k].length > 0
    ).length;
  }

  function renderComparePlansContent() {
    const selA = $("cmpSelectA");
    const selB = $("cmpSelectB");
    const bodyEl = $("cmpMetricsBody");
    const diffEl = $("cmpCourseDiff");
    const gridEl = $("cmpDiffGrid");
    if (!selA || !selB || !bodyEl || !diffEl || !gridEl) return;

    const rankA = Number(selA.value);
    const rankB = Number(selB.value);
    state.compareModal.rankA = rankA;
    state.compareModal.rankB = rankB;

    const planA = getPlanByRankOrVariant(rankA);
    const planB = getPlanByRankOrVariant(rankB);
    if (!planA || !planB) return;

    if ($("cmpHeadA")) $("cmpHeadA").textContent = `Phương án #${rankA}`;
    if ($("cmpHeadB")) $("cmpHeadB").textContent = `Phương án #${rankB}`;
    if ($("btnComparePickA")) $("btnComparePickA").textContent = `Chọn #${rankA}`;
    if ($("btnComparePickB")) $("btnComparePickB").textContent = `Chọn #${rankB}`;

    const metrics = [
      {
        label: "Điểm Rubric",
        a: Number(planA.rubric_score ?? 0),
        b: Number(planB.rubric_score ?? 0),
        fmt: (v) => `${Number.isInteger(v) ? v : v.toFixed(1)}đ`,
        higherBetter: true,
      },
      {
        label: "Tín chỉ",
        a: Number(planA.total_credits ?? 0),
        b: Number(planB.total_credits ?? 0),
        fmt: (v) => `${v} TC`,
        higherBetter: null,
      },
      {
        label: "Số ngày học",
        a: countPlanStudyDays(planA),
        b: countPlanStudyDays(planB),
        fmt: (v) => `${v} ngày`,
        higherBetter: false,
      },
      {
        label: "Tải trung bình",
        a: Number(planA.term_avg_workload ?? planA.avg_workload ?? 0),
        b: Number(planB.term_avg_workload ?? planB.avg_workload ?? 0),
        fmt: (v) => `${v.toFixed(1).replace(/\.0$/, "")}/5`,
        higherBetter: false,
      },
      {
        label: "Đổi cơ sở",
        a: Number(planA.campus_switches ?? 0),
        b: Number(planB.campus_switches ?? 0),
        fmt: (v) => `${v} lần`,
        higherBetter: false,
      },
      {
        label: "Tiết trống chờ",
        a: Number(planA.idle_periods ?? 0),
        b: Number(planB.idle_periods ?? 0),
        fmt: (v) => `${v} tiết`,
        higherBetter: false,
      },
      {
        label: "Đổi lớp Đ1",
        a: Number(planA.d1_edits_count ?? 0),
        b: Number(planB.d1_edits_count ?? 0),
        fmt: (v) => (v === 0 ? "Giữ Đ1" : `Đổi ${v} Đ1`),
        higherBetter: false,
      },
    ];

    bodyEl.innerHTML = metrics
      .map((m) => {
        const aBetter =
          m.higherBetter === true ? m.a > m.b : m.higherBetter === false ? m.a < m.b : false;
        const bBetter =
          m.higherBetter === true ? m.b > m.a : m.higherBetter === false ? m.b < m.a : false;
        return `
          <tr>
            <td>${escapeHtml(m.label)}</td>
            <td class="num ${aBetter ? "is-better" : ""}">${escapeHtml(m.fmt(m.a))}</td>
            <td class="num ${bBetter ? "is-better" : ""}">${escapeHtml(m.fmt(m.b))}</td>
          </tr>`;
      })
      .join("");

    const mapA = new Map(extractPlanCourseGroupsList(planA).map((x) => [x.code, x]));
    const mapB = new Map(extractPlanCourseGroupsList(planB).map((x) => [x.code, x]));
    const onlyA = [];
    const onlyB = [];
    const swapped = [];
    let identicalCount = 0;

    for (const [code, itemA] of mapA.entries()) {
      const itemB = mapB.get(code);
      if (!itemB) {
        onlyA.push(itemA);
      } else if (normalizeGroupKey(itemA.group) !== normalizeGroupKey(itemB.group)) {
        swapped.push({ code, name: itemA.name, from: itemA.group, to: itemB.group });
      } else {
        identicalCount += 1;
      }
    }
    for (const [code, itemB] of mapB.entries()) {
      if (!mapA.has(code)) onlyB.push(itemB);
    }

    diffEl.innerHTML = `
      <div class="cmp-diff-col">
        <div class="cmp-diff-col-head">Chỉ ở #${rankA} (${onlyA.length})</div>
        <div class="cmp-chip-list">
          ${onlyA.length ? onlyA.map((c) => `<span class="cmp-chip is-a" title="${escapeHtml(c.name)}"><span class="mono">${escapeHtml(c.code)}</span> ${escapeHtml(c.group)}</span>`).join("") : `<span class="muted" style="font-size:var(--fs-xs)">Không có</span>`}
        </div>
      </div>
      <div class="cmp-diff-col">
        <div class="cmp-diff-col-head">Chung môn · khác nhóm (${swapped.length}) · Giống hệt: ${identicalCount}</div>
        <div class="cmp-chip-list">
          ${swapped.length ? swapped.map((s) => `<span class="cmp-chip is-swap" title="${escapeHtml(s.name)}"><span class="mono">${escapeHtml(s.code)}</span> ${escapeHtml(s.from)} → ${escapeHtml(s.to)}</span>`).join("") : `<span class="muted" style="font-size:var(--fs-xs)">Không đổi nhóm</span>`}
        </div>
      </div>
      <div class="cmp-diff-col">
        <div class="cmp-diff-col-head">Chỉ ở #${rankB} (${onlyB.length})</div>
        <div class="cmp-chip-list">
          ${onlyB.length ? onlyB.map((c) => `<span class="cmp-chip is-b" title="${escapeHtml(c.name)}"><span class="mono">${escapeHtml(c.code)}</span> ${escapeHtml(c.group)}</span>`).join("") : `<span class="muted" style="font-size:var(--fs-xs)">Không có</span>`}
        </div>
      </div>
    `;

    // Compact visual weekly diff grid (T2-T7 / CN x min..max periods, supporting Period 1 & Sunday)
    let hasDay8 = false;
    let minP = 16;
    let maxP = 1;
    const slotKey = (d, it) =>
      `${d}:${Number(it.start)}:${Number(it.end)}:${String(it.code || "").toUpperCase()}:${normalizeGroupKey(it.group || "")}`;
    const aKeys = new Set();
    const bKeys = new Set();
    const entries = [];

    for (const [dStr, items] of Object.entries(planA.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        if (d === 8) hasDay8 = true;
        minP = Math.min(minP, s);
        maxP = Math.max(maxP, e);
        aKeys.add(slotKey(d, it));
      }
    }
    for (const [dStr, items] of Object.entries(planB.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        if (d === 8) hasDay8 = true;
        minP = Math.min(minP, s);
        maxP = Math.max(maxP, e);
        bKeys.add(slotKey(d, it));
      }
    }

    const seenShared = new Set();
    for (const [dStr, items] of Object.entries(planA.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        const k = slotKey(d, it);
        const isShared = bKeys.has(k);
        if (isShared) seenShared.add(k);
        entries.push({
          day: d,
          start: s,
          end: e,
          code: String(it.code || ""),
          sub: isShared ? `${it.group || ""}` : `A · ${it.group || ""}`,
          cls: isShared ? "is-shared" : "is-a",
          tip: `${isShared ? "Chung" : `Chỉ #${rankA}`}: ${it.name} (${it.code} ${it.group})`,
        });
      }
    }
    for (const [dStr, items] of Object.entries(planB.day_schedule || {})) {
      const d = Number(dStr);
      if (d < 2 || d > 8) continue;
      for (const it of items || []) {
        const s = Number(it.start);
        const e = Number(it.end);
        if (!Number.isFinite(s) || !Number.isFinite(e) || s < 1 || e > 16 || s > e) continue;
        const k = slotKey(d, it);
        if (seenShared.has(k)) continue;
        entries.push({
          day: d,
          start: s,
          end: e,
          code: String(it.code || ""),
          sub: `B · ${it.group || ""}`,
          cls: "is-b",
          tip: `Chỉ #${rankB}: ${it.name} (${it.code} ${it.group})`,
        });
      }
    }

    const days = hasDay8 ? [2, 3, 4, 5, 6, 7, 8] : [2, 3, 4, 5, 6, 7];

    if (minP > maxP) {
      minP = 2;
      maxP = 10;
    }
    minP = Math.max(1, Math.min(16, minP));
    maxP = Math.max(minP, Math.min(16, maxP));
    const totalRows = maxP - minP + 1;

    gridEl.style.gridTemplateColumns = `34px repeat(${days.length}, minmax(0, 1fr))`;
    gridEl.style.gridTemplateRows = `auto repeat(${totalRows}, 22px)`;

    const parts = [`<div class="spg-head" style="grid-column:1;grid-row:1">Tiết</div>`];
    days.forEach((d, idx) => {
      parts.push(`<div class="spg-head" style="grid-column:${idx + 2};grid-row:1">${d === 8 ? "CN" : `T${d}`}</div>`);
    });
    for (let p = minP; p <= maxP; p++) {
      const r = p - minP + 2;
      parts.push(`<div class="spg-period mono" style="grid-column:1;grid-row:${r}">${p}</div>`);
      days.forEach((_, idx) => {
        parts.push(`<div class="spg-cell-bg" style="grid-column:${idx + 2};grid-row:${r}"></div>`);
      });
    }
    const clusterCompareDay = (dayEntries) => {
      if (typeof buildDayOverlapClusters === "function") {
        return buildDayOverlapClusters(dayEntries, (x) => x.start, (x) => x.end);
      }
      const sorted = [...dayEntries].sort((a, b) => a.start - b.start || b.end - a.end);
      const clusters = [];
      for (const item of sorted) {
        const cur = clusters[clusters.length - 1];
        if (!cur || item.start > cur.end) {
          clusters.push({ start: item.start, end: item.end, items: [item] });
        } else {
          cur.items.push(item);
          if (item.end > cur.end) cur.end = item.end;
        }
      }
      return clusters.map((cl) => {
        const laneEnds = [];
        const placed = cl.items.map((item) => {
          let lane = laneEnds.findIndex((endP) => endP < item.start);
          if (lane < 0) {
            lane = laneEnds.length;
            laneEnds.push(item.end);
          } else {
            laneEnds[lane] = item.end;
          }
          return {
            item,
            lane,
            rowStart: item.start - cl.start + 1,
            rowSpan: Math.max(1, item.end - item.start + 1),
          };
        });
        return { ...cl, laneCount: Math.max(1, laneEnds.length), placed };
      });
    };

    for (const d of days) {
      const col = days.indexOf(d) + 2;
      const dayEntries = entries.filter((ent) => ent.day === d);
      for (const cl of clusterCompareDay(dayEntries)) {
        if (cl.items.length === 1) {
          const ent = cl.items[0];
          const rStart = ent.start - minP + 2;
          const rSpan = Math.max(1, ent.end - ent.start + 1);
          parts.push(
            `<div class="cmp-slot-card ${ent.cls}" style="grid-column:${col};grid-row:${rStart} / span ${rSpan}" title="${escapeHtml(ent.tip)}">
              <span class="spg-card-code mono">${escapeHtml(ent.code)}</span>
              <span class="spg-card-sub">${escapeHtml(ent.sub)}</span>
            </div>`
          );
        } else {
          const cStart = cl.start - minP + 2;
          const cSpan = Math.max(1, cl.end - cl.start + 1);
          const inner = cl.placed
            .map(
              ({ item: ent, lane, rowStart, rowSpan }) =>
                `<div class="cmp-slot-card ${ent.cls}" style="grid-column:${lane + 1};grid-row:${rowStart} / span ${rowSpan}" title="${escapeHtml(ent.tip)}">
                  <span class="spg-card-code mono">${escapeHtml(ent.code)}</span>
                  <span class="spg-card-sub">${escapeHtml(ent.sub)}</span>
                </div>`
            )
            .join("");
          parts.push(
            `<div class="spg-overlap-cell" style="grid-column:${col};grid-row:${cStart} / span ${cSpan};grid-template-columns:repeat(${cl.laneCount}, minmax(0, 1fr));grid-template-rows:repeat(${cSpan}, minmax(0, 1fr))">${inner}</div>`
          );
        }
      }
    }
    gridEl.innerHTML = parts.join("");
  }

  function openComparePlansModal(rankA = null, rankB = null, triggerEl = null) {
    const clusters = state.result?.clusters || [];
    if (clusters.length < 2) {
      showToast("Cần ít nhất 2 phương án để so sánh.", "warn");
      return;
    }
    const selA = $("cmpSelectA");
    const selB = $("cmpSelectB");
    if (!selA || !selB) return;

    const optionsHtml = clusters
      .map(
        (c) =>
          `<option value="${c.rank}">Phương án #${c.rank} · ${c.total_credits} TC${c.rubric_score != null ? ` (${Math.round(Number(c.rubric_score))}đ)` : ""}</option>`
      )
      .join("");
    selA.innerHTML = optionsHtml;
    selB.innerHTML = optionsHtml;

    const resolvedA =
      rankA && clusters.some((c) => c.rank === Number(rankA))
        ? Number(rankA)
        : state.selectedRank || clusters[0].rank;
    let resolvedB =
      rankB && clusters.some((c) => c.rank === Number(rankB)) && Number(rankB) !== resolvedA
        ? Number(rankB)
        : clusters.find((c) => c.rank !== resolvedA)?.rank ?? clusters[0].rank;

    selA.value = String(resolvedA);
    selB.value = String(resolvedB);
    renderComparePlansContent();
    openModal($("comparePlansModal"), triggerEl, selB);
  }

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
    state.mobileTab = "steps";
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

  window.addEventListener(
    "scroll",
    () => {
      if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
        closeInlineHelpPopover();
      }
    },
    { passive: true }
  );

  $("stageScroll")?.addEventListener(
    "scroll",
    () => {
      if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
        closeInlineHelpPopover();
      }
    },
    { passive: true }
  );

  document.querySelector("#settingsDrawer .drawer-body")?.addEventListener(
    "scroll",
    () => {
      if ($("inlineHelpPopover") && !$("inlineHelpPopover").hidden) {
        closeInlineHelpPopover();
      }
    },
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

  function closeUpdatesPopover() {
    if ($("updatesPopover")) $("updatesPopover").hidden = true;
    $("btnUpdatesPopover")?.setAttribute("aria-expanded", "false");
  }

  function renderUpdatesUi() {
    const data = state.updatesData;
    const recent = Array.isArray(data?.recent) ? data.recent : [];
    const serverTime = String(data?.serverTime || "");
    const dismissed = readDismissedUpdateIds();
    const undismissed = recent.filter((item) => item && item.id && !dismissed.has(String(item.id)));

    // 1. Landing Stack (up to 2 rows + expandable extra)
    const landingBar = $("landingUpdatesBar");
    if (landingBar) {
      if (!undismissed.length) {
        landingBar.hidden = true;
        landingBar.innerHTML = "";
      } else {
        const buildRow = (entry) => {
          const rel = formatRelativeUpdateTimeVi(entry.deployed_at, serverTime);
          const tmBtn = entry.updates_tm_script
            ? `<a class="update-tm-btn" href="/static/bkplan-dkmh-highlighter.user.js" target="_blank" rel="noopener noreferrer">Cập nhật trợ lý</a>`
            : "";
          return `
            <div class="update-banner-row" data-update-id="${escapeHtml(entry.id)}">
              <span class="update-time-pill num">${escapeHtml(rel)}</span>
              <span class="update-banner-text">${escapeHtml(entry.title || "Cập nhật mới")}</span>
              <div class="update-banner-actions">
                ${tmBtn}
                <a class="update-detail-link" href="/docs#changelog" target="_blank" rel="noopener noreferrer">Chi tiết ↗</a>
                <button type="button" class="update-dismiss-btn" data-dismiss-update="${escapeHtml(entry.id)}" aria-label="Ẩn thông báo cập nhật" title="Ẩn thông báo">×</button>
              </div>
            </div>`;
        };
        const topTwo = undismissed.slice(0, 2);
        const extra = undismissed.slice(2);
        const extraHtml = extra.length
          ? `<div class="updates-stack-extra" id="landingUpdatesExtra" hidden>${extra.map(buildRow).join("")}</div>
             <button type="button" class="updates-more-btn" id="btnLandingUpdatesMore" aria-expanded="false">+${extra.length} lần cập nhật khác hôm nay ▾</button>`
          : "";
        landingBar.innerHTML = `${topTwo.map(buildRow).join("")}${extraHtml}`;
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

    // 1b. Seat Radar Slide-Over Drawer (horizontal swipe-right on mobile/touch)
    const radarBackdrop = $("radarDrawer");
    const radarPanel = radarBackdrop?.querySelector(".drawer-panel");
    if (radarBackdrop && radarPanel) {
      attachSwipeToDismiss(radarPanel, {
        axis: "x",
        backdropEl: radarBackdrop,
        isEnabled: (e) => !radarBackdrop.hidden && isTouchOrMobile(e),
        getScrollEl: () => radarPanel.querySelector(".drawer-body"),
        dismissThreshold: 110,
        velocityThreshold: 0.11,
        onDismiss: () => closeRadarDrawer(),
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
        getScrollEl: () => card,
        dismissThreshold: 96,
        velocityThreshold: 0.11,
        onDismiss: () => closeModal(backdrop, false),
      });
    });
  }

  // Initialize Group B interaction managers once at boot
  initRoadmapTctlGateLinking();
  initFastTooltipManager();
  initMobileSwipeDismiss();
  syncSfxToggleUi();

  // Load persisted custom blocks before initial state hydration
  state.customBlocks = loadCustomBlocks();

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
})();

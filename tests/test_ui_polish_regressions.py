"""Regression tests for the 5-phase web UI audit fixes (contrast, modals, mobile, a11y, docs/error)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
INDEX_HTML = WEB_DIR / "index.html"
STYLES_CSS = WEB_DIR / "styles.css"
APP_JS = WEB_DIR / "app.js"
DOCS_HTML = WEB_DIR / "docs.html"
ERROR_HTML = WEB_DIR / "error.html"


def _hex_rgb(h: str) -> tuple[int, int, int]:
    return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))


def _blend(
    fg: tuple[int, int, int], bg: tuple[int, int, int], alpha: float
) -> tuple[int, int, int]:
    return (
        round(fg[0] * alpha + bg[0] * (1.0 - alpha)),
        round(fg[1] * alpha + bg[1] * (1.0 - alpha)),
        round(fg[2] * alpha + bg[2] * (1.0 - alpha)),
    )


def _lum(rgb: tuple[int, int, int]) -> float:
    def _lin(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(rgb[0]) + 0.7152 * _lin(rgb[1]) + 0.0722 * _lin(rgb[2])


def _contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _parse_rgba(raw: str) -> tuple[int, int, int, float]:
    m = re.search(r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([0-9.]+)\s*\)", raw)
    assert m, f"Expected rgba(...), got: {raw}"
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), float(m.group(4)))


def test_dark_theme_ink_muted_and_active_pills_wcag_aa() -> None:
    """All 4 dark curated themes + custom dark baseline pass >= 4.5:1 for --ink-muted on every surface."""
    css = STYLES_CSS.read_text(encoding="utf-8")

    for theme_sel in (
        'html[data-theme="pure-black"]',
        'html[data-theme="graphite-amber"]',
        'html[data-theme="obsidian-pine"]',
        'html[data-theme="noir-burgundy"]',
        'html[data-theme="custom"][data-scheme="dark"]',
    ):
        idx = css.index(theme_sel)
        body = css[css.index("{", idx) + 1 : css.index("}", idx)]
        toks = {
            m.group(1): m.group(2).strip() for m in re.finditer(r"(--[a-z0-9-]+):\s*([^;]+);", body)
        }
        mut = _hex_rgb(toks["--ink-muted"])
        card = _hex_rgb(toks["--card-bg"])
        flt = _hex_rgb(toks["--surface-float"])
        wr, wg, wb, wa = _parse_rgba(toks["--glass-well"])
        br, bg, bb, ba = _parse_rgba(toks["--btn-sec-bg"])

        well_on_float = _blend((wr, wg, wb), flt, wa)
        btn_on_card = _blend((br, bg, bb), card, ba)
        btn_on_float = _blend((br, bg, bb), flt, ba)

        for label, surf in (
            ("card", card),
            ("float", flt),
            ("well@float", well_on_float),
            ("btn@card", btn_on_card),
            ("btn@float", btn_on_float),
        ):
            ratio = _contrast(mut, surf)
            assert ratio >= 4.5, f"{theme_sel} --ink-muted on {label} failed AA: {ratio:.2f}"

    # Active topbar tab count pill uses opaque --accent + --on-accent (never mixes toward --on-accent)
    assert ".workspace-mode-btn.is-active .count-pill {" in css
    pill_idx = css.index(".workspace-mode-btn.is-active .count-pill {")
    pill_body = css[pill_idx : css.index("}", pill_idx)]
    assert "background: var(--accent);" in pill_body
    assert "color: var(--on-accent);" in pill_body
    assert "color-mix(in srgb, var(--accent) 84%, var(--on-accent))" not in pill_body

    # Global readable placeholder and full opacity on compare/slot/steps/excluded/radar text rules
    assert "input::placeholder,\ntextarea::placeholder {" in css
    for sel in (
        ".plan-card .plan-compare-btn {",
        ".slot-catalog,\n.slot-cat {",
        ".week-tag,\n.slot-week {",
        ".excluded-cat-chip-cnt {",
        "tr.steps-keep-row td {",
        ".steps-keep-table td {",
        ".radar-grp-chip.is-other-prefix {",
    ):
        s_idx = css.index(sel)
        s_body = css[s_idx : css.index("}", s_idx)]
        assert "opacity: 1;" in s_body, f"{sel} must enforce opacity: 1"
        assert not re.search(r"opacity:\s*0\.", s_body), f"{sel} still uses fractional opacity"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_custom_theme_studio_wcag_aa_on_elevated_wells_and_slots_node() -> None:
    """Custom Dark & Light Studio guarantee >= 4.5:1 for muted ink, accent-ink on accent-soft, and slot inks."""
    js = APP_JS.read_text(encoding="utf-8")
    start = js.index('const THEME_STORAGE_KEY = "bkplan_theme";')
    end = js.index("function prefersReducedMotion()")
    engine_src = js[start:end]

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const engineSrc = fs.readFileSync(0, "utf8");

const props = new Map();
const root = {
  dataset: { theme: "pure-black", scheme: "dark" },
  style: {
    colorScheme: "dark",
    setProperty: (k, v) => props.set(k, String(v)),
    removeProperty: (k) => props.delete(k),
  },
};
const sandbox = {
  localStorage: { _m: new Map(), getItem(k) { return this._m.get(k) ?? null; }, setItem(k, v) { this._m.set(k, String(v)); }, removeItem(k) { this._m.delete(k); } },
  CustomEvent: function (t, i) { this.type = t; this.detail = i?.detail ?? null; },
  window: { matchMedia: () => ({ matches: false, addEventListener: () => {} }), dispatchEvent: () => {} },
  document: { activeElement: null, documentElement: root, querySelector: () => null, querySelectorAll: () => [], getElementById: () => null },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(engineSrc, sandbox);
const api = sandbox.window.BKPlanTheme;

function hexToRgb(h) {
  return [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
}
function parseColorOver(raw, bg) {
  if (raw.startsWith("#")) return hexToRgb(raw);
  const m = raw.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)/);
  if (!m) throw new Error("Unparseable color: " + raw);
  const a = m[4] === undefined ? 1 : Number(m[4]);
  return [
    Math.round(Number(m[1]) * a + bg[0] * (1 - a)),
    Math.round(Number(m[2]) * a + bg[1] * (1 - a)),
    Math.round(Number(m[3]) * a + bg[2] * (1 - a)),
  ];
}
function lum(rgb) {
  const f = (c) => { const s = c / 255; return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); };
  return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2]);
}
function cr(a, b) {
  const la = lum(a), lb = lum(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

const combos = [
  { canvas: "#000000", accent: "#60a5fa", surfaceStyle: "layered" },
  { canvas: "#000000", accent: "#dc2626", surfaceStyle: "layered" },
  { canvas: "#111114", accent: "#a78bfa", surfaceStyle: "glass" },
  { canvas: "#121110", accent: "#f0b84c", surfaceStyle: "contrast" },
  { canvas: "#121110", accent: "#ea580c", surfaceStyle: "contrast", slotPalette: "vivid" },
  { canvas: "#18181b", accent: "#059669", surfaceStyle: "layered" },
  { canvas: "#1a1f2b", accent: "#38d9c4", surfaceStyle: "solid", slotPalette: "vivid" },
  { canvas: "#f4f1e8", accent: "#703517", surfaceStyle: "layered" },
  { canvas: "#f4f1e8", accent: "#b45309", surfaceStyle: "layered", slotPalette: "vivid" },
  { canvas: "#ffffff", accent: "#2563eb", surfaceStyle: "solid", slotPalette: "vivid" },
  { canvas: "#ffffff", accent: "#dc2626", surfaceStyle: "layered", slotPalette: "vivid" },
  { canvas: "#f8fafc", accent: "#0284c7", surfaceStyle: "glass", slotPalette: "vivid" },
];

for (const cfg of combos) {
  api.setCustom(cfg, false);
  const card = hexToRgb(props.get("--card-bg"));
  const elev = hexToRgb(props.get("--surface-float"));
  const pane = parseColorOver(props.get("--glass-pane"), hexToRgb(props.get("--canvas")));
  const recessed = parseColorOver(props.get("--glass-recessed"), hexToRgb(props.get("--canvas")));
  const mut = hexToRgb(props.get("--ink-muted"));
  const acc = hexToRgb(props.get("--accent"));
  const onAcc = hexToRgb(props.get("--on-accent"));
  const accInk = hexToRgb(props.get("--accent-ink"));
  const accSoftOnCard = parseColorOver(props.get("--accent-soft"), card);
  const accSoftOnPane = parseColorOver(props.get("--accent-soft"), pane);
  const accSoftOnRec = parseColorOver(props.get("--accent-soft"), recessed);
  const wellOnElev = parseColorOver(props.get("--glass-well"), elev);

  if (cr(onAcc, acc) < 4.5) {
    console.error("FAIL on-accent on accent", cfg, cr(onAcc, acc));
    process.exit(1);
  }
  if (cr(mut, wellOnElev) < 4.5) {
    console.error("FAIL ink-muted on well@elev", cfg, cr(mut, wellOnElev));
    process.exit(1);
  }
  for (const [label, bg] of [
    ["accent-soft@card", accSoftOnCard],
    ["accent-soft@pane", accSoftOnPane],
    ["accent-soft@recessed", accSoftOnRec],
  ]) {
    if (cr(accInk, bg) < 4.55) {
      console.error("FAIL accent-ink on " + label, cfg, cr(accInk, bg));
      process.exit(1);
    }
  }
  for (const [inkVar, slotVar, softVar] of [
    ["--emerald-ink", "--slot-focus-bg", "--emerald-soft"],
    ["--amber-ink", "--slot-swap-bg", "--amber-soft"],
    ["--rose-ink", "--slot-retake-bg", "--rose-soft"],
    ["--teal-ink", "--slot-light-bg", "--teal-soft"],
  ]) {
    const fg = hexToRgb(props.get(inkVar));
    const bgSlot = parseColorOver(props.get(slotVar), card);
    const bgSoftOnHighlight = parseColorOver(props.get(softVar), accSoftOnCard);
    if (cr(fg, bgSlot) < 4.5) {
      console.error("FAIL semantic slot contrast", cfg, inkVar, slotVar, cr(fg, bgSlot));
      process.exit(1);
    }
    if (cr(fg, bgSoftOnHighlight) < 4.5) {
      console.error("FAIL semantic pill on highlighted row", cfg, inkVar, softVar, cr(fg, bgSoftOnHighlight));
      process.exit(1);
    }
  }
}
console.log(JSON.stringify({ ok: true, tested: combos.length }));
"""
    proc = subprocess.run(
        ["node", "-e", harness],
        input=engine_src,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"Node custom theme check failed:\n{proc.stderr}\n{proc.stdout}"
    assert json.loads(proc.stdout.strip())["ok"] is True


def test_modal_toast_radar_focus_and_scroll_contracts() -> None:
    """Verify Toast z-index above modals, Radar modal focus/shortcut trap, getFocusable, and Escape restore."""
    css = STYLES_CSS.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")

    # Toast sits above modals/popovers (z=150) and doesn't block underlying clicks
    toast_idx = css.index(".toast-region {")
    toast_body = css[toast_idx : css.index("}", toast_idx)]
    assert "z-index: 150;" in toast_body
    assert "pointer-events: none;" in toast_body
    toast_card_idx = css.index(".toast {")
    toast_card_body = css[toast_card_idx : css.index("}", toast_card_idx)]
    assert "pointer-events: auto;" in toast_card_body

    # Backdrop scroll-lock + expanded getFocusable (excludes tabindex="-1" & aria-hidden)
    assert "body.has-open-modal {" in css
    assert 'document.body.classList.add("has-open-modal")' in js
    assert 'document.body.classList.remove("has-open-modal")' in js
    gf_idx = js.index("function getFocusable(container)")
    gf_body = js[gf_idx : gf_idx + 460]
    for sel in (
        "a[href]",
        "textarea:not([disabled])",
        "summary",
        'el.getAttribute("tabindex") !== "-1"',
        'el.getAttribute("aria-hidden") !== "true"',
    ):
        assert sel in gf_body, f"getFocusable missing {sel}"

    # Shared trapFocusTab pulls stray focus back inside active modal/rubricPopover/inlineHelpPopover
    assert "function trapFocusTab(ev, container)" in js
    trap_idx = js.index("function trapFocusTab(ev, container)")
    trap_body = js[trap_idx : trap_idx + 420]
    assert "!container.contains(document.activeElement)" in trap_body
    rubric_click_idx = js.index('$("btnRubric")?.addEventListener("click"')
    rubric_click_body = js[rubric_click_idx : rubric_click_idx + 450]
    assert "firstFocusable.focus()" in rubric_click_body

    # Radar modal routes through openModal / closeModal (including resetRadarClientState) with no duplicate Escape
    radar_open_idx = js.index("async function openRadarModal(")
    radar_open_body = js[radar_open_idx : radar_open_idx + 420]
    assert "openModal(modal," in radar_open_body
    radar_close_idx = js.index("function closeRadarModal(")
    radar_close_body = js[radar_close_idx : radar_close_idx + 350]
    assert "closeModal(modal," in radar_close_body
    radar_reset_idx = js.index("function resetRadarClientState()")
    radar_reset_end = js.index("async function toggleSessionWatch(", radar_reset_idx)
    radar_reset_body = js[radar_reset_idx:radar_reset_end]
    assert "closeModal(modal, false)" in radar_reset_body
    assert 'if (e.key === "Escape" && $("radarModal") && !$("radarModal").hidden)' not in js
    assert 'state.activeModal === $("radarModal")' in js

    # Inline help scroll debounce across all 3 scroll listeners
    assert "function handleInlineHelpScroll()" in js
    assert "inlineHelpOpenedAt" in js
    assert "inlineHelpScrollOrigin" in js
    assert "maxDelta <= 12" in js


def test_mobile_export_touch_targets_nav_and_disjoint_week_contracts() -> None:
    """Verify mobile PNG button, >=24px WCAG 2.5.8 targets, 16px mobile inputs, mobileTab & disjoint overlap."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    css = STYLES_CSS.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")

    # Mobile export PNG button wired
    assert 'id="btnOpenExportPngMobile"' in html
    assert '$("btnOpenExportPngMobile")?.addEventListener("click"' in js

    # MobileTab separates roadmap & excluded from steps and hides left-rail on both
    assert 'else if (state.stageView === "roadmap") state.mobileTab = "roadmap";' in js
    assert 'else if (state.stageView === "excluded") state.mobileTab = "excluded";' in js
    assert 'body[data-mobile-tab="roadmap"] .left-rail,' in css
    assert 'body[data-mobile-tab="excluded"] .left-rail,' in css

    # 16px mobile input floor to stop iOS Safari auto-zoom
    assert (
        'input:not([type="checkbox"]):not([type="radio"]):not([type="range"]):not([type="color"]),'
        in css
    )
    assert "font-size: 16px !important;" in css

    # WCAG 2.5.8 >= 24px controls (incl. share-course-check, inline-help-more, gpa-scale-summary, smart-why-btn, sfx slider)
    assert "width: 28px;\n  height: 33px;" in css  # .gpa-track-target-pin
    assert "width: 24px;\n  height: 24px;\n  min-width: 24px;\n  min-height: 24px;" in css
    assert ".gpa-retake-check,\n.share-course-check {" in css
    for sel in (
        ".gpa-scale-summary {",
        ".share-select-toggle {",
        ".smart-why-btn {",
        ".inline-help-more {",
    ):
        s_idx = css.index(sel)
        s_body = css[s_idx : css.index("}", s_idx)]
        assert "min-height: 24px;" in s_body, f"{sel} missing WCAG 2.5.8 min-height: 24px"
    sfx_idx = css.index(".settings-sfx-slider {")
    assert "height: 24px;" in css[sfx_idx : css.index("}", sfx_idx)]
    assert ".tt-cell-overlap-grid .week-tag.is-disjoint-week {" in css
    assert "order: -1;" in css


def test_css_a11y_hygiene_docs_and_error_editorial_contracts() -> None:
    """Zero pulsing-dot, zero outline:none, zero undefined CSS vars, gated hovers, clean headings & SVGs."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    css = STYLES_CSS.read_text(encoding="utf-8")
    docs = DOCS_HTML.read_text(encoding="utf-8")
    err = ERROR_HTML.read_text(encoding="utf-8")

    # No pulsing dot, no outline: none, no emerald dark-glow on TM / DKMH CTA buttons
    assert "updatesDotPulse" not in css
    assert ".topbar-updates-btn:not(.has-unread) .updates-dot" in css
    assert re.search(r"outline\s*:\s*none", css) is None
    for cta_sel in (
        ".steps-launch-btn.is-tm-ready:not(:disabled) {",
        ".tm-primary-install-btn.btn-primary {",
        ".steps-launch-btn.is-tm-ready:not(:disabled):hover,\n  .tm-primary-install-btn.btn-primary:hover {",
    ):
        c_idx = css.index(cta_sel)
        c_body = css[c_idx : css.index("}", c_idx)]
        assert "color-mix(in srgb, var(--emerald)" not in c_body, f"Dark glow left in {cta_sel}"

    # Zero undefined CSS variables (excluding inline-styled custom properties)
    defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", css))
    inline_ok = {"--sw-canvas", "--sw-surface", "--sw-accent", "--dot-color"}
    undefined = {
        m.group(1)
        for m in re.finditer(r"var\((--[a-z0-9-]+)\)", css)
        if m.group(1) not in defined and m.group(1) not in inline_ok
    }
    assert undefined == set(), f"Undefined CSS variables in styles.css: {undefined}"

    # Zero px line-heights and zero fixed bare 1fr grid tracks
    assert re.search(r"line-height\s*:\s*\d+(?:\.\d+)?px", css) is None
    bare_1fr = [
        ln.strip()
        for ln in css.splitlines()
        if "grid-template-columns" in ln and "1fr" in ln and "minmax(" not in ln
    ]
    assert bare_1fr == [], f"Found bare 1fr grid-template-columns: {bare_1fr}"

    # Zero decorative SVGs without aria-hidden in index.html
    missing_svg_ah = [
        m.group(0)
        for m in re.finditer(r"<svg\b[^>]*>", html)
        if "aria-hidden" not in m.group(0) and "aria-label" not in m.group(0)
    ]
    assert missing_svg_ah == [], f"SVGs missing aria-hidden: {missing_svg_ah[:5]}"

    # Semantic headings & required ARIA labels in index.html
    assert '<h1 class="sr-only" id="workspaceHeading">' in html
    assert '<h1 class="scan-screen-title" id="scanScreenTitle">' in html
    assert '<h2 class="bento-title">Quét HTTP chỉ đọc</h2>' in html
    for marker in (
        'id="btnToggleTmSettings" aria-expanded="false" aria-controls="tmAdvancedActions" aria-label=',
        'id="btnToggleConflicts" aria-expanded="true" aria-controls="conflictList" aria-label=',
        'id="btnRadarToggleOpts" aria-expanded="false" aria-controls="radarFilterOptions" aria-label=',
        'id="inpJsonUpload" accept=".json,application/json" aria-label=',
        'aria-label="Tối đa 1 môn cải thiện"',
    ):
        assert marker in html, f"Missing ARIA marker in index.html: {marker}"

    # /docs editorial polish: viewport-fit=cover, 64ch, pretty/balance, no left accent bar, targeted reduced-motion
    assert "viewport-fit=cover" in docs
    assert "max-width: 64ch;" in docs
    assert "text-wrap: pretty;" in docs
    assert "text-wrap: balance;" in docs
    assert "inset 3px 0 0 var(--accent)" not in docs
    assert "<h3>Tầng 1 · Bắt buộc</h3>" in docs
    assert "<h3>Tìm môn theo tên/mã, trải nhóm lớp &amp; báo lỗi ngay</h3>" in docs
    rm_idx = docs.index("@media (prefers-reduced-motion: reduce)")
    rm_block = docs[rm_idx : rm_idx + 420]
    assert "transition: none !important;" not in rm_block

    # /error crisp integer px typography (zero fractional rem font sizes)
    assert re.search(r"font-size\s*:\s*[^;]*rem", err) is None
    assert "font-size: 24px;" in err
    assert "font-size: 14px;" in err
    assert "@media (hover: hover) and (pointer: fine)" in err
    assert "@media (hover: hover) and (pointer: fine)" in docs


def test_scrim_ui_redesign_phase3_contracts() -> None:
    """Guard Phase 3 Scrim UI fixes: gear button, scrim tokens, campus opacity, GPA ticks, health label."""
    web_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
    tokens = (web_dir / "css" / "00_tokens.css").read_text(encoding="utf-8")
    updates = (web_dir / "css" / "01_basecomponents_c_updates.css").read_text(encoding="utf-8")
    a11y = (web_dir / "css" / "11_accessibility.css").read_text(encoding="utf-8")
    campus = (web_dir / "css" / "01_campus_scene.css").read_text(encoding="utf-8")
    drawers = (web_dir / "css" / "05a_drawers_and_login_modals.css").read_text(encoding="utf-8")
    rescue = (web_dir / "css" / "03d_planner_rescue_and_glow.css").read_text(encoding="utf-8")
    gpa_css = (web_dir / "css" / "07_gpa_studio.css").read_text(encoding="utf-8")
    monitor_js = (web_dir / "js" / "15_mybk_monitor.js").read_text(encoding="utf-8")
    index_html = (web_dir / "index.html").read_text(encoding="utf-8")

    # P0 #1: Clean 34x34 icon-only gear button without visible colliding text
    assert ".settings-trigger-text {\n  display: none;\n}" in a11y
    gear_block = updates[
        updates.index(".settings-gear-btn {") : updates.index(".settings-gear-btn {") + 220
    ]
    assert "width: 34px;" in gear_block and "height: 34px;" in gear_block

    # P0 #2 & P1 #3: Natural campus height & 50% dark glass, softened scrim on light themes
    assert "--campus-height: clamp(86px, 14dvh, 176px);" in campus
    assert "--campus-clear: 50%;" in campus
    assert (
        'html[data-scheme="light"] .campus-scene[data-glass]:not([hidden]) ~ .app-shell' in campus
    )
    assert (
        'id="campusGlass" class="settings-sfx-slider" min="0" max="75" step="5" value="50"'
        in index_html
    )

    # P1 #6: No ambiguous "..." short label on health pill
    assert 'id="mybkHealthShort">MyBK</span>' in index_html
    assert 'shortText: "MyBK"' in monitor_js

    # P2 #7: Unified scrim & z-index tokens wired across modals, drawers, and dialogs
    for tok in ("--scrim-modal:", "--scrim-drawer:", "--z-modal: 70;"):
        assert tok in tokens, f"Missing token {tok} in 00_tokens.css"
    assert "var(--scrim-drawer, var(--backdrop-scrim))" in drawers
    assert "var(--scrim-modal, var(--backdrop-scrim))" in drawers
    assert "var(--scrim-modal, var(--backdrop-scrim))" in rescue

    # P2 #8: GPA axis tick buttons have gap between number and classification label
    axis_block = gpa_css[
        gpa_css.index(".gpa-axis-mark.is-btn {") : gpa_css.index(".gpa-axis-mark.is-btn {") + 180
    ]
    assert "gap: 4px;" in axis_block


def test_live_ui_audit_wave4_polish_contracts() -> None:
    """Guard 11 live UI audit fixes across topbar, modals, rail, roadmap, steps, and share."""
    web_dir = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
    responsive = (web_dir / "css" / "10_responsive.css").read_text(encoding="utf-8")
    controls = (web_dir / "css" / "01_basecomponents_b_controls.css").read_text(encoding="utf-8")
    rail = (web_dir / "css" / "03a_planner_workspace_and_rail.css").read_text(encoding="utf-8")
    roadmap = (web_dir / "css" / "08_roadmap_and_zero_credit.css").read_text(encoding="utf-8")
    monitor = (web_dir / "css" / "09_monitor_and_radar.css").read_text(encoding="utf-8")
    a11y = (web_dir / "css" / "11_accessibility.css").read_text(encoding="utf-8")
    steps_css = (web_dir / "css" / "04_dkmh_steps_and_excluded.css").read_text(encoding="utf-8")
    radar_js = (web_dir / "js" / "16_seat_radar.js").read_text(encoding="utf-8")
    rail_js = (web_dir / "js" / "04b_rubric_summer_rails.js").read_text(encoding="utf-8")
    index_html = (web_dir / "index.html").read_text(encoding="utf-8")

    assert ".campus-trigger span {" not in responsive
    assert "@media (min-width: 981px) and (max-width: 1100px)" in responsive
    assert "max-width: 224px;" in monitor
    assert "max-width: 148px;" not in monitor
    assert "max-width: 132px;" not in responsive
    assert "grid-template-rows: subgrid;" in roadmap
    assert (
        "flex-wrap: wrap;"
        in rail[rail.index("#candidateRoleChips {") : rail.index("#candidateRoleChips {") + 100]
    )
    assert ".rm-block-card .rm-progress-track {\n  margin-top: auto;\n}" in roadmap
    assert ".rm-card:first-child:has(.roadmap-blocks-grid.is-sparse)" not in roadmap
    assert "max-width: 760px;" not in roadmap
    assert "flex-wrap: nowrap;" in steps_css
    assert ".ui-switch-inline:has(.ui-switch-input:disabled)" in controls
    assert "-moz-appearance: none;" in controls
    assert 'id="shareCodeOutput" class="mono share-code-output" rows="4"' in index_html
    assert "margin-left: auto;" in a11y[a11y.index(".export-menu-chevron {") :]
    assert '!$("radarCourseSuggest").hidden' in radar_js
    assert ">· ${Number(cl.variant_count)} cách xếp</span>" not in rail_js

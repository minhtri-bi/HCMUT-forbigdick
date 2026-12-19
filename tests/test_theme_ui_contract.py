from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
INDEX_HTML = WEB_DIR / "index.html"
APP_JS = WEB_DIR / "app.js"

EXPECTED_THEMES = [
    ("pure-black", "dark", "#000000"),
    ("graphite-amber", "dark", "#121110"),
    ("obsidian-pine", "dark", "#070d0a"),
    ("noir-burgundy", "dark", "#0f090b"),
    ("warm-paper", "light", "#f4f1e8"),
    ("swiss-ash", "light", "#f3f3f4"),
]

EXPECTED_CUSTOM_BASES = ["#000000", "#111114", "#f4f1e8", "#ffffff"]
EXPECTED_CUSTOM_ACCENTS = [
    "#f4f4f5",
    "#f0b84c",
    "#38d9c4",
    "#e27ec0",
    "#a78bfa",
    "#fb923c",
    "#34d399",
    "#60a5fa",
]

EXPECTED_CUSTOM_CSS_VARS = [
    "--canvas",
    "--bg-mesh",
    "--ink",
    "--ink-secondary",
    "--ink-muted",
    "--accent",
    "--accent-hover",
    "--on-accent",
    "--accent-soft",
    "--accent-border",
    "--accent-ring",
    "--accent-ink",
    "--accent-glow",
    "--accent-shadow",
    "--brand-bg",
    "--brand-fg",
    "--brand-border",
    "--brand-arrow",
    "--title-accent-ink",
    "--beam-1",
    "--beam-2",
    "--beam-3",
    "--glass-recessed",
    "--glass-pane",
    "--glass-card",
    "--glass-elevated",
    "--glass-well",
    "--glass-hover",
    "--surface-calm",
    "--surface-float",
    "--surface-disabled",
    "--blur-recessed",
    "--blur-pane",
    "--blur-card",
    "--blur-elevated",
    "--glass-border",
    "--glass-border-strong",
    "--border-float",
    "--hairline",
    "--hairline-strong",
    "--specular-rim",
    "--specular-rim-soft",
    "--control-bg",
    "--control-bg-hover",
    "--card-bg",
    "--card-bg-hover",
    "--subcard-bg",
    "--table-bg",
    "--table-head-bg",
    "--seg-active-bg",
    "--btn-sec-bg",
    "--btn-sec-hover",
    "--bar-tint",
    "--well-hover",
    "--select-option-bg",
    "--toast-bg",
    "--switch-track",
    "--switch-track-border",
    "--switch-thumb-checked",
    "--seat-tag-bg",
    "--gpa-dot-ring",
    "--scrollbar-thumb",
    "--scrollbar-thumb-hover",
    "--shadow-sm",
    "--shadow-md",
    "--shadow-lg",
    "--shadow-float",
    "--control-radius",
    "--radius-sm",
    "--radius-md",
    "--radius-lg",
    "--radius-xl",
    "--radius-2xl",
    "--emerald",
    "--emerald-live",
    "--on-emerald",
    "--emerald-soft",
    "--emerald-border",
    "--emerald-ink",
    "--amber",
    "--amber-soft",
    "--amber-border",
    "--amber-ink",
    "--rose",
    "--on-rose",
    "--rose-soft",
    "--rose-border",
    "--rose-ink",
    "--teal",
    "--teal-soft",
    "--teal-border",
    "--teal-ink",
    "--slot-d1-dot",
    "--slot-d1-bg",
    "--slot-d1-border",
    "--slot-d1-ink",
    "--slot-swap-bg",
    "--slot-swap-border",
    "--slot-focus-bg",
    "--slot-focus-border",
    "--slot-retake-bg",
    "--slot-retake-border",
    "--slot-light-bg",
    "--slot-light-border",
]

FORBIDDEN_OCEAN_BLUE_RE = re.compile(
    r"(dce4f0|0066dc|3b96ff|38bdf8|0b111e|0f172a|0b4ea2|09101f|121f3a|edf4fc|f9fbff)",
    re.IGNORECASE,
)


def _extract_head_bootstrap_script(html: str) -> str:
    head_match = re.search(r"<head>(.*?)</head>", html, re.DOTALL | re.IGNORECASE)
    assert head_match is not None, "<head> block not found"
    head = head_match.group(1)
    script_match = re.search(r"<script>(.*?)</script>", head, re.DOTALL | re.IGNORECASE)
    assert script_match is not None, "inline anti-FOUC <script> not found in <head>"
    css_pos = head.find("/static/styles.css")
    assert css_pos != -1, "styles.css link not found in <head>"
    assert script_match.start() < css_pos, "anti-FOUC script must run before styles.css"
    return script_match.group(1)


def _extract_theme_engine_block(js: str) -> str:
    start = js.index('const THEME_STORAGE_KEY = "bkplan_theme";')
    end = js.index("function prefersReducedMotion()")
    return js[start:end]


def test_index_html_default_pure_black_and_switcher_contract() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")

    # Default Pure Black static attributes, obsidian favicon, and cache-bust version
    assert '<html lang="vi" data-theme="pure-black" data-scheme="dark">' in html
    assert '<meta name="theme-color" content="#000000">' in html
    assert "fill='%2309090B'" in html
    assert 'fill="currentColor"' in html
    assert 'stroke="var(--brand-arrow, #3ecf8e)"' in html
    assert 'stop-color="var(--accent)"' in html
    m_css_v = re.search(r"/static/styles\.css\?v=(\w+)", html)
    m_sfx_v = re.search(r"/static/sfx\.js\?v=(\w+)", html)
    m_app_v = re.search(r"/static/app\.js\?v=(\w+)", html)
    assert m_css_v and m_sfx_v and m_app_v
    assert m_css_v.group(1) == m_sfx_v.group(1) == m_app_v.group(1)

    # Accessible Theme Switcher & Custom Theme Studio DOM contract
    for marker in (
        'id="themeAnchor"',
        'id="btnThemeToggle"',
        'aria-controls="themePopover"',
        'aria-haspopup="dialog"',
        'id="themeTriggerSwatches"',
        'id="themeTriggerLabel"',
        'id="themePopover"',
        'id="themePopSub"',
        'id="btnCloseTheme"',
        'id="themeModeTabs"',
        'role="tablist"',
        'id="tabThemePresets"',
        'aria-controls="themePresetsPanel"',
        'data-theme-tab="presets"',
        'id="tabThemeCustom"',
        'aria-controls="themeCustomPanel"',
        'data-theme-tab="custom"',
        'id="themeCustomTabDot"',
        'id="themePresetsPanel"',
        'aria-labelledby="tabThemePresets"',
        'id="themeRadioGroup"',
        'role="radiogroup"',
        'id="themeCustomPanel"',
        'aria-labelledby="tabThemeCustom"',
        'id="customStudioStatus"',
        'id="customStatusText"',
        'id="customSchemeBadge"',
        'id="btnCustomApply"',
        'id="customCanvasPicker"',
        'id="customCanvasPreview"',
        'id="customCanvasHex"',
        'id="customBasePresets"',
        'id="customAutoSurface"',
        'id="customSurfaceControls"',
        'id="customSurfacePicker"',
        'id="customSurfacePreview"',
        'id="customSurfaceHex"',
        'id="customAccentPicker"',
        'id="customAccentPreview"',
        'id="customAccentHex"',
        'id="customAccentDots"',
        'id="customContrastBar"',
        'id="customContrastInkVal"',
        'id="customContrastInkGrade"',
        'id="customAccentBtnSample"',
        'id="customContrastAccentVal"',
        'id="customContrastAccentGrade"',
        'id="customContrastSepVal"',
        'id="customContrastSepGrade"',
        'id="customCraftControls"',
        'id="customSurfaceStyleGroup"',
        'id="customRadiusGroup"',
        'id="customSlotPaletteGroup"',
        'id="customAtmosphereGroup"',
        'id="customAutoGuard"',
        'id="customGuardBadge"',
        'id="customSavedSection"',
        'id="customSavedList"',
        'id="btnCustomSavePreset"',
        'id="customImportRow"',
        'id="inpCustomThemeCode"',
        'id="btnCustomImportApply"',
        'id="btnCustomCopyCode"',
        'id="btnCustomPasteCode"',
        'id="btnCustomSeedFromPreset"',
        'id="btnCustomReset"',
    ):
        assert marker in html

    # All 6 curated themes present in order
    found_choices = re.findall(r'data-theme-choice="([^"]+)"', html)
    assert found_choices == [theme_id for theme_id, _, _ in EXPECTED_THEMES]

    # Quick base chips (4) & accent quick-dots (8) present in exact order
    found_bases = re.findall(r'data-custom-base="([^"]+)"', html)
    assert [b.lower() for b in found_bases] == EXPECTED_CUSTOM_BASES
    found_accents = re.findall(r'data-custom-accent="([^"]+)"', html)
    assert [a.lower() for a in found_accents] == EXPECTED_CUSTOM_ACCENTS

    # Zero ocean-blue leftovers in HTML, JS & Docs
    assert FORBIDDEN_OCEAN_BLUE_RE.search(html) is None
    js = APP_JS.read_text(encoding="utf-8")
    assert FORBIDDEN_OCEAN_BLUE_RE.search(js) is None
    docs = (WEB_DIR / "docs.html").read_text(encoding="utf-8")
    assert FORBIDDEN_OCEAN_BLUE_RE.search(docs) is None
    for theme_id, _, _ in EXPECTED_THEMES:
        assert f'html[data-theme="{theme_id}"]' in docs


def test_app_js_theme_api_and_canvas_palettes_contract() -> None:
    js = APP_JS.read_text(encoding="utf-8")

    for marker in (
        'const THEME_STORAGE_KEY = "bkplan_theme";',
        'const CUSTOM_THEME_STORAGE_KEY = "bkplan_custom_theme_v1";',
        'const DEFAULT_THEME_ID = "pure-black";',
        'const CUSTOM_THEME_ID = "custom";',
        "CUSTOM_CSS_VARS",
        "clearCustomThemeStyles",
        "deriveCustomTheme",
        "setCustomTheme",
        "resetCustomTheme",
        "seedCustomFromPreset",
        "syncCustomStudioUi",
        "setThemePopoverTab",
        "window.BKPlanTheme",
        "getCustom:",
        "setCustom:",
        "resetCustom:",
        "seedCustomFrom:",
        "customVarNames:",
        '"bkplan:themechange"',
        "CANVAS_THEME_PALETTES",
        "buildCustomCanvasPalette",
        "resolveCanvasPalette",
        "openThemePopover",
        "closeThemePopover",
    ):
        assert marker in js

    for theme_id, _, _ in EXPECTED_THEMES:
        assert f'"{theme_id}"' in js

    for css_var in EXPECTED_CUSTOM_CSS_VARS:
        assert f'"{css_var}"' in js


def test_runtime_and_exporter_light_roles_match_cyan_theme_tokens() -> None:
    studio = (WEB_DIR / "js" / "01_theme_studio.js").read_text(encoding="utf-8")
    exporter = (WEB_DIR / "js" / "14_wallpaper_exporter.js").read_text(encoding="utf-8")

    # Custom semantic light slots keep the existing dark/light contrast levels,
    # but their hue must stay in the cyan/teal family used by 00_tokens.css.
    assert "teal: { h: 188, s: 0.62, l: 0.74 }" in studio
    assert "teal: { h: 188, s: 0.42, l: 0.44 }" in studio
    assert "teal: { h: 262" not in studio
    assert "teal: { h: 248" not in studio

    expected_light_roles = (
        ("rgba(79, 179, 194, 0.14)", "#4fb3c2"),
        ("rgba(67, 183, 197, 0.14)", "#43b7c5"),
        ("rgba(60, 137, 173, 0.14)", "#3c89ad"),
        ("rgba(70, 181, 196, 0.14)", "#46b5c4"),
        ("rgba(25, 112, 123, 0.10)", "#19707b"),
        ("rgba(40, 109, 120, 0.10)", "#286d78"),
    )
    for bg, stroke in expected_light_roles:
        assert f'light: "{bg}"' in exporter
        assert f'light: "{stroke}"' in exporter

    # Violet remains reserved for explicit user-created custom blocks.
    assert exporter.count('custom: "rgba(167, 139, 250, 0.20)"') == 4
    assert 'custom: "rgba(124, 58, 237, 0.12)"' in exporter
    assert 'custom: "rgba(124, 58, 237, 0.11)"' in exporter


def test_campus_transparency_slider_feeds_workspace_surfaces() -> None:
    css = (WEB_DIR / "css" / "01_campus_scene.css").read_text(encoding="utf-8")

    assert "--campus-glass: color-mix(" in css
    assert (
        "background: linear-gradient(135deg, var(--specular-rim-soft), transparent 44%), var(--campus-glass);"
        in css
    )
    assert css.count("background: var(--campus-glass);") >= 4


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_anti_fouc_bootstrap_and_app_js_syntax_with_node() -> None:
    # 1. Full syntax check on app.js
    syntax_proc = subprocess.run(
        ["node", "--check", str(APP_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax_proc.returncode == 0, syntax_proc.stderr

    # 2. Execute the inline <head> anti-FOUC script across presets, legacy keys,
    #    valid custom dark/light/manual-surface themes, and corrupt custom JSON fallbacks.
    html = INDEX_HTML.read_text(encoding="utf-8")
    bootstrap_js = _extract_head_bootstrap_script(html)

    preset_cases = [
        (None, None, "pure-black", "dark", "#000000"),
        ("", None, "pure-black", "dark", "#000000"),
        ("unknown-theme", None, "pure-black", "dark", "#000000"),
        ("toString", None, "pure-black", "dark", "#000000"),
        ("constructor", None, "pure-black", "dark", "#000000"),
        ("dark", None, "pure-black", "dark", "#000000"),
        ("light", None, "warm-paper", "light", "#f4f1e8"),
        *[(tid, None, tid, scheme, color) for tid, scheme, color in EXPECTED_THEMES],
        # Fail-closed corrupt/invalid custom storage cases -> pure-black with 0 inline vars
        ("custom", None, "pure-black", "dark", "#000000"),
        ("custom", "{not-valid-json", "pure-black", "dark", "#000000"),
        ("custom", "[]", "pure-black", "dark", "#000000"),
        (
            "custom",
            json.dumps({"canvas": "red", "accent": "#a78bfa"}),
            "pure-black",
            "dark",
            "#000000",
        ),
        (
            "custom",
            json.dumps({"canvas": "#000000", "accent": "#12345"}),
            "pure-black",
            "dark",
            "#000000",
        ),
        ("custom", json.dumps({"canvas": "#000000"}), "pure-black", "dark", "#000000"),
    ]

    custom_cases = [
        {
            "name": "valid-dark-auto",
            "storedCustom": json.dumps(
                {
                    "canvas": "#000000",
                    "surface": "#18181f",
                    "autoSurface": True,
                    "accent": "#A78BFA",
                }
            ),
            "expScheme": "dark",
            "expCanvas": "#000000",
            "expAccent": "#a78bfa",
            "expCardBg": "#18181f",
            "expInk": "#f5f5f7",
            "expOnAccent": "#09090b",
            "expMesh": "none",
        },
        {
            "name": "valid-light-auto",
            "storedCustom": json.dumps(
                {"canvas": "#F5F2EB", "autoSurface": True, "accent": "#703517"}
            ),
            "expScheme": "light",
            "expCanvas": "#f5f2eb",
            "expAccent": "#703517",
            "expCardBg": "#fdfcfb",
            "expInk": "#141416",
            "expOnAccent": "#ffffff",
            "expMesh": None,
        },
        {
            "name": "valid-dark-manual-surface",
            "storedCustom": json.dumps(
                {
                    "canvas": "#0d1117",
                    "surface": "#1a2230",
                    "autoSurface": False,
                    "accent": "#38D9C4",
                }
            ),
            "expScheme": "dark",
            "expCanvas": "#0d1117",
            "expAccent": "#38d9c4",
            "expCardBg": "#1a2230",
            "expInk": "#f5f5f7",
            "expOnAccent": "#09090b",
            "expMesh": None,
        },
        {
            "name": "anti-clash-white-on-white-accent",
            "storedCustom": json.dumps(
                {
                    "canvas": "#FFFFFF",
                    "autoSurface": True,
                    "accent": "#F4F4F5",
                    "autoGuard": True,
                }
            ),
            "expScheme": "light",
            "expCanvas": "#ffffff",
            "expAccent": None,
            "expCardBg": "#ffffff",
            "expInk": "#141416",
            "expOnAccent": "#ffffff",
            "expMesh": None,
        },
    ]

    harness = r"""
const vm = require("vm");
const [bootstrapSrc, presetJson, customJson, allowedVarsJson] = process.argv.slice(1);
const presetCases = JSON.parse(presetJson);
const customCases = JSON.parse(customJson);
const allowedVars = new Set(JSON.parse(allowedVarsJson));

function runBoot(storedTheme, storedCustom) {
  let metaContent = "";
  const props = new Map();
  const root = {
    dataset: {},
    style: {
      colorScheme: "",
      setProperty: (k, v) => { props.set(k, String(v)); },
      removeProperty: (k) => { props.delete(k); },
    },
  };
  const sandbox = {
    localStorage: {
      getItem: (k) => {
        if (k === "bkplan_theme") return storedTheme;
        if (k === "bkplan_custom_theme_v1") return storedCustom;
        return null;
      },
    },
    document: {
      documentElement: root,
      querySelector: (sel) =>
        sel === 'meta[name="theme-color"]'
          ? { setAttribute: (_k, v) => { metaContent = v; } }
          : null,
    },
  };
  vm.runInNewContext(bootstrapSrc, sandbox);
  return { root, metaContent, props };
}

for (const [stored, storedCustom, expId, expScheme, expColor] of presetCases) {
  const { root, metaContent, props } = runBoot(stored, storedCustom);
  if (
    root.dataset.theme !== expId ||
    root.dataset.scheme !== expScheme ||
    root.style.colorScheme !== expScheme ||
    metaContent !== expColor ||
    props.size !== 0
  ) {
    console.error("FAIL PRESET/FALLBACK", {
      stored,
      storedCustom,
      got: { theme: root.dataset.theme, scheme: root.dataset.scheme, colorScheme: root.style.colorScheme, metaContent, props: Object.fromEntries(props) },
      exp: { expId, expScheme, expColor },
    });
    process.exit(1);
  }
}

const requiredBootVars = [
  "--canvas", "--bg-mesh", "--ink", "--ink-secondary", "--ink-muted",
  "--accent", "--on-accent", "--card-bg", "--glass-pane", "--glass-card", "--surface-float",
];

for (const c of customCases) {
  const { root, metaContent, props } = runBoot("custom", c.storedCustom);
  if (
    root.dataset.theme !== "custom" ||
    root.dataset.scheme !== c.expScheme ||
    root.style.colorScheme !== c.expScheme ||
    metaContent !== c.expCanvas
  ) {
    console.error("FAIL CUSTOM ATTR", c.name, { theme: root.dataset.theme, scheme: root.dataset.scheme, colorScheme: root.style.colorScheme, metaContent });
    process.exit(1);
  }
  for (const k of props.keys()) {
    if (!allowedVars.has(k)) {
      console.error("FAIL CUSTOM VAR NOT IN CUSTOM_CSS_VARS", c.name, k);
      process.exit(1);
    }
  }
  for (const k of requiredBootVars) {
    if (!props.has(k)) {
      console.error("FAIL MISSING BOOT VAR", c.name, k);
      process.exit(1);
    }
  }
  if (
    props.get("--canvas") !== c.expCanvas ||
    (c.expAccent !== null && props.get("--accent") !== c.expAccent) ||
    (c.expAccent === null && props.get("--accent") === "#f4f4f5") ||
    props.get("--card-bg") !== c.expCardBg ||
    props.get("--ink") !== c.expInk ||
    props.get("--on-accent") !== c.expOnAccent ||
    (c.expMesh !== null && props.get("--bg-mesh") !== c.expMesh)
  ) {
    console.error("FAIL CUSTOM TOKEN VALUES", c.name, Object.fromEntries(props), c);
    process.exit(1);
  }
}
"""
    run_proc = subprocess.run(
        [
            "node",
            "-e",
            harness,
            bootstrap_js,
            json.dumps(preset_cases),
            json.dumps(custom_cases),
            json.dumps(EXPECTED_CUSTOM_CSS_VARS),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run_proc.returncode == 0, run_proc.stderr or run_proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_custom_theme_engine_derivation_wcag_and_cleanup_with_node() -> None:
    js = APP_JS.read_text(encoding="utf-8")
    engine_src = _extract_theme_engine_block(js)

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const engineSrc = payload.engineSrc;
const expectedVars = payload.expectedVars;

const store = new Map();
const props = new Map();
const events = [];
let metaContent = "";

const classListOf = (set) => ({
  add: (c) => set.add(c),
  remove: (c) => set.delete(c),
  toggle: (c, force) => (force === undefined ? (set.has(c) ? set.delete(c) : set.add(c)) : force ? set.add(c) : set.delete(c)),
  contains: (c) => set.has(c),
});

const toggleClasses = new Set();
const dotCanvas = { style: {} };
const dotAccent = { style: {} };
const triggerLabel = { textContent: "" };
const toggleBtn = {
  title: "",
  attrs: {},
  classList: classListOf(toggleClasses),
  setAttribute(k, v) { this.attrs[k] = String(v); },
};

const root = {
  dataset: { theme: "pure-black", scheme: "dark" },
  style: {
    colorScheme: "dark",
    setProperty: (k, v) => { props.set(k, String(v)); },
    removeProperty: (k) => { props.delete(k); },
  },
};

const sandbox = {
  localStorage: {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)); },
    removeItem: (k) => { store.delete(k); },
  },
  CustomEvent: function (type, init) {
    this.type = type;
    this.detail = init ? init.detail : null;
  },
  window: {
    matchMedia: () => ({ matches: false, addEventListener: () => {} }),
    dispatchEvent: (ev) => { events.push(ev); },
  },
  document: {
    activeElement: null,
    documentElement: root,
    querySelector: (sel) =>
      sel === 'meta[name="theme-color"]'
        ? { setAttribute: (_k, v) => { metaContent = v; } }
        : null,
    querySelectorAll: () => [],
    getElementById: (id) => {
      if (id === "btnThemeToggle") return toggleBtn;
      if (id === "themeTriggerLabel") return triggerLabel;
      if (id === "themeTriggerSwatches") {
        return {
          querySelector: (sel) => (sel === ".theme-dot-canvas" ? dotCanvas : sel === ".theme-dot-accent" ? dotAccent : null),
        };
      }
      return null;
    },
  },
};
sandbox.globalThis = sandbox;

vm.runInNewContext(engineSrc, sandbox);
const api = sandbox.window.BKPlanTheme;

function assert(cond, msg) {
  if (!cond) {
    console.error("ASSERT FAILED:", msg);
    process.exit(1);
  }
}

function lum(hex) {
  const r = parseInt(hex.slice(1, 3), 16);
  const g = parseInt(hex.slice(3, 5), 16);
  const b = parseInt(hex.slice(5, 7), 16);
  const f = (c) => { const s = c / 255; return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

function contrast(a, b) {
  const la = lum(a), lb = lum(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

// 1. Exact 42 CUSTOM_CSS_VARS list
assert(JSON.stringify(api.customVarNames()) === JSON.stringify(expectedVars), "customVarNames mismatch");
assert(api.get() === "pure-black" && props.size === 0, "initial load must be pure-black with 0 inline vars");

// 2. Apply dark custom theme -> sets all 42 inline vars, updates trigger & storage
const darkCfg = api.setCustom({ canvas: "#000000", accent: "#a78bfa" }, true);
assert(api.get() === "custom", "expected custom theme active");
assert(root.dataset.scheme === "dark", "expected dark scheme");
assert(metaContent === "#000000", "expected theme-color #000000");
assert(triggerLabel.textContent === "Tự phối", "expected Tự phối trigger label");
assert(toggleClasses.has("is-custom"), "expected is-custom class on trigger");
assert(dotCanvas.style.background === "#000000" && dotAccent.style.background === "#a78bfa", "trigger swatches mismatch");
assert(store.get("bkplan_theme") === "custom", "bkplan_theme not persisted");
assert(JSON.parse(store.get("bkplan_custom_theme_v1")).accent === "#a78bfa", "custom config not persisted");
assert(props.size === expectedVars.length, `expected ${expectedVars.length} inline vars, got ${props.size}`);
for (const v of expectedVars) assert(props.has(v), `missing inline var ${v}`);
assert(events[events.length - 1].detail.custom.accent === "#a78bfa", "themechange missing custom payload");

// 3. Apply light custom theme + manual surface override + re-enable autoSurface
const lightCfg = api.setCustom({ canvas: "#f5f2eb", accent: "#8b4a1e" }, true);
assert(root.dataset.scheme === "light", "expected light scheme for #f5f2eb");
assert(props.get("--ink") === "#141416", "expected crisp dark ink on light canvas");
assert(contrast(props.get("--ink"), "#f5f2eb") >= 7.0, "light ink contrast should be AAA");
assert(lightCfg.autoSurface === true, "autoSurface should stay true");

const manualCfg = api.setCustom({ surface: "#e8e0d0" }, true);
assert(manualCfg.autoSurface === false && manualCfg.surface === "#e8e0d0", "manual surface must flip autoSurface=false");
assert(props.get("--card-bg") === "#e8e0d0", "card-bg must reflect manual surface");

const backToAuto = api.setCustom({ autoSurface: true }, true);
assert(backToAuto.autoSurface === true && backToAuto.surface !== "#e8e0d0", "re-enabling autoSurface must recompute surface");

// 4. Exhaustive WCAG AA >= 4.5:1 guarantee for --on-accent across tricky accents (including crossover grays)
const accentSamples = [
  "#000000", "#ffffff", "#f4f4f5", "#f0b84c", "#38d9c4", "#e27ec0",
  "#a78bfa", "#fb923c", "#34d399", "#60a5fa", "#703517", "#facc15",
  "#737373", "#757575", "#767676", "#777777", "#787878", "#797979", "#808080",
];
for (const acc of accentSamples) {
  api.setCustom({ canvas: "#000000", accent: acc, autoGuard: false }, false);
  const effAcc = props.get("--accent");
  const onAcc = props.get("--on-accent");
  const ratio = contrast(effAcc, onAcc);
  assert(ratio >= 4.5, `WCAG AA failed for accent=${acc} onAccent=${onAcc} ratio=${ratio.toFixed(2)}`);
}

// 4b. Anti-Clash Guard: rescues white-on-white accent (#ffffff + #f4f4f5), inverted manual surface polarity, and semantic clash
api.setCustom({ canvas: "#ffffff", accent: "#f4f4f5", autoSurface: true, autoGuard: true }, false);
const rescuedAcc = props.get("--accent");
assert(rescuedAcc !== "#f4f4f5", "Anti-Clash Guard must rescue #f4f4f5 accent on #ffffff canvas");
assert(contrast(rescuedAcc, "#ffffff") >= 3.3, `Rescued accent contrast too low: ${contrast(rescuedAcc, "#ffffff").toFixed(2)}`);
assert(contrast(rescuedAcc, props.get("--on-accent")) >= 4.5, "Rescued accent button ink must pass AA");

api.setCustom({ canvas: "#f4f1e8", surface: "#111114", autoSurface: false, accent: "#703517", autoGuard: true }, false);
assert(contrast(props.get("--ink"), props.get("--card-bg")) >= 7.0, "Anti-Clash Guard must protect readability against opposite-polarity manual surface");

// 4c. Craft axes (surfaceStyle, radiusPreset, slotPalette, atmosphere) + share code round-trip + saved presets
api.setCustom({
  canvas: "#141923",
  accent: "#38d9c4",
  surfaceStyle: "solid",
  radiusPreset: "sharp",
  slotPalette: "vivid",
  atmosphere: "clean",
  autoGuard: true,
}, true);
assert(props.get("--blur-pane") === "none", "solid surfaceStyle must disable blur");
assert(props.get("--control-radius") === "6px", "sharp radiusPreset must set 6px control radius");
assert(props.get("--bg-mesh") === "none", "clean atmosphere must disable bg-mesh");

const code = api.encodeCustomCode();
assert(code.startsWith("BKTHEME1:"), "share code must have BKTHEME1 prefix");
const decoded = api.decodeCustomCode(code);
assert(decoded && decoded.canvas === "#141923" && decoded.surfaceStyle === "solid" && decoded.radiusPreset === "sharp" && decoded.slotPalette === "vivid" && decoded.atmosphere === "clean", "decodeCustomCode round-trip failed");
assert(api.decodeCustomCode("BKTHEME1:bad-code") === null, "malformed code must return null");
assert(api.decodeCustomCode("<script>alert(1)</script>") === null, "XSS payload code must return null");

const savedList = api.saveCustomPreset("Ocean Lab");
assert(savedList.length === 1 && savedList[0].name === "Ocean Lab", "saveCustomPreset failed");
assert(api.listSavedCustom().length === 1, "listSavedCustom failed");
const afterDel = api.deleteCustomPreset(savedList[0].id);
assert(afterDel.length === 0, "deleteCustomPreset failed");

// 5. CRITICAL CLEANUP: switching back to presets removes 100% of inline --* properties!
for (const preset of ["pure-black", "warm-paper", "obsidian-pine"]) {
  api.setCustom({ canvas: "#111114", accent: "#fb923c", surfaceStyle: "glass", radiusPreset: "soft" }, false);
  assert(props.size === expectedVars.length, "precondition custom vars applied");
  api.set(preset, true);
  assert(api.get() === preset, `expected preset ${preset}`);
  assert(props.size === 0, `LEAKED INLINE VARS after switching to ${preset}: ${Array.from(props.keys()).join(", ")}`);
  assert(!toggleClasses.has("is-custom"), "is-custom class must be removed on preset");
  assert(events[events.length - 1].detail.custom === null, "themechange custom payload must be null for preset");
}

// 6. seedCustomFrom & resetCustom
const seeded = api.seedCustomFrom("obsidian-pine", true);
assert(api.get() === "custom" && seeded.canvas === "#070d0a" && seeded.accent === "#38d9c4", "seedCustomFrom failed");
const reset = api.resetCustom(true);
assert(api.get() === "custom" && reset.canvas === "#000000" && reset.surface === "#18181f" && reset.accent === "#f4f4f5" && reset.autoSurface === true && reset.surfaceStyle === "layered" && reset.autoGuard === true, "resetCustom failed");
"""

    run_proc = subprocess.run(
        ["node", "-e", harness],
        input=json.dumps({"engineSrc": engine_src, "expectedVars": EXPECTED_CUSTOM_CSS_VARS}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert run_proc.returncode == 0, run_proc.stderr or run_proc.stdout


def test_wcag_aa_accent_ink_and_on_emerald_rose_css_tokens() -> None:
    """[M-CSS-2] Active text buttons/tabs use --accent-ink; GPA gain/drop tags use --on-emerald/--on-rose."""
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    def _rule_bodies(selector_prefix: str) -> list[str]:
        bodies: list[str] = []
        pos = 0
        while True:
            idx = css.find(selector_prefix, pos)
            if idx == -1:
                break
            open_b = css.index("{", idx)
            close_b = css.index("}", open_b)
            bodies.append(css[open_b + 1 : close_b])
            pos = close_b + 1
        assert bodies, f"Selector not found: {selector_prefix}"
        return bodies

    def _rule_body(selector_prefix: str) -> str:
        return _rule_bodies(selector_prefix)[0]

    for sel in (".text-btn {", ".rail-tab.is-active {", ".view-switch .view-btn.is-active {"):
        bodies = _rule_bodies(sel)
        assert any("color: var(--accent-ink);" in b for b in bodies), f"{sel} missing --accent-ink"
        assert all("color: var(--accent);" not in b for b in bodies), f"{sel} still uses --accent"
    assert "color: var(--on-emerald);" in _rule_body(
        ".gpa-track-dot-proj.is-gain .gpa-track-dot-tag {"
    )
    assert "color: var(--on-rose);" in _rule_body(
        ".gpa-track-dot-proj.is-drop .gpa-track-dot-tag {"
    )

    # All 6 curated themes + custom dark/light baselines define --on-emerald and --on-rose with >= 4.5:1 AA
    assert css.count("--on-emerald:") == 8
    assert css.count("--on-rose:") == 8

    def _rel_lum(hex_str: str) -> float:
        r, g, b = (int(hex_str[i : i + 2], 16) / 255.0 for i in (1, 3, 5))

        def _lin(c: float) -> float:
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)

    def _contrast(a: str, b: str) -> float:
        la, lb = _rel_lum(a), _rel_lum(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

    for theme_sel in (
        'html[data-theme="pure-black"]',
        'html[data-theme="graphite-amber"]',
        'html[data-theme="obsidian-pine"]',
        'html[data-theme="noir-burgundy"]',
        'html[data-theme="warm-paper"]',
        'html[data-theme="swiss-ash"]',
        'html[data-theme="custom"][data-scheme="dark"]',
        'html[data-theme="custom"][data-scheme="light"]',
    ):
        body = _rule_body(theme_sel)
        em = re.search(r"--emerald:\s*(#[0-9a-f]{6})", body, re.IGNORECASE)
        on_em = re.search(r"--on-emerald:\s*(#[0-9a-f]{6})", body, re.IGNORECASE)
        ro = re.search(r"--rose:\s*(#[0-9a-f]{6})", body, re.IGNORECASE)
        on_ro = re.search(r"--on-rose:\s*(#[0-9a-f]{6})", body, re.IGNORECASE)
        assert em and on_em and ro and on_ro, f"Missing tokens in {theme_sel}"
        assert _contrast(em.group(1), on_em.group(1)) >= 4.5, f"AA fail emerald in {theme_sel}"
        assert _contrast(ro.group(1), on_ro.group(1)) >= 4.5, f"AA fail rose in {theme_sel}"


def test_curated_themes_monotonic_elevation_and_semantic_separation() -> None:
    """All 6 curated themes maintain distinct 5-tier surfaces and >=65 RGB distance from semantic roles."""
    import math

    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    def _hex_rgb(h: str) -> tuple[int, int, int]:
        return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))

    def _rgb_dist(a: str, b: str) -> float:
        ra, rb = _hex_rgb(a), _hex_rgb(b)
        return math.sqrt(sum((x - y) ** 2 for x, y in zip(ra, rb, strict=True)))

    def _lum(h: str) -> float:
        def _lin(c: int) -> float:
            s = c / 255.0
            return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

        r, g, b = _hex_rgb(h)
        return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)

    def _parse_rgb_like(raw: str) -> str:
        m_hex = re.search(r"#[0-9a-f]{6}", raw, re.IGNORECASE)
        if m_hex:
            return m_hex.group(0).lower()
        m_rgba = re.search(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", raw)
        assert m_rgba, f"Cannot parse color: {raw}"
        return f"#{int(m_rgba.group(1)):02x}{int(m_rgba.group(2)):02x}{int(m_rgba.group(3)):02x}"

    for theme_id, scheme, _ in EXPECTED_THEMES:
        idx = css.index(f'html[data-theme="{theme_id}"]')
        body = css[css.index("{", idx) + 1 : css.index("}", idx)]
        tokens = {
            m.group(1): m.group(2).strip() for m in re.finditer(r"(--[a-z0-9-]+):\s*([^;]+);", body)
        }
        accent = _parse_rgb_like(tokens["--accent"])
        for sem in ("--emerald", "--amber", "--rose", "--teal"):
            sem_hex = _parse_rgb_like(tokens[sem])
            dist = _rgb_dist(accent, sem_hex)
            assert dist >= 65.0, (
                f"{theme_id} accent {accent} clashes with {sem} {sem_hex} (dist={dist:.1f})"
            )

        canvas = _parse_rgb_like(tokens["--canvas"])
        recessed = _parse_rgb_like(tokens["--glass-recessed"])
        pane = _parse_rgb_like(tokens["--glass-pane"])
        card = _parse_rgb_like(tokens["--card-bg"])
        elev = _parse_rgb_like(tokens["--surface-float"])
        if scheme == "dark":
            assert _lum(canvas) < _lum(recessed) < _lum(pane) < _lum(card) < _lum(elev), (
                f"Dark surface elevation not strictly monotonic in {theme_id}"
            )
        else:
            assert _lum(recessed) < _lum(canvas) < _lum(pane) < _lum(card) <= _lum(elev), (
                f"Light surface elevation hierarchy broken in {theme_id}"
            )

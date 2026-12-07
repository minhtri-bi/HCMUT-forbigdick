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


def test_index_html_default_pure_black_and_switcher_contract() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")

    # Default Pure Black static attributes & obsidian favicon
    assert '<html lang="vi" data-theme="pure-black" data-scheme="dark">' in html
    assert '<meta name="theme-color" content="#000000">' in html
    assert "fill='%2309090B'" in html
    assert 'fill="currentColor"' in html
    assert 'stroke="var(--brand-arrow, #3ecf8e)"' in html
    assert 'stop-color="var(--accent)"' in html

    # Accessible Theme Switcher DOM contract
    for marker in (
        'id="themeAnchor"',
        'id="btnThemeToggle"',
        'aria-controls="themePopover"',
        'aria-haspopup="dialog"',
        'id="themeTriggerSwatches"',
        'id="themeTriggerLabel"',
        'id="themePopover"',
        'id="btnCloseTheme"',
        'id="themeRadioGroup"',
        'role="radiogroup"',
    ):
        assert marker in html

    # All 6 themes present in curated order
    found_choices = re.findall(r'data-theme-choice="([^"]+)"', html)
    assert found_choices == [theme_id for theme_id, _, _ in EXPECTED_THEMES]

    # Zero ocean-blue leftovers in HTML & JS
    assert FORBIDDEN_OCEAN_BLUE_RE.search(html) is None
    js = APP_JS.read_text(encoding="utf-8")
    assert FORBIDDEN_OCEAN_BLUE_RE.search(js) is None


def test_app_js_theme_api_and_canvas_palettes_contract() -> None:
    js = APP_JS.read_text(encoding="utf-8")

    for marker in (
        'const THEME_STORAGE_KEY = "bkplan_theme";',
        'const DEFAULT_THEME_ID = "pure-black";',
        "window.BKPlanTheme",
        '"bkplan:themechange"',
        "CANVAS_THEME_PALETTES",
        "resolveCanvasPalette",
        "openThemePopover",
        "closeThemePopover",
    ):
        assert marker in js

    for theme_id, _, _ in EXPECTED_THEMES:
        assert f'"{theme_id}"' in js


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

    # 2. Execute the inline <head> anti-FOUC script across all themes + legacy keys + invalid inputs
    html = INDEX_HTML.read_text(encoding="utf-8")
    bootstrap_js = _extract_head_bootstrap_script(html)

    cases = [
        (None, "pure-black", "dark", "#000000"),
        ("", "pure-black", "dark", "#000000"),
        ("unknown-theme", "pure-black", "dark", "#000000"),
        ("dark", "pure-black", "dark", "#000000"),
        ("light", "warm-paper", "light", "#f4f1e8"),
        *[(tid, tid, scheme, color) for tid, scheme, color in EXPECTED_THEMES],
    ]

    harness = r"""
const vm = require("vm");
const [bootstrapSrc, casesJson] = process.argv.slice(1);
const cases = JSON.parse(casesJson);
for (const [stored, expId, expScheme, expColor] of cases) {
  let metaContent = "";
  const root = { dataset: {}, style: {} };
  const sandbox = {
    localStorage: {
      getItem: (k) => (k === "bkplan_theme" ? stored : null),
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
  if (root.dataset.theme !== expId || root.dataset.scheme !== expScheme || root.style.colorScheme !== expScheme || metaContent !== expColor) {
    console.error("FAIL", { stored, got: { theme: root.dataset.theme, scheme: root.dataset.scheme, colorScheme: root.style.colorScheme, metaContent }, exp: { expId, expScheme, expColor } });
    process.exit(1);
  }
}
"""
    run_proc = subprocess.run(
        ["node", "-e", harness, bootstrap_js, json.dumps(cases)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run_proc.returncode == 0, run_proc.stderr or run_proc.stdout

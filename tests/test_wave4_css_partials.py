"""Wave 4.5 regression tests: modular CSS partials, 4-file theme token sync, WCAG AA & Playwright layout QA."""

from __future__ import annotations

import contextlib
import importlib.util
import re
import shutil
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner import webapp

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"
CSS_DIR = WEB_DIR / "css"
JS_DIR = WEB_DIR / "js"
BUNDLER_PATH = REPO_ROOT / "scripts" / "build_web_bundle.py"


def _load_bundler() -> Any:
    spec = importlib.util.spec_from_file_location("build_web_bundle_w45", BUNDLER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.strip().lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _parse_surface_rgb(raw: str, canvas_rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    m_hex = re.search(r"#[0-9a-f]{6}", raw, re.IGNORECASE)
    if m_hex:
        return _hex_to_rgb(m_hex.group(0))
    m_rgba = re.search(
        r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)",
        raw,
        re.IGNORECASE,
    )
    assert m_rgba, f"Cannot parse color value: {raw!r}"
    r, g, b = int(m_rgba.group(1)), int(m_rgba.group(2)), int(m_rgba.group(3))
    alpha = float(m_rgba.group(4)) if m_rgba.group(4) is not None else 1.0
    return (
        round(r * alpha + canvas_rgb[0] * (1.0 - alpha)),
        round(g * alpha + canvas_rgb[1] * (1.0 - alpha)),
        round(b * alpha + canvas_rgb[2] * (1.0 - alpha)),
    )


def _rel_lum(rgb: tuple[int, int, int]) -> float:
    def _lin(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(rgb[0]) + 0.7152 * _lin(rgb[1]) + 0.0722 * _lin(rgb[2])


def _contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = _rel_lum(a), _rel_lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def test_css_partials_manifest_zero_top_level_duplicates_and_no_dead_recovery_banner() -> None:
    """Assembled styles.css has 12 ordered partials, 0 duplicate top-level selectors, and 0 dead #recoveryBanner."""
    bundler = _load_bundler()
    assert len(bundler.WEB_CSS_PARTIALS) == 12
    assert bundler.WEB_CSS_PARTIALS[0] == "00_tokens.css"

    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    assert "#recoveryBanner" not in css
    assert ".rubric-health-body" not in css
    assert ".calendar-key-row" not in css
    assert ".bkal-credit-card" not in css
    assert css.count("!important") <= 60

    # Verify pyproject.toml packages web/css/*
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"web/css/*"' in pyproject

    # Parse top-level selectors across assembled styles.css and assert zero duplicates
    depth = 0
    in_comment = False
    cur: list[str] = []
    occurrences: dict[str, list[int]] = defaultdict(list)
    line_no = 1
    sel_start = 1
    i = 0
    n = len(css)
    while i < n:
        ch = css[i]
        if ch == "\n":
            line_no += 1
        if not in_comment and css[i : i + 2] == "/*":
            in_comment = True
            i += 2
            continue
        if in_comment:
            if css[i : i + 2] == "*/":
                in_comment = False
                i += 2
                continue
            i += 1
            continue
        if ch == "{":
            if depth == 0:
                sel = " ".join("".join(cur).split())
                if sel and not sel.startswith("@"):
                    occurrences[sel].append(sel_start)
                cur = []
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
            if depth == 0:
                cur = []
                sel_start = line_no
        elif depth == 0:
            if not cur and not ch.isspace():
                sel_start = line_no
            cur.append(ch)
        i += 1

    duplicates = {s: ls for s, ls in occurrences.items() if len(ls) > 1}
    assert duplicates == {}, f"Duplicate top-level CSS selectors found: {duplicates}"


def test_css_hygiene_checker_catches_all_forbidden_patterns() -> None:
    """Negative tests ensuring check_css_hygiene catches every AGENTS.md CSS violation."""
    bundler = _load_bundler()
    assert bundler.check_css_hygiene(".ok { font-size: 12px; transition: opacity 150ms; }\n") == []

    bad_cases = [
        (".a { color: red;", "Unbalanced CSS braces"),
        (".a { font-style: italic; }", "font-style: italic"),
        (".a { transition: all 150ms ease; }", "transition: all"),
        (".a { background: url(https://example.com/a.png); }", "external URL"),
        (".a { font-size: 11.5px; }", ".5px subpixel"),
        (".a { font-size: 10px; }", "< 11px"),
    ]
    for snippet, expected_substr in bad_cases:
        issues = bundler.check_css_hygiene(snippet)
        assert any(expected_substr in msg for msg in issues), (
            f"Expected hygiene error containing {expected_substr!r} for {snippet!r}, got {issues}"
        )


def test_four_file_theme_token_sync_catches_drift(tmp_path: Path) -> None:
    """Negative tests proving check_theme_token_sync catches drift across docs.html, error.html, 01_theme_studio.js & index.html."""
    bundler = _load_bundler()

    # Copy real web files into isolated tmp_path to mutate one file at a time
    fake_web = tmp_path / "web"
    (fake_web / "css").mkdir(parents=True)
    (fake_web / "js").mkdir(parents=True)
    shutil.copy2(CSS_DIR / "00_tokens.css", fake_web / "css" / "00_tokens.css")
    shutil.copy2(JS_DIR / "01_theme_studio.js", fake_web / "js" / "01_theme_studio.js")
    for name in ("docs.html", "error.html", "index.html"):
        shutil.copy2(WEB_DIR / name, fake_web / name)

    # Clean baseline passes
    assert bundler.check_theme_token_sync(fake_web) == []

    # 1. Drift --ink-muted in docs.html (pure-black)
    docs_orig = (fake_web / "docs.html").read_text(encoding="utf-8")
    (fake_web / "docs.html").write_text(
        docs_orig.replace("--ink-muted: #9d9da9;", "--ink-muted: #92929e;", 1),
        encoding="utf-8",
    )
    issues_docs = bundler.check_theme_token_sync(fake_web)
    assert any("docs.html" in m and "--ink-muted" in m for m in issues_docs), issues_docs
    (fake_web / "docs.html").write_text(docs_orig, encoding="utf-8")

    # 2. Drift --ink-muted in error.html (obsidian-pine)
    err_orig = (fake_web / "error.html").read_text(encoding="utf-8")
    (fake_web / "error.html").write_text(
        err_orig.replace("--ink-muted: #9fb9aa;", "--ink-muted: #94b0a0;", 1),
        encoding="utf-8",
    )
    issues_err = bundler.check_theme_token_sync(fake_web)
    assert any("error.html" in m and "--ink-muted" in m for m in issues_err), issues_err
    (fake_web / "error.html").write_text(err_orig, encoding="utf-8")

    # 3. Drift THEMES swatch in 01_theme_studio.js
    js_orig = (fake_web / "js" / "01_theme_studio.js").read_text(encoding="utf-8")
    (fake_web / "js" / "01_theme_studio.js").write_text(
        js_orig.replace('"#F0B84C"', '"#112233"', 1),
        encoding="utf-8",
    )
    issues_js = bundler.check_theme_token_sync(fake_web)
    assert any("01_theme_studio.js" in m and "graphite-amber" in m for m in issues_js), issues_js
    (fake_web / "js" / "01_theme_studio.js").write_text(js_orig, encoding="utf-8")

    # 4. Drift inkMutBase dark hex in 01_theme_studio.js
    (fake_web / "js" / "01_theme_studio.js").write_text(
        js_orig.replace('hexToRgb("#9d9da9")', 'hexToRgb("#808080")', 1),
        encoding="utf-8",
    )
    issues_mut = bundler.check_theme_token_sync(fake_web)
    assert any("inkMutBase dark" in m for m in issues_mut), issues_mut
    (fake_web / "js" / "01_theme_studio.js").write_text(js_orig, encoding="utf-8")

    # 5. Drift anti-FOUC map M in index.html
    idx_orig = (fake_web / "index.html").read_text(encoding="utf-8")
    (fake_web / "index.html").write_text(
        idx_orig.replace(
            '"warm-paper": ["light", "#f4f1e8"]', '"warm-paper": ["light", "#ffffff"]'
        ),
        encoding="utf-8",
    )
    issues_idx = bundler.check_theme_token_sync(fake_web)
    assert any("index.html" in m and "warm-paper" in m for m in issues_idx), issues_idx


def test_docs_and_error_wcag_aa_contrast_across_all_curated_themes() -> None:
    """All 6 curated themes + custom baselines pass >= 4.5:1 WCAG AA in docs.html and error.html."""
    bundler = _load_bundler()
    selectors = [f'html[data-theme="{tid}"]' for tid, _ in bundler.CURATED_THEMES] + list(
        bundler.CUSTOM_THEME_SELECTORS
    )

    for fname in ("docs.html", "error.html"):
        text = (WEB_DIR / fname).read_text(encoding="utf-8")
        for sel in selectors:
            toks = bundler._extract_css_theme_tokens(text, sel)
            assert toks is not None, f"{fname} missing {sel}"
            canvas = _hex_to_rgb(toks["--canvas"])
            card_raw = toks.get("--card-bg") or toks["--glass-card"]
            card = _parse_surface_rgb(card_raw, canvas)
            for ink_var in ("--ink", "--ink-secondary", "--ink-muted"):
                fg = _hex_to_rgb(toks[ink_var])
                for surf_lbl, bg in (("canvas", canvas), ("card", card)):
                    ratio = _contrast(fg, bg)
                    assert ratio >= 4.5, (
                        f"{fname} [{sel}] {ink_var} on {surf_lbl} failed WCAG AA: {ratio:.2f}"
                    )


def test_playwright_css_partials_dark_light_desktop_and_mobile_visual_layout(
    tmp_path: Path,
) -> None:
    """Real Edge/Chromium E2E verifying dark+light themes, desktop 1366x768 & mobile 390x844 layout & token sync."""
    playwright_sync = pytest.importorskip("playwright.sync_api")

    server, _state = webapp.create_server(
        host="127.0.0.1",
        port=0,
        root_dir=tmp_path,
        public_demo=True,
    )
    port = int(server.server_address[1])
    base_url = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        with playwright_sync.sync_playwright() as p:
            browser = None
            for channel in ("msedge", "chrome", None):
                with contextlib.suppress(playwright_sync.Error, OSError):
                    browser = (
                        p.chromium.launch(headless=True, channel=channel)
                        if channel
                        else p.chromium.launch(headless=True)
                    )
                    break
            if browser is None:
                pytest.skip("No Chromium/Edge browser available for Playwright visual QA")

            context = browser.new_context(viewport={"width": 1366, "height": 768})
            page = context.new_page()
            console_errors: list[str] = []
            page_errors: list[str] = []
            failed_assets: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on(
                "response",
                lambda resp: (
                    failed_assets.append(f"{resp.status} {resp.url}")
                    if resp.status >= 400 and "/nonexistent-404" not in resp.url
                    else None
                ),
            )

            # 1. Desktop 1366x768 workspace across dark & light curated themes
            page.goto(base_url, wait_until="domcontentloaded")
            page.wait_for_function("() => window.__BKPLAN_APP_READY__ === true", timeout=10_000)
            page.wait_for_selector("#viewCalendar:not([hidden])", timeout=15_000)
            page.wait_for_selector(".slot-block", timeout=15_000)

            expected_muted = {
                "pure-black": "#9d9da9",
                "graphite-amber": "#b3aa9e",
                "obsidian-pine": "#9fb9aa",
                "noir-burgundy": "#baa3ab",
                "warm-paper": "#625a50",
                "swiss-ash": "#5b5b65",
            }
            for theme_id, exp_muted in expected_muted.items():
                metrics = page.evaluate(
                    """(tid) => {
                      window.BKPlanTheme.set(tid, true);
                      const rootCs = getComputedStyle(document.documentElement);
                      const split = document.querySelector('.main-split');
                      const splitCs = split ? getComputedStyle(split) : null;
                      return {
                        activeTheme: document.documentElement.dataset.theme,
                        inkMuted: rootCs.getPropertyValue('--ink-muted').trim().toLowerCase(),
                        overflow: document.documentElement.scrollWidth - window.innerWidth,
                        rowGap: splitCs ? splitCs.rowGap : '',
                        cols: splitCs ? splitCs.gridTemplateColumns : '',
                      };
                    }""",
                    theme_id,
                )
                assert metrics["activeTheme"] == theme_id
                assert metrics["inkMuted"] == exp_muted, (
                    f"Theme {theme_id} muted mismatch: {metrics}"
                )
                assert metrics["overflow"] <= 1, f"Desktop overflow on {theme_id}: {metrics}"
                assert metrics["rowGap"] in ("0px", "normal"), (
                    f"Desktop 1366x768 unified left-rail seam broken on {theme_id}: {metrics}"
                )
                assert metrics["cols"].startswith("320px"), (
                    f"Desktop 1366x768 320px left rail broken on {theme_id}: {metrics}"
                )

            # Switch through all 5 workspace tabs on desktop in light (warm-paper) & dark (pure-black)
            for theme_id in ("warm-paper", "pure-black"):
                page.evaluate("(tid) => window.BKPlanTheme.set(tid, true)", theme_id)
                for btn_id, view_id in (
                    ("#btnTabSteps", "#viewSteps"),
                    ("#btnTabRoadmap", "#viewRoadmap"),
                    ("#btnTabGpa", "#viewGpa"),
                    ("#btnTabBkalendar", "#viewBkalendar"),
                    ("#btnModePlanner", "#viewCalendar"),
                ):
                    page.click(btn_id)
                    page.wait_for_selector(f"{view_id}:not([hidden])", timeout=5_000)
                    ov = page.evaluate(
                        "() => document.documentElement.scrollWidth - window.innerWidth"
                    )
                    assert ov <= 1, f"Desktop overflow on {view_id} ({theme_id}): {ov}"

            # 2. Mobile 390x844 layout check in both dark (pure-black) and light (swiss-ash)
            page.set_viewport_size({"width": 390, "height": 844})
            for theme_id in ("pure-black", "swiss-ash"):
                page.evaluate("(tid) => window.BKPlanTheme.set(tid, true)", theme_id)
                mob = page.evaluate(
                    """() => {
                      const dock = document.querySelector('.mobile-bottom-nav');
                      const dockCs = dock ? getComputedStyle(dock) : null;
                      const sel = document.querySelector('select');
                      const selCs = sel ? getComputedStyle(sel) : null;
                      return {
                        overflow: document.documentElement.scrollWidth - window.innerWidth,
                        dockDisplay: dockCs ? dockCs.display : 'none',
                        selectFs: selCs ? parseFloat(selCs.fontSize) : 0,
                      };
                    }"""
                )
                assert mob["overflow"] <= 1, f"Mobile 390x844 overflow ({theme_id}): {mob}"
                assert mob["dockDisplay"] != "none", f"Mobile dock missing ({theme_id}): {mob}"
                assert mob["selectFs"] >= 16.0, f"Mobile select font < 16px ({theme_id}): {mob}"

            # Assert zero console errors across the entire desktop & mobile workspace journey
            assert console_errors == [], f"Console errors on workspace: {console_errors}"

            # 3. Cross-surface /docs & /nonexistent-404 (error.html) theme sync + desktop & mobile layout check
            for theme_id, exp_muted in (
                ("pure-black", "#9d9da9"),
                ("obsidian-pine", "#9fb9aa"),
                ("warm-paper", "#625a50"),
            ):
                page.goto(base_url, wait_until="domcontentloaded")
                page.evaluate("(tid) => localStorage.setItem('bkplan_theme', tid)", theme_id)

                for vp in ({"width": 1366, "height": 768}, {"width": 390, "height": 844}):
                    page.set_viewport_size(vp)
                    for route in ("/docs", "/nonexistent-404"):
                        page.goto(f"{base_url}{route}", wait_until="domcontentloaded")
                        info = page.evaluate(
                            """() => ({
                              theme: document.documentElement.dataset.theme,
                              inkMuted: getComputedStyle(document.documentElement).getPropertyValue('--ink-muted').trim().toLowerCase(),
                              overflow: document.documentElement.scrollWidth - window.innerWidth,
                            })"""
                        )
                        assert info["theme"] == theme_id, f"{route} theme mismatch: {info}"
                        assert info["inkMuted"] == exp_muted, (
                            f"{route} --ink-muted drift on {theme_id}: {info}"
                        )
                        assert info["overflow"] <= 1, (
                            f"{route} overflow on {theme_id} @ {vp}: {info}"
                        )

            unexpected_console = [msg for msg in console_errors if "404 (Not Found)" not in msg]
            assert failed_assets == [], f"Unexpected 4xx/5xx static responses: {failed_assets}"
            assert page_errors == [], f"Page errors detected: {page_errors}"
            assert unexpected_console == [], f"Unexpected console errors: {unexpected_console}"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

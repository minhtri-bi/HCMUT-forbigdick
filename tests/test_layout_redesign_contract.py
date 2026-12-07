from __future__ import annotations

from pathlib import Path

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "hcmut_planner" / "web"
INDEX_HTML = WEB_DIR / "index.html"
STYLES_CSS = WEB_DIR / "styles.css"
APP_JS = WEB_DIR / "app.js"


def test_single_tier_five_tab_navigation_and_corner_conventions() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")

    # Single-tier 5-workspace topbar navigation (no duplicated stage-bar .view-switch)
    nav_start = html.index('id="workspaceModeSwitch"')
    nav_end = html.index("</nav>", nav_start)
    nav_block = html[nav_start:nav_end]
    for tab_id in (
        'id="btnModePlanner"',
        'id="btnTabSteps"',
        'id="btnTabRoadmap"',
        'id="btnTabGpa"',
        'id="btnTabBkalendar"',
    ):
        assert tab_id in nav_block
    assert 'class="view-switch"' not in html

    # Corner Settings Gear popover unifies 6-theme switcher, sound toggle, and read-only safety badge
    pop_start = html.index('id="themePopover"')
    pop_end = html.index("<!-- Student Account & Academic Profile Pill", pop_start)
    settings_block = html[pop_start:pop_end]
    for marker in (
        'id="themeRadioGroup"',
        'id="btnSfxToggle"',
        'id="sfxStateLabel"',
        'id="roBadge"',
        "settings-shortcuts-foot",
    ):
        assert marker in settings_block

    # Outermost corner profile pill carries avatar monogram & hosts full student greeting inside popover
    prof_start = html.index('id="profileAnchor"')
    prof_end = html.index("</header>", prof_start)
    prof_block = html[prof_start:prof_end]
    assert 'id="profileAvatar"' in prof_block
    assert 'id="headerStudentGreeting"' in prof_block
    assert 'id="headerStudentName"' in prof_block


def test_decluttered_planner_stage_and_full_canvas_subviews() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    css = STYLES_CSS.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")

    # Collapsible sidebar toggle, discoverable rail footer for excluded courses, and single-bar calendar
    assert 'id="btnToggleSidebar"' in html
    assert 'id="btnRailOpenExcluded"' in html
    assert 'id="railExcludedCount"' in html
    assert 'class="calendar-key-row"' not in html
    assert 'class="legend calendar-foot-legend"' in html

    # Full-canvas DKMH focused checklist + collapsible Keep-D1 accordion + quick export popover
    for marker in (
        'id="stepsPlanLabel"',
        'id="btnStepsPrevPlan"',
        'id="btnStepsNextPlan"',
        'id="btnStepsMoreMenu"',
        'id="stepsMorePopover"',
        'id="btnToggleTmSettings"',
        'id="tmAdvancedActions"',
        'id="stepsKeepDetails"',
        'id="stepsKeepTableBody"',
    ):
        assert marker in html

    # Full-canvas Excluded subview breadcrumb + quick filter trigger + unified BKalendar header
    assert 'id="btnBackFromExcluded"' in html
    assert 'id="btnExcludedOpenFilter"' in html
    assert "bkal-unified-header" in html

    # Full-canvas mode classes & sidebar collapse wired in JS and CSS
    assert "is-full-canvas-mode" in js and "is-full-canvas-mode" in css
    assert "is-rail-collapsed" in js and "is-rail-collapsed" in css
    assert "is-steps-mode" in js and "is-roadmap-mode" in js and "is-excluded-mode" in js

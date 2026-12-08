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


def test_mobile_monitor_popover_and_chrome_typography_floor() -> None:
    """[M-CSS-1] [L-CSS] Desktop monitor-popover scoped to >=769px; non-grid chrome >= 12px."""
    css = STYLES_CSS.read_text(encoding="utf-8")

    # Mobile <=768px .mybk-monitor-anchor must NOT force stale `order: 1;`
    mob_idx = css.index("@media (max-width: 768px) {\n  .mybk-monitor-anchor")
    mob_block = css[mob_idx : mob_idx + 800]
    assert "order: 1;" not in mob_block
    assert "left: 8px;" in mob_block and "right: 8px;" in mob_block

    # Desktop `.topbar-actions .monitor-popover` must be scoped inside `@media (min-width: 769px)`
    assert "@media (min-width: 769px) {\n  .topbar-actions .monitor-popover {" in css

    # Non-grid workspace chrome badges enforce >= 12px (`var(--fs-xs)`)
    def _rule_body(sel: str) -> str:
        idx = css.index(sel)
        open_b = css.index("{", idx)
        close_b = css.index("}", open_b)
        return css[open_b + 1 : close_b]

    for selector in (
        ".connection-bar-badge {",
        ".workspace-mode-btn .count-pill {",
        ".settings-theme-grid .theme-option-desc {",
        ".settings-shortcuts-foot kbd {",
        ".profile-avatar {",
        ".custom-scheme-pill {",
        ".custom-accent-sample {",
        ".custom-contrast-grade {",
    ):
        body = _rule_body(selector)
        assert "font-size: var(--fs-xs);" in body, f"{selector} must use var(--fs-xs)"
        assert "11px" not in body and "--fs-grid-tag" not in body


def test_roadmap_and_gpa_appended_active_progress_effect_contract() -> None:
    """In-progress semester credits render as a translucent striped emerald continuation across all themes."""
    css = STYLES_CSS.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")
    html = INDEX_HTML.read_text(encoding="utf-8")

    # Unified translucent emerald continuation (never raw --accent which can vanish on light custom themes)
    active_idx = css.index(".rm-progress-active,\n.gpa-recon-bar-active {")
    active_end = css.index("}", active_idx)
    active_body = css[active_idx:active_end]
    assert "var(--emerald)" in active_body
    assert "var(--accent)" not in active_body

    # GPU-composited entrance & hero-only drift gated by prefers-reduced-motion + forced-colors fallback
    assert "@keyframes activeProgressDrift" in css
    assert "@keyframes activeSegmentExtend" in css
    assert (
        "translate3d("
        in css[
            css.index("@keyframes activeProgressDrift") : css.index(
                "@keyframes activeProgressDrift"
            )
            + 160
        ]
    )
    assert (
        ".rm-overall-track .rm-progress-active::before,\n  .gpa-recon-track .gpa-recon-bar-active::before {\n    animation: activeProgressDrift"
        in css
    )
    assert ".rm-block-card:hover .rm-progress-active::before {" in css
    assert (
        ".rm-progress-active,\n  .gpa-recon-bar-active,\n  .rm-progress-active::before,\n  .gpa-recon-bar-active::before {\n    animation: none !important;"
        in css
    )
    assert ".rm-legend-swatch.is-active" in css
    assert ".rm-pill-active" in css
    assert ".rm-block-active-hint" in css
    assert (
        "font-size: var(--fs-xs);"
        in css[
            css.index(".rm-block-active-hint {") : css.index(
                "}", css.index(".rm-block-active-hint {")
            )
        ]
    )

    # JS renders matching legend swatches, empty-segment guards, and track join classes
    for marker in (
        "rm-pill-active",
        "rm-legend-swatch is-active",
        "rm-tc-active",
        "rm-block-active-hint",
        'classList.toggle("has-earned"',
        'classList.toggle("has-active"',
    ):
        assert marker in js

    # Initial GPA bar segments start hidden before hydration
    assert 'class="gpa-recon-bar-earned is-empty" id="gpaReconBarEarned"' in html
    assert 'class="gpa-recon-bar-active is-empty" id="gpaReconBarActive"' in html


def test_dkmh_cta_hierarchy_gpa_term_custom_modal_and_proximity_glow_contracts() -> None:
    """Verify ĐKMH button hierarchy, Semester GPA + Custom Modal, Roadmap detail, and block/button glow."""
    css = STYLES_CSS.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")
    html = INDEX_HTML.read_text(encoding="utf-8")

    # 1. ĐKMH primary CTA & status states
    assert "steps-launch-btn" in html
    assert "steps-raw-dkmh-link" in html
    assert "is-tm-ready" in js and "is-tm-missing" in js
    assert "steps-all-kept-pill" in js and ".steps-all-kept-pill" in css

    # 2. Semester GPA (GPA kỳ này) & Custom GPA Course Popup Modal
    for marker in (
        'id="gpaTermCard"',
        'id="gpaTerm4"',
        'id="gpaTerm10"',
        'id="gpaTermCredits"',
        'id="gpaTermClassPill"',
        'id="gpaActiveTermPill"',
        'id="gpaCustomCourseModal"',
        'id="gpaCustomCourseForm"',
        'id="inpGpaCustomName"',
        'id="inpGpaCustomCredits"',
        'id="chkGpaCustomRetake"',
        'id="btnConfirmGpaCustomCourse"',
    ):
        assert marker in html, f"Missing GPA marker {marker}"
    assert "openGpaCustomCourseModal" in js
    assert "termGpa4" in js and "termGpa10" in js

    # 3. Expandable Roadmap block cards & CP-SAT feasibility probe
    for marker in (
        "renderRoadmapBlockDetailHtml",
        "triggerRoadmapBlockSatCheck",
        "/api/roadmap/check-sat",
        "data-roadmap-block=",
        "data-roadmap-block-add=",
        "rmBlockDetailPanel",
    ):
        assert marker in js, f"Missing Roadmap interactive marker {marker}"
    assert ".rm-block-detail {" in css and "grid-column: 1 / -1;" in css

    # 4. Timetable block glow (Main + BKalendar) & button proximity spotlight
    assert ".slot-block.is-glow-active::before" in css
    assert ".bkal-grid-card.is-glow-active::before" in css
    assert ".btn:not(:disabled).is-prox-glow::before" in css
    assert "PROX_RADIUS" in js and "is-prox-glow" in js


def test_roadmap_block_courses_and_real_cpsat_probe() -> None:
    """Backend enriches each curriculum_health block with courses and probes real CP-SAT feasibility."""
    from hcmut_planner.webapp import AppState, RoadmapCheckSatRequest, _load_demo_workspace

    app_state = AppState(root_dir=Path(__file__).resolve().parents[1])
    res = app_state.load_workspace(_load_demo_workspace(), save_cache=False)
    ch = res["curriculum_health"]
    blocks = ch["blocks"]
    assert blocks and all(isinstance(b.get("courses"), list) for b in blocks)

    eligible_codes: list[str] = []
    for blk in blocks:
        for item in blk["courses"]:
            assert {"code", "name", "credits", "status", "has_open_sections"} <= set(item)
            if item["status"] == "eligible" and len(eligible_codes) < 3:
                eligible_codes.append(item["code"])

    assert eligible_codes, "Demo workspace should expose eligible roadmap courses"
    req = RoadmapCheckSatRequest.model_validate({"codes": eligible_codes})
    sat = app_state.check_roadmap_sat_candidates(req.codes)
    assert sat["ok"] is True
    assert set(sat["results"]) == set(eligible_codes)
    for code, entry in sat["results"].items():
        assert entry["code"] == code
        assert isinstance(entry["feasible"], bool)
        assert isinstance(entry["needs_cap_raise"], bool)

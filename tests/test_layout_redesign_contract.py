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
    from hcmut_planner.app.schemas import RoadmapCheckSatRequest
    from hcmut_planner.app.state import AppState, _load_demo_workspace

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


def test_group_a_motion_interaction_polish_contracts() -> None:
    """Verify all 9 Group A motion & interaction polish contracts across CSS, JS, HTML, and SFX."""
    import re

    css = STYLES_CSS.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")
    html = INDEX_HTML.read_text(encoding="utf-8")
    sfx_js = (WEB_DIR / "sfx.js").read_text(encoding="utf-8")

    # A1: Semantic press-scale tokens & zero remaining raw :active scale(0.xx)
    assert "--press-scale-btn: 0.96;" in css
    assert "--press-scale-card: 0.985;" in css
    assert "transform: scale(var(--press-scale-btn));" in css
    assert "transform: scale(var(--press-scale-card));" in css
    css_lines = css.splitlines()
    raw_active_scales = [
        (i + 1, ln.strip())
        for i, ln in enumerate(css_lines)
        if "transform: scale(0." in ln and ":active" in "\n".join(css_lines[max(0, i - 3) : i])
    ]
    assert raw_active_scales == [], f"Found raw :active scale rules: {raw_active_scales}"

    # A2: 1-frame theme-switch transition suppression
    assert "html.is-theme-switching" in css
    assert "beginThemeTransitionSuppression" in js
    assert "finishThemeTransitionSuppression" in js
    assert "is-theme-switching" in js

    # A3: Shorter asymmetric exit transitions (allow-discrete + toast.is-leaving)
    assert "--dur-exit: 135ms;" in css
    assert "allow-discrete" in css
    assert ".modal-backdrop[hidden]" in css
    assert ".drawer-backdrop[hidden]" in css
    assert ".popover-card[hidden]" in css
    assert ".course-popover[hidden]" in css
    assert ".toast.is-leaving" in css
    assert "dismissToastEl" in js

    # A4: Dynamic trigger-aware --transform-origin for .inline-help-popover
    help_idx = css.index(".inline-help-popover {")
    help_body = css[help_idx : css.index("}", help_idx)]
    assert "var(--transform-origin" in help_body
    pos_idx = js.index("function positionInlineHelpPopover(")
    pos_body = js[pos_idx : pos_idx + 1500]
    assert "--transform-origin" in pos_body and "dataset.placement" in pos_body

    # A5: Compositor-friendly clip-path on .seg-slider-pill and .gpa-track-bar-proj (no width/left transition)
    for sel in (
        ".workspace-mode-switch .seg-slider-pill {",
        ".rail-mode-tabs .seg-slider-pill {",
        ".view-switch .seg-slider-pill {",
        ".gpa-track-bar-proj {",
    ):
        idx = css.index(sel)
        body = css[idx : css.index("}", idx)]
        assert "clip-path" in body, f"{sel} must transition clip-path"
        assert "width 240ms" not in body and "width 220ms" not in body and "left 220ms" not in body
    assert "pill.style.clipPath =" in js
    assert "projBar.style.clipPath =" in js

    # A6: Skip .stage-view entrance animation on keyboard / high-frequency tab switches
    assert "body.is-instant-stage-switch .stage-view:not([hidden])" in css
    assert "markStageSwitchSpeed" in js and "is-instant-stage-switch" in js

    # A7: All 3 previously ungated :hover selectors are now gated in @media (hover: hover) and (pointer: fine)
    for hover_sel in (
        ".cb-dkmh-select:hover {",
        ".cb-dkmh-preset-btn:hover {",
        ".settings-gear-btn:hover .settings-gear-icon {",
    ):
        pos = css.index(hover_sel)
        prefix = css[max(0, pos - 120) : pos]
        assert "@media (hover: hover) and (pointer: fine)" in prefix, (
            f"{hover_sel} must be gated in @media (hover: hover) and (pointer: fine)"
        )

    # A8: Zero static/idle will-change left in styles.css
    assert "will-change" not in css

    # A9: prefers-reduced-motion in sfx.js + compact volume slider in Settings Gear popover
    assert "prefers-reduced-motion: reduce" in sfx_js
    assert "getVolume" in sfx_js and "setVolume" in sfx_js
    assert 'id="inpSfxVolume"' in html and 'id="sfxVolumeValue"' in html
    assert re.search(r"font-size\s*:\s*\d+\.5px", css) is None


def test_group_b_ux_upgrades_contracts() -> None:
    """Verify all 4 Group B student UX upgrades across HTML, CSS, and JS."""
    css = STYLES_CSS.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")
    html = INDEX_HTML.read_text(encoding="utf-8")

    # B1: Proportional TCTL ticks on Roadmap overall graduation bar linked with gate pills
    for marker in (
        "rm-overall-track-wrap",
        "rm-overall-ticks",
        "rm-tctl-tick",
        "data-tctl-gate-idx",
        "is-gate-linked",
        "initRoadmapTctlGateLinking",
        "crowdedIdxSet",
        'role="button" aria-pressed="false"',
        "pinnedGateIdx",
    ):
        assert marker in js, f"Missing Roadmap TCTL tick marker {marker}"
    assert ".rm-tctl-tick.is-gate-linked" in css
    assert ".roadmap-gate-pill.is-gate-linked" in css

    # B2: Shared fast skip-delay tooltip manager (350ms initial / 400ms skip window)
    assert 'id="bkFastTooltip"' in html and 'role="tooltip"' in html
    assert ".fast-tooltip" in css and '.fast-tooltip[data-instant="true"]' in css
    for marker in (
        "initFastTooltipManager",
        "OPEN_DELAY_MS = 350",
        "SKIP_WINDOW_MS = 400",
        "stashNativeTitle",
        "restoreNativeTitle",
        "pruneDisconnectedFastTooltip",
        "if (openTimer !== null)",
    ):
        assert marker in js, f"Missing Fast Tooltip marker {marker}"

    # B3: Pointer Events swipe-to-dismiss with setPointerCapture, rolling 0.11 velocity & rubber-band damping
    for marker in (
        "attachSwipeToDismiss",
        "initMobileSwipeDismiss",
        "setPointerCapture",
        "velocityThreshold = Number(opts.velocityThreshold) || 0.11",
        "rubberBand",
        "is-swipe-dragging",
        "computeReleaseVelocity",
        "hasScrolledAncestor",
        "suppressNextClick",
        "isTouchOrMobile",
    ):
        assert marker in js, f"Missing Swipe-to-Dismiss marker {marker}"
    assert ".is-swipe-dragging" in css
    assert ".modal-card > .modal-head," in css
    assert "touch-action: none;" in css

    # A6 regression: markStageSwitchSpeed must NOT clear body.is-instant-stage-switch via setTimeout
    mark_idx = js.index("function markStageSwitchSpeed(")
    mark_body = js[mark_idx : js.index("}", mark_idx) + 1]
    assert "setTimeout" not in mark_body, (
        "Removing is-instant-stage-switch on a timer replays stageViewEnter late"
    )

    # A9 regression: muted SFX slider thumb matches 0% readout
    sync_sfx_idx = js.index("function syncSfxToggleUi(")
    sync_sfx_body = js[sync_sfx_idx : sync_sfx_idx + 1400]
    assert "const displayPct = muted ? 0 : volPct;" in sync_sfx_body

    # B4: GPA compact/expandable course-card toggle + live +1 letter grade delta cue
    assert 'id="btnGpaCompactToggle"' in html
    assert "#gpaActiveSection.is-compact-cards" in css
    assert ".gpa-next-delta-chip" in css
    for marker in (
        "computeCourseNextGradeDelta",
        "syncGpaNextGradeDeltasInPlace",
        "getGpaExpandTooltip",
        "data-toggle-course-expand",
        "data-course-next-delta",
        "data-bump-grade",
        "is-compact-cards",
    ):
        assert marker in js, f"Missing GPA compact/delta marker {marker}"


def test_sfx_reduced_motion_volume_theme_suppression_and_gpa_next_delta_node() -> None:
    """Node VM behavioral proof for sfx.js reduced-motion/volume, applyTheme suppression, and GPA +1 grade delta."""
    import json
    import shutil
    import subprocess

    from hcmut_planner.rules.gpa import HCMUT_GRADE_SCALE, REPRESENTATIVE_SCORES

    node_bin = shutil.which("node")
    if not node_bin:
        return

    harness = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const [sfxPath, appPath] = process.argv.slice(1);
const sfxSrc = fs.readFileSync(sfxPath, "utf8");
const appSrc = fs.readFileSync(appPath, "utf8");

// 1. Test sfx.js reduced-motion silence, explicit override, volume clamping & masterGain routing
function runSfxHarness(reducedMotionMatches) {
  const store = new Map();
  let lastMasterGain = null;
  let synthStarts = 0;

  class FakeAudioCtx {
    constructor() {
      this.state = "running";
      this.currentTime = 0;
      this.sampleRate = 44100;
      this.destination = { kind: "dest" };
    }
    createGain() {
      const node = {
        context: this,
        isMaster: false,
        gain: {
          value: 1,
          setValueAtTime(v) {
            this.value = v;
            if (node.isMaster) lastMasterGain = v;
          },
          linearRampToValueAtTime() {},
          exponentialRampToValueAtTime() {},
        },
        connect(target) {
          if (target === this.context.destination) {
            this.isMaster = true;
            lastMasterGain = this.gain.value;
          }
        },
        disconnect() {},
      };
      return node;
    }
    createBuffer(_ch, len) {
      const arr = new Float32Array(len);
      return { getChannelData: () => arr };
    }
    createBufferSource() {
      return { buffer: null, connect() {}, disconnect() {}, start() { synthStarts += 1; }, stop() {} };
    }
    createBiquadFilter() {
      return { type: "", frequency: { setValueAtTime() {} }, Q: { setValueAtTime() {} }, connect() {}, disconnect() {} };
    }
    createOscillator() {
      return {
        type: "",
        frequency: { setValueAtTime() {}, exponentialRampToValueAtTime() {} },
        detune: { setValueAtTime() {} },
        connect() {},
        disconnect() {},
        start() { synthStarts += 1; },
        stop() {},
      };
    }
  }

  const sandbox = {
    Math, Number, String, Boolean, Object, Promise, WeakMap, Float32Array,
    performance: { now: () => 10000 },
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
    },
    window: {
      AudioContext: FakeAudioCtx,
      matchMedia: (q) => ({ matches: q.includes("prefers-reduced-motion") && reducedMotionMatches }),
    },
    document: { addEventListener() {} },
  };
  vm.runInNewContext(sfxSrc, sandbox);
  return { api: sandbox.window.BKPlanSFX, store, getStarts: () => synthStarts, getGain: () => lastMasterGain };
}

// Reduced motion ON -> muted by default, zero playback
const rm = runSfxHarness(true);
assert.strictEqual(rm.api.isMuted(), true);
assert.strictEqual(rm.api.isReducedMotionMuted(), true);
assert.strictEqual(rm.api.playTap(), false);
assert.strictEqual(rm.getStarts(), 0);
// Explicit volume change > 0 unmutes & sets masterGain
assert.strictEqual(rm.api.setVolume(0.45), 0.45);
assert.strictEqual(rm.api.getVolume(), 0.45);
assert.strictEqual(rm.api.isMuted(), false);
assert.strictEqual(rm.api.playTap(), true);
assert(rm.getStarts() > 0);
assert.strictEqual(rm.getGain(), 0.45);
// Clamping & 0 volume silences
assert.strictEqual(rm.api.setVolume(5), 1);
assert.strictEqual(rm.api.setVolume(-2), 0);
assert.strictEqual(rm.api.isMuted(), true);

// Reduced motion OFF -> enabled by default at volume 1.0
const normal = runSfxHarness(false);
assert.strictEqual(normal.api.isMuted(), false);
assert.strictEqual(normal.api.getVolume(), 1);
assert.strictEqual(normal.api.playTap(), true);

// 2. Test applyTheme 1-frame transition suppression (.is-theme-switching added & removed on rAF)
const themeSrc = appSrc.slice(
  appSrc.indexOf('const THEME_STORAGE_KEY = "bkplan_theme";'),
  appSrc.indexOf("function prefersReducedMotion()")
);
const rootClasses = new Set();
const rafQueue = [];
let styleFlushCount = 0;
const themeSandbox = {
  localStorage: { _m: new Map(), getItem(k) { return this._m.get(k) ?? null; }, setItem(k, v) { this._m.set(k, String(v)); } },
  CustomEvent: function (t, i) { this.type = t; this.detail = i?.detail ?? null; },
  requestAnimationFrame: (cb) => { rafQueue.push(cb); return rafQueue.length; },
  cancelAnimationFrame: () => {},
  window: {
    matchMedia: () => ({ matches: false, addEventListener: () => {} }),
    getComputedStyle: () => { styleFlushCount += 1; return { backgroundColor: "#000000" }; },
    dispatchEvent: () => {},
  },
  document: {
    activeElement: null,
    documentElement: {
      dataset: { theme: "pure-black", scheme: "dark" },
      style: { colorScheme: "dark", setProperty() {}, removeProperty() {} },
      classList: {
        add: (c) => rootClasses.add(c),
        remove: (c) => rootClasses.delete(c),
        contains: (c) => rootClasses.has(c),
      },
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: () => null,
  },
};
themeSandbox.globalThis = themeSandbox;
vm.runInNewContext(themeSrc, themeSandbox);
// Initial boot does not trigger unnecessary suppression
assert.strictEqual(rootClasses.has("is-theme-switching"), false);
assert.strictEqual(styleFlushCount, 0);
// Subsequent theme switch adds class, flushes style, then removes on next rAF
themeSandbox.window.BKPlanTheme.set("warm-paper", true);
assert.strictEqual(rootClasses.has("is-theme-switching"), true);
assert.strictEqual(styleFlushCount, 1);
assert.strictEqual(rafQueue.length, 1);
rafQueue.shift()();
assert.strictEqual(rootClasses.has("is-theme-switching"), false);

// 3. Test computeCourseNextGradeDelta exact math (normal, retake, maxed A, excluded)
const gpaSrc = appSrc.slice(
  appSrc.indexOf("const GPA_TARGET_LETTERS ="),
  appSrc.indexOf("/* ---- GPA Studio Event Bindings ---- */")
);
const gpaSandbox = {
  state: {
    workspaceMeta: { program_id: "cs_2024", cohort_year: 2024, active_term: "HK262" },
    isDemoWorkspace: false,
    result: {
      gpa_summary: {
        scale: JSON.parse(process.argv[3]),
        current: { earned_credits: 60, gpa_credits: 60, total_points_4: 180, computed_gpa_4: 3.0 },
        graded_courses: [{ code: "CO2003", credits: 4, letter: "C", gpa4: 2.0, counted_in_gpa: true }],
        active_courses: [],
        retake_candidates: [],
      },
    },
    pinnedCodes: new Set(),
    gpa: { initializedKey: null, calcMode: "components", compactCards: false, expandedCardIds: new Set(), targetCumGpa4: 3.2, activeCourses: [], retakeSelections: {}, showBRetakes: false, auditFilter: "all", nextId: 1 },
  },
  $: () => null,
  document: { querySelectorAll: () => [], querySelector: () => null, activeElement: null },
  localStorage: { _m: new Map(), getItem(k) { return this._m.get(k) ?? null; }, setItem(k, v) { this._m.set(k, String(v)); } },
  escapeHtml: (s) => String(s ?? ""),
  foldVi: (s) => String(s ?? "").toLowerCase(),
  formatCohortLabel: (y) => `K${y}`,
  getCatalogEntries: () => [],
  pickDefaultCatalogCohort: (c) => c[0],
  getPlanByRankOrVariant: () => null,
  showToast: () => {},
  animateNumberTick: () => {},
  Math, Number, String, Boolean, Array, Object, Set, Map, JSON,
};
vm.createContext(gpaSandbox);
vm.runInContext(gpaSrc + "\nglobalThis.__g = { computeGpaProjection, computeCourseNextGradeDelta };", gpaSandbox);

const cNormal = { id: "c1", code: "CO2013", name: "CSDL", credits: 4, included: true, targetLetter: "B+", manualScore: null, components: [{ name: "CK", weight: 100, score: null }] };
const cRetake = { id: "c2", code: "CO2003", name: "CTDL", credits: 4, included: true, is_retake: true, prior_gpa4: 2.0, targetLetter: "D+", manualScore: null, components: [{ name: "CK", weight: 100, score: null }] };
const cMaxed = { id: "c3", code: "MT1005", name: "GT2", credits: 4, included: true, targetLetter: "A", manualScore: null, components: [{ name: "CK", weight: 100, score: null }] };
const cExcl = { id: "c4", code: "SP1033", name: "KTCT", credits: 2, included: false, targetLetter: "B", manualScore: null, components: [{ name: "CK", weight: 100, score: null }] };
gpaSandbox.state.gpa.activeCourses = [cNormal, cRetake, cMaxed, cExcl];
const proj = gpaSandbox.__g.computeGpaProjection();
// projGpaCredits = 60 (base) + 4 (cNormal) + 4 (cMaxed) = 68 (retake CO2003 already in base, cExcl excluded)
assert.strictEqual(proj.projGpaCredits, 68);

const dNormal = gpaSandbox.__g.computeCourseNextGradeDelta(cNormal, proj);
assert.strictEqual(dNormal.hidden, false);
assert.strictEqual(dNormal.actionable, true);
assert.strictEqual(dNormal.nextLetter, "A");
assert(Math.abs(dNormal.deltaCum - (4 * 0.5) / 68) < 1e-9);
assert.strictEqual(dNormal.text, "B+ → A: +0.03");

// Retake below prior (D+ 1.5 -> C 2.0 vs prior 2.0): cumulative delta = 0.00!
const dRetakeBelow = gpaSandbox.__g.computeCourseNextGradeDelta(cRetake, proj);
assert.strictEqual(dRetakeBelow.nextLetter, "C");
assert.strictEqual(dRetakeBelow.deltaCum, 0);
assert.strictEqual(dRetakeBelow.text, "D+ → C: +0.00");

// Retake above prior (C 2.0 -> C+ 2.5 vs prior 2.0): cumulative delta = 4*0.5/68
cRetake.targetLetter = "C";
const dRetakeAbove = gpaSandbox.__g.computeCourseNextGradeDelta(cRetake, proj);
assert.strictEqual(dRetakeAbove.nextLetter, "C+");
assert(Math.abs(dRetakeAbove.deltaCum - (4 * 0.5) / 68) < 1e-9);

// Maxed A -> Tối đa 4.0, not actionable
const dMaxed = gpaSandbox.__g.computeCourseNextGradeDelta(cMaxed, proj);
assert.strictEqual(dMaxed.isMaxed, true);
assert.strictEqual(dMaxed.actionable, false);
assert.strictEqual(dMaxed.text, "Tối đa 4.0");

// Excluded -> hidden
const dExcl = gpaSandbox.__g.computeCourseNextGradeDelta(cExcl, proj);
assert.strictEqual(dExcl.hidden, true);

console.log(JSON.stringify({ ok: true }));
"""
    proc = subprocess.run(
        [
            node_bin,
            "-e",
            harness,
            str(WEB_DIR / "sfx.js"),
            str(APP_JS),
            json.dumps(
                [
                    dict(row, representative_score=REPRESENTATIVE_SCORES[row["letter"]])
                    for row in HCMUT_GRADE_SCALE
                ]
            ),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"Node test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert json.loads(proc.stdout.strip())["ok"] is True

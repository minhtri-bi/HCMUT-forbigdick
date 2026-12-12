"""Wave 4.4 tests: Frontend JS SSOT, manifest/ownership, TDZ guard, 3 Medium fixes, Node & Playwright QA."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from hcmut_planner.app.schemas import CustomCalendarBlock, RoadmapCheckSatRequest
from hcmut_planner.domain.models import (
    CustomBusySlot,
    InteractiveFilter,
    WorkspaceCourse,
    WorkspaceData,
    WorkspaceSection,
    WorkspaceSlot,
)
from hcmut_planner.domain.schedule import parse_week_mask, section_hits_busy_slots
from hcmut_planner.planner.calendar_ics import build_calendar_export_bundle
from hcmut_planner.planner.solver import solve_interactive
from hcmut_planner.planner.variants import enumerate_cluster_variants
from hcmut_planner.webapp import create_server

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"
JS_DIR = WEB_DIR / "js"
APP_JS = WEB_DIR / "app.js"
SFX_JS = WEB_DIR / "sfx.js"
BUNDLER_PATH = REPO_ROOT / "scripts" / "build_web_bundle.py"

_NODE_AVAILABLE = shutil.which("node") is not None


def _load_bundler() -> Any:
    spec = importlib.util.spec_from_file_location("build_web_bundle_w44", BUNDLER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_node(script: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    proc = subprocess.run(
        ["node", "-e", script],
        input=json.dumps(payload or {}, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"Node failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert lines, f"Node produced empty stdout. STDERR:\n{proc.stderr}"
    return json.loads(lines[-1])


# =============================================================================
# 1. Manifest Order, Module Ownership & TDZ Forward-Ref Guard
# =============================================================================


def test_w44_manifest_order_module_ownership_and_tdz_guard(tmp_path: Path) -> None:
    """Verify 00..17 ascending manifest, clean ownership boundaries, and TDZ forward-ref guard."""
    bundler = _load_bundler()

    expected_manifest = (
        "00_schedule_primitives.js",
        "01_theme_studio.js",
        "02_state_and_recovery.js",
        "03_api_and_filters.js",
        "04_planner_grid.js",
        "05_dkmh_guide_and_excluded.js",
        "06_gpa_studio.js",
        "07_course_popover_and_flows.js",
        "08_events_and_program_explorer.js",
        "09_course_picker_and_scan.js",
        "10_bkalendar.js",
        "11_custom_slots.js",
        "12_share_and_friend_match.js",
        "13_roadmap_and_diff.js",
        "14_wallpaper_exporter.js",
        "15_mybk_monitor.js",
        "16_seat_radar.js",
        "17_help_updates_and_boot.js",
    )
    assert bundler.WEB_JS_MODULES == expected_manifest
    assert list(bundler.WEB_JS_MODULES) == sorted(bundler.WEB_JS_MODULES)
    assert bundler.find_missing_dom_ids(WEB_DIR, JS_DIR) == []
    assert bundler.find_tdz_forward_refs(JS_DIR, bundler.WEB_JS_MODULES) == []

    # Ownership invariants across refactored modules
    m00 = (JS_DIR / "00_schedule_primitives.js").read_text(encoding="utf-8")
    m01 = (JS_DIR / "01_theme_studio.js").read_text(encoding="utf-8")
    m04 = (JS_DIR / "04_planner_grid.js").read_text(encoding="utf-8")
    m05 = (JS_DIR / "05_dkmh_guide_and_excluded.js").read_text(encoding="utf-8")
    m06 = (JS_DIR / "06_gpa_studio.js").read_text(encoding="utf-8")
    m07 = (JS_DIR / "07_course_popover_and_flows.js").read_text(encoding="utf-8")
    m09 = (JS_DIR / "09_course_picker_and_scan.js").read_text(encoding="utf-8")
    m10 = (JS_DIR / "10_bkalendar.js").read_text(encoding="utf-8")
    m12 = (JS_DIR / "12_share_and_friend_match.js").read_text(encoding="utf-8")
    m13 = (JS_DIR / "13_roadmap_and_diff.js").read_text(encoding="utf-8")
    m14 = (JS_DIR / "14_wallpaper_exporter.js").read_text(encoding="utf-8")
    m15 = (JS_DIR / "15_mybk_monitor.js").read_text(encoding="utf-8")
    m16 = (JS_DIR / "16_seat_radar.js").read_text(encoding="utf-8")
    m17 = (JS_DIR / "17_help_updates_and_boot.js").read_text(encoding="utf-8")

    # SSOT primitives live in 00 and are not duplicated
    for sym in (
        "const PERIOD_TIMES =",
        "const COURSE_CODE_RE =",
        "function sectionMatchesGroup(",
        "function weeksOverlap(",
        "function normalizeCampus(",
        "function isPhysicalCampusSwitch(",
        "function findSectionClashes(",
    ):
        assert sym in m00
    assert "const PERIOD_TIMES =" not in m01
    assert "function findSectionClashes(" not in m06
    assert "function slotsShareWeekJs(" not in m04
    assert "function normalizeGroupKey(" not in m12

    # Listeners belong to their owning modules
    assert '$("gpaActiveList")?.addEventListener(' in m06
    assert '$("gpaActiveList")?.addEventListener(' not in m09
    assert '$("stepsSortSwitch")?.addEventListener(' in m05
    assert '$("stepsSortSwitch")?.addEventListener(' not in m14
    assert '$("backupModeChips")?.addEventListener(' in m13
    assert '$("btnComparePlans")?.addEventListener(' in m13
    assert '$("roadmapBlocksGrid")?.addEventListener(' in m13
    for moved_id in ("backupModeChips", "btnComparePlans", "roadmapBlocksGrid"):
        assert f'$("{moved_id}")' not in m14

    # Boot & global lifecycle hooks live only in final module 17
    assert "window.__BKPLAN_APP_READY__ = true;" in m17
    assert "window.__BKPLAN_APP_READY__" not in m15
    assert "function runPostBootTasks()" in m17
    assert "function runPostBootTasks()" not in m15
    assert "state.sessionKeepAliveTimer =" in m17
    assert "state.sessionKeepAliveTimer =" not in m10
    assert 'addEventListener("beforeunload"' in m17
    assert 'addEventListener("beforeunload"' not in m10
    assert 'addEventListener("beforeunload"' not in m15
    assert 'addEventListener("beforeunload"' not in m16

    # The planner and workspace flows must not read the later Radar state directly.
    assert "radarState" not in m04 and "radarState" not in m07
    assert "refreshRadarAfterSolveIfActive" in m04 and "refreshRadarAfterSolveIfActive" in m16

    # Adversarial tests for TDZ forward-ref detector (positive + negative + tricky JS constructs)
    synth = tmp_path / "synth_js"
    synth.mkdir()
    (synth / "01_early.js").write_text(
        """
  // radarState in comment must be ignored
  const str = "radarState and monitorState";
  const obj = { radarState: 1, other: foo.monitorState };
  function safeShadow(radarState) {
    const monitorState = 42;
    return radarState + monitorState;
  }
  function safeDestructured({ radarState }) {
    return radarState;
  }
  function safeDefaultObj(radarState = {}) {
    return radarState;
  }
  function safeNestedDestr({ a: radarState = {} } = {}) {
    return radarState;
  }
  const arrowSafe = (radarState) => radarState + 1;
  const arrowDestrSafe = ({ radarState }) => {
    return radarState;
  };
  function safeForLoop() {
    for (let radarState = 0; radarState < 2; radarState++) {
      console.log(radarState);
    }
  }
  const tplRegex = `${/['"`{]/.test(x)}`;
  const eqRegex = x === /['"`]/;
  const badDirect = radarState.data;
  function badInFn() {
    const t = `${monitorState.status}`;
    return ok ? LateClass : { radarState };
  }
  function badDefaultArg(x = radarState) {
    return x;
  }
  const badArrowDefault = (x = radarState) => x;
  function badComputedDestr(o) {
    const { [radarState]: v } = o;
    return v;
  }
  function badForLeak(arr) {
    for (const radarState of arr) {
      console.log(radarState);
    }
    return radarState;
  }
  function badForOfRhs() {
    for (const radarState of radarState) {
      console.log(radarState);
    }
  }
  function badSelfTdz() {
    const radarState = radarState.data;
    return radarState;
  }
  function badAsiComma() {
    const a = 1
    x = 1, radarState = 2
  }
  class SubLate extends LateClass {}
""",
        encoding="utf-8",
    )
    (synth / "02_late.js").write_text(
        """
  const radarState = { data: null };
  let monitorState = { status: "UP" };
  class LateClass {}
""",
        encoding="utf-8",
    )
    hits = bundler.find_tdz_forward_refs(synth, ("01_early.js", "02_late.js"))
    hit_syms = [(mod, sym, decl) for mod, _ln, sym, decl in hits]
    assert hit_syms == [
        ("01_early.js", "radarState", "02_late.js"),  # badDirect
        ("01_early.js", "monitorState", "02_late.js"),  # badInFn tpl
        ("01_early.js", "LateClass", "02_late.js"),  # badInFn ternary
        ("01_early.js", "radarState", "02_late.js"),  # badInFn shorthand
        ("01_early.js", "radarState", "02_late.js"),  # badDefaultArg
        ("01_early.js", "radarState", "02_late.js"),  # badArrowDefault
        ("01_early.js", "radarState", "02_late.js"),  # badComputedDestr
        ("01_early.js", "radarState", "02_late.js"),  # badForLeak
        ("01_early.js", "radarState", "02_late.js"),  # badForOfRhs
        ("01_early.js", "radarState", "02_late.js"),  # badSelfTdz
        ("01_early.js", "radarState", "02_late.js"),  # badAsiComma
        ("01_early.js", "LateClass", "02_late.js"),  # SubLate extends
    ]


# =============================================================================
# 2. Real Node Unit Tests: 00_schedule_primitives.js
# =============================================================================


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_node_00_schedule_primitives_comprehensive() -> None:
    """Execute real 00_schedule_primitives.js directly in Node VM across HCMUT tracks/faculties."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const src = fs.readFileSync(payload.filePath, "utf8");

const sandbox = {
  state: {
    filter: { min_gap_periods: 2, forbid_same_day_switch: false },
    customBlocks: [],
  },
  $: () => null,
};
const ctx = vm.createContext(sandbox);
vm.runInContext(
  src +
    "\nglobalThis.__api = { PERIOD_TIMES, COURSE_CODE_RE, isValidCourseCode, normalizeCampus, isPhysicalCampusSwitch, normalizeGroupKey, groupLabelMatches, sectionMatchesGroup, parseWeekInputStrict, parseWeekList, normalizeSlotWeekList, weeksOverlap, slotsShareWeekJs, slotsAreDisjointWeeks, formatCompactWeekRange, formatWeekListForInput, slotsHaveCampusTravelViolation, slotsConflictJs, findSectionClashes };",
  ctx
);
const api = ctx.__api;
const eqJson = (a, b) => assert.strictEqual(JSON.stringify(a), JSON.stringify(b));

// 1. PERIOD_TIMES 1..16
for (let p = 1; p <= 16; p += 1) {
  assert(Array.isArray(api.PERIOD_TIMES[p]) && api.PERIOD_TIMES[p].length === 2, `Missing period ${p}`);
}
eqJson(api.PERIOD_TIMES[1], ["06:00", "06:50"]);
eqJson(api.PERIOD_TIMES[15], ["20:00", "20:50"]);
eqJson(api.PERIOD_TIMES[16], ["21:00", "21:50"]);

// 2. COURSE_CODE_RE across standard + CNTN D.3 + 0-TC codes
for (const okCode of ["CO2039", "CO200B", "EE100E", "ME403A", "CH200D", "AS200B", "PE1003", "SK1001", "LA0017"]) {
  assert.strictEqual(api.isValidCourseCode(okCode), true, `Expected valid: ${okCode}`);
}
for (const badCode of ["", "CO20", "123456", "CO20399", "C1003"]) {
  assert.strictEqual(api.isValidCourseCode(badCode), false, `Expected invalid: ${badCode}`);
}

// 3. Canonical group matching across all 8 HCMUT tracks
assert.strictEqual(api.sectionMatchesGroup({ group: "L01_L01" }, "L01"), true);
assert.strictEqual(api.sectionMatchesGroup({ group: "L01" }, "L01-L01"), true);
assert.strictEqual(api.sectionMatchesGroup({ group: "A01/A01" }, "A01"), true);
assert.strictEqual(api.sectionMatchesGroup({ group: "TN01_TN02" }, "TN01"), true);
assert.strictEqual(api.sectionMatchesGroup({ group: "VP01" }, "VP01_VP02"), true);
assert.strictEqual(api.sectionMatchesGroup({ group: "DTQ01" }, "DTQ01"), true);
assert.strictEqual(api.sectionMatchesGroup({ group: "L010" }, "L01"), false);
assert.strictEqual(api.sectionMatchesGroup({ group: "L01_L02" }, "L01_L01"), false);
assert.strictEqual(api.sectionMatchesGroup({ group: "L01", label: "L01/L01" }, "L01/L02"), false);
assert.strictEqual(api.sectionMatchesGroup({ group: "DTQ01", subgroup: "DTQ02" }, "DTQ01/DTQ03"), false);
assert.strictEqual(api.sectionMatchesGroup({ group: "CC01" }, "CC01/CC03"), true);

// 4. Week parser & overlap (HK1 cross-year incl. week 53, HK2, pipe, positional, alternating Lab, invalid, fallbacks)
eqJson(api.parseWeekInputStrict("1-4, 6").weeks, [1, 2, 3, 4, 6]);
eqJson(api.parseWeekInputStrict("1234567").weeks, [1, 2, 3, 4, 5, 6, 7]);
assert.strictEqual(api.weeksOverlap({ weeks_raw: "1234567" }, { weeks: [7] }), true);
assert.strictEqual(api.weeksOverlap({ weeks_raw: "1234567" }, { weeks: [15] }), false);
eqJson(api.parseWeekInputStrict("45-02").weeks, [1, 2, 45, 46, 47, 48, 49, 50, 51, 52]);
eqJson(api.parseWeekInputStrict("53-02").weeks, [1, 2, 53]);
eqJson(api.parseWeekInputStrict("1|2|-|4").weeks, [1, 2, 4]);
eqJson(api.parseWeekInputStrict("12-4-6").weeks, [1, 2, 4, 6]);
eqJson(api.parseWeekInputStrict("").weeks, []);
assert.strictEqual(api.parseWeekInputStrict("0-5").ok, false);
assert.strictEqual(api.parseWeekInputStrict("54").ok, false);
assert.strictEqual(api.parseWeekInputStrict("tuan 2").ok, false);
assert.strictEqual(api.parseWeekInputStrict("10-5").ok, false);
assert.strictEqual(api.parseWeekInputStrict([1.9]).ok, false);
assert.strictEqual(api.formatWeekListForInput([1, 2, 3, 4, 6, 8, 9]), "1-4, 6, 8-9");

// Fallback parity: empty weeks/week_list must fall through to weeks / weeks_raw, and booleans must be ignored
eqJson(api.normalizeSlotWeekList({ weeks: [], weeks_raw: "2,4,6" }), [2, 4, 6]);
eqJson(api.normalizeSlotWeekList({ week_list: [], weeks: [1, 3, 5] }), [1, 3, 5]);
eqJson(api.normalizeSlotWeekList([true, false, 2, 4]), [2, 4]);
assert.strictEqual(
  api.weeksOverlap({ weeks: [], weeks_raw: "1,3,5" }, { weeks: [2, 4, 6] }),
  false
);

assert.strictEqual(api.weeksOverlap({ weeks: [1, 3, 5] }, { weeks: [2, 4, 6] }), false);
assert.strictEqual(api.weeksOverlap({ weeks: [1, 3, 5] }, { weeks: [3, 6] }), true);
assert.strictEqual(api.weeksOverlap({ weeks: [1, 3, 5] }, { weeks: [] }), true); // conservative fallback
assert.strictEqual(
  api.slotsAreDisjointWeeks(
    { isCustomBlock: true, customBlock: { weeks: [2, 4, 6] } },
    { week_list: [1, 3, 5] }
  ),
  true
);
assert.strictEqual(
  api.slotsAreDisjointWeeks(
    { isCustomBlock: true, customBlock: { weeks: [] } },
    { week_list: [1, 3, 5] }
  ),
  false
);

// 5. Campus normalization & CS1<->CS2 travel checks (incl. room fallback)
assert.strictEqual(api.normalizeCampus("BK-CS1", ""), "CS1");
assert.strictEqual(api.normalizeCampus("Cơ sở 2", ""), "CS2");
assert.strictEqual(api.normalizeCampus("", "H6-201"), "CS2");
assert.strictEqual(api.normalizeCampus("", "B4-301"), "CS1");
assert.strictEqual(api.normalizeCampus("ONLINE", ""), "ONLINE");
assert.strictEqual(api.isPhysicalCampusSwitch("BK-CS1", "Cơ sở 2"), true);
assert.strictEqual(api.isPhysicalCampusSwitch("", "", "B4-201", "H6-101"), true);
assert.strictEqual(api.isPhysicalCampusSwitch("CS1", "ONLINE"), false);
assert.strictEqual(
  api.slotsConflictJs(
    { day: 2, start: 2, end: 4, campus: "", room: "B4-201", weeks: [1, 2] },
    { day: 2, start: 6, end: 7, campus: "", room: "H6-301", weeks: [1, 2] },
    2,
    false
  ),
  true
);
assert.strictEqual(
  api.slotsConflictJs(
    { day: 2, start: 2, end: 4, campus: "CS1", weeks: [1, 3] },
    { day: 2, start: 6, end: 7, campus: "CS2", weeks: [2, 4] },
    2,
    false
  ),
  false
);

// 6. findSectionClashes week-aware customBlocks
sandbox.state.customBlocks = [
  { day: 4, start_period: 2, end_period: 4, weeks: [2, 4, 6], kind: "busy", title: "Giờ bận", avoid_conflict: true },
];
const oddLab = { group: "ME01_A", slots: [{ day: 4, start: 2, end: 4, campus: "CS2", weeks: [1, 3, 5] }] };
const evenLab = { group: "ME01_B", slots: [{ day: 4, start: 2, end: 4, campus: "CS2", weeks: [2, 4, 6] }] };
const allWeeksSec = { group: "ME01_C", slots: [{ day: 4, start: 2, end: 4, campus: "CS2", weeks: [] }] };
eqJson(api.findSectionClashes(oddLab, "ME2011", null), []);
eqJson(api.findSectionClashes(evenLab, "ME2011", null), ["Giờ bận"]);
eqJson(api.findSectionClashes(allWeeksSec, "ME2011", null), ["Giờ bận"]);

console.log(JSON.stringify({ ok: true }));
"""
    assert _run_node(script, {"filePath": str(JS_DIR / "00_schedule_primitives.js")})["ok"] is True


# =============================================================================
# 3. Real Node Unit Tests: 10_bkalendar.js (GCal Duplicate-Calendar Prevention)
# =============================================================================


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_node_10_bkalendar_prevents_duplicate_gcal_calendars() -> None:
    """Execute real 10_bkalendar.js pushToGoogleCalendarApi in Node VM across repeat pushes."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const src = fs.readFileSync(payload.filePath, "utf8");

// Extract pure logic + pushToGoogleCalendarApi up to initBkalendarViewState
const slice = src.slice(0, src.indexOf("function initBkalendarViewState("));

const storage = new Map();
const fetchLog = [];
const remoteCalendars = new Map();
const remoteEvents = new Map(); // calId -> Map<eventId, body>
let nextCalNum = 1;
let nextEvNum = 1;

function makeJsonResp(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() { return body; },
  };
}

const mockFetch = async (url, init = {}) => {
  const method = String(init.method || "GET").toUpperCase();
  fetchLog.push({ method, url, body: init.body || "" });

  const calListItemMatch = url.match(/\/users\/me\/calendarList\/([^/?]+)$/);
  if (method === "GET" && calListItemMatch) {
    const cid = decodeURIComponent(calListItemMatch[1]);
    if (!remoteCalendars.has(cid)) return makeJsonResp(404, { error: { message: "Not found" } });
    return makeJsonResp(200, remoteCalendars.get(cid));
  }
  if (method === "GET" && url.includes("/users/me/calendarList?")) {
    if (sandbox.__failCalendarList) return makeJsonResp(500, { error: { message: "transient" } });
    const u = new URL(url);
    const pt = u.searchParams.get("pageToken") || "";
    const allItems = Array.from(remoteCalendars.values()).map((c) => ({
      id: c.id,
      summary: c.summary,
      description: c.description,
      primary: false,
      deleted: false,
      accessRole: c.accessRole || "owner",
    }));
    if (sandbox.__paginateCalendarList && !pt) {
      return makeJsonResp(200, { items: [{ id: "other_cal", summary: "Other", primary: false, deleted: false, accessRole: "owner" }], nextPageToken: "page2" });
    }
    return makeJsonResp(200, { items: allItems });
  }
  if (method === "POST" && url.endsWith("/calendars")) {
    const body = JSON.parse(init.body || "{}");
    const id = `cal_${nextCalNum++}`;
    remoteCalendars.set(id, { id, ...body, accessRole: "owner", primary: false, deleted: false });
    remoteEvents.set(id, new Map());
    return makeJsonResp(200, { id, summary: body.summary });
  }
  const evListMatch = url.match(/\/calendars\/([^/?]+)\/events\?/);
  if (method === "GET" && evListMatch) {
    const cid = decodeURIComponent(evListMatch[1]);
    const evMap = remoteEvents.get(cid) || new Map();
    const u = new URL(url);
    const pt = u.searchParams.get("pageToken") || "";
    const props = u.searchParams.getAll("privateExtendedProperty");
    const items = [];
    for (const [eid, body] of evMap.entries()) {
      const priv = body?.extendedProperties?.private || {};
      // Repeated Google private-property constraints can match ANY one of the filters.
      const ok = props.some((kv) => {
        const idx = kv.indexOf("=");
        const k = kv.slice(0, idx);
        const v = kv.slice(idx + 1);
        return String(priv[k] || "") === v;
      });
      if (ok) items.push({ id: eid, status: "confirmed", ...body });
    }
    if (sandbox.__paginateEvents && items.length > 1) {
      if (pt && sandbox.__failEventPage) return makeJsonResp(500, {});
      if (!pt) return makeJsonResp(200, { items: items.slice(0, 1), nextPageToken: "ev_page2" });
      return makeJsonResp(200, { items: items.slice(1) });
    }
    return makeJsonResp(200, { items });
  }
  const evPostMatch = url.match(/\/calendars\/([^/?]+)\/events$/);
  if (method === "POST" && evPostMatch) {
    sandbox.__evPostCount = (sandbox.__evPostCount || 0) + 1;
    if (sandbox.__failOnEvPostCount && sandbox.__evPostCount === sandbox.__failOnEvPostCount) {
      return makeJsonResp(500, { error: { message: "Mid-batch simulated error" } });
    }
    const cid = decodeURIComponent(evPostMatch[1]);
    if (!remoteEvents.has(cid)) remoteEvents.set(cid, new Map());
    const body = JSON.parse(init.body || "{}");
    const eid = `ev_${nextEvNum++}`;
    remoteEvents.get(cid).set(eid, body);
    if (sandbox.__loseReceipt) return makeJsonResp(200, {});
    return makeJsonResp(200, { id: eid });
  }
  const evItemMatch = url.match(/\/calendars\/([^/?]+)\/events\/([^/?]+)$/);
  if (evItemMatch && method === "PUT") {
    const cid = decodeURIComponent(evItemMatch[1]);
    const eid = decodeURIComponent(evItemMatch[2]);
    if (sandbox.__deletedPrimaryIds && sandbox.__deletedPrimaryIds.has(eid)) {
      return makeJsonResp(404, { error: { message: "Deleted event" } });
    }
    if (!remoteEvents.has(cid)) remoteEvents.set(cid, new Map());
    const body = JSON.parse(init.body || "{}");
    remoteEvents.get(cid).set(eid, body);
    return makeJsonResp(200, { id: eid });
  }
  if (evItemMatch && method === "DELETE") {
    const cid = decodeURIComponent(evItemMatch[1]);
    const eid = decodeURIComponent(evItemMatch[2]);
    if (eid === sandbox.__refuseDelete) return makeJsonResp(403, {});
    remoteEvents.get(cid)?.delete(eid);
    return makeJsonResp(204, {});
  }
  return makeJsonResp(500, { error: { message: `Unhandled mock: ${method} ${url}` } });
};

const dom = {
  btnPushGcalApi: { disabled: false },
  calGapiStatus: { hidden: true, textContent: "", innerHTML: "", className: "" },
  inpCalSemester: { value: "HK262" },
  inpCalName: { value: "TKB HK262 — BK Plan" },
  selCalReminder: { value: "15" },
  chkCalIncludeDkmh: { checked: false },
};
let lastToast = "";
const sandbox = {
  fetch: mockFetch,
  crypto: require("node:crypto").webcrypto,
  URL,
  URLSearchParams,
  Date,
  Math,
  Set,
  Map,
  Array,
  Object,
  JSON,
  Promise,
  setTimeout,
  encodeURIComponent,
  GCAL_GSI_SCRIPT_URL: "https://accounts.google.com/gsi/client",
  window: {
    google: {
      accounts: {
        oauth2: {
          initTokenClient: ({ callback }) => ({
            requestAccessToken: () => callback({ access_token: "tok_test_123" }),
          }),
        },
      },
    },
  },
  document: { querySelector: () => null, createElement: () => ({}), head: { appendChild: () => {} } },
  localStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  },
  $: (id) => dom[id] || null,
  escapeHtml: (s) => String(s ?? ""),
  sfx: () => ({ playSuccess() {} }),
  showToast: (m) => { lastToast = m; },
  apiPost: async (path, payload) => {
    assert.strictEqual(path, "/api/calendar/preview");
    assert.strictEqual(payload.selection_id, "current");
    return sandbox.state.calExport.preview;
  },
  getSelectedPlan: () => ({ rank: 1, variant_index: 1, total_credits: 15, steps: [] }),
  getSelectedVariantIndex: () => 1,
  getCustomCalendarBlocksPayload: () => [],
  state: {
    googleClientId: "test-client-id.apps.googleusercontent.com",
    activeTerm: "HK262",
    selectedRank: 1,
    workspaceMeta: { term: "HK262" },
    activeVariantByRank: {},
    result: { clusters: [{ rank: 1, selection_id: "current", total_credits: 15, steps: [] }] },
    calExport: {
      source: "plan",
      planScope: "full_semester",
      pasteExpanded: false,
      colorMode: "rainbow",
      preview: null,
      previewKey: "",
      pushing: false,
      pushedCalendars: {},
      gsiLoadPromise: null,
    },
  },
};
const ctx = vm.createContext(sandbox);
vm.runInContext(
  slice + "\nglobalThis.__api = { pushToGoogleCalendarApi, computeCalPayloadKey, loadGcalCalendarRegistry };",
  ctx
);
const api = ctx.__api;

(async () => {
  const samplePreview = {
    semester: "HK262",
    calendar_name: "TKB HK262 — BK Plan",
    events: [
      { summary: "CO2039", start_iso: "2026-01-12T07:00:00+07:00", end_iso: "2026-01-12T09:50:00+07:00" },
      { summary: "MT1003", start_iso: "2026-01-13T07:00:00+07:00", end_iso: "2026-01-13T09:50:00+07:00" },
    ],
  };
  sandbox.state.calExport.preview = samplePreview;
  sandbox.state.calExport.previewKey = api.computeCalPayloadKey();

  // Push #1: creates secondary calendar once + inserts 2 managed events
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteCalendars.size, 1);
  const calId1 = Array.from(remoteCalendars.keys())[0];
  assert.strictEqual(remoteEvents.get(calId1).size, 2);
  const deletedSince = (index) => fetchLog.slice(index).filter((r) => r.method === "DELETE")
    .map((r) => new URL(r.url).pathname.split("/events/")[1]).sort();
  const events1 = remoteEvents.get(calId1);
  const initialIds = [...events1.keys()];
  const tags = events1.get(initialIds[0]).extendedProperties.private;
  const protectedIds = ["personal", "other-term", "other-batch", "legacy", "not-managed", "no-key"];
  for (const [id, privateTags] of [
    ["personal", {}],
    ["other-term", { ...tags, bkplanKey: tags.bkplanKey.replace("HK262", "HK261") }],
    ["other-batch", { ...tags, bkplanBatch: "some-other-export" }],
    ["legacy", { bkplanManaged: "1", bkplanKey: tags.bkplanKey }],
    ["not-managed", { bkplanKey: tags.bkplanKey, bkplanBatch: tags.bkplanBatch }],
    ["no-key", { bkplanManaged: "1", bkplanBatch: tags.bkplanBatch }],
  ]) events1.set(id, { extendedProperties: { private: privateTags } });
  sandbox.__paginateEvents = true;
  const beforeSecond = fetchLog.length;

  // Push #2 (repeat click): reuses calId1, 0 new calendars created, replaces 2 managed events, keeps manual event
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteCalendars.size, 1, "Repeat push must NOT create duplicate secondary calendar");
  const createCalls = fetchLog.filter((r) => r.method === "POST" && r.url.endsWith("/calendars"));
  assert.strictEqual(createCalls.length, 1);
  assert.deepStrictEqual(deletedSince(beforeSecond), initialIds.sort());
  assert(protectedIds.every((id) => events1.has(id)));
  const filters = new URL(fetchLog.slice(beforeSecond).find((r) => r.url.includes("/events?")).url)
    .searchParams.getAll("privateExtendedProperty");
  assert.deepStrictEqual(filters.sort(), ["bkplanManaged=1", `bkplanKey=${tags.bkplanKey}`, `bkplanBatch=${tags.bkplanBatch}`].sort());
  assert(lastToast.includes("không tạo lịch trùng"), `Unexpected toast: ${lastToast}`);

  // Incomplete listing must not authorize any mutations, even on the verified first page.
  sandbox.__failEventPage = true;
  const beforeBrokenPage = fetchLog.length;
  await api.pushToGoogleCalendarApi();
  assert(!fetchLog.slice(beforeBrokenPage).some((r) => r.method !== "GET"));
  assert(dom.calGapiStatus.className.includes("is-error"));
  sandbox.__failEventPage = false;

  // Lost batch metadata: recover even a renamed calendar by marker, but append only.
  remoteCalendars.get(calId1).summary = "Renamed in Google";
  const beforeRecovery = fetchLog.length;
  const beforeRecoveryIds = [...events1.keys()];
  storage.clear();
  sandbox.state.calExport.pushedCalendars = {};
  sandbox.__paginateCalendarList = true;
  sandbox.__paginateEvents = true;
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteCalendars.size, 1, "Paginated calendarList should reuse existing calendar across pages");
  assert.deepStrictEqual(deletedSince(beforeRecovery), []);
  assert(beforeRecoveryIds.every((id) => events1.has(id)));
  assert.strictEqual(events1.size, beforeRecoveryIds.length + 2);
  assert(dom.calGapiStatus.textContent.includes("không xóa sự kiện cũ"));
  sandbox.__paginateCalendarList = false;
  sandbox.__paginateEvents = false;

  // Push #4 (saved calendar becomes read-only shared calendar after account switch): must NOT reuse read-only calendar
  remoteCalendars.get(calId1).accessRole = "reader";
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteCalendars.size, 2, "Read-only calendar must not be reused for writes");
  const calIdWritable = Array.from(remoteCalendars.keys()).find((id) => id !== calId1);
  assert.strictEqual(remoteEvents.get(calIdWritable).size, 2);

  // Push #5 (mid-batch event failure right after POST /calendars + calendarList unavailable on retry):
  // newly created calendar MUST be persisted immediately and reused on retry (0 duplicates)
  remoteCalendars.clear();
  remoteEvents.clear();
  storage.clear();
  sandbox.state.calExport.pushedCalendars = {};
  sandbox.__failCalendarList = false;
  sandbox.__evPostCount = 0;
  sandbox.__failOnEvPostCount = 2; // Ev1 succeeds, Ev2 fails with 500
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteCalendars.size, 1, "First push created 1 calendar before mid-batch failure");
  const partialCalId = Array.from(remoteCalendars.keys())[0];
  assert.strictEqual(remoteEvents.get(partialCalId).size, 1, "Ev1 was inserted before failure");
  assert(dom.calGapiStatus.innerHTML.includes("1/2"));
  sandbox.__failCalendarList = true;
  sandbox.__failOnEvPostCount = 0;
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteCalendars.size, 1, "Retry after mid-batch failure MUST reuse persisted calendarId even if calendarList fails");
  assert.strictEqual(remoteEvents.get(partialCalId).size, 2, "Retry replaces partially-inserted Ev1 cleanly");
  sandbox.__failCalendarList = false;

  // A successful HTTP response without an insertion receipt is not a complete replacement.
  const goodIds = [...remoteEvents.get(partialCalId).keys()];
  const beforeLostReceipt = fetchLog.length;
  sandbox.__loseReceipt = true;
  await api.pushToGoogleCalendarApi();
  assert.deepStrictEqual(deletedSince(beforeLostReceipt), []);
  assert(goodIds.every((id) => remoteEvents.get(partialCalId).has(id)));
  assert(dom.calGapiStatus.className.includes("is-error"));
  sandbox.__loseReceipt = false;
  const partialIds = [...remoteEvents.get(partialCalId).keys()];
  sandbox.__refuseDelete = goodIds[0];
  const beforeRefusal = fetchLog.length;
  await api.pushToGoogleCalendarApi();
  assert.deepStrictEqual(deletedSince(beforeRefusal), partialIds.sort());
  assert(dom.calGapiStatus.className.includes("is-error"));
  assert(dom.calGapiStatus.textContent.includes("chưa dọn xong 1"));
  const beforeRetryIds = [...remoteEvents.get(partialCalId).keys()];
  sandbox.__refuseDelete = null;
  const beforeRetry = fetchLog.length;
  await api.pushToGoogleCalendarApi();
  assert.deepStrictEqual(deletedSince(beforeRetry), beforeRetryIds.sort());
  assert.strictEqual(remoteEvents.get(partialCalId).size, 2);

  // Push #6 (user deleted calendar on Google): recreates cleanly
  remoteCalendars.delete(partialCalId);
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteCalendars.size, 1);
  const calId2 = Array.from(remoteCalendars.keys())[0];
  assert.notStrictEqual(calId2, partialCalId);
  assert.strictEqual(remoteEvents.get(calId2).size, 2);

  // Push #7 & #8: Single DKMH reminder on primary prefers live remote ID over stale local ID and passes status="confirmed"
  remoteEvents.set("primary", new Map());
  sandbox.state.calExport.source = "dkmh_window";
  sandbox.state.calExport.preview = {
    semester: "HK262",
    calendar_name: "Nhắc ĐKMH HK262 — BK Plan",
    events: [
      {
        summary: "Mở ĐKMH HK262",
        is_dkmh_reminder: true,
        start_iso: "2026-01-05T09:00:00+07:00",
        end_iso: "2026-01-05T09:30:00+07:00",
      },
    ],
  };
  sandbox.state.calExport.previewKey = api.computeCalPayloadKey();
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteEvents.get("primary").size, 1);
  const livePrimaryId = Array.from(remoteEvents.get("primary").keys())[0];
  // Inject a stale deleted ID ahead of live ID in localStorage registry
  const regNow = api.loadGcalCalendarRegistry();
  const dkmhKey = Object.keys(regNow).find((k) => k.startsWith("dkmh_window::"));
  regNow[dkmhKey].eventIds = ["ev_stale_deleted", livePrimaryId];
  sandbox.localStorage.setItem("bkplan_gcal_pushed_calendars_v1", JSON.stringify(regNow));
  sandbox.__deletedPrimaryIds = new Set(["ev_stale_deleted"]);
  const logLenBeforePut = fetchLog.length;
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(remoteEvents.get("primary").size, 1, "Repeat DKMH reminder push must update in-place");
  const putCalls = fetchLog.slice(logLenBeforePut).filter((r) => r.method === "PUT");
  assert.strictEqual(putCalls.length, 1);
  assert(putCalls[0].url.endsWith(`/events/${livePrimaryId}`), `Expected PUT to live ID, got ${putCalls[0].url}`);
  assert.strictEqual(JSON.parse(putCalls[0].body).status, "confirmed");
  assert(lastToast.includes("không tạo sự kiện trùng"), `Unexpected DKMH toast: ${lastToast}`);

  // Two terms share the primary calendar. Re-exporting one never changes the other's reminder.
  const primary = remoteEvents.get("primary");
  sandbox.state.calExport.preview.semester = "HK261";
  await api.pushToGoogleCalendarApi();
  const otherTermId = [...primary.keys()].find((id) => id !== livePrimaryId);
  assert(otherTermId);
  const oldReminder = primary.get(otherTermId);
  sandbox.state.calExport.preview.semester = "HK262";
  const beforeTermSwitch = fetchLog.length;
  await api.pushToGoogleCalendarApi();
  assert.deepStrictEqual(fetchLog.slice(beforeTermSwitch).filter((r) => r.method !== "GET")
    .map((r) => [r.method, new URL(r.url).pathname]), [["PUT", `/calendar/v3/calendars/primary/events/${livePrimaryId}`]]);
  assert.strictEqual(primary.get(otherTermId), oldReminder);

  // Two exact markers are ambiguous, regardless of names. No calendar or event writes.
  sandbox.state.calExport.source = "plan";
  sandbox.state.calExport.preview = samplePreview;
  sandbox.state.calExport.previewKey = api.computeCalPayloadKey();
  storage.clear();
  sandbox.state.calExport.pushedCalendars = {};
  remoteCalendars.set("clone", { ...remoteCalendars.get(calId2), id: "clone", summary: "Renamed copy" });
  const beforeCollision = fetchLog.length;
  await api.pushToGoogleCalendarApi();
  assert(dom.calGapiStatus.className.includes("is-error"));
  assert(!fetchLog.slice(beforeCollision).some((r) => r.method !== "GET"));
  const beforeStale = fetchLog.length;
  sandbox.apiPost = async () => { throw new Error("STALE_WORKSPACE"); };
  let oauthStarted = false;
  sandbox.window.google.accounts.oauth2.initTokenClient = () => { oauthStarted = true; throw new Error("unexpected OAuth"); };
  await api.pushToGoogleCalendarApi();
  assert.strictEqual(oauthStarted, false);
  assert.strictEqual(fetchLog.length, beforeStale);
  assert(dom.calGapiStatus.className.includes("is-error"));

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    assert _run_node(script, {"filePath": str(JS_DIR / "10_bkalendar.js")})["ok"] is True


# =============================================================================
# 4. Real Node Unit Tests: 13_roadmap_and_diff.js (Full Batched SAT Check)
# =============================================================================


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_node_13_roadmap_batched_sat_no_8_course_truncation() -> None:
    """Execute triggerRoadmapBlockSatCheck in Node VM with 19 eligible courses -> 3 batches (8+8+3)."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const src = fs.readFileSync(payload.filePath, "utf8");

const s = src.indexOf("let roadmapExpandedCat = null;");
const e = src.indexOf("const MILESTONE_CHECKS_STORAGE_KEY =");
assert(s !== -1 && e !== -1);
const slice = src.slice(s, e);

const batchesSent = [];
let renderCalls = 0;
const sandbox = {
  Set,
  Map,
  Array,
  Object,
  JSON,
  Promise,
  state: {
    stageView: "roadmap",
    pinnedCodes: new Set(),
    excludedCodes: new Set(),
    result: { gpa_summary: { graded_courses: [] }, excluded: [] },
  },
  readFilterFromControls: () => ({
    min_credits: 14,
    max_credits: 18,
    allowed_prefixes: ["L"],
    allow_d1_edits: true,
    max_d1_edits: 2,
    exclude_full: true,
    max_workload: 5,
    min_gap_periods: 2,
    forbid_same_day_switch: false,
    zero_credit_mode: "auto",
    zero_credit_buckets: [],
    custom_busy_slots: [{ day: 4, start_period: 2, end_period: 4, weeks: [2, 4, 6] }],
  }),
  renderRoadmapView: () => { renderCalls += 1; },
  apiPost: async (url, body) => {
    assert.strictEqual(url, "/api/roadmap/check-sat");
    batchesSent.push([...body.codes]);
    const results = {};
    for (const code of body.codes) {
      results[code] = { code, feasible: true, needs_cap_raise: false, group: "L01", schedule: "T2 P2-4" };
    }
    return { ok: true, results };
  },
};
const ctx = vm.createContext(sandbox);
vm.runInContext(
  slice +
    "\nglobalThis.__api = { triggerRoadmapBlockSatCheck, getRoadmapFilterSignature, roadmapSatCache, setExpanded: (c) => { roadmapExpandedCat = c; } };",
  ctx
);
const api = ctx.__api;

(async () => {
  api.setExpanded("major_elective");
  const courses = [];
  for (let i = 1; i <= 19; i += 1) {
    courses.push({ code: `CO3${String(i).padStart(3, "0")}`, name: `Môn ${i}`, credits: 3, status: "eligible" });
  }
  // Add duplicate and non-eligible courses to ensure deduplication & filtering
  courses.push({ code: "CO3001", name: "Dup", credits: 3, status: "eligible" });
  courses.push({ code: "CO4099", name: "Locked", credits: 3, status: "locked" });

  await api.triggerRoadmapBlockSatCheck({ category: "major_elective", courses }, false);

  assert.deepStrictEqual(
    batchesSent.map((b) => b.length),
    [8, 8, 3],
    `Expected batches [8, 8, 3], got ${JSON.stringify(batchesSent)}`
  );
  const sig = api.getRoadmapFilterSignature();
  const cached = api.roadmapSatCache.get(`${sig}::major_elective`);
  assert.strictEqual(Object.keys(cached).length, 19, "All 19 eligible courses must have SAT results");
  assert.strictEqual(cached["CO3009"].feasible, true, "9th course (index 8) must NOT be dropped");
  assert.strictEqual(cached["CO3019"].feasible, true, "19th course must be checked");
  assert(renderCalls >= 4, `Expected progressive re-renders per batch, got ${renderCalls}`);

  // Second call without forceRecheck hits cache -> 0 extra POST calls
  await api.triggerRoadmapBlockSatCheck({ category: "major_elective", courses }, false);
  assert.strictEqual(batchesSent.length, 3);

  // Filter change mid-batch aborts remaining batches immediately (1 POST instead of 3)
  let dynamicMaxCredits = 18;
  sandbox.readFilterFromControls = () => ({
    min_credits: 14,
    max_credits: dynamicMaxCredits,
    allowed_prefixes: ["L"],
    custom_busy_slots: [],
  });
  const oldSignature = api.getRoadmapFilterSignature();
  const filterChangeBatches = [];
  sandbox.apiPost = async (url, body) => {
    filterChangeBatches.push([...body.codes]);
    if (filterChangeBatches.length === 1) dynamicMaxCredits = 21;
    const results = {};
    for (const c of body.codes) results[c] = { code: c, feasible: true };
    return { ok: true, results };
  };
  api.setExpanded("major_core");
  await api.triggerRoadmapBlockSatCheck({ category: "major_core", courses }, false);
  assert(!api.roadmapSatCache.has(`${oldSignature}::major_core`));
  assert.strictEqual(
    filterChangeBatches.length,
    1,
    `Expected stale run to abort after batch 1 on filter change, got ${filterChangeBatches.length}`
  );
  const base = sandbox.readFilterFromControls();
  let fields = {};
  sandbox.readFilterFromControls = () => ({ ...base, ...fields });
  const probe = { category: "math_science", courses: courses.slice(0, 1) };
  const submitted = [];
  sandbox.apiPost = async (_, body) => {
    submitted.push(JSON.parse(JSON.stringify(body)));
    return { results: { [body.codes[0]]: { feasible: true } } };
  };
  api.setExpanded(probe.category);
  sandbox.state.workspaceVersion = 1;
  for (const change of [{}, {locked_groups: {EE2001:"L02"}}, {blocked_sections:[{code:"CH2003",group:"L01"}]},
      {force_include_codes:["ME2001","CH2002"]}, {custom_busy_slots:[{day:2,start_period:1,end_period:2}]}]) {
    Object.assign(fields, change);
    const before = submitted.length;
    await api.triggerRoadmapBlockSatCheck(probe);
    assert.strictEqual(submitted.length, before + 1);
    assert.strictEqual(JSON.stringify(submitted.at(-1).filter), JSON.stringify(sandbox.readFilterFromControls()));
  }
  fields.force_include_codes.reverse();
  await api.triggerRoadmapBlockSatCheck(probe);
  assert.strictEqual(submitted.length, 5);
  sandbox.state.workspaceVersion++;
  await api.triggerRoadmapBlockSatCheck(probe);
  assert.strictEqual(submitted.at(-1).workspace_version, 2);

  // Collapsing the block mid-batch stops subsequent batches while keeping batch 1 cached
  const collapseBatches = [];
  sandbox.apiPost = async (url, body) => {
    collapseBatches.push([...body.codes]);
    if (collapseBatches.length === 1) api.setExpanded(null);
    const results = {};
    for (const c of body.codes) results[c] = { code: c, feasible: true };
    return { ok: true, results };
  };
  api.setExpanded("major_foundation");
  await api.triggerRoadmapBlockSatCheck({ category: "major_foundation", courses }, false);
  assert.strictEqual(
    collapseBatches.length,
    1,
    `Expected run to abort after batch 1 on panel collapse, got ${collapseBatches.length}`
  );
  // Re-expanding resumes only remaining 11 uncached courses (8 + 3)
  sandbox.apiPost = async (url, body) => {
    collapseBatches.push([...body.codes]);
    const results = {};
    for (const c of body.codes) results[c] = { code: c, feasible: true };
    return { ok: true, results };
  };
  api.setExpanded("major_foundation");
  await api.triggerRoadmapBlockSatCheck({ category: "major_foundation", courses }, false);
  assert.deepStrictEqual(
    collapseBatches.map((b) => b.length),
    [8, 8, 3],
    `Expected resume to fetch remaining [8, 3] without re-fetching first 8, got ${JSON.stringify(collapseBatches)}`
  );

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    assert _run_node(script, {"filePath": str(JS_DIR / "13_roadmap_and_diff.js")})["ok"] is True


# =============================================================================
# 5. Real Node Unit Tests: 15_mybk_monitor.js, 16_seat_radar.js & sfx.js
# =============================================================================


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_node_15_monitor_16_radar_and_sfx() -> None:
    """Execute real 15_mybk_monitor.js, 16_seat_radar.js, and sfx.js code paths in Node VM."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));

// --- A. 15_mybk_monitor.js ---
{
  const src = fs.readFileSync(payload.monitorPath, "utf8");
  const head = src.slice(0, src.indexOf("function renderMonitorSparkline("));
  const tail = src.slice(src.indexOf("function ensureMybkMonitorStreamRunning()"));
  let startedStream = 0;
  let renderedWebhook = 0;
  let scheduledPoll = 0;
  const dom = { inpMonitorWebhookUrl: { value: "https://discord.com/api/webhooks/123/abc" } };
  const ctx = vm.createContext({
    Date,
    Number,
    String,
    Boolean,
    Math,
    $: (id) => dom[id] || null,
    localStorage: { _m: new Map(), getItem(k) { return this._m.get(k) ?? null; }, setItem(k, v) { this._m.set(k, v); } },
    startMybkMonitorStream: () => { startedStream += 1; },
    renderMonitorWebhookUi: () => { renderedWebhook += 1; },
    scheduleMonitorFallbackPoll: () => { scheduledPoll += 1; },
  });
  vm.runInContext(
    head +
      "\n" +
      tail +
      "\nglobalThis.__mon = { DISCORD_WEBHOOK_CLIENT_RE, monitorState, formatMonitorLatency, formatPeakStartShort, getMonitorStatusMeta, ensureMybkMonitorStreamRunning, resetMonitorWebhookState, syncMonitorOnVisibilityResume };",
    ctx
  );
  const mon = ctx.__mon;
  assert.strictEqual(mon.formatMonitorLatency(245.4), "245ms");
  assert.strictEqual(mon.formatMonitorLatency(1500), "1.5s");
  assert.strictEqual(mon.formatMonitorLatency(0), "--");
  assert.strictEqual(mon.formatPeakStartShort("2026-08-10T09:00:00+07:00"), "09:00 10/08");
  assert.strictEqual(mon.getMonitorStatusMeta("UP", 120).tone, "is-up");
  assert.strictEqual(mon.getMonitorStatusMeta("SLOW", 2500).tone, "is-slow");
  assert.strictEqual(mon.getMonitorStatusMeta("DKMH_OK_SSO_DOWN", 300).tone, "is-partial");
  assert.strictEqual(mon.getMonitorStatusMeta("DOWN", 0).tone, "is-down");
  assert.strictEqual(mon.getMonitorStatusMeta("CHALLENGE", 0).tone, "is-challenge");
  assert.strictEqual(mon.getMonitorStatusMeta("", 0).tone, "is-pending");
  assert.strictEqual(mon.DISCORD_WEBHOOK_CLIENT_RE.test("https://discord.com/api/webhooks/123456789/abc_DEF-123"), true);
  assert.strictEqual(mon.DISCORD_WEBHOOK_CLIENT_RE.test("https://evil.example/api/webhooks/1/x"), false);

  mon.ensureMybkMonitorStreamRunning();
  assert.strictEqual(startedStream, 1);
  mon.monitorState.configured = true;
  mon.monitorState.webhook.configured = true;
  mon.resetMonitorWebhookState();
  assert.strictEqual(mon.monitorState.webhook.configured, false);
  assert.strictEqual(dom.inpMonitorWebhookUrl.value, "");
  assert.strictEqual(renderedWebhook, 1);
  mon.monitorState.pollTimer = 99;
  mon.monitorState.pollInFlight = false;
  mon.monitorState.eventSource = null;
  mon.syncMonitorOnVisibilityResume();
  assert.strictEqual(scheduledPoll, 1);
}

// --- B. 16_seat_radar.js ---
{
  const p00 = fs.readFileSync(payload.primitivesPath, "utf8");
  const src = fs.readFileSync(payload.radarPath, "utf8");
  const head = src.slice(0, src.indexOf("function renderRadarUi()"));
  const tail = src.slice(src.indexOf("function refreshRadarAfterSolveIfActive()"));
  let refreshed = 0;
  let closedEs = 0;
  let clearedTimers = 0;
  const dom = { radarModal: { hidden: true } };
  const storage = new Map();
  const ctx = vm.createContext({
    Date,
    Number,
    String,
    Boolean,
    Math,
    Set,
    Map,
    Array,
    Object,
    JSON,
    clearTimeout: () => { clearedTimers += 1; },
    clearInterval: () => { clearedTimers += 1; },
    $: (id) => dom[id] || null,
    escapeHtml: (s) => String(s ?? ""),
    localStorage: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
    },
    state: { hasWorkspace: true },
    refreshRadarState: () => { refreshed += 1; },
  });
  vm.runInContext(
    p00 +
      "\n" +
      head +
      "\n" +
      tail +
      "\nglobalThis.__rad = { radarState, loadRadarPrefs, saveRadarPrefs, formatDurationCompact, formatSourceLabel, renderLiveSectionRows, refreshRadarAfterSolveIfActive, resumeRadarOnVisibility, teardownRadarOnUnload };",
    ctx
  );
  const rad = ctx.__rad;
  const eqJson = (a, b) => assert.strictEqual(JSON.stringify(a), JSON.stringify(b));
  eqJson(rad.loadRadarPrefs(), { maxDuration: 30, interval: 35 });
  rad.saveRadarPrefs(60, 45);
  eqJson(rad.loadRadarPrefs(), { maxDuration: 60, interval: 45 });
  assert.strictEqual(rad.formatDurationCompact(45), "45s");
  assert.strictEqual(rad.formatDurationCompact(125), "2p 5s");
  assert.strictEqual(rad.formatDurationCompact(3660), "1g 1p");
  assert.strictEqual(rad.formatSourceLabel("personal"), "Phiên của bạn");

  // Canonical group matching via 00_schedule_primitives.sectionMatchesGroup
  const liveInfo = {
    sections: [
      { group: "L01_L01", registered: 48, capacity: 50, remaining: 2, is_full: false, is_tight: true, fits_schedule: true },
      { group: "L010", registered: 50, capacity: 50, remaining: 0, is_full: true, is_tight: false, fits_schedule: false },
      { group: "L02_L02", registered: 30, capacity: 50, remaining: 20, is_full: false, is_tight: false, fits_schedule: true },
    ],
  };
  const html = rad.renderLiveSectionRows("CO2039", liveInfo, "L01");
  assert(html.includes("L01_L01"), "Should match canonical self-subgroup L01_L01");
  assert(!html.includes("L010"), "Must NOT match prefix collision L010");
  assert(!html.includes("L02_L02"), "Must NOT show unrelated group L02_L02");

  // refreshRadarAfterSolveIfActive gates cleanly without external radarState reference
  rad.refreshRadarAfterSolveIfActive();
  assert.strictEqual(refreshed, 0);
  rad.radarState.data = { smart_config: { enabled: true } };
  rad.refreshRadarAfterSolveIfActive();
  assert.strictEqual(refreshed, 1);

  rad.radarState.esReconnectTimer = 1;
  rad.radarState.tickerTimer = 2;
  rad.radarState.es = { close: () => { closedEs += 1; } };
  rad.teardownRadarOnUnload();
  assert.strictEqual(closedEs, 1);
  assert.strictEqual(clearedTimers, 2);
}

// --- C. sfx.js ---
{
  const sfxSrc = fs.readFileSync(payload.sfxPath, "utf8");
  const storage = new Map();
  let storageReads = 0;
  let oscStarts = 0;
  let reducedMotion = false;
  let nowMs = 1000;

  class MockAudioContext {
    constructor() {
      this.state = "running";
      this.currentTime = 1.0;
      this.sampleRate = 44100;
      this.destination = {};
    }
    createGain() {
      return {
        gain: {
          value: 1,
          setValueAtTime() {},
          exponentialRampToValueAtTime() {},
          linearRampToValueAtTime() {},
        },
        connect() {},
      };
    }
    createOscillator() {
      return {
        type: "sine",
        frequency: {
          value: 440,
          setValueAtTime() {},
          exponentialRampToValueAtTime() {},
          linearRampToValueAtTime() {},
        },
        detune: {
          value: 0,
          setValueAtTime() {},
          exponentialRampToValueAtTime() {},
          linearRampToValueAtTime() {},
        },
        connect() {},
        start() { oscStarts += 1; },
        stop() {},
      };
    }
    createBiquadFilter() {
      return {
        type: "bandpass",
        frequency: { value: 1000, setValueAtTime() {}, exponentialRampToValueAtTime() {}, linearRampToValueAtTime() {} },
        Q: { value: 1, setValueAtTime() {}, exponentialRampToValueAtTime() {}, linearRampToValueAtTime() {} },
        connect() {},
      };
    }
    createBuffer(ch, len) {
      return { getChannelData: () => new Float32Array(len) };
    }
    createBufferSource() {
      return { buffer: null, connect() {}, start() {}, stop() {} };
    }
    resume() { return Promise.resolve(); }
  }

  const win = {
    AudioContext: MockAudioContext,
    matchMedia: () => ({ matches: reducedMotion }),
    addEventListener: () => {},
  };
  const ctx = vm.createContext({
    window: win,
    document: { addEventListener: () => {} },
    localStorage: {
      getItem: (k) => { storageReads += 1; return storage.has(k) ? storage.get(k) : null; },
      setItem: (k, v) => storage.set(k, String(v)),
    },
    WeakMap,
    Float32Array,
    Math,
    Number,
    String,
    Boolean,
    Object,
    Promise,
    performance: { now: () => nowMs },
    Date: { now: () => nowMs },
    setTimeout,
  });
  vm.runInContext(sfxSrc, ctx);
  const sfx = win.BKPlanSFX;
  assert(sfx && typeof sfx.playTap === "function");

  // Volume clamp & persistence
  assert.strictEqual(sfx.setVolume(1.75), 1);
  assert.strictEqual(sfx.setVolume(-0.2), 0);
  assert.strictEqual(sfx.setVolume(0.65), 0.65);
  assert.strictEqual(sfx.getVolume(), 0.65);

  // Caching avoids repeated sync localStorage reads on rapid calls
  const readsBefore = storageReads;
  sfx.isMuted();
  sfx.isMuted();
  sfx.getVolume();
  sfx.getVolume();
  assert(storageReads - readsBefore <= 2, `Expected cached storage reads, got ${storageReads - readsBefore}`);

  // Play sound + debounce + mute
  sfx.setMuted(false);
  sfx.playTap();
  const afterFirstTap = oscStarts;
  assert(afterFirstTap >= 1, "playTap should trigger oscillator");
  sfx.playTap(); // within 90ms debounce -> suppressed
  assert.strictEqual(oscStarts, afterFirstTap, "Debounced playTap should not re-trigger");
  nowMs += 500;
  sfx.playToggle(true);
  sfx.playPop("in");
  nowMs += 500;
  sfx.playSuccess();
  nowMs += 500;
  sfx.playError();
  assert(oscStarts > afterFirstTap);

  const beforeMuted = oscStarts;
  sfx.setMuted(true);
  nowMs += 500;
  sfx.playTap();
  assert.strictEqual(oscStarts, beforeMuted, "Muted sfx must not play");
}

console.log(JSON.stringify({ ok: true }));
"""
    res = _run_node(
        script,
        {
            "primitivesPath": str(JS_DIR / "00_schedule_primitives.js"),
            "monitorPath": str(JS_DIR / "15_mybk_monitor.js"),
            "radarPath": str(JS_DIR / "16_seat_radar.js"),
            "sfxPath": str(SFX_JS),
        },
    )
    assert res["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_node_12_share_custom_block_weeks_roundtrip() -> None:
    """Verify week-aware custom blocks survive Share encode/decode and dedup by weeks cleanly."""
    script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const p00 = fs.readFileSync(payload.primitivesPath, "utf8");
const s11 = fs.readFileSync(payload.customSlotsPath, "utf8");
const s12 = fs.readFileSync(payload.sharePath, "utf8");

const slice11 = s11.slice(0, s11.indexOf("function loadCustomBlocks()"));
const slice12A = s12.slice(0, s12.indexOf("function buildFriendMatchSlotLookup("));
const slice12B = s12.slice(
  s12.indexOf("function mergeDecodedBlocksOptIn("),
  s12.indexOf("function slotsOverlapRanges(")
);

const sandbox = {
  TextEncoder,
  TextDecoder,
  Uint8Array,
  Set,
  Map,
  Array,
  Object,
  JSON,
  Promise,
  Math,
  Date,
  btoa: (s) => Buffer.from(s, "binary").toString("base64"),
  atob: (s) => Buffer.from(s, "base64").toString("binary"),
  $: (id) => (id === "shareImportBlocks" ? { checked: true } : null),
  saveCustomBlocks: () => {},
  state: {
    activeTerm: "HK262",
    workspaceMeta: { term: "HK262", dot_dk_name: "HK262_D2" },
    customBlocks: [
      { id: "b1", title: "Lab riêng", code: "", day: 4, start_period: 2, end_period: 4, weeks: [1, 3, 5], room: "H6", color: "violet", kind: "custom", avoid_conflict: true },
      { id: "b2", title: "Lab riêng", code: "", day: 4, start_period: 2, end_period: 4, weeks: [2, 4, 6], room: "H6", color: "violet", kind: "custom", avoid_conflict: true },
      { id: "b3", title: "Mọi tuần", code: "", day: 2, start_period: 8, end_period: 9, weeks: [], room: "", color: "slate", kind: "busy", avoid_conflict: true },
    ],
  },
};
const ctx = vm.createContext(sandbox);
vm.runInContext(
  p00 + "\n" + slice11 + "\n" + slice12A + "\n" + slice12B +
    "\nglobalThis.__api = { encodeShareScheduleCode, decodeShareScheduleCode, mergeDecodedBlocksOptIn };",
  ctx
);
const api = ctx.__api;

(async () => {
  const plan = { rank: 1, total_credits: 0, day_schedule: {}, steps: [] };
  const enc = await api.encodeShareScheduleCode(plan, { includeCustom: true, includeBusy: true });
  const dec = await api.decodeShareScheduleCode(enc.code);
  assert.strictEqual(dec.blocks.length, 3);
  assert.strictEqual(JSON.stringify(dec.blocks[0].weeks), JSON.stringify([1, 3, 5]));
  assert.strictEqual(JSON.stringify(dec.blocks[1].weeks), JSON.stringify([2, 4, 6]));
  assert.strictEqual(JSON.stringify(dec.blocks[2].weeks), JSON.stringify([]));

  // Merge into empty customBlocks -> BOTH odd-week and even-week blocks with identical title/day/period are preserved!
  sandbox.state.customBlocks = [];
  const added = api.mergeDecodedBlocksOptIn(dec);
  assert.strictEqual(added, 3, "Odd-week and even-week blocks must not collide in dedup key");
  assert.strictEqual(sandbox.state.customBlocks.length, 3);
  assert.strictEqual(JSON.stringify(sandbox.state.customBlocks[0].weeks), JSON.stringify([1, 3, 5]));
  assert.strictEqual(JSON.stringify(sandbox.state.customBlocks[1].weeks), JSON.stringify([2, 4, 6]));

  // Re-merging exact same decoded payload adds 0 duplicates
  assert.strictEqual(api.mergeDecodedBlocksOptIn(dec), 0);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    res = _run_node(
        script,
        {
            "primitivesPath": str(JS_DIR / "00_schedule_primitives.js"),
            "customSlotsPath": str(JS_DIR / "11_custom_slots.js"),
            "sharePath": str(JS_DIR / "12_share_and_friend_match.js"),
        },
    )
    assert res["ok"] is True


# =============================================================================
# 6. Backend Week-Aware CustomBusySlot, Calendar Export & Roadmap SAT Cap
# =============================================================================


def test_backend_week_aware_custom_busy_slots_solver_variants_and_calendar() -> None:
    """Verify week-aware CustomBusySlot across multi-faculty courses, variants, calendar, and DTO validation."""
    # Validation: backwards-compatible empty weeks, explicit weeks, weeks_raw, and invalid inputs
    b_all = CustomBusySlot(day=2, start_period=2, end_period=4)
    assert b_all.weeks == ()
    b_even = CustomBusySlot(day=2, start_period=2, end_period=4, weeks=[6, 2, 4, 2])
    assert b_even.weeks == (2, 4, 6)
    b_raw = CustomBusySlot(day=2, start_period=2, end_period=4, weeks_raw="35-38, 1")
    assert b_raw.weeks == (1, 35, 36, 37, 38)

    with pytest.raises(ValidationError):
        CustomBusySlot(day=2, start_period=2, end_period=4, weeks=[0, 2])
    with pytest.raises(ValidationError):
        CustomBusySlot(day=2, start_period=2, end_period=4, weeks=[54])
    with pytest.raises(ValidationError):
        CustomBusySlot(day=2, start_period=2, end_period=4, weeks=[True])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        CustomBusySlot(day=2, start_period=2, end_period=4, weeks=[1.9])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        CustomCalendarBlock(id="bad", title="Bad", day=2, start_period=2, end_period=4, weeks=[1.9])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        CustomCalendarBlock(id="bad2", title="Bad2", day=2, start_period=2, end_period=4, weeks=123)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        CustomBusySlot(day=2, start_period=2, end_period=4, weeks_raw="not-weeks")
    assert parse_week_mask("53-02") == (1, 2, 53)

    # Multi-faculty sections: ME (Mechanical odd/even Labs), CH (Chemical all-weeks), CO200B (CNTN D.3)
    sec_me_odd = WorkspaceSection(
        code="ME2011",
        group="L01_L01",
        registered=15,
        capacity=50,
        slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-201", campus="CS2", weeks=(1, 3, 5)),),
    )
    sec_me_even = WorkspaceSection(
        code="ME2011",
        group="L01_L02",
        registered=15,
        capacity=50,
        slots=(WorkspaceSlot(day=4, start=2, end=4, room="H6-201", campus="CS2", weeks=(2, 4, 6)),),
    )
    sec_ch_all = WorkspaceSection(
        code="CH1003",
        group="L01",
        registered=10,
        capacity=50,
        slots=(WorkspaceSlot(day=4, start=2, end=4, room="B4-201", campus="CS1", weeks=()),),
    )

    even_busy = (CustomBusySlot(day=4, start_period=2, end_period=4, weeks=(2, 4, 6)),)
    assert section_hits_busy_slots(sec_me_odd, even_busy) is False
    assert section_hits_busy_slots(sec_me_even, even_busy) is True
    assert section_hits_busy_slots(sec_ch_all, even_busy) is True

    # Full CP-SAT solve + variant enumeration with even-week busy block picks odd Lab ME2011 (L01_L01),
    # rejects even Lab L01_L02, and allows all-weeks busy block to block both!
    ws = WorkspaceData(
        term="HK262",
        dot_dk_name="HK262_D2",
        courses=(
            WorkspaceCourse(code="ME2011", name="Thí nghiệm Cơ khí", credits=3, groups=("A",)),
            WorkspaceCourse(code="EE2003", name="Mạch điện", credits=3, groups=("A",)),
            WorkspaceCourse(code="CH1003", name="Hóa đại cương", credits=3, groups=("A",)),
        ),
        sections=(
            sec_me_odd,
            sec_me_even,
            WorkspaceSection(
                code="EE2003",
                group="L01",
                registered=10,
                capacity=50,
                slots=(
                    WorkspaceSlot(
                        day=2, start=2, end=4, room="B1-201", campus="CS1", weeks=(1, 2, 3, 4, 5, 6)
                    ),
                ),
            ),
            sec_ch_all,
        ),
    )

    flt_even_busy = InteractiveFilter(
        allowed_prefixes=("L",),
        min_credits=6,
        max_credits=12,
        pinned_codes=("ME2011", "EE2003"),
        custom_busy_slots=even_busy,
    )
    res_even = solve_interactive(ws, flt_even_busy)
    assert res_even["clusters"], (
        "Odd-week ME2011 Lab must remain feasible with even-week busy block"
    )
    top_steps = {st["code"]: st for st in res_even["clusters"][0]["steps"]}
    assert top_steps["ME2011"]["to_group"] == "L01_L01"
    assert "CH1003" not in top_steps, "All-weeks CH1003 overlaps even-week busy block"

    variants = enumerate_cluster_variants(ws, flt_even_busy, res_even["clusters"][0])
    assert len(variants) == 1
    assert any(st["to_group"] == "L01_L01" for st in variants[0]["steps"])

    # Backwards compatibility: busy block with empty weeks=() blocks odd-week Lab too
    flt_all_busy = flt_even_busy.model_copy(
        update={"custom_busy_slots": (CustomBusySlot(day=4, start_period=2, end_period=4),)}
    )
    res_all = solve_interactive(ws, flt_all_busy)
    assert res_all["clusters"] == []

    # Calendar export with week-aware CustomCalendarBlock emits EXDATE for alternating weeks
    blk_even = CustomCalendarBlock(
        id="cb_even",
        title="Làm thêm tuần chẵn",
        day=4,
        start_period=2,
        end_period=4,
        weeks=[2, 4, 6],
        kind="busy",
    )
    preview = build_calendar_export_bundle(
        rows=(),
        semester=262,
        custom_blocks=[blk_even.model_dump()],
    )
    custom_evs = [ev for ev in preview["events"] if ev.get("is_custom_block")]
    assert len(custom_evs) == 1
    assert custom_evs[0]["weeks_count"] == 3
    assert custom_evs[0]["has_exdate"] is True
    assert custom_evs[0]["exdate_count"] == 2
    assert any(r.startswith("EXDATE;") for r in custom_evs[0]["recurrence"])
    assert "Tuần áp dụng (3 tuần): 2, 4, 6" in custom_evs[0]["description"]

    # Raw dict custom block with empty weeks=[] + weeks_raw="6, 2, 4" still uses weeks_raw and sorts canonically
    preview_raw = build_calendar_export_bundle(
        rows=(),
        semester=262,
        custom_blocks=[
            {
                "id": "cb_raw",
                "title": "Lab cách tuần",
                "day": 5,
                "start_period": 2,
                "end_period": 4,
                "weeks": [],
                "weeks_raw": "6, 2, 4",
                "kind": "busy",
            }
        ],
    )
    raw_evs = [ev for ev in preview_raw["events"] if ev.get("is_custom_block")]
    assert len(raw_evs) == 1
    assert raw_evs[0]["weeks_count"] == 3
    assert raw_evs[0]["has_exdate"] is True
    assert raw_evs[0]["exdate_count"] == 2
    assert "Tuần áp dụng (3 tuần): 2, 4, 6" in raw_evs[0]["description"]

    # HK1 cross-year custom block (weeks 48, 50, 52, 2) spans into Jan next year with EXDATEs
    preview_hk1 = build_calendar_export_bundle(
        rows=(),
        semester=261,
        custom_blocks=[
            {
                "id": "cb_hk1",
                "title": "Trực nhóm HK1",
                "day": 4,
                "start_period": 2,
                "end_period": 4,
                "weeks": [48, 50, 52, 2],
                "kind": "busy",
            }
        ],
    )
    hk1_evs = [ev for ev in preview_hk1["events"] if ev.get("is_custom_block")]
    assert len(hk1_evs) == 1
    assert hk1_evs[0]["weeks_count"] == 4
    assert hk1_evs[0]["start_iso"].startswith("2026-11-")
    assert hk1_evs[0]["has_exdate"] is True
    assert any("202701" in r for r in hk1_evs[0]["recurrence"])

    # RoadmapCheckSatRequest no longer truncates silently at 8 codes
    req_12 = RoadmapCheckSatRequest.model_validate(
        {"codes": [f"CO30{i:02d}" for i in range(1, 13)]}
    )
    assert len(req_12.codes) == 12


# =============================================================================
# 7. Playwright E2E QA for W4.4 Behaviors
# =============================================================================


def test_playwright_w44_week_busy_blocks_roadmap_batches_and_gcal_reuse(tmp_path: Path) -> None:
    """Real browser E2E verifying boot readiness, week-aware busy blocks, moved listeners, batched SAT, and GCal reuse."""
    playwright_sync = pytest.importorskip("playwright.sync_api")
    from hcmut_planner.catalog.demo import build_demo_workspace_for_program

    server, state = create_server(host="127.0.0.1", port=0, root_dir=tmp_path, cloud_mode=False)
    ws = build_demo_workspace_for_program("cse__khoa_hoc_may_tinh__2024", target_semester=5)
    state.load_workspace(ws, save_cache=False)
    port = server.server_address[1]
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
                pytest.skip("No Chromium/Edge browser available for Playwright E2E")

            context = browser.new_context(viewport={"width": 1366, "height": 768})
            page = context.new_page()
            console_errors: list[str] = []
            page_errors: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )

            # Capture /api/solve requests & intercept /api/roadmap/check-sat + Google Calendar API
            solve_payloads: list[dict[str, Any]] = []
            sat_batches: list[list[str]] = []
            gcal_create_count = 0
            gcal_created_summary = "TKB HK262 — BK Plan"
            gcal_remote_events: dict[str, dict[str, Any]] = {}
            deleted_events: list[str] = []
            gcal_next_ev = 1

            def _enrich_demo_payload(data: dict[str, Any]) -> dict[str, Any]:
                data["google_client_id"] = "test-w44-client.apps.googleusercontent.com"
                blocks = (data.get("result") or {}).get("curriculum_health", {}).get("blocks") or []
                if blocks:
                    extra_courses = [
                        {
                            "code": f"CO39{i:02d}",
                            "name": f"Học phần kiểm thử SAT #{i}",
                            "credits": 3,
                            "status": "eligible",
                            "has_open_sections": True,
                            "unlocks_count": 0,
                        }
                        for i in range(1, 12)
                    ]
                    blocks[0]["courses"] = extra_courses
                return data

            def _handle_workspace_load(route: Any) -> None:
                resp = route.fetch()
                data = _enrich_demo_payload(resp.json())
                route.fulfill(
                    status=resp.status,
                    content_type="application/json",
                    body=json.dumps(data),
                )

            def _handle_solve(route: Any) -> None:
                with contextlib.suppress(json.JSONDecodeError, TypeError):
                    solve_payloads.append(json.loads(route.request.post_data or "{}"))
                resp = route.fetch()
                data = _enrich_demo_payload(resp.json())
                route.fulfill(
                    status=resp.status,
                    content_type="application/json",
                    body=json.dumps(data),
                )

            def _handle_sat(route: Any) -> None:
                body = json.loads(route.request.post_data or "{}")
                codes = list(body.get("codes") or [])
                sat_batches.append(codes)
                results = {
                    c: {
                        "code": c,
                        "feasible": True,
                        "needs_cap_raise": False,
                        "group": "L01",
                        "schedule": "T2 P2-4",
                    }
                    for c in codes
                }
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({"ok": True, "results": results}),
                )

            def _handle_gcal(route: Any) -> None:
                nonlocal gcal_create_count, gcal_created_summary, gcal_next_ev
                url = route.request.url
                method = route.request.method.upper()
                cors_headers = {
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, If-Match",
                    "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                }
                if method == "OPTIONS":
                    route.fulfill(status=204, headers=cors_headers, body="")
                    return
                if method == "GET" and url.endswith("/users/me/calendarList/cal_w44_1"):
                    route.fulfill(
                        status=200 if gcal_create_count > 0 else 404,
                        headers=cors_headers,
                        content_type="application/json",
                        body=json.dumps(
                            {
                                "id": "cal_w44_1",
                                "summary": gcal_created_summary,
                                "primary": False,
                                "deleted": False,
                                "accessRole": "owner",
                            }
                            if gcal_create_count > 0
                            else {"error": {"message": "Not found"}}
                        ),
                    )
                    return
                if method == "GET" and "/users/me/calendarList" in url:
                    items = (
                        [
                            {
                                "id": "cal_w44_1",
                                "summary": gcal_created_summary,
                                "primary": False,
                                "deleted": False,
                                "accessRole": "owner",
                            }
                        ]
                        if gcal_create_count > 0
                        else [
                            {"id": name, "summary": gcal_created_summary, "accessRole": "owner"}
                            for name in ("personal-a", "personal-b")
                        ]
                    )
                    route.fulfill(
                        status=200,
                        headers=cors_headers,
                        content_type="application/json",
                        body=json.dumps({"items": items}),
                    )
                    return
                if method == "POST" and url.endswith("/calendars"):
                    gcal_create_count += 1
                    with contextlib.suppress(json.JSONDecodeError, TypeError):
                        req_body = json.loads(route.request.post_data or "{}")
                        if req_body.get("summary"):
                            gcal_created_summary = str(req_body["summary"])
                    route.fulfill(
                        status=200,
                        headers=cors_headers,
                        content_type="application/json",
                        body=json.dumps({"id": f"cal_w44_{gcal_create_count}"}),
                    )
                    return
                if method == "GET" and "/events?" in url:
                    items = [
                        {"id": eid, "status": "confirmed", **ev}
                        for eid, ev in gcal_remote_events.items()
                    ]
                    route.fulfill(
                        status=200,
                        headers=cors_headers,
                        content_type="application/json",
                        body=json.dumps({"items": items}),
                    )
                    return
                if method == "POST" and url.endswith("/events"):
                    eid = f"ev_{gcal_next_ev}"
                    gcal_next_ev += 1
                    gcal_remote_events[eid] = json.loads(route.request.post_data or "{}")
                    route.fulfill(
                        status=200,
                        headers=cors_headers,
                        content_type="application/json",
                        body=json.dumps({"id": eid}),
                    )
                    return
                if method == "DELETE" and "/events/" in url:
                    eid = url.rsplit("/", 1)[-1]
                    deleted_events.append(eid)
                    gcal_remote_events.pop(eid, None)
                    route.fulfill(status=204, headers=cors_headers, body="")
                    return
                route.fulfill(
                    status=200,
                    headers=cors_headers,
                    content_type="application/json",
                    body="{}",
                )

            page.route("**/api/state", _handle_workspace_load)
            page.route("**/api/workspace/load", _handle_workspace_load)
            page.route("**/api/solve", _handle_solve)
            page.route("**/api/roadmap/check-sat", _handle_sat)
            page.route("https://www.googleapis.com/calendar/v3/**", _handle_gcal)
            gsi_mock_js = """
window.google = {
  accounts: {
    oauth2: {
      initTokenClient: ({ callback }) => ({
        requestAccessToken: () => callback({ access_token: "pw_tok_123" }),
      }),
    },
  },
};
"""
            page.route(
                "https://accounts.google.com/gsi/client*",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/javascript",
                    body=gsi_mock_js,
                ),
            )

            page.goto(base_url, wait_until="domcontentloaded")
            page.wait_for_function("() => window.__BKPLAN_APP_READY__ === true", timeout=10_000)
            page.wait_for_selector("#viewCalendar:not([hidden])", timeout=15_000)
            page.wait_for_selector(".slot-block", timeout=15_000)

            # 1. Week-aware custom busy block creation + persistence + /api/solve parity
            solve_payloads.clear()
            page.click("#btnAddCustomBlock")
            page.wait_for_selector("#customBlockModal:not([hidden])", timeout=5_000)
            page.fill("#cbTitle", "Làm thêm tuần chẵn")
            page.click('#cbWeekPresets [data-cb-week-preset="even"]')
            preset_val = page.input_value("#cbWeeksInput")
            assert preset_val.strip() != "", "Even-week preset should populate #cbWeeksInput"
            page.fill("#cbWeeksInput", "tuan 2")
            hint_err_cls = page.get_attribute("#cbWeeksHint", "class") or ""
            assert "is-err" in hint_err_cls, "Invalid weeks input must show .is-err styling"
            page.fill("#cbWeeksInput", "2,4,6,8")
            hint_txt = page.text_content("#cbWeeksHint") or ""
            assert "4 tuần" in hint_txt
            assert "is-err" not in (page.get_attribute("#cbWeeksHint", "class") or "")

            page.click("#btnCbSave")
            page.wait_for_selector("#customBlockModal[hidden]", state="attached", timeout=5_000)
            page.wait_for_function(
                "() => (JSON.parse(localStorage.getItem('bkplan_custom_blocks_v1') || '[]')).some(b => Array.isArray(b.weeks) && b.weeks.join(',') === '2,4,6,8')",
                timeout=8_000,
            )
            page.wait_for_function(
                "() => !document.querySelector('#solvingPill') || document.querySelector('#solvingPill').hidden",
                timeout=10_000,
            )
            assert any(
                any(
                    slot.get("weeks") == [2, 4, 6, 8]
                    for slot in (pl.get("custom_busy_slots") or [])
                )
                for pl in solve_payloads
            ), f"Expected weeks=[2,4,6,8] in /api/solve payload, got {solve_payloads}"

            # 2. Moved listeners: Steps sort (05), GPA Studio (06), Compare Plans (13)
            page.click("#btnTabSteps")
            page.wait_for_selector("#viewSteps:not([hidden])", timeout=5_000)
            page.click('#stepsSortSwitch [data-steps-sort="default"]')
            assert (
                page.get_attribute('#stepsSortSwitch [data-steps-sort="default"]', "aria-selected")
                == "true"
            )

            page.click("#btnTabGpa")
            page.wait_for_selector("#viewGpa:not([hidden])", timeout=5_000)
            page.click('#gpaTargetPresets [data-gpa-target="3.60"]')
            assert page.input_value("#inpGpaTargetCum") == "3.60"

            page.click("#btnModePlanner")
            page.wait_for_selector("#viewCalendar:not([hidden])", timeout=5_000)
            if page.locator("#btnComparePlans").is_visible():
                page.click("#btnComparePlans")
                page.wait_for_selector("#comparePlansModal:not([hidden])", timeout=5_000)
                page.click("#btnCloseCompareModal")
                page.wait_for_selector(
                    "#comparePlansModal[hidden]", state="attached", timeout=5_000
                )

            # 3. Roadmap batched SAT check (11 eligible courses -> 2 batches of 8 + 3, all 11 SAT OK)
            sat_batches.clear()
            page.click("#btnTabRoadmap")
            page.wait_for_selector("#viewRoadmap:not([hidden])", timeout=5_000)
            page.locator("#roadmapBlocksGrid [data-roadmap-block]").first.click()
            page.wait_for_selector("#rmBlockDetailPanel", timeout=5_000)
            page.wait_for_function(
                "() => document.querySelectorAll('#rmBlockDetailPanel .rm-sat-pill.pill-emerald').length === 11",
                timeout=10_000,
            )
            assert [len(b) for b in sat_batches] == [8, 3], f"Expected [8, 3], got {sat_batches}"

            # 4. BKalendar repeat Google Calendar API push reuses existing secondary calendar (0 duplicates)
            page.click("#btnTabBkalendar")
            page.wait_for_selector("#viewBkalendar:not([hidden])", timeout=5_000)
            page.click('#calSourceTabs [data-cal-source="plan"]')
            page.wait_for_function(
                "() => { const s = document.querySelector('#calPreviewSummary'); return s && s.textContent && s.textContent.includes('buổi'); }",
                timeout=10_000,
            )
            page.click("#btnPushGcalApi")
            page.wait_for_function(
                "() => { const el = document.querySelector('#calGapiStatus'); return el && !el.hidden && (el.classList.contains('is-done') || el.classList.contains('is-error')); }",
                timeout=15_000,
            )
            first_status_cls = page.get_attribute("#calGapiStatus", "class") or ""
            first_status_txt = page.text_content("#calGapiStatus") or ""
            assert "is-done" in first_status_cls, (
                f"First GCal push failed: class={first_status_cls!r} text={first_status_txt!r}"
            )
            assert gcal_create_count == 1
            previous = set(gcal_remote_events)
            assert previous
            tags = next(iter(gcal_remote_events.values()))["extendedProperties"]["private"]
            gcal_remote_events.update(
                {
                    "personal": {"summary": "Private"},
                    "other-term": {
                        "extendedProperties": {"private": {**tags, "bkplanKey": "HK251"}}
                    },
                    "legacy": {"extendedProperties": {"private": {"bkplanManaged": "1"}}},
                }
            )
            page.click("#btnPushGcalApi")
            page.wait_for_function(
                "() => { const el = document.querySelector('#calGapiStatus'); return el && !el.hidden && (el.textContent.includes('không tạo lịch trùng') || el.classList.contains('is-error')); }",
                timeout=15_000,
            )
            second_status_cls = page.get_attribute("#calGapiStatus", "class") or ""
            second_status_txt = page.text_content("#calGapiStatus") or ""
            assert "is-done" in second_status_cls and "không tạo lịch trùng" in second_status_txt, (
                f"Second GCal push unexpected status: class={second_status_cls!r} text={second_status_txt!r}"
            )
            assert gcal_create_count == 1, "Second GCal push must reuse existing secondary calendar"
            assert sorted(deleted_events) == sorted(previous)
            assert {"personal", "other-term", "legacy"} <= gcal_remote_events.keys()

            # 5. Mobile 390x844 viewport check for #customBlockModal (#cbWeekPresets / #cbWeeksInput / #cbWeeksHint)
            page.click("#btnModePlanner")
            page.wait_for_selector("#viewCalendar:not([hidden])", timeout=5_000)
            page.set_viewport_size({"width": 390, "height": 844})
            page.evaluate("() => document.getElementById('btnAddCustomBlock')?.click()")
            page.wait_for_selector("#customBlockModal:not([hidden])", timeout=5_000)
            mob_metrics = page.evaluate(
                """() => {
                  const modal = document.querySelector('#customBlockModal .modal-card');
                  const hint = document.getElementById('cbWeeksHint');
                  const presets = document.getElementById('cbWeekPresets');
                  const input = document.getElementById('cbWeeksInput');
                  const hintCs = hint ? getComputedStyle(hint) : null;
                  const btnCs = presets?.querySelector('button') ? getComputedStyle(presets.querySelector('button')) : null;
                  return {
                    docOverflow: document.documentElement.scrollWidth - window.innerWidth,
                    modalRight: modal ? modal.getBoundingClientRect().right : 0,
                    inputRight: input ? input.getBoundingClientRect().right : 0,
                    hintTop: hint ? hint.getBoundingClientRect().top : 0,
                    inputBottom: input ? input.getBoundingClientRect().bottom : 0,
                    hintFs: hintCs ? parseFloat(hintCs.fontSize) : 0,
                    btnFs: btnCs ? parseFloat(btnCs.fontSize) : 0,
                  };
                }"""
            )
            assert mob_metrics["docOverflow"] <= 1, f"Mobile horizontal overflow: {mob_metrics}"
            assert mob_metrics["inputRight"] <= mob_metrics["modalRight"] + 1
            assert mob_metrics["hintTop"] >= mob_metrics["inputBottom"], (
                f"#cbWeeksHint must not overlap #cbWeeksInput: {mob_metrics}"
            )
            assert mob_metrics["hintFs"] >= 12.0 and mob_metrics["btnFs"] >= 12.0
            page.click("#btnCloseCbModal")

            assert page_errors == [], f"Page errors detected: {page_errors}"
            assert console_errors == [], f"Console errors detected: {console_errors}"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        # Keep proxy env clean for subsequent tests
        os.environ.pop("HTTP_PROXY", None)

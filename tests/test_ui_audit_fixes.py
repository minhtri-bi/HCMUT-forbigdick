"""Frontend regression & Python<->JS parity tests for the 14-item audit fixes."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from hcmut_planner.rules.gpa import (
    HCMUT_GRADE_SCALE,
    REPRESENTATIVE_SCORES,
    _solve_required_term_avg_gpa4,
    simulate_gpa_projection,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = REPO_ROOT / "src" / "hcmut_planner" / "web"
APP_JS = WEB_DIR / "app.js"
INDEX_HTML = WEB_DIR / "index.html"
STYLES_CSS = WEB_DIR / "styles.css"
README_MD = REPO_ROOT / "README.md"

_NODE_AVAILABLE = shutil.which("node") is not None


def _run_node(script: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute a Node script with optional JSON stdin and return parsed JSON stdout."""
    proc = subprocess.run(
        ["node", "-e", script],
        input=json.dumps(payload or {}, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"Node failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    out = proc.stdout.strip()
    return json.loads(out) if out else {}


_SLICE_HELPER_JS = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const src = fs.readFileSync(payload.appJsPath, "utf8");
const eqJson = (a, b, msg) => assert.strictEqual(JSON.stringify(a), JSON.stringify(b), msg);

function sliceBetween(startMarker, endMarker) {
  const s = src.indexOf(startMarker);
  assert(s !== -1, `Start marker not found: ${startMarker}`);
  const e = src.indexOf(endMarker, s);
  assert(e !== -1, `End marker not found: ${endMarker} (after ${startMarker})`);
  return src.slice(s, e);
}
"""


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_h1_matches_course_search_and_slot_finder_node() -> None:
    """[H1] matchesCourseSearch supports optional extra (group/room/campus) & slot finder sorts."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function foldVi(", "const EXCLUDED_CATEGORY_ORDER"),
  sliceBetween("function findSectionClashes(", "/* ---- End 00_schedule_primitives ---- */"),
  sliceBetween("function getCourseMetaLookup(", "function clearSlotSelectionVisuals("),
].join("\n\n");

const sandbox = {
  $: () => null,
  getSelectedPlan: () => sandbox.state._plan || null,
  state: {
    filter: { min_gap_periods: 2, forbid_same_day_switch: false },
    customBlocks: [],
    result: {
      d1_courses: [],
      candidates: [
        { code: "CH1003", name: "Hóa đại cương", credits: 3 },
        { code: "CO2013", name: "Hệ cơ sở dữ liệu", credits: 4 },
        { code: "MT1003", name: "Giải tích 1", credits: 4 },
      ],
      excluded: [],
      d1_dropped: [],
      course_sections: {
        CH1003: [
          { group: "A01_A01", room: "H6-201", campus: "CS2", remaining: 5, slots: [{ day: 4, start: 2, end: 4, campus: "CS2" }] },
          { group: "A02_A02", room: "B4-301", campus: "CS1", remaining: 25, slots: [{ day: 4, start: 2, end: 4, campus: "CS1" }] },
        ],
        CO2013: [
          { group: "L01", room: "H6-201", campus: "CS2", remaining: 12, slots: [{ day: 4, start: 2, end: 4, campus: "CS2" }] },
        ],
        MT1003: [
          { group: "L02", room: "H1-101", campus: "CS2", remaining: 40, slots: [{ day: 4, start: 2, end: 4, campus: "CS2" }] },
        ],
      },
    },
  },
};

vm.runInNewContext(
  code + "\nglobalThis.__api = { matchesCourseSearch, findMatchingDkmhSectionsForSlot };",
  sandbox
);
const { matchesCourseSearch, findMatchingDkmhSectionsForSlot } = sandbox.__api;

// Backward-compatible object without `extra`
assert(matchesCourseSearch("CO2013", { code: "CO2013", name: "Hệ cơ sở dữ liệu" }) >= 120);
assert(matchesCourseSearch("he co so", { code: "CO2013", name: "Hệ cơ sở dữ liệu" }) > 0);
assert.strictEqual(matchesCourseSearch("vat ly", { code: "CO2013", name: "Hệ cơ sở dữ liệu" }), 0);

// Optional `extra`: exact/prefix/substring, hyphenated room & underscored group, multi-token Vietnamese
assert(matchesCourseSearch("H6-201", { code: "CH1003", name: "Hóa đại cương", extra: "A01_A01 H6-201 CS2" }) > 0);
assert(matchesCourseSearch("A01_A01", { code: "CH1003", name: "Hóa đại cương", extra: "A01_A01 H6-201 CS2" }) > 0);
assert(matchesCourseSearch("201", { code: "CH1003", name: "Hóa đại cương", extra: "A01_A01 H6-201 CS2" }) > 0);
assert(matchesCourseSearch("hóa A01", { code: "CH1003", name: "Hóa đại cương", extra: "A01_A01 H6-201 CS2" }) > 0);
assert.strictEqual(matchesCourseSearch("hóa B99", { code: "CH1003", name: "Hóa đại cương", extra: "A01_A01 H6-201 CS2" }), 0);

// Slot finder filters by group/room/Vietnamese query and ranks non-clashing -> score -> remaining
const byRoom = findMatchingDkmhSectionsForSlot(4, 2, 4, { query: "H6-201" });
eqJson(byRoom.map((x) => `${x.code}:${x.sec.group}`), ["CO2013:L01", "CH1003:A01_A01"]);

const byViGroup = findMatchingDkmhSectionsForSlot(4, 2, 4, { query: "hóa A01" });
eqJson(byViGroup.map((x) => `${x.code}:${x.sec.group}`), ["CH1003:A01_A01"]);

// Non-clashing sections sort ahead of clashing ones
sandbox.state._plan = { day_schedule: { "4": [{ code: "ZZ1000", day: 4, start: 2, end: 4, campus: "CS1" }] } };
const allUnfiltered = findMatchingDkmhSectionsForSlot(4, 2, 4, {});
assert.strictEqual(allUnfiltered.length, 4);
assert(allUnfiltered.every((x) => x.clashes.includes("ZZ1000")));

console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_h2_m1_find_section_clashes_meta_lookup_and_modal_reset_node() -> None:
    """[H2] + [M1-UI] ignoreCodes, modal reset, CS1<->CS2 gap, customBlocks, hits_busy, 6-source meta."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function foldVi(", "const EXCLUDED_CATEGORY_ORDER"),
  sliceBetween("function findSectionClashes(", "/* ---- End 00_schedule_primitives ---- */"),
  sliceBetween("function getCourseMetaLookup(", "function clearSlotSelectionVisuals("),
  sliceBetween("function applyCbSlotRange(", "function findOverlappingD1CodesForBlock("),
].join("\n\n");

const dom = {
  customBlockModal: { hidden: true },
  cbDkmhSearch: { value: "stale query" },
  cbDkmhNoClashOnly: { checked: true },
  cbDay: { value: "2" },
  cbStartPeriod: { value: "2" },
  cbEndPeriod: { value: "3" },
  cbDkmhDay: { value: "2" },
  cbDkmhStartPeriod: { value: "2" },
  cbDkmhEndPeriod: { value: "3" },
  cbTimePreview: { textContent: "" },
  cbDkmhSlotInfo: { textContent: "" },
  cbTabDkmhCount: { textContent: "" },
  cbAvoidConflict: { checked: false },
  cbIncludeCalendar: { checked: false },
  cbTitle: { value: "" },
  cbCode: { value: "" },
  cbRoom: { value: "" },
  cbNote: { value: "" },
  cbTabCustom: { hidden: false },
  cbTabDkmh: { hidden: true },
  cbDkmhList: { innerHTML: "" },
};

const sandbox = {
  CUSTOM_BLOCK_COLORS: new Set(["violet", "emerald", "amber", "rose", "cobalt", "slate"]),
  $: (id) => dom[id] || null,
  document: { querySelectorAll: () => [] },
  escapeHtml: (s) => String(s ?? ""),
  formatSlotRangeLabel: (d, s, e) => `T${d} · Tiết ${s}–${e}`,
  renderSectionSeatTag: () => "",
  closeSlotContextMenu: () => {},
  closeCoursePopover: () => {},
  closeVariantPopover: () => {},
  openModal: () => {},
  getSelectedPlan: () => sandbox.state._plan || null,
  state: {
    filter: { min_gap_periods: 2, forbid_same_day_switch: false },
    customBlocks: [],
    lockedGroups: {},
    cbModal: { tab: "custom", editId: null, day: 2, startPeriod: 2, endPeriod: 3, color: "violet", sourceGrid: "timetable", replacingCourse: null },
    result: {
      d1_courses: [{ code: "co2013", name: "Hệ CSDL", credits: 4 }],
      candidates: [{ code: "CO2017", name: "Hệ điều hành", credits: 3 }],
      excluded: [{ code: "co3065", name: "CNPM Nâng cao", credits: 3, category: "time_conflict", reason_tag: "Trùng giờ bận" }],
      d1_dropped: [{ code: "CO2007", name: "Kiến trúc MT", credits: 4 }],
      course_sections: {
        co3065: [{ group: "A01", room: "H6-201", campus: "CS2", remaining: 10, hits_busy: true, slots: [{ day: 4, start: 2, end: 4, campus: "CS2" }] }],
        CO2017: [{ group: "L01", room: "H6-202", campus: "CS2", remaining: 15, slots: [{ day: 3, start: 2, end: 4, campus: "CS2" }] }],
      },
    },
    _plan: {
      added_courses: [{ code: "MT1003", name: "Giải tích 1", credits: 4 }],
      steps: [{ code: "sp1031", name: "Triết học Mác-Lênin", credits: 3, action: "GIỮ NGUYÊN Đ1" }],
      day_schedule: {
        "3": [
          { code: "CO2003", day: 3, start: 2, end: 4, campus: "CS1" },
          { code: "MT1003", day: 3, start: 6, end: 7, campus: "CS2" },
        ],
      },
    },
  },
};

vm.runInNewContext(
  code + "\nglobalThis.__api = { findSectionClashes, getCourseMetaLookup, findMatchingDkmhSectionsForSlot, openCustomBlockModal };",
  sandbox
);
const { findSectionClashes, getCourseMetaLookup, findMatchingDkmhSectionsForSlot, openCustomBlockModal } = sandbox.__api;

// [H2] Replacing course ignored with ignoreCodes + survives noClashOnly
const secAtCo2003 = { group: "L01", slots: [{ day: 3, start: 2, end: 4, campus: "CS2" }] };
eqJson(findSectionClashes(secAtCo2003, "CO2017", sandbox.state._plan), ["CO2003"]);
eqJson(findSectionClashes(secAtCo2003, "CO2017", sandbox.state._plan, { ignoreCodes: ["co2003"] }), []);
const noClashWithReplace = findMatchingDkmhSectionsForSlot(3, 2, 4, { noClashOnly: true, ignoreCodes: ["CO2003"] });
eqJson(noClashWithReplace.map((x) => x.code), ["CO2017"]);

// [H2] openCustomBlockModal resets BOTH #cbDkmhSearch and #cbDkmhNoClashOnly
openCustomBlockModal({ tab: "dkmh", day: 3, startPeriod: 2, endPeriod: 4, replacingCourse: { code: "CO2003", group: "L01", isD1: false } });
assert.strictEqual(dom.cbDkmhSearch.value, "");
assert.strictEqual(dom.cbDkmhNoClashOnly.checked, false);

// [M1-UI] CS1<->CS2 travel gap (gap=1 < min_gap=2 -> clash)
const secCs2 = { group: "L02", slots: [{ day: 3, start: 6, end: 7, campus: "CS2" }] };
eqJson(findSectionClashes(secCs2, "CO2017", sandbox.state._plan, { ignoreCodes: ["MT1003"] }), ["CO2003 (CS1↔CS2)"]);

// Explicit state.filter.min_gap_periods = 0 must NOT coerce to 2
sandbox.state.filter.min_gap_periods = 0;
eqJson(findSectionClashes(secCs2, "CO2017", sandbox.state._plan, { ignoreCodes: ["MT1003"] }), []);

// forbid_same_day_switch = true still flags CS1<->CS2 even when min_gap = 0
sandbox.state.filter.forbid_same_day_switch = true;
eqJson(findSectionClashes(secCs2, "CO2017", sandbox.state._plan, { ignoreCodes: ["MT1003"] }), ["CO2003 (CS1↔CS2)"]);
sandbox.state.filter.forbid_same_day_switch = false;
sandbox.state.filter.min_gap_periods = 2;

// Live customBlocks (avoid_conflict=true) checked even when curPlan is null
sandbox.state.customBlocks = [
  { day: 4, start_period: 2, end_period: 4, kind: "custom", title: "Học IELTS", avoid_conflict: true },
  { day: 4, start_period: 2, end_period: 4, kind: "custom", title: "Ghi chú mềm", avoid_conflict: false },
];
const secDay4 = { group: "A01", slots: [{ day: 4, start: 3, end: 5, campus: "CS2" }] };
eqJson(findSectionClashes(secDay4, "CO3065", null), ["Học IELTS"]);

// Backend sec.hits_busy fallback when customBlocks is empty -> "Giờ bận"
sandbox.state.customBlocks = [];
eqJson(findSectionClashes({ ...secDay4, hits_busy: true }, "CO3065", null), ["Giờ bận"]);

// [M1-UI] getCourseMetaLookup covers all 6 sources with case-insensitive keys
const meta = getCourseMetaLookup();
assert.strictEqual(meta.get("CO2013").isD1, true);
assert.strictEqual(meta.get("CO2013").credits, 4);
assert.strictEqual(meta.get("CO2017").name, "Hệ điều hành");
assert.strictEqual(meta.get("MT1003").name, "Giải tích 1");
assert.strictEqual(meta.get("SP1031").isD1, true);
assert.strictEqual(meta.get("CO3065").name, "CNPM Nâng cao");
assert.strictEqual(meta.get("CO3065").credits, 3);
assert.strictEqual(meta.get("CO2007").credits, 4);
assert.strictEqual(meta.get("CO2007").isD1, true);

console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_h3_variant_state_export_payload_cache_key_and_race_guard_node() -> None:
    """[H3-UI] getSelectedVariantIndex, buildCalendarExportPayload, computeCalPayloadKey, resetVariantState & solveSeq guard."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function resetVariantState(", "function renderVariantControls("),
  sliceBetween("async function selectVariantByIndex(", "function renderSelectedPlanStage("),
  sliceBetween("function getSelectedPlan(", "function parseViDateTimeHcm("),
  sliceBetween("function effectiveCalSource(", "function formatCalEventTimeRange("),
].join("\n\n");

let resolveFetch = null;
let stageRendered = 0;
let previewScheduled = 0;

const dom = {
  inpCalPaste: { value: "" },
  selCalReminder: { value: "15" },
  inpCalSemester: { value: "HK262" },
  chkCalIncludeDkmh: { checked: true },
  inpCalName: { value: "TKB" },
  inpDkmhStart: { value: "" },
  inpDkmhEnd: { value: "" },
};

const var1 = { rank: 1, variant_index: 1, variant_total: 2, total_credits: 15, steps: [{ code: "SP1033", to_group: "A04", action: "ĐĂNG KÝ MỚI Đ2" }] };
const var2 = { rank: 1, variant_index: 2, variant_total: 2, total_credits: 15, steps: [{ code: "SP1033", to_group: "A01", action: "ĐĂNG KÝ MỚI Đ2" }] };
var1.selection_id = "primary";
var2.selection_id = "alternative";

const sandbox = {
  $: (id) => dom[id] || null,
  getCustomCalendarBlocksPayload: () => [],
  renderSelectedPlanStage: () => { stageRendered += 1; },
  applyBkalAutoDefaults: () => {},
  syncCalendarModalUi: () => {},
  syncExportMenuPopover: () => {},
  buildDkmhGcalUrlForPlan: () => "",
  scheduleCalendarPreview: () => { previewScheduled += 1; },
  pulsePlanRank: () => {},
  showToast: () => {},
  fetchVariantsForRank: () => new Promise((res) => { resolveFetch = res; }),
  state: {
    solveSeq: 1,
    selectedRank: 1,
    stageView: "bkalendar",
    workspaceMeta: null,
    variantsCache: new Map([["1:1", [var1, var2]]]),
    activeVariantByRank: { 1: var2 },
    result: { clusters: [var1] },
    calExport: { source: "current_tkb", planScope: "current_week", pasteExpanded: false, colorMode: "rainbow", preview: { events: [1] }, previewKey: "old" },
  },
};

vm.runInNewContext(
  code + "\nglobalThis.__api = { resetVariantState, selectVariantByIndex, getSelectedPlan, getSelectedVariantIndex, buildCalendarExportPayload, computeCalPayloadKey, syncSelectedPlanReminders };",
  sandbox
);
const api = sandbox.__api;

// Variant index & calendar payload / cache key sensitivity
assert.strictEqual(api.getSelectedVariantIndex(), 2);
assert.strictEqual(api.getSelectedVariantIndex(9), 1);

const payloadV2 = api.buildCalendarExportPayload();
assert.strictEqual(payloadV2.rank, 1);
assert.strictEqual(payloadV2.variant_index, 2);
assert.strictEqual(payloadV2.selection_id, "alternative");

const keyV2 = api.computeCalPayloadKey();
const keyV1 = api.computeCalPayloadKey({ variant_index: 1 });
assert.notStrictEqual(keyV1, keyV2);
assert(keyV2.includes("A01"), "V2 payload key should hash V2 steps");
assert(keyV1.includes("A04"), "V1 payload key should hash V1 steps");

// resetVariantState clears calendar preview & previewKey and increments solveSeq
api.resetVariantState();
assert.strictEqual(sandbox.state.calExport.preview, null);
assert.strictEqual(sandbox.state.calExport.previewKey, "");
assert.strictEqual(sandbox.state.solveSeq, 2);
assert.strictEqual(api.getSelectedVariantIndex(), 1);

// selectVariantByIndex stale solveSeq race guard + syncSelectedPlanReminders with chkCalIncludeDkmh
(async () => {
  const pending = api.selectVariantByIndex(1, 2);
  // A newer solve resets variant state before fetchVariantsForRank resolves
  api.resetVariantState();
  resolveFetch([var1, var2]);
  await pending;
  assert.strictEqual(sandbox.state.activeVariantByRank[1], undefined, "stale variant must NOT be applied");
  assert.strictEqual(stageRendered, 0);
  assert.strictEqual(previewScheduled, 0);

  // Non-stale selection applies cleanly & refreshes BKalendar preview because chkCalIncludeDkmh is checked
  const okPromise = api.selectVariantByIndex(1, 2);
  resolveFetch([var1, var2]);
  await okPromise;
  assert.strictEqual(sandbox.state.activeVariantByRank[1].variant_index, 2);
  assert.strictEqual(stageRendered, 1);
  assert.strictEqual(previewScheduled, 1);

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_bkalendar_export_buttons_follow_fresh_preview_state_node() -> None:
    """BKalendar export controls stay disabled until a current non-empty preview is ready."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function isCalendarExportReady(", "function buildBkalEmptyScanHtml("),
].join("\n\n");
const ids = [
  "tabCalPlan", "calPaneCurrentTkb", "calPanePlan", "calPaneDkmh", "calPaneExam",
  "calExportActions", "btnBkalAddCustomBlock", "bkalTimetableControls",
  "calPlanScopeWrap", "calIncludeDkmhWrap", "calPasteWrap", "btnToggleCalPaste",
  "calCurrentTkbStatus", "btnScanCurrentTkb", "calPlanStatus", "calDkmhTitle",
  "calDkmhPlanBadge", "btnCalDkmhGcal", "bkalPreviewViewSwitch",
  "bkalWeekGridWrap", "calPreviewList", "btnPushGcalApi", "btnDownloadCalIcs",
];
const dom = Object.fromEntries(ids.map((id) => [
  id,
  {
    hidden: false,
    disabled: false,
    textContent: "",
    href: "",
    value: "",
    setAttribute() {},
    classList: { toggle() {} },
  },
]));
let examSyncs = 0;
let examReady = false;
const sandbox = {
  $: (id) => dom[id] || null,
  document: { querySelectorAll: () => [] },
  computeCalPayloadKey: () => "fresh",
  buildCalendarExportPayload: () => ({ source: sandbox.state.calExport.source }),
  getSelectedPlan: () => null,
  formatTermShort: () => "",
  buildDkmhGcalUrlForPlan: () => "",
  syncExamControls: () => {
    examSyncs += 1;
    dom.btnPushGcalApi.disabled = !examReady;
    dom.btnDownloadCalIcs.disabled = !examReady;
  },
  state: {
    activeTerm: "",
    currentTkbCount: 1,
    workspaceMeta: null,
    examSchedule: null,
    calExport: {
      source: "plan",
      planScope: "current_week",
      pasteExpanded: false,
      colorMode: "rainbow",
      previewView: "grid",
      preview: { events: [{ code: "CO2017" }] },
      previewKey: "fresh",
      loading: false,
      pushing: false,
    },
  },
};
vm.runInNewContext(code + "\nglobalThis.__api = { syncCalendarModalUi };", sandbox);
const syncCalendarModalUi = sandbox.__api.syncCalendarModalUi;
const assertDisabled = (message) => {
  assert.strictEqual(dom.btnPushGcalApi.disabled, true, message);
  assert.strictEqual(dom.btnDownloadCalIcs.disabled, true, message);
};
const assertEnabled = (message) => {
  assert.strictEqual(dom.btnPushGcalApi.disabled, false, message);
  assert.strictEqual(dom.btnDownloadCalIcs.disabled, false, message);
};

syncCalendarModalUi();
assertEnabled("matching non-empty preview enables both exports");
sandbox.state.calExport.preview = null;
syncCalendarModalUi();
assertDisabled("missing preview disables both exports");
sandbox.state.calExport.preview = { events: [{ code: "CO2017" }] };
sandbox.state.calExport.previewKey = "stale";
syncCalendarModalUi();
assertDisabled("stale preview key disables both exports");
sandbox.state.calExport.previewKey = "fresh";
sandbox.state.calExport.loading = true;
syncCalendarModalUi();
assertDisabled("loading preview disables both exports");
sandbox.state.calExport.loading = false;
sandbox.state.calExport.pushing = true;
syncCalendarModalUi();
assertDisabled("pushing disables both exports");
sandbox.state.calExport.pushing = false;
syncCalendarModalUi();
assertEnabled("completed preview re-enables both exports");

sandbox.state.calExport.source = "exam_schedule";
sandbox.state.examSchedule = { term: "HK262", kind: "midterm", terms: { HK262: { midterm: 1 } } };
examReady = false;
syncCalendarModalUi();
assert.strictEqual(examSyncs, 1);
assertDisabled("exam controls retain their dedicated readiness gate");
examReady = true;
syncCalendarModalUi();
assert.strictEqual(examSyncs, 2);
assertEnabled("exam controls still follow their dedicated gate");
console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_m4_recovery_banner_only_loosens_never_tightens_node() -> None:
    """[M4] renderRecoveryBanner emits only strictly loosening controls (never tightens 5 -> 4)."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = sliceBetween("function renderRecoveryBanner(", "function renderCreditChips(");
const dom = {
  solveErrorBanner: { hidden: true, innerHTML: "" },
  selMaxWorkload: { value: "5" },
  chkForbidSwitch: { checked: false },
  chkKeepD1: { checked: false },
  inpMaxD1Edits: { value: "2" },
  chkStrictRules: { checked: false },
};
const sandbox = {
  DEFAULT_MAX_WORKLOAD: 5,
  escapeHtml: (s) => String(s ?? ""),
  $: (id) => dom[id] || null,
};
vm.runInNewContext(code + "\nglobalThis.__fn = renderRecoveryBanner;", sandbox);
const renderRecoveryBanner = sandbox.__fn;

// Default max_workload=5, no D1, strict off -> NO workload4/workload5/d1edits3/notctl, only reset
renderRecoveryBanner({ clusters: [], d1_courses: [] });
assert.strictEqual(dom.solveErrorBanner.hidden, false);
assert(!dom.solveErrorBanner.innerHTML.includes("workload4"));
assert(!dom.solveErrorBanner.innerHTML.includes("workload5"));
assert(!dom.solveErrorBanner.innerHTML.includes("allow_switch"));
assert(!dom.solveErrorBanner.innerHTML.includes("d1edits3"));
assert(!dom.solveErrorBanner.innerHTML.includes("notctl"));
assert(dom.solveErrorBanner.innerHTML.includes('data-recover="reset"'));

// max_workload=4 + forbidSwitch + strictRules + D1 with max_d1_edits=2 -> emits workload5, allow_switch, d1edits3, notctl
dom.selMaxWorkload.value = "4";
dom.chkForbidSwitch.checked = true;
dom.chkStrictRules.checked = true;
renderRecoveryBanner({ clusters: [], d1_courses: [{ code: "CO2013" }] });
assert(dom.solveErrorBanner.innerHTML.includes('data-recover="workload5"'));
assert(!dom.solveErrorBanner.innerHTML.includes('data-recover="workload4"'));
assert(dom.solveErrorBanner.innerHTML.includes('data-recover="allow_switch"'));
assert(dom.solveErrorBanner.innerHTML.includes('data-recover="d1edits3"'));
assert(dom.solveErrorBanner.innerHTML.includes('data-recover="notctl"'));

// max_workload=3 -> emits workload4; D1 with max_d1_edits=4 -> omits d1edits3
dom.selMaxWorkload.value = "3";
dom.inpMaxD1Edits.value = "4";
renderRecoveryBanner({ clusters: [], d1_courses: [{ code: "CO2013" }] });
assert(dom.solveErrorBanner.innerHTML.includes('data-recover="workload4"'));
assert(!dom.solveErrorBanner.innerHTML.includes('data-recover="d1edits3"'));

console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_m5_friend_pin_replaces_own_lock_without_self_clash_node() -> None:
    """[M5] applyFriendPinFromDecoded replaces own lock without self-clash while catching real clashes."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function normalizeGroupKey(", "function parseWeekInputStrict("),
  sliceBetween("function slotsOverlapRanges(", "function applyFriendMatchFromDecoded("),
  sliceBetween("function applyFriendPinFromDecoded(", "// Share Modal & Friend-Match Event Bindings"),
].join("\n\n");

let lastToast = "";
const sandbox = {
  $: () => null,
  sfx: () => ({ playSuccess() {} }),
  showToast: (m) => { lastToast = m; },
  runSolve: () => {},
  captureEditStabilityAnchor: () => {},
  clearShareHashFromUrl: () => {},
  closeModal: () => {},
  resetVariantState: () => {},
  renderPinChips: () => {},
  mergeDecodedBlocksOptIn: () => 0,
  classifySharedCourses: (d) => d._compat,
  state: {
    hasWorkspace: true,
    lockedGroups: {},
    pinnedCodes: new Set(),
    excludedCodes: new Set(),
    shareModal: { decoded: null, openedFromHash: false },
    result: {
      course_sections: {
        CO2013: [
          { group: "L01", slots: [{ day: 2, start: 2, end: 4 }] },
          { group: "L01_B", slots: [{ day: 2, start: 2, end: 4 }, { day: 4, start: 7, end: 8 }] },
          { group: "L02", slots: [{ day: 5, start: 7, end: 9 }] },
        ],
        MT1003: [{ group: "L01", slots: [{ day: 2, start: 2, end: 4 }] }],
        PH1003: [{ group: "L01", slots: [{ day: 6, start: 2, end: 4 }] }],
        SP1033: [{ group: "L01", slots: [{ day: 6, start: 3, end: 5 }] }],
      },
    },
  },
};

vm.runInNewContext(code + "\nglobalThis.__fn = applyFriendPinFromDecoded;", sandbox);
const applyFriendPinFromDecoded = sandbox.__fn;

// Case 1: Friend has overlapping subgroup L01_B of CO2013 (already locked on L01) -> must NOT self-clash
sandbox.state.lockedGroups = { CO2013: "L01" };
sandbox.state.shareModal.decoded = {
  courses: [{ code: "CO2013", group: "L01_B" }],
  _compat: {
    items: [
      { course: { code: "CO2013" }, status: "exact", isD1: false, matchedSection: { group: "L01_B", slots: [{ day: 2, start: 2, end: 4 }, { day: 4, start: 7, end: 8 }] } },
    ],
  },
};
applyFriendPinFromDecoded();
assert.strictEqual(sandbox.state.lockedGroups.CO2013, "L01_B");
assert(!lastToast.includes("bỏ qua"), `Unexpected self-clash skip: ${lastToast}`);

// Case 2: Friend moves CO2013 L01 -> L02 (freeing T2 P2-4) so friend's MT1003 L01 fits;
// meanwhile genuine cross-course clash (SP1033 overlapping existing lock PH1003 on T6 P2-4) IS rejected!
sandbox.state.lockedGroups = { CO2013: "L01", PH1003: "L01" };
sandbox.state.pinnedCodes = new Set();
sandbox.state.shareModal.decoded = {
  courses: [
    { code: "CO2013", group: "L02" },
    { code: "MT1003", group: "L01" },
    { code: "SP1033", group: "L01" },
  ],
  _compat: {
    items: [
      { course: { code: "CO2013" }, status: "exact", isD1: false, matchedSection: { group: "L02", slots: [{ day: 5, start: 7, end: 9 }] } },
      { course: { code: "MT1003" }, status: "exact", isD1: false, matchedSection: { group: "L01", slots: [{ day: 2, start: 2, end: 4 }] } },
      { course: { code: "SP1033" }, status: "exact", isD1: false, matchedSection: { group: "L01", slots: [{ day: 6, start: 3, end: 5 }] } },
    ],
  },
};
applyFriendPinFromDecoded();
assert.strictEqual(sandbox.state.lockedGroups.CO2013, "L02");
assert.strictEqual(sandbox.state.lockedGroups.MT1003, "L01");
assert.strictEqual(sandbox.state.lockedGroups.SP1033, undefined, "Genuine cross-course clash must be skipped");
assert(lastToast.includes("bỏ qua 1 môn trùng giờ"), `Expected 1 skipped clash toast, got: ${lastToast}`);

console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_m6_public_demo_state_hydration_and_login_modal_guard_node() -> None:
    """[M6-UI] applyStatePayload never coerces uploaded JSON to demo in public_demo; login modal blocked."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function applyPlannerSnapshot(", "async function runSolve("),
  sliceBetween("function applyStatePayload(", "async function refreshState("),
  sliceBetween("function openLoginModalWithExtraCodes(", "async function submitTctdSelectedCourses("),
].join("\n\n");

let openedLoginModal = false;
let lastToast = null;

const sandbox = {
  $: () => null,
  applyDeploymentModeUi: () => {},
  resetVariantState: () => {},
  applyFilterToControls: () => {},
  applyHashToState: () => {},
  renderApp: () => {},
  initBkalendarViewState: () => {},
  isScanStreamActive: () => false,
  renderScanProgressUi: () => {},
  startScanProgressStream: () => {},
  parseExtraCourseCodesInput: (x) => String(x || "").split(",").filter(Boolean),
  closeModal: () => {},
  openModal: () => { openedLoginModal = true; },
  renderTctdResultsList: () => {},
  renderTctdSelectedTray: () => {},
  showToast: (m, t) => { lastToast = { m, t }; },
  state: {
    publicDemo: false,
    isDemoWorkspace: true,
    hasWorkspace: false,
    stageView: "calendar",
    tctdModal: { error: "", isDemo: false, selected: new Map() },
  },
};

vm.runInNewContext(
  code + "\nglobalThis.__api = { applyStatePayload, openLoginModalWithExtraCodes };",
  sandbox
);
const { applyStatePayload, openLoginModalWithExtraCodes } = sandbox.__api;

// 1. Explicit is_demo=false with public_demo=true -> stays false
applyStatePayload({ public_demo: true, is_demo: false, has_workspace: true }, { applyHash: false });
assert.strictEqual(sandbox.state.publicDemo, true);
assert.strictEqual(sandbox.state.isDemoWorkspace, false);

// 2. Omitted is_demo + real scan_audit metadata with public_demo=true -> stays false (no coercion)
sandbox.state.isDemoWorkspace = true;
applyStatePayload(
  {
    public_demo: true,
    has_workspace: true,
    workspace_meta: { term: "HK262", scan_audit: { source_mode: "http_readonly" } },
  },
  { applyHash: false }
);
assert.strictEqual(sandbox.state.isDemoWorkspace, false);

// 3. Omitted is_demo & workspace_meta with public_demo=true -> does NOT flip false -> true
applyStatePayload({ public_demo: true }, { applyHash: false });
assert.strictEqual(sandbox.state.isDemoWorkspace, false);

// 4. openLoginModalWithExtraCodes MUST NOT open loginModal in public_demo
openLoginModalWithExtraCodes(["IM1003"], "");
assert.strictEqual(openedLoginModal, false);
assert.strictEqual(lastToast.t, "error");
assert(sandbox.state.tctdModal.error.length > 0);

console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_l1_gpa_reverse_solver_python_js_parity_and_auto_assign_node() -> None:
    """[L1] Exact Python<->JS parity on piecewise-linear GPA reverse-solver + autoAssignCourseTargets."""
    # Matrix of (name, fixed_pts4, cr_total, target_cum, pending_items[(cr, floor)])
    matrix: list[tuple[str, float, int, float, list[tuple[int, float]]]] = [
        ("retake_already_met_below_base", 61.0, 20, 2.80, [(3, 2.0)]),
        ("retake_already_met_equal_base", 61.0, 20, 3.05, [(3, 2.0)]),
        ("retake_feasible", 61.0, 20, 3.10, [(3, 2.0)]),
        ("retake_infeasible", 61.0, 20, 3.50, [(3, 2.0)]),
        ("pure_new_feasible", 60.0, 26, 3.10, [(3, 0.0), (3, 0.0)]),
        ("pure_new_already_met", 72.0, 23, 3.00, [(3, 0.0)]),
        ("mixed_new_and_retake_low_target", 60.0, 23, 2.80, [(3, 0.0), (3, 3.0)]),
        ("mixed_new_and_retake_high_target", 60.0, 23, 3.05, [(3, 0.0), (3, 3.0)]),
        ("multi_floor_retakes_mid", 50.0, 20, 2.60, [(3, 1.0), (4, 2.5)]),
        ("multi_floor_retakes_upper", 50.0, 20, 2.80, [(3, 1.0), (4, 2.5)]),
        ("degenerate_A_4_retake", 60.0, 20, 3.50, [(3, 4.0)]),
        ("no_pending_already_met", 68.0, 20, 3.20, []),
        ("no_pending_impossible", 56.0, 20, 3.20, []),
    ]

    py_results: list[dict[str, Any]] = []
    for name, fixed_pts4, cr_total, target_cum, pending_items in matrix:
        req, max_ach, status = _solve_required_term_avg_gpa4(
            fixed_pts4, cr_total, target_cum, pending_items
        )
        py_results.append(
            {
                "name": name,
                "fixedPts4": fixed_pts4,
                "crTotal": cr_total,
                "targetCum": target_cum,
                "pendingItems": [{"credits": cr, "floor": flr} for cr, flr in pending_items],
                "pyRequired": req,
                "pyMaxAchievable": max_ach,
                "pyStatus": status,
            }
        )

    # Also cross-check end-to-end simulate_gpa_projection on the audit's exact motivating case
    e2e_summary = {
        "current": {
            "gpa_credits": 20,
            "total_points_4": 61.0,
            "total_points_10": 152.0,
            "computed_gpa_4": 3.05,
            "computed_gpa_10": 7.6,
        },
        "graded_courses": [
            {
                "code": "CO2013",
                "credits": 3,
                "score": 6.0,
                "letter": "C",
                "gpa4": 2.0,
                "counted_in_gpa": True,
            }
        ],
        "active_courses": [],
        "d1_extra_courses": [],
    }
    e2e_py = simulate_gpa_projection(
        e2e_summary,
        active_targets=[{"code": "CO2013", "credits": 3, "target_letter": "B"}],
        target_cum_gpa4=3.00,
    )
    assert e2e_py["target_status"] == "already_met"
    assert e2e_py["required_term_avg_gpa4"] == 0.0

    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("const GPA_AUTO_STEPS =", "const GPA_WEIGHT_PRESETS ="),
  sliceBetween("function solveRequiredTermAvgGpa4(", "function describeRequiredTermBand("),
  sliceBetween("function autoAssignCourseTargets(", "/* ---- GPA Studio Event Bindings ---- */"),
].join("\n\n");

let lastToast = "";
const sandbox = {
  $: () => null,
  document: { querySelector: () => null },
  classifyGpa4: () => ({ rank: 1, label: "Khá" }),
  defaultRetakeTarget: () => "A",
  updateGpaCourseCardInPlace: () => {},
  updateGpaSummaryInPlace: () => {},
  saveGpaStateToStorage: () => {},
  showToast: (m) => { lastToast = m; },
  evaluateGpaCourse: (c) => c._eval || { isCompleted: false, status: "pending", calcForLetter: () => ({ kind: "ok" }) },
  getFallbackGpaSummary: () => sandbox.state._summary,
  getGpaScale: () => payload.scale,
  state: {
    _summary: null,
    gpa: { activeCourses: [], retakeSelections: {}, targetCumGpa4: 3.0 },
  },
};

vm.runInNewContext(
  code + "\nglobalThis.__api = { solveRequiredTermAvgGpa4, computeGpaProjection, autoAssignCourseTargets };",
  sandbox
);
const { solveRequiredTermAvgGpa4, computeGpaProjection, autoAssignCourseTargets } = sandbox.__api;

// 1. Exact parity across entire vector matrix
for (const row of payload.matrix) {
  const js = solveRequiredTermAvgGpa4(row.fixedPts4, row.crTotal, row.targetCum, row.pendingItems);
  assert.strictEqual(js.status, row.pyStatus, `Status mismatch on ${row.name}: js=${js.status} py=${row.pyStatus}`);
  const jsMaxRounded = Math.round(js.maxAchievable * 100) / 100;
  assert(
    Math.abs(jsMaxRounded - row.pyMaxAchievable) <= 1e-4,
    `maxAchievable mismatch on ${row.name}: js=${jsMaxRounded} py=${row.pyMaxAchievable}`
  );
  if (row.pyRequired === null) {
    assert.strictEqual(js.required, null, `Expected null required on ${row.name}`);
  } else {
    const jsReqRounded = Math.round(js.required * 100) / 100;
    assert(
      Math.abs(jsReqRounded - row.pyRequired) <= 1e-4,
      `required mismatch on ${row.name}: js=${jsReqRounded} py=${row.pyRequired}`
    );
  }
}

// 2. End-to-end computeGpaProjection matches e2e_py
sandbox.state._summary = payload.e2eSummary;
sandbox.state.gpa.targetCumGpa4 = 3.0;
sandbox.state.gpa.activeCourses = [
  { id: "c1", code: "CO2013", credits: 3, included: true, targetLetter: "B" },
];
const proj = computeGpaProjection();
assert.strictEqual(proj.targetStatus, "already_met");
assert.strictEqual(proj.requiredTermAvg, 0.0);

// 3. autoAssignCourseTargets skips A (4.0) retakes and bumps improvable courses cleanly
sandbox.state._summary = {
  current: { gpa_credits: 20, total_points_4: 60.0, total_points_10: 150.0, computed_gpa_4: 3.0, computed_gpa_10: 7.5 },
  graded_courses: [
    { code: "CO1005", credits: 4, score: 9.0, letter: "A", gpa4: 4.0, counted_in_gpa: true },
    { code: "CO2013", credits: 3, score: 6.0, letter: "C", gpa4: 2.0, counted_in_gpa: true },
  ],
  retake_candidates: [],
};
sandbox.state.gpa.targetCumGpa4 = 3.15;
const cAlreadyA = { id: "cA", code: "CO1005", credits: 4, included: true, targetLetter: "D" };
const cRetakeC = { id: "cC", code: "CO2013", credits: 3, included: true, targetLetter: "D" };
const cNew = { id: "cN", code: "CO3005", credits: 3, included: true, targetLetter: "D" };
sandbox.state.gpa.activeCourses = [cAlreadyA, cRetakeC, cNew];
autoAssignCourseTargets();

// A (4.0) retake cannot improve above 4.0 so must NOT be bumped off step 0 ("D")
assert.strictEqual(cAlreadyA.targetLetter, "D", "A=4.0 retake should not be bumped");
// Achieved cumulative GPA with assigned targets must reach >= 3.15
const afterProj = computeGpaProjection();
assert(afterProj.projGpa4 >= 3.15 - 1e-9, `Expected projGpa4 >= 3.15, got ${afterProj.projGpa4}`);
assert(lastToast.includes("3.15"), `Expected reached toast, got: ${lastToast}`);

console.log(JSON.stringify({ ok: true }));
"""
    )
    assert (
        _run_node(
            script,
            {
                "appJsPath": str(APP_JS),
                "matrix": py_results,
                "e2eSummary": e2e_summary,
                "scale": [
                    dict(row, representative_score=REPRESENTATIVE_SCORES[row["letter"]])
                    for row in HCMUT_GRADE_SCALE
                ],
            },
        )["ok"]
        is True
    )


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_l3_tab2_slot_range_sync_and_preset_chips_node() -> None:
    """[L3] applyCbSlotRange syncs Tab 1 <-> Tab 2 selects, preset aria-pressed, and clamps eP >= sP."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function foldVi(", "const EXCLUDED_CATEGORY_ORDER"),
  sliceBetween("function findSectionClashes(", "/* ---- End 00_schedule_primitives ---- */"),
  sliceBetween("function getCourseMetaLookup(", "function clearSlotSelectionVisuals("),
  sliceBetween("function applyCbSlotRange(", "function syncCbColorSwatches("),
].join("\n\n");

const presetBtns = ["2-6", "7-11", "12-14", "1-14"].map((rng) => ({
  dataset: { cbRange: rng },
  active: false,
  attrs: {},
  classList: {
    toggle(cls, val) {
      if (cls === "is-active") this._btn.active = Boolean(val);
    },
  },
  setAttribute(k, v) {
    this.attrs[k] = String(v);
  },
}));
presetBtns.forEach((b) => { b.classList._btn = b; });

const dom = {
  cbDay: { value: "2" },
  cbStartPeriod: { value: "2" },
  cbEndPeriod: { value: "2" },
  cbDkmhDay: { value: "2" },
  cbDkmhStartPeriod: { value: "2" },
  cbDkmhEndPeriod: { value: "2" },
  cbTimePreview: { textContent: "" },
  cbDkmhSlotInfo: { textContent: "" },
  cbTabDkmhCount: { textContent: "" },
};

let rerendered = 0;
const sandbox = {
  $: (id) => dom[id] || null,
  document: { querySelectorAll: () => presetBtns },
  formatSlotRangeLabel: (d, s, e) => `T${d} · Tiết ${s}–${e}`,
  renderCbDkmhList: () => { rerendered += 1; },
  getSelectedPlan: () => null,
  state: {
    filter: { min_gap_periods: 2, forbid_same_day_switch: false },
    customBlocks: [],
    cbModal: { tab: "dkmh", day: 4, startPeriod: 2, endPeriod: 2, replacingCourse: null },
    result: {
      candidates: [{ code: "CO2013", name: "Hệ CSDL", credits: 4 }],
      course_sections: {
        CO2013: [{ group: "L01", slots: [{ day: 4, start: 4, end: 6, campus: "CS2" }] }],
      },
    },
  },
};

vm.runInNewContext(code + "\nglobalThis.__api = { applyCbSlotRange, syncCbTimePreview };", sandbox);
const { applyCbSlotRange, syncCbTimePreview } = sandbox.__api;

// Initially single right-clicked T4 P2 -> 0 matches
applyCbSlotRange(4, 2, 2, { rerenderDkmh: true });
assert.strictEqual(dom.cbTabDkmhCount.textContent, "0");
assert(presetBtns.every((b) => b.attrs["aria-pressed"] === "false"));

// Click "Sáng (2–6)" preset -> syncs both tabs, activates 2-6 chip, finds CO2013 (P4-6)
applyCbSlotRange(4, 2, 6, { rerenderDkmh: true });
assert.strictEqual(dom.cbDay.value, "4");
assert.strictEqual(dom.cbDkmhDay.value, "4");
assert.strictEqual(dom.cbStartPeriod.value, "2");
assert.strictEqual(dom.cbDkmhStartPeriod.value, "2");
assert.strictEqual(dom.cbEndPeriod.value, "6");
assert.strictEqual(dom.cbDkmhEndPeriod.value, "6");
assert.strictEqual(dom.cbTimePreview.textContent, "T4 · Tiết 2–6");
assert.strictEqual(dom.cbDkmhSlotInfo.textContent, "T4 · Tiết 2–6");
assert.strictEqual(dom.cbTabDkmhCount.textContent, "1");
assert.strictEqual(presetBtns[0].active, true);
assert.strictEqual(presetBtns[0].attrs["aria-pressed"], "true");
assert.strictEqual(presetBtns[1].attrs["aria-pressed"], "false");
assert.strictEqual(rerendered, 2);

// Tab 2 change with start > end clamps end = start and syncs back to Tab 1
dom.cbDkmhDay.value = "5";
dom.cbDkmhStartPeriod.value = "9";
dom.cbDkmhEndPeriod.value = "4";
syncCbTimePreview("dkmh");
assert.strictEqual(dom.cbDay.value, "5");
assert.strictEqual(dom.cbStartPeriod.value, "9");
assert.strictEqual(dom.cbEndPeriod.value, "9");
assert.strictEqual(dom.cbDkmhEndPeriod.value, "9");
assert.strictEqual(rerendered, 3);

console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


def test_l2_l3_l4_static_html_css_js_readme_contracts() -> None:
    """[L2] [L3] [L4] Static invariants across app.js, index.html, styles.css, and README.md."""
    js = APP_JS.read_text(encoding="utf-8")
    html = INDEX_HTML.read_text(encoding="utf-8")
    css = STYLES_CSS.read_text(encoding="utf-8")
    readme = README_MD.read_text(encoding="utf-8")

    # [L2] Zero boolean second argument to showToast(...)
    assert re.search(r"showToast\([^)]*,\s*(?:true|false)\b", js) is None

    # [L3] Tab 2 quick day/period controls & 4 session chips present
    for marker in (
        'id="cbDkmhDay"',
        'id="cbDkmhStartPeriod"',
        'id="cbDkmhEndPeriod"',
        'id="cbDkmhRangePresets"',
        'data-cb-range="2-6"',
        'data-cb-range="7-11"',
        'data-cb-range="12-14"',
        'data-cb-range="1-14"',
    ):
        assert marker in html, f"Missing [L3] marker: {marker}"

    # [L3] DESIGN.md / AGENTS.md CSS hygiene invariants
    assert "font-style: italic" not in css
    assert "transition: all" not in css
    assert re.search(r"https?://", css) is None
    assert re.search(r"font-size\s*:\s*\d+\.5px", css) is None
    small_px = [
        m.group(0)
        for m in re.finditer(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", css)
        if float(m.group(1)) < 11
    ]
    assert small_px == [], f"Found <11px font-size: {small_px}"
    assert css.count("{") == css.count("}")

    # [L4] Dead DOM IDs removed from app.js, live IDs & tested CSS preserved
    assert '"btnExportPlanCsv"' not in js
    assert '"btnExportPlanCsv2"' in js
    for dead_tok in ('"tmMoreMenu"', '"btnTmMore"', '"tmMoreWrap"', "closeTmMoreMenu"):
        assert dead_tok not in js, f"Dead TM ref still in app.js: {dead_tok}"
    assert 'id="btnTmMoreUpdate"' in html and '"btnTmMoreUpdate"' in js
    assert ".tm-more-menu" in css and ".tm-more-menu.is-align-left" in css

    # [L4] Sidebar toggle tooltip updated to (B) and README updated to 6-criterion
    assert 'id="btnToggleSidebar"' in html
    assert 'title="Thu gọn cột phương án (B)"' in html
    assert "([)" not in html
    assert "6-criterion Workload Rubric" in readme
    assert "5-criterion Workload Rubric" not in readme

    # Cache-buster sync across all 3 static assets + TM_EXPECTED_VERSION synced to 1.2.7
    m_css = re.search(r"/static/styles\.css\?v=(\w+)", html)
    m_sfx = re.search(r"/static/sfx\.js\?v=(\w+)", html)
    m_app = re.search(r"/static/app\.js\?v=(\w+)", html)
    assert m_css and m_sfx and m_app
    assert m_css.group(1) == m_sfx.group(1) == m_app.group(1)
    assert 'TM_EXPECTED_VERSION = "1.2.7"' in js
    assert "state.lastFilter" not in js


def test_audit_24h_frontend_static_contracts() -> None:
    """Static regression guards for H-BUG-1..2, M-HTML-1, M-FE-6, and L-HTML/FE."""
    js = APP_JS.read_text(encoding="utf-8")
    html = INDEX_HTML.read_text(encoding="utf-8")

    # H-BUG-1: no stale `actionable.map` reference in #btnCopyAllCodes
    assert "actionable.map(" not in js
    assert "actionableItems.map((" in js

    # H-BUG-2: #chkAssumePassed and #chkStrictRules live inside <div class="ui-switch-card ...">
    # with explicit <label for="..."> and NO .inline-help-btn inside any <label>.
    for chk_id in ("chkAssumePassed", "chkStrictRules"):
        assert f'<label for="{chk_id}"' in html
        assert f'id="{chk_id}"' in html
    for label_match in re.finditer(r"<label\b[^>]*>[\s\S]*?</label>", html):
        assert "inline-help-btn" not in label_match.group(0), (
            f"Found inline-help-btn nested inside <label>: {label_match.group(0)[:120]}"
        )

    # M-HTML-1: #assetFallbackGuard injects <style id="assetFallbackStyle"> instead of inline ov.style.cssText
    guard_block = html[html.index('id="assetFallbackGuard"') :]
    assert "assetFallbackStyle" in guard_block
    assert ".app-error-overlay[hidden]" in guard_block
    assert "ov.style.cssText" not in guard_block

    # L-HTML: prototype-safe theme map lookup + role="alert" on #loginFormError
    assert "Object.prototype.hasOwnProperty.call(M, raw)" in html
    assert 'id="loginFormError" role="alert"' in html

    # M-FE-6: #btnClearSession resets monitorState.webhook (via TDZ-safe resetMonitorWebhookState) & Compare Pick syncs reminders + closes variant popover
    clear_idx = js.index('$("btnClearSession")?.addEventListener')
    clear_block = js[clear_idx : clear_idx + 1800]
    assert "resetMonitorWebhookState()" in clear_block
    reset_fn_idx = js.index("function resetMonitorWebhookState()")
    reset_fn_block = js[reset_fn_idx : reset_fn_idx + 600]
    assert "monitorState.webhook =" in reset_fn_block
    assert "inpMonitorWebhookUrl" in reset_fn_block
    assert "renderMonitorWebhookUi()" in reset_fn_block

    cmp_pick_idx = js.index('$("btnComparePickA")?.addEventListener')
    cmp_pick_block = js[cmp_pick_idx : cmp_pick_idx + 1200]
    assert cmp_pick_block.count("closeVariantPopover()") == 2
    assert cmp_pick_block.count("syncSelectedPlanReminders({ refreshPreview: true })") == 2

    # L-FE: zero inline 11.5px or 11px font-sizes; global shortcuts skip active scanScreen; SSE .catch
    assert "font-size:11.5px" not in js
    assert "font-size:11px" not in js
    assert 'state.scanScreenMode !== "hidden"' in js
    assert "Promise.resolve(handleScanStatusUpdate(scan, runToken)).catch(" in js

    # PNG canvas exporter supports Period 1 & Sunday (day=8 -> CN)
    png_idx = js.index("function renderTimetableToCanvas(")
    png_end = js.index("function refreshExportPngPreview(", png_idx)
    png_block = js[png_idx:png_end]
    assert "hasDay8" in png_block
    assert 'd === 8 ? "CN"' in png_block
    assert "Math.max(1, Math.min(minP, 2))" in png_block


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_audit_24h_frontend_runtime_fixes_node() -> None:
    """Node-VM behavioral tests for H-BUG-1, M-FE-1..6, and L-FE fixes in app.js."""
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = [
  sliceBetween("function foldVi(", "function formatYearVi("),
  sliceBetween("function stopHealthReconnectLoop(", "function setAppShellSiblingsInert("),
  sliceBetween("function showAppErrorOverlay(", "function openCorruptStorageDialog("),
  sliceBetween("function stepStorageKey(", "function computeStudentInitials("),
  sliceBetween("function renderSelectedPlanStage(", "function getSlotSeatStats("),
  sliceBetween("function renderD2StepsChecklist(", "function renderExcludedView("),
  sliceBetween("function applyPlannerSnapshot(", "function resetVariantState("),
  sliceBetween("async function handleScanStatusUpdate(", "function scheduleScanFallbackPoll("),
  sliceBetween("async function handleExportPlan(", "/* ---- BKalendar Timetable"),
  sliceBetween("function countPlanStudyDays(", "function openComparePlansModal("),
  sliceBetween("function renderMonitorSparkline(", "function syncMonitorCheckButtonUi("),
].join("\n\n");

const copiedTexts = [];
const toasts = [];
const scanScreenCalls = [];
const inlineBannerCalls = [];
const connBarCalls = [];
let refreshStateImpl = async () => {};
let apiPostImpl = async () => ({});
let fetchImpl = async () => ({ ok: true, status: 200, json: async () => ({ status: "ok", maintenance: false }) });
let renderAppCount = 0;

const makeEl = (extra = {}) => ({
  hidden: false,
  disabled: false,
  open: true,
  textContent: "",
  innerHTML: "",
  value: "",
  style: {},
  dataset: {},
  attrs: {},
  classList: {
    _s: new Set(),
    add(c) { this._s.add(c); },
    remove(c) { this._s.delete(c); },
    toggle(c, v) { if (v) this._s.add(c); else this._s.delete(c); },
    contains(c) { return this._s.has(c); },
  },
  setAttribute(k, v) { this.attrs[k] = String(v); },
  getAttribute(k) { return this.attrs[k] || null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  focus() {},
  ...extra,
});

const dom = new Proxy({}, {
  get(target, prop) {
    if (!(prop in target)) target[prop] = makeEl();
    return target[prop];
  },
});

const lsStore = new Map();
const sandbox = {
  RECONNECT_BACKOFF_MS: [2000, 4000, 8000, 15000],
  CSRF_RELOAD_MESSAGE: "csrf",
  AbortController,
  setTimeout,
  clearTimeout,
  fetch: (...args) => fetchImpl(...args),
  navigator: {
    onLine: true,
    clipboard: { writeText: (t) => { copiedTexts.push(t); return Promise.resolve(); } },
  },
  localStorage: {
    getItem: (k) => (lsStore.has(k) ? lsStore.get(k) : null),
    setItem: (k, v) => lsStore.set(k, String(v)),
  },
  document: {
    hidden: false,
    activeElement: null,
    querySelectorAll: () => [],
  },
  $: (id) => dom[id],
  escapeHtml: (s) => String(s ?? ""),
  sfx: () => ({ playPop() {}, playSuccess() {}, playError() {}, playToggle() {} }),
  showToast: (m, t = "info") => toasts.push({ m, t }),
  announceStatus: () => {},
  buildDisconnectMessage: (m) => `msg:${m}`,
  parseRetryAfterSeconds: () => null,
  setConnectionBarState: (m, opts) => {
    sandbox.errRecovery.connState = m;
    connBarCalls.push({ m, opts });
  },
  setAppShellSiblingsInert: () => {},
  inspectCorruptStorageKeys: () => [],
  hideStorageResetConfirm: () => {},
  runPostBootTasks: () => {},
  startMybkMonitorStream: () => {},
  refreshState: () => refreshStateImpl(),
  apiPost: (...args) => apiPostImpl(...args),
  downloadCsvBlob: () => {},
  getSelectedPlan: () => sandbox.state._plan || null,
  getSelectedVariantIndex: () => 1,
  getPlanByRankOrVariant: (rank) =>
    (sandbox.state.result?.clusters || []).find((c) => c.rank === rank) || null,
  extractPlanCourseGroupsList: (plan) => plan.added_courses || [],
  normalizeGroupKey: (g) => String(g || "").trim().toUpperCase(),
  formatMonitorClock: (iso) => (iso ? `CLK(${iso})` : "--:--:--"),
  formatMonitorLatency: (ms) => `${ms}ms`,
  syncTampermonkeyHelper: () => {},
  splitStepNoteAndDetail: (st) => ({ shortNote: st.note || "", detailNote: "" }),
  getOrderedPlanSteps: (plan) =>
    (plan.steps || []).map((st, i) => ({
      st,
      isActionable: st.action !== "GIỮ NGUYÊN Đ1",
      actionKey: `${st.code}:${i}`,
      hotness: null,
    })),
  renderVariantControls: () => {},
  notifyShareSourceChanged: () => {},
  renderBackupModeBar: () => {},
  renderEditStabilityBar: () => {},
  renderFriendMatchBar: () => {},
  renderPlanDock: () => {},
  readFilterFromControls: () => ({}),
  applyFilterToControls: () => {},
  resetVariantState: () => { sandbox.state.solveSeq += 1; },
  renderApp: () => { renderAppCount += 1; },
  syncSelectedPlanReminders: () => {},
  pulsePlanRank: () => {},
  updateDrawerLiveStatus: () => {},
  applyDeploymentModeUi: () => {},
  stopScanProgressStream: () => {},
  applyBkalAutoDefaults: () => {},
  syncCalendarModalUi: () => {},
  refreshCalendarPreview: async () => {},
  enterWorkspaceFromScanScreen: () => {},
  handleSessionExpired: () => {},
  isScanStreamActive: () => false,
  renderScanProgressUi: () => {},
  renderScanScreen: (mode, scan) => {
    sandbox.state.scanScreenMode = mode;
    scanScreenCalls.push({ mode, scan });
  },
  renderInlineScanBanner: (mode, scan) => {
    inlineBannerCalls.push({ mode, scan });
  },
  monitorState: { eventSource: null },
  appErrorOverlayDepth: 0,
  appErrorOverlayOpen: false,
  errRecovery: {
    connState: "",
    connectionLost: false,
    bootFailed: false,
    healthBackoffIndex: 0,
    healthProbeInFlight: false,
    healthReconnectTimer: null,
    healthProbeAbort: null,
    overlayDismissible: false,
    pendingResetScope: "corrupt",
    corruptStorageKeys: [],
    overlayTriggerEl: null,
  },
  state: {
    hasWorkspace: true,
    selectedRank: 1,
    solveSeq: 1,
    isSolving: false,
    pendingSolve: false,
    solveDebounceTimer: null,
    stepsSortMode: "hot",
    stepsKeepExpanded: false,
    scanRunToken: 1,
    handledDoneScanToken: 0,
    scanInlineMode: false,
    scanScreenMode: "hidden",
    activeScanOnlyCodes: [],
    activeScanTkbOnly: false,
    quickRefreshCodes: [],
    tkbOnlyScan: false,
    lastScanMeta: { tkbOnly: true, onlyCodes: [] },
    excludedCodes: new Set(),
    workspaceMeta: { term: "HK262" },
    gpa: { initializedKey: null },
    calExport: { source: "current_tkb", pasteExpanded: false },
    compareModal: { rankA: 1, rankB: 2 },
    activeVariantByRank: {},
    result: { clusters: [] },
  },
};

vm.runInNewContext(
  code +
    "\nglobalThis.__api = { EXCLUDED_CATEGORY_ORDER, FORCE_INCLUDABLE_EXCLUDED_CATS, inferExcludedCategory, stopHealthReconnectLoop, markConnectionRecoveredIfNeeded, probeServerHealth, showAppErrorOverlay, hideAppErrorOverlay, readStepChecks, renderSelectedPlanStage, renderD2StepsChecklist, runSolve, handleScanStatusUpdate, handleExportPlan, renderComparePlansContent, renderMonitorSparkline };",
  sandbox
);
const api = sandbox.__api;

(async () => {
  // 1. H-BUG-1: #btnCopyAllCodes works with actionableItems including HỦY MÔN Đ1
  const planSteps = {
    cluster_id: "c1",
    steps: [
      { step: "Bước 9", action: "ĐĂNG KÝ MỚI Đ2", code: "CO2013", name: "CSDL", credits: 4, to_group: "L01", seats: "10/50", schedule: "T2" },
      { step: "Bước 8", action: "ĐỔI NHÓM Đ1", code: "MT1003", name: "Giải tích", credits: 4, from_group: "A01", to_group: "A02", seats: "5/50", schedule: "T3" },
      { step: "Bước 7", action: "HỦY MÔN Đ1", code: "PH1003", name: "Vật lý", credits: 4, from_group: "L03", to_group: "", seats: "-", schedule: "-" },
    ],
  };
  api.renderD2StepsChecklist(planSteps);
  dom.btnCopyAllCodes.onclick();
  assert.strictEqual(copiedTexts.length, 1);
  assert.strictEqual(
    copiedTexts[0],
    "Bước 1: CO2013 (L01) - CSDL\nBước 2: MT1003 (A01 -> A02) - Giải tích\nBước 3: PH1003 (Hủy L03) - Vật lý"
  );

  // 2. M-FE-3: readStepChecks safely returns {} on "null" / "[]" / corrupt JSON
  lsStore.set("hcmut_d2_checks::HK262::c1", "null");
  eqJson(api.readStepChecks(planSteps), {});
  lsStore.set("hcmut_d2_checks::HK262::c1", "[1,2]");
  eqJson(api.readStepChecks(planSteps), {});
  lsStore.set("hcmut_d2_checks::HK262::c1", "{bad");
  eqJson(api.readStepChecks(planSteps), {});

  // 3. L-FE: time_conflict category excluded from FORCE_INCLUDABLE_EXCLUDED_CATS
  assert(api.EXCLUDED_CATEGORY_ORDER.includes("time_conflict"));
  assert(!api.FORCE_INCLUDABLE_EXCLUDED_CATS.has("time_conflict"));
  assert.strictEqual(api.inferExcludedCategory({ code: "CO3065", category: "time_conflict", reason: "Trùng giờ bận" }), "time_conflict");

  // 4. L-FE: 0 plans clears mobileAgendaList, mobileDayTabs, stepsKeepDetails, stepsKeepTableBody, tabStepsCount
  dom.mobileAgendaList.innerHTML = "<div>stale</div>";
  dom.mobileDayTabs.innerHTML = "<button>stale</button>";
  dom.stepsKeepDetails.hidden = false;
  dom.stepsKeepDetails.open = true;
  dom.stepsKeepTableBody.innerHTML = "<tr>stale</tr>";
  dom.tabStepsCount.hidden = false;
  dom.tabStepsCount.textContent = "5";
  sandbox.state._plan = null;
  sandbox.state.result = { clusters: [] };
  api.renderSelectedPlanStage();
  assert.strictEqual(dom.mobileAgendaList.innerHTML, "");
  assert.strictEqual(dom.mobileDayTabs.innerHTML, "");
  assert.strictEqual(dom.stepsKeepDetails.hidden, true);
  assert.strictEqual(dom.stepsKeepDetails.open, false);
  assert.strictEqual(dom.stepsKeepTableBody.innerHTML, "");
  assert.strictEqual(dom.tabStepsCount.hidden, true);
  assert.strictEqual(dom.tabStepsCount.textContent, "0");

  // 5. L-FE: showAppErrorOverlay & hideAppErrorOverlay no-op when dataset.errorKind === "asset"
  dom.appErrorOverlay.hidden = false;
  dom.appErrorOverlay.dataset.errorKind = "asset";
  dom.appErrorTitle.textContent = "ASSET BROKEN";
  api.showAppErrorOverlay({ kind: "runtime", title: "OVERWRITE", force: true });
  assert.strictEqual(dom.appErrorTitle.textContent, "ASSET BROKEN");
  api.hideAppErrorOverlay(false);
  assert.strictEqual(dom.appErrorOverlay.hidden, false, "Asset fallback overlay must not be hidden");
  dom.appErrorOverlay.dataset.errorKind = "";
  dom.appErrorOverlay.hidden = true;

  // 6. M-FE-1: handleScanStatusUpdate idle -> recoverable error; done + refreshState reject -> error
  sandbox.state.scanScreenMode = "running";
  sandbox.state.scanInlineMode = false;
  await api.handleScanStatusUpdate({ status: "idle" }, 1);
  assert.strictEqual(sandbox.state.scanScreenMode, "error");
  assert.strictEqual(sandbox.state.lastScanMeta.tkbOnly, true, "Must preserve lastScanMeta CTĐT/TKB UI");

  sandbox.state.scanRunToken = 2;
  sandbox.state.scanScreenMode = "running";
  refreshStateImpl = async () => { throw new Error("boom refresh"); };
  await api.handleScanStatusUpdate({ status: "done" }, 2);
  assert.strictEqual(sandbox.state.scanScreenMode, "error");
  assert(scanScreenCalls[scanScreenCalls.length - 1].scan.error.includes("boom refresh"));
  refreshStateImpl = async () => {};

  // 7. M-FE-2: external abort from stopHealthReconnectLoop does NOT flip connectionLost back to true
  sandbox.errRecovery.connectionLost = true;
  fetchImpl = (_url, opts) => new Promise((_res, rej) => {
    opts.signal.addEventListener("abort", () => {
      const err = new Error("Aborted");
      err.name = "AbortError";
      rej(err);
    });
  });
  const probePromise = api.probeServerHealth({ manual: false });
  api.markConnectionRecoveredIfNeeded();
  const probeRes = await probePromise;
  assert.strictEqual(probeRes, false);
  assert.strictEqual(sandbox.errRecovery.connectionLost, false, "External abort must not re-set connectionLost");
  assert.strictEqual(sandbox.errRecovery.connState, "recovered");

  // M-FE-2: prevBackoff preserved across failing refreshState when bootFailed=true
  sandbox.errRecovery.bootFailed = true;
  sandbox.errRecovery.connectionLost = true;
  sandbox.errRecovery.healthBackoffIndex = 1;
  fetchImpl = async () => ({ ok: true, status: 200, json: async () => ({ status: "ok", maintenance: false }) });
  refreshStateImpl = async () => { throw new Error("state 500"); };
  const bootFailRes = await api.probeServerHealth({ manual: false });
  assert.strictEqual(bootFailRes, false);
  assert.strictEqual(sandbox.errRecovery.healthBackoffIndex, 2, "Backoff must increment from prevBackoff=1 to 2");
  api.stopHealthReconnectLoop();
  refreshStateImpl = async () => {};
  const bootOkRes = await api.probeServerHealth({ manual: false });
  assert.strictEqual(bootOkRes, true);
  assert.strictEqual(sandbox.errRecovery.healthBackoffIndex, 0);
  assert.strictEqual(sandbox.errRecovery.bootFailed, false);

  // 8. M-FE-4: runSolve drops stale response when solveSeq changes mid-flight
  let resolveSolve = null;
  apiPostImpl = () => new Promise((r) => { resolveSolve = r; });
  sandbox.state.hasWorkspace = true;
  sandbox.state.solveSeq = 10;
  renderAppCount = 0;
  const solvePromise = api.runSolve();
  sandbox.state.solveSeq = 11; // Workspace changed while solve in flight
  resolveSolve({ filter: { min_credits: 12 }, result: { clusters: [{ rank: 1 }] } });
  await solvePromise;
  assert.strictEqual(renderAppCount, 0, "Stale runSolve response must NOT render");

  // 9. M-FE-5: handleExportPlan catches errors and shows error toast
  apiPostImpl = async () => { throw new Error("HTTP 500"); };
  toasts.length = 0;
  await api.handleExportPlan();
  assert(toasts.some((t) => t.t === "error" && t.m.includes("HTTP 500")));

  // 10. M-FE-6: renderMonitorSparkline reads s.at & uses var(--fs-xs); Compare grid supports Period 1 + CN
  api.renderMonitorSparkline([]);
  assert(dom.monitorSparkline.innerHTML.includes("var(--fs-xs)"));
  api.renderMonitorSparkline([{ at: "2026-12-08T10:00:00+07:00", status: "UP", latency_ms: 120 }]);
  assert(dom.monitorSparkline.innerHTML.includes("CLK(2026-12-08T10:00:00+07:00)"));

  sandbox.state.result = {
    clusters: [
      {
        rank: 1,
        total_credits: 4,
        rubric_score: 90,
        d1_edits: 0,
        campus_switches: 0,
        free_days: 4,
        heavy_count: 0,
        added_courses: [{ code: "CO2013", name: "CSDL", group: "L01" }],
        day_schedule: { "2": [{ code: "CO2013", name: "CSDL", group: "L01", start: 1, end: 2 }] },
      },
      {
        rank: 2,
        total_credits: 4,
        rubric_score: 85,
        d1_edits: 0,
        campus_switches: 0,
        free_days: 4,
        heavy_count: 0,
        added_courses: [{ code: "CO2013", name: "CSDL", group: "L02" }],
        day_schedule: { "8": [{ code: "CO2013", name: "CSDL", group: "L02", start: 2, end: 4 }] },
      },
    ],
  };
  dom.cmpSelectA.value = "1";
  dom.cmpSelectB.value = "2";
  api.renderComparePlansContent();
  assert(dom.cmpDiffGrid.innerHTML.includes(">CN</div>"), "Compare grid must add CN column for Sunday");
  assert(dom.cmpDiffGrid.innerHTML.includes("grid-row:2 / span 2"), "Period 1 must render on grid-row:2, not header row 1");
  assert(!dom.cmpCourseDiff.innerHTML.includes("11.5px"), "Compare diff must not use 11.5px");

  console.log(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


def test_slice3_frontend_audit_regressions() -> None:
    """Cover Share->TM week_list, quick export preview refresh, GSI cleanup, dot-hint, header pill, feesPending, and Roadmap SAT."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")

    # 1. Static HTML placeholders cleared and all 3 asset cache-busters synced
    assert 'id="headerTermPill" hidden></span>' in html
    assert 'id="calDkmhTitle">Đợt ĐKMH</strong>' in html
    assert 'id="calDkmhTitle">HK262_D2' not in html
    m_css = re.search(r"/static/styles\.css\?v=(\w+)", html)
    m_sfx = re.search(r"/static/sfx\.js\?v=(\w+)", html)
    m_app = re.search(r"/static/app\.js\?v=(\w+)", html)
    assert m_css and m_sfx and m_app
    assert m_css.group(1) == m_sfx.group(1) == m_app.group(1) == "20261231monitorradar"

    # 2. Share->TM reads week_list before weeks fallback
    assert "Array.isArray(s.week_list) ? s.week_list : Array.isArray(s.weeks) ? s.weeks : []" in js

    # 3. Quick export sets plan source, collapses paste mode, and awaits preview refresh
    quick_ics_idx = js.index('$("btnQuickExportIcs")?.addEventListener')
    quick_ics_blk = js[quick_ics_idx : quick_ics_idx + 520]
    assert 'state.calExport.source = "plan";' in quick_ics_blk
    assert "state.calExport.pasteExpanded = false;" in quick_ics_blk
    assert 'await refreshCalendarPreview("plan");' in quick_ics_blk

    quick_gcal_idx = js.index('$("btnQuickExportGcal")?.addEventListener')
    quick_gcal_blk = js[quick_gcal_idx : quick_gcal_idx + 600]
    assert 'await refreshCalendarPreview("plan");' in quick_gcal_blk

    # 4. GSI load failure clears gsiLoadPromise and removes failed <script>
    gsi_idx = js.index("function loadGoogleGsiScript()")
    gsi_blk = js[gsi_idx : gsi_idx + 1200]
    assert "state.calExport.gsiLoadPromise = null;" in gsi_blk
    assert "node.remove()" in gsi_blk

    # 5. Paste toggle refreshes preview when collapsed
    paste_idx = js.index('$("btnToggleCalPaste")?.addEventListener')
    paste_blk = js[paste_idx : paste_idx + 300]
    assert "else refreshCalendarPreview();" in paste_blk

    # 6. Dot-hint helpers prevent stale dot leak on full rescan and retry
    assert "function resetLoginModalTransientState(" in js
    assert "function resolveLoginModalDotHint()" in js
    assert "function resetWorkspaceTransientUiState()" in js
    assert 'state.quickRefreshDotHint = state.workspaceMeta?.dot_dk_name || "";' in js
    assert js.count("meta.onlyCodes?.length ? state.workspaceMeta?.dot_dk_name") == 2
    assert "closeCoursePopover(true)" in js

    # 7. #headerTermPill hides when missing meta and has no HK262 fallback
    assert 'meta.dot_dk_name || meta.term || "HK262"' not in js
    assert 'rawDot.replaceAll("_", " ")' in js

    # 8. data-fees-pending cleared on invalid budget and current solve error
    solve_idx = js.index("async function runSolve(")
    solve_blk = js[solve_idx : solve_idx + 1500]
    assert solve_blk.count("delete document.body.dataset.feesPending;") >= 2

    # 9. Expanded Roadmap block auto-rechecks SAT once per (satSig, category)
    assert 'let roadmapSatLastAutoKey = "";' in js
    assert 'const autoKey = `${satSig}::${String(expBlk.category || "")}`;' in js
    assert "triggerRoadmapBlockSatCheck(expBlk, false);" in js

    # 10. Repair dialog guards optional origin?.isConnected and expired scan resets examSchedule
    assert "if (origin?.isConnected && origin.getClientRects().length) origin.focus();" in js
    assert js.count("if (!state.hasMybkSession && state.examSchedule) resetExamSchedule();") >= 2


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_monitor_peak_start_rejects_missing_or_invalid_iso_node() -> None:
    script = (
        _SLICE_HELPER_JS
        + r"""
const code = sliceBetween("function formatPeakStartShort(", "function getMonitorStatusMeta(");
const context = { console };
vm.runInNewContext(code + "\nglobalThis.formatPeakStartShort = formatPeakStartShort;", context);
const cases = [
  [undefined, "--"],
  [null, "--"],
  ["", "--"],
  ["not-an-iso", "--"],
  ["2026-02-31T09:00:00+07:00", "--"],
  ["2026-12-08T09:07:00+07:00", "09:07 08/12"],
];
for (const [input, expected] of cases) {
  assert.strictEqual(context.formatPeakStartShort(input), expected);
}
console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_monitor_check_now_finally_restores_button_for_missing_monitor_payload_node() -> None:
    script = (
        _SLICE_HELPER_JS
        + r"""
(async () => {
const stateCode = sliceBetween("const monitorState = {", "function loadMonitorAlertPref(");
const syncCode = sliceBetween("function syncMonitorCheckButtonUi(", "function applyMonitorSnapshot(");
const handlerCode = sliceBetween(
  '$("btnMonitorCheckNow")?.addEventListener("click"',
  "function ensureMybkMonitorStreamRunning("
);
const button = {
  disabled: false,
  textContent: "",
  addEventListener(_event, listener) {
    this.listener = listener;
  },
};
const dom = { btnMonitorCheckNow: button };
const $ = (id) => dom[id] || null;
const toasts = [];
const context = {
  console,
  $,
  apiPost: async () => ({}),
  showToast: (message, tone) => toasts.push({ message, tone }),
  sfx: () => ({ playTap() {} }),
  setInterval: (fn) => {
    context.intervalFn = fn;
    return 1;
  },
  clearInterval: () => {},
};
vm.runInNewContext(
  `${stateCode}\n${syncCode}\n${handlerCode}\nglobalThis.monitorState = monitorState;`,
  context
);

let resolvePending;
context.apiPost = () => new Promise((resolve) => {
  resolvePending = resolve;
});
const pending = button.listener();
assert.strictEqual(button.disabled, true);
assert.strictEqual(button.textContent, "Đang đo...");
context.monitorState.snapshot = { probe_in_flight: false };
context.syncMonitorCheckButtonUi();
assert.strictEqual(button.textContent, "Đang đo...", "Concurrent sync must preserve manual loading");
resolvePending({ ok: true, accepted: true });
await pending;
assert.strictEqual(context.monitorState.checkNowInFlight, false);
assert.strictEqual(button.disabled, false);
assert.strictEqual(button.textContent, "Kiểm tra");

context.apiPost = async () => ({ ok: true, accepted: false, retry_after_s: 4 });
await button.listener();
assert.strictEqual(context.monitorState.checkNowInFlight, false);
assert.strictEqual(button.disabled, true);
assert.match(button.textContent, /^Đợi \d+s$/);
const cooldownUntil = context.monitorState.cooldownUntil;
context.startMonitorCooldownTicker(0);
assert.strictEqual(context.monitorState.cooldownUntil, cooldownUntil, "Stale zero cooldown must not erase active deadline");
assert.strictEqual(button.disabled, true);
assert.strictEqual(button.textContent, "Đợi 4s");
assert.strictEqual(toasts.length, 1);
context.monitorState.cooldownUntil = 0;
console.log(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_seat_radar_discover_signature_includes_workspace_epoch_node() -> None:
    script = (
        _SLICE_HELPER_JS
        + r"""
(async () => {
const code = sliceBetween("async function openRadarModal(", "function closeRadarModal(");
const modal = { hidden: true };
const dom = { radarModal: modal };
const calls = [];
const context = {
  console,
  document: { activeElement: null },
  $: (id) => dom[id] || null,
  openModal: () => {},
  renderRadarTopBadge: () => {},
  sfx: () => ({ playPop() {} }),
  refreshRadarState: async () => {},
  runRadarDiscover: (opts) => calls.push({ silent: opts.silent }),
  state: {
    hasWorkspace: true,
    workspaceEpoch: 11,
    workspaceMeta: { term: "HK262" },
    selectedRank: 1,
    result: { clusters: [{ rubric_score: 80 }] },
  },
  radarState: { lastDiscoverSig: "" },
};
vm.runInNewContext(
  `${code}\nglobalThis.openRadarModal = openRadarModal; globalThis.radarState = radarState;`,
  context
);

await context.openRadarModal();
assert.strictEqual(calls.length, 1);
context.state.workspaceEpoch = 12;
await context.openRadarModal();
assert.strictEqual(calls.length, 2, "Workspace epoch changes must rediscover");
context.state.workspaceMeta.term = "HK263";
await context.openRadarModal();
assert.strictEqual(calls.length, 3, "Term changes must produce a distinct signature");
console.log(JSON.stringify({ ok: true }));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True


@pytest.mark.skipif(not _NODE_AVAILABLE, reason="node not installed")
def test_seat_radar_open_login_resets_modal_transients_node() -> None:
    script = (
        _SLICE_HELPER_JS
        + r"""
const listenerCode = sliceBetween(
  '$("btnRadarOpenLogin")?.addEventListener("click"',
  '$("btnRadarToggleOpts")?.addEventListener("click"'
);
const elements = {
  radarModal: { hidden: false },
  loginModal: {},
  btnRadarOpenLogin: {},
  btnOpenLogin: {},
  quickRefreshBanner: { hidden: false },
  inpDotHint: { textContent: "stale dot" },
  loginFormError: { textContent: "stale error" },
};
const calls = [];
const $ = (id) => elements[id] || null;
const resetLoginModalTransientState = () => {
  calls.push("reset");
  elements.quickRefreshBanner.hidden = true;
  elements.inpDotHint.textContent = "";
  elements.loginFormError.textContent = "";
};
const applyDeploymentModeUi = () => calls.push("mode");
const openModal = (modal, trigger) => {
  calls.push("open");
  modal.hidden = false;
  assert.strictEqual(trigger, elements.btnRadarOpenLogin);
};
const closeRadarModal = () => {
  calls.push("close");
  elements.radarModal.hidden = true;
};
elements.btnOpenLogin.addEventListener = (_event, listener) => {
  elements.btnOpenLogin.listener = listener;
};
elements.btnOpenLogin.click = () => {
  calls.push("delegate");
  elements.btnOpenLogin.listener();
};
elements.btnOpenLogin.listener = () => {
  resetLoginModalTransientState();
  applyDeploymentModeUi();
};
elements.btnRadarOpenLogin.addEventListener = (_event, listener) => {
  elements.btnRadarOpenLogin.listener = listener;
};
const context = {
  console,
  $,
  closeRadarModal,
  resetLoginModalTransientState,
  applyDeploymentModeUi,
  openModal,
};
vm.runInNewContext(listenerCode, context);

elements.btnRadarOpenLogin.listener();
assert.deepStrictEqual(calls, ["close", "delegate", "reset", "mode"]);
assert.strictEqual(elements.radarModal.hidden, true);

elements.btnOpenLogin.click = null;
delete elements.btnOpenLogin;
calls.length = 0;
elements.radarModal.hidden = false;
elements.quickRefreshBanner.hidden = false;
elements.inpDotHint.textContent = "stale dot";
elements.loginFormError.textContent = "stale error";
elements.btnRadarOpenLogin.listener();
assert.deepStrictEqual(calls, ["close", "reset", "mode", "open"]);
assert.strictEqual(elements.radarModal.hidden, true);
assert.strictEqual(elements.quickRefreshBanner.hidden, true);
assert.strictEqual(elements.inpDotHint.textContent, "");
assert.strictEqual(elements.loginFormError.textContent, "");
console.log(JSON.stringify({ ok: true }));
"""
    )
    assert _run_node(script, {"appJsPath": str(APP_JS)})["ok"] is True

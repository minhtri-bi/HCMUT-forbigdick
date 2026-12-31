# BK Plan Architecture & Graphify Code-Graph Map

Generated from the offline AST Graphify index (`.graphify/graphify-out/graph.json`) on `origin/main` so parallel OMP agents can locate owning seams, assess blast radius, and slice work safely without duplicating rules.

## 1. Graphify Snapshot Metadata

- **Git HEAD**: `ab0f4df` (`ci: pin actions/checkout@v7.0.1 and astral-sh/setup-uv@v7 by commit SHA`)
- **Indexed source**: `src/hcmut_planner` (`124` code files scanned in `meta.json`; Graphify CLI discovered `132` code files)
- **AST graph size**: `4,033` nodes, `11,976` edges (`--code-only --no-cluster`)
- **Note**: Graphify skips CSS partials (`36` files) and flags `web/css/00_tokens.css` as potentially sensitive; confirm CSS and dynamic JS dispatch directly in source.
- **Refresh & query commands** (0 LLM tokens, offline):
  ```bash
  uv run python scripts/refresh_graphify.py extract --force
  uv run python scripts/refresh_graphify.py check-fresh
  uv run python scripts/refresh_graphify.py affected <symbol> --depth 2
  uv run python scripts/refresh_graphify.py path <from_symbol> <to_symbol>
  uv run python scripts/refresh_graphify.py god-nodes --top 20
  ```

## 2. 6-Layer Python DAG & Web Subsystems

Strictly acyclic imports: each Python layer imports only from the same layer or lower (`L0 -> L1 -> L2 -> L3 -> L4 -> L5`). No network clients in `L0–L3` except `catalog/sync.py`.

| Layer | Directory (`src/hcmut_planner/`) | Files | Lines | Largest File | Core Ownership |
| --- | --- | ---: | ---: | --- | --- |
| L0 | `domain/` | 6 | 2,372 | `domain/schedule.py` (711L) | Pure models (`models.py`), week-aware schedule math (`schedule.py`), canonical semester/date math (`calendar_math.py`, incl. `now_vn_iso`, `parse_vn_datetime`, `resolve_current_term`, `advance_term`), Vietnamese text folding (`text.py`), grade helpers (`grade.py`). |
| L1 | `rules/` | 13 | 10,300 | `rules/zero_credit.py` (1,608L) | Academic policy, quotas (`quotas.py`), TCTD (`tctd.py`), tracks (`tracks.py`), tuition (`tuition.py`), GPA (`gpa.py`), standing (`standing.py`), registration profile (`registration_profile.py`), roadmap (`roadmap.py`). |
| L2 | `catalog/` | 8 | 6,617 | `catalog/pdf_layout.py` (1,834L) | Curriculum parsing/matching (`parser.py`, `pdf_layout.py`, `matcher.py`), category classification (`course_categories.py`), packaged store (`store.py`), demo builder (`demo.py`), catalog sync (`sync.py`). |
| L3 | `planner/` | 16 | 10,448 | `planner/solver.py` (1,887L) | Eligibility (`eligibility.py`), conflicts (`conflicts.py`), constraints (`constraints.py`), OR-Tools solver (`solver.py`), rubric/scoring (`rubric.py`, `scoring.py`), cluster/variants/repair, ICS export (`calendar_ics.py`), upgrade radar. |
| L4 | `mybk/` | 17 | 14,344 | `mybk/parsers.py` (1,956L) | Read-only MyBK acquisition & security (`security.py`, `http_client.py`), scanning & split fetch stages (`scanner.py` 1,364L, `ctdt_tkb_fetch.py` 629L, `quick_refresh.py` 444L, `dkmh_scraper.py`), DKMH round selection (`dot_selection.py`), HTML/TKB parsing (`parsers.py`, `tkb_paste_parser.py`), enrichment, monitor/health, seat radar, Discord webhooks. |
| L5 | `app/` | 21 | 10,781 | `app/radar_manager.py` (1,740L) | HTTP server & dispatch (`server.py`, `http_dispatch.py`), public/workspace/planner/monitor/radar route modules (`routes_*.py`), session orchestration (`session_runner.py`, `queues.py`, `sse.py`), state/storage (`state.py`, `workspace_store.py`), campus news/scene adapters. |
| Entry | `cli.py`, `webapp.py`, `__init__.py` | 3 | 111 | `cli.py` (95L) | CLI/web launch wrappers only; do not import upward from layers. |
| Web (root) | `web/` | 4 | 8,666 | `web/index.html` (4,396L) | HTML shell, `changelog.json`, `docs.html`, `sfx.js`, plus generated bundles (`app.js`, `styles.css`, `bkplan-dkmh-highlighter.user.js` — exempt from line cap, never edit directly). |
| Web JS | `web/js/` | 27 | 30,385 | `web/js/07_course_popover_and_flows.js` (1,919L) | Ordered zero-import browser modules (`00_schedule_primitives.js` through `17_help_updates_and_boot.js`, with split `04a..04f`, `06a..06c`, `09a..09b`), bundled by `scripts/build_web_bundle.py`. |
| Web CSS | `web/css/` | 21 | 25,680 | `web/css/02_landing_and_scan.css` (1,998L) | Ordered CSS partials (`00_tokens.css` through `11_accessibility.css`, with split `03a..03d`, `05a..05c`); no `@import`. |
| Web TM | `web/tm/` | 11 | 5,715 | `web/tm/04c_dom_screen3_assistant.js` (1,021L) | Read-only Tampermonkey v1.2.8 userscript sources (`00_meta.js` through `05_hud_ui.js`, with split `04a..04e`, plus `styles.css`); keep strict 1 `.click(` guard and 3-way version sync (`00_meta.js`, `01_readonly_guard.js`, `web/js/04f_tampermonkey.js`). |

Test suite footprint: `79` `tests/test_*.py` files.
Manifest bundler: `scripts/build_web_bundle.py` (`1,618L` — emits `27` JS modules, `21` CSS partials, `11` TM sources).

## 3. Top 20 Graphify God-Nodes

Run `uv run python scripts/refresh_graphify.py affected "<symbol>" --depth 2` and inspect direct callers in source **before** changing any symbol below:

| Rank | Symbol | Edges | Layer / Owner |
| ---: | --- | ---: | --- |
| 1 | `AppState` | 140 | `app/state.py` |
| 2 | `WorkspaceSection` | 96 | `domain/models.py` |
| 3 | `WorkspaceData` | 88 | `domain/models.py` |
| 4 | `InteractiveFilter` | 73 | `domain/models.py` |
| 5 | `fold_vi()` | 73 | `domain/text.py` |
| 6 | `escapeHtml()` | 72 | `web/js/02_state_and_recovery.js` (bundled as `web/app.js`) |
| 7 | `_prepare_solve_context()` | 67 | `planner/eligibility.py` |
| 8 | `SolveContext` | 55 | `planner/context.py` |
| 9 | `WorkspaceCourse` | 53 | `domain/models.py` |
| 10 | `MybkHealthMonitor` | 53 | `mybk/monitor.py` |
| 11 | `showToast()` | 51 | `web/js/02_state_and_recovery.js` (bundled as `web/app.js`) |
| 12 | `_scan_mybk_via_http()` | 49 | `mybk/scanner.py` |
| 13 | `make_handler()` | 47 | `app/server.py` |
| 14 | `WorkspaceStore` | 44 | `app/workspace_store.py` |
| 15 | `CourseConstraintSpec` | 43 | `planner/constraints.py` |
| 16 | `ScanProgress` | 42 | `mybk/http_client.py` |
| 17 | `ServerContext` | 41 | `app/routes_context.py` |
| 18 | `SessionRadarManager` | 40 | `app/radar_manager.py` |
| 19 | `_ReadOnlyHttpClient` | 39 | `mybk/http_client.py` |
| 20 | `apiPost()` | 39 | `web/js/03_api_and_filters.js` (bundled as `web/app.js`) |

## 4. `MAX_SOURCE_LINES = 2000` Hotspot & God-Function Register

`scripts/check_harness.py` rejects net-positive edits to handwritten `.py`, `.js`, and `.css` files exceeding `2,000` lines. Extract a coherent responsibility beside the owner (never arbitrary line chunks) before adding code to any near-ceiling file.

### Files Currently Exceeding 2,000 Lines (0 hard blockers)

All 7 former `> 2,000L` blockers were decomposed cleanly across Waves 2 & 3 (`42eb32d`, `97c57bd`, `e3e22a4`, `2b9ceb9`, `51b7fbd`):
- `mybk/scanner.py` (`2,247L` -> `1,364L`) + `mybk/ctdt_tkb_fetch.py` (`629L`) + `mybk/quick_refresh.py` (`444L`)
- `web/tm/04_dom_scanners.js` (`2,649L`) -> `04a_dom_surfaces.js` (`425L`), `04b_dom_screen1_screen2.js` (`569L`), `04c_dom_screen3_assistant.js` (`1,021L`), `04d_dom_screen3_highlighters.js` (`454L`), `04e_dom_orchestrator.js` (`180L`)
- `web/js/04_planner_grid.js` (`3,277L`) -> `04a_planner_shell.js` (`523L`), `04b_rubric_summer_rails.js` (`647L`), `04c_solve_variants.js` (`471L`), `04d_grid_rendering.js` (`761L`), `04e_smart_profile_registration.js` (`523L`), `04f_tampermonkey.js` (`352L`)
- `web/css/03_planner_and_timetable.css` (`4,161L`) -> `03a_planner_workspace_and_rail.css` (`1,071L`), `03b_planner_stage_and_timetable.css` (`1,279L`), `03c_planner_popovers_and_blocks.css` (`1,241L`), `03d_planner_rescue_and_glow.css` (`570L`)
- `web/css/05_modals_and_drawers.css` (`3,944L`) -> `05a_drawers_and_login_modals.css` (`1,754L`), `05b_tctd_and_share_modals.css` (`927L`), `05c_wallpaper_exporter_modal.css` (`1,263L`)
- `web/js/06_gpa_studio.js` (`3,525L`) -> `06a_gpa_engine.js` (`1,139L`), `06b_gpa_rendering.js` (`1,266L`), `06c_gpa_audit_and_events.js` (`1,120L`)
- `web/js/09_course_picker_and_scan.js` (`2,407L`) -> `09a_tctd_picker_and_modals.js` (`909L`), `09b_scan_flow_and_actions.js` (`1,498L`)

### Near-Ceiling Files (1,700–2,000 Lines — 16 files)

| Lines | Path | Note |
| ---: | --- | --- |
| 1,998 | `src/hcmut_planner/web/css/02_landing_and_scan.css` | **2 lines of headroom** — split before adding rules. |
| 1,956 | `src/hcmut_planner/web/css/10_responsive.css` | 44 lines of headroom. |
| 1,956 | `src/hcmut_planner/mybk/parsers.py` | 44 lines of headroom. |
| 1,919 | `src/hcmut_planner/web/js/07_course_popover_and_flows.js` | 81 lines of headroom. |
| 1,904 | `src/hcmut_planner/mybk/http_client.py` | 96 lines of headroom. |
| 1,887 | `src/hcmut_planner/planner/solver.py` | 113 lines of headroom. |
| 1,865 | `src/hcmut_planner/mybk/seat_radar.py` | 135 lines of headroom. |
| 1,834 | `src/hcmut_planner/catalog/pdf_layout.py` | 166 lines of headroom. |
| 1,828 | `src/hcmut_planner/web/css/07_gpa_studio.css` | 172 lines of headroom. |
| 1,788 | `src/hcmut_planner/planner/eligibility.py` | 212 lines of headroom. |
| 1,754 | `src/hcmut_planner/web/js/01_theme_studio.js` | 246 lines of headroom. |
| 1,754 | `src/hcmut_planner/web/css/05a_drawers_and_login_modals.css` | 246 lines of headroom. |
| 1,742 | `src/hcmut_planner/web/js/08_events_and_program_explorer.js` | 258 lines of headroom. |
| 1,740 | `src/hcmut_planner/app/radar_manager.py` | 260 lines of headroom. |
| 1,734 | `src/hcmut_planner/web/css/01_base_and_shell.css` | 266 lines of headroom. |
| 1,732 | `src/hcmut_planner/web/css/04_dkmh_steps_and_excluded.css` | 268 lines of headroom. |

Also notable outside `src/`: `scripts/build_web_bundle.py` (`1,618L`).

### Largest Python Functions (>= 350 Lines — 20 functions)

Deferred maintainability candidates (none block current CI):

| Lines | Location | Function |
| ---: | --- | --- |
| 1,499 | `planner/eligibility.py:189` | `_prepare_solve_context()` |
| 959 | `planner/rubric.py:396` | `score_plan_rubric()` |
| 891 | `rules/quotas.py:62` | `compute_canonical_block_quotas()` |
| 683 | `rules/gpa.py:623` | `build_gpa_workspace_summary()` |
| 674 | `app/server.py:103` | `make_handler()` |
| 653 | `mybk/scanner.py:496` | `_scan_mybk_via_http()` |
| 577 | `catalog/pdf_layout.py:859` | `parse_curriculum_pdf()` |
| 574 | `catalog/parser.py:306` | `build_catalog_bundle()` |
| 563 | `mybk/ctdt_tkb_fetch.py:67` | `fetch_ctdt_and_tkb_via_http()` |
| 524 | `planner/cluster.py:260` | `_build_cluster_from_assignment()` |
| 502 | `mybk/enrichment.py:243` | `_prepare_course_enrichment()` |
| 432 | `rules/registration_profile.py:145` | `infer_student_registration_profile()` |
| 407 | `planner/calendar_ics.py:533` | `build_calendar_export_bundle()` |
| 406 | `planner/solver.py:1421` | `assemble()` |
| 405 | `catalog/demo.py:49` | `build_demo_workspace_for_program()` |
| 376 | `mybk/quick_refresh.py:69` | `quick_refresh_dkmh_via_http()` |
| 366 | `mybk/dkmh_scraper.py:302` | `scrape()` |
| 358 | `app/session_runner.py:668` | `start_scan()` |
| 354 | `app/routes_workspace.py:211` | `handle_post()` |
| 351 | `rules/tctd.py:492` | `audit_tctd_progress()` |

## 5. Parallel OMP Safe-Slicing Matrix

Use this matrix when decomposing work into parallel worktrees coordinated via Substate (`AGENTS.md` §7):

| Workstream Domain | Owned Source Paths | Parallel Safe? | Serialized Dependencies / Locks |
| --- | --- | --- | --- |
| Domain / term / text math | `domain/text.py`, `domain/calendar_math.py`, `domain/schedule.py` | Yes (disjoint from UI/TM) | Avoid concurrent edits to `domain/models.py`; rebuild Graphify after merge. |
| Rules / academic policy | `rules/*.py` | Yes (per policy module) | Coordinate `rules/__init__.py` exports and downstream `planner/` assertions. |
| Catalog / demo data | `catalog/*.py` | Yes | Only one owner on `catalog/store.py` or packaged JSON snapshots. |
| MyBK acquisition / radar | `mybk/*.py` (excluding `parsers.py` / `scanner.py` collisions) | Partial | Pair `mybk/dot_selection.py` changes carefully with TM `web/tm/02_schedule_and_codes.js` and `04a..04e`. |
| App routes & public HTTP | `app/routes_public.py`, `app/routes_monitor.py`, `app/routes_radar.py`, `app/routes_planner.py`, `app/routes_workspace.py` | Yes (per route file) | Serialize `app/server.py` and `app/state.py` (`AppState` has 140 edges). |
| Tampermonkey userscript | `web/tm/*.js`, `web/tm/styles.css` | **Serialize** | Touches `web/bkplan-dkmh-highlighter.user.js`, 3-way version sync (`00_meta.js`, `01_readonly_guard.js`, `web/js/04f_tampermonkey.js`), test files, and `changelog.json --tm`. |
| Web UI feature JS/CSS | Isolated `web/js/<feature>.js`, `web/css/<feature>.css` | Partial | Rebuild **only** one bundle at a time (`lock/web-bundle` Substate key) because `web/app.js`, `web/styles.css`, `web/index.html`, and `web/changelog.json` are shared aggregations. |
| Full pytest & CI gate | `tests/` | **Queue (`limit 1`)** | Run `substate run --queue pytest --limit 1 -- uv run pytest -q ...` on `acer` to prevent CPU/Playwright contention. |

## 6. SSOT Duplication Status & Completed Audit Waves

### Duplicate Top-Level Python Symbols (6 remaining — all intentional or delegating)

| Symbol | Locations | Status |
| --- | --- | --- |
| `_CacheEntry` | `mybk/http_client.py`, `mybk/seat_radar.py` | Intentionally kept separate (distinct TTL/data semantics). |
| `parse_vn_datetime` | `domain/calendar_math.py`, `mybk/health_prober.py` | Consolidated in Wave 2 (`00899f9`): `health_prober.py` delegates to `domain.calendar_math.parse_vn_datetime` while preserving its required 2-arg fallback + `DEFAULT_PEAK_START` contract. |
| `slugify` | `domain/text.py`, `catalog/course_categories.py` | Consolidated: `course_categories.py` delegates to `domain.text.slugify` with `or "unknown"` empty fallback. |
| `handle_peek_get`, `handle_post`, `handle_pre_session_get` | `app/routes_*.py` | Intentional route handler interface conventions. |

*`_now_vn_iso` duplication was eliminated in Wave 2 (`00899f9`): `app/radar_manager.py`, `mybk/seat_radar.py`, and `planner/upgrade_radar.py` import `domain.calendar_math.now_vn_iso as _now_vn_iso` directly (re-exported in `app/state.py`).*

### Resolved Remediation Waves (All Merged to `origin/main`)

- **Wave 1 (`02ac93f`, CI `52940530763` PASS)**: Resolved all 12 P1/P2 defects from `BKPLAN_AUDIT_2026-12-23.md` — TM `1.2.7 -> 1.2.8` with Unicode `Đ` boundaries, compound `_D2_BS` dot codes, and `termNum*1000 + roundRank` parity; bounded `18..39` term regex (incl. trailing `_` dot codes & standalone HK3), dynamic defaults, and `/static/` `Cache-Control: no-cache`; Monitor `Date.UTC` validation + `checkNowInFlight`/`finally`/`0s` cooldown guard; Seat Radar `workspaceEpoch` + `term` `discoverSig` and `#btnOpenLogin` delegation.
- **Wave 2 (`d765f08`, CI `52944448534` PASS)**: Consolidated `now_vn_iso` and `parse_vn_datetime` in `domain/calendar_math.py`; split `mybk/scanner.py` (`ctdt_tkb_fetch.py`, `quick_refresh.py`), `web/tm/04_dom_scanners.js` (`04a..04e`), and `web/js/04_planner_grid.js` (`04a..04f`); updated `DESIGN.md` dead slash-path.
- **Wave 3 (`ab0f4df`, branch CI `52956234653` PASS)**: Split the last 4 `> 2,000L` files (`web/css/03_*`, `web/css/05_*`, `web/js/06_*`, `web/js/09_*`), eliminating all `> 2,000L` blockers; SHA-pinned `actions/checkout@v7.0.1` and `astral-sh/setup-uv@v7` across `.github/workflows/ci.yml` and `.github/workflows/release.yml` (0 Node.js 20 deprecation warnings); closed superseded Dependabot PRs #1 and #2.

### Deferred Backlog (Non-Blocking)

- Split near-ceiling files (`02_landing_and_scan.css` at `1,998L`, `10_responsive.css`, `mybk/parsers.py`, `07_course_popover_and_flows.js`, etc.) before adding new code.
- Decompose top oversized Python functions (`_prepare_solve_context()`, `score_plan_rubric()`, `compute_canonical_block_quotas()`, `build_gpa_workspace_summary()`, `make_handler()`).
- Optional Phase 2.3 live read-only MyBK/DKMH checks when an authenticated student session is available.

# BK Plan Architecture & Graphify Code-Graph Map

Generated from the offline AST Graphify index (`.graphify/graphify-out/graph.json`) on `origin/main` so parallel OMP agents can locate owning seams, assess blast radius, and slice work safely without duplicating rules.

## 1. Graphify Snapshot Metadata

- **Git HEAD**: `63148b4` (`docs(audit): document newly discovered bugs and deferred follow-ups`)
- **Indexed source**: `src/hcmut_planner` (`110` code files scanned)
- **AST graph size**: `3,995` nodes, `11,972` edges (`--code-only --no-cluster`)
- **Note**: Graphify skips CSS partials (`31` files) and flags `web/css/00_tokens.css` as potentially sensitive; confirm CSS and dynamic JS dispatch directly in source.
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
| L0 | `domain/` | 6 | 2,287 | `domain/schedule.py` (711L) | Pure models (`models.py`), week-aware schedule math (`schedule.py`), semester/date math (`calendar_math.py`), Vietnamese text folding (`text.py`), grade helpers (`grade.py`). |
| L1 | `rules/` | 13 | 10,304 | `rules/zero_credit.py` (1,608L) | Academic policy, quotas (`quotas.py`), TCTD (`tctd.py`), tracks (`tracks.py`), tuition (`tuition.py`), GPA (`gpa.py`), standing (`standing.py`), registration profile (`registration_profile.py`), roadmap (`roadmap.py`). |
| L2 | `catalog/` | 8 | 6,614 | `catalog/pdf_layout.py` (1,834L) | Curriculum parsing/matching (`parser.py`, `pdf_layout.py`, `matcher.py`), category classification (`course_categories.py`), packaged store (`store.py`), demo builder (`demo.py`), catalog sync (`sync.py`). |
| L3 | `planner/` | 16 | 10,448 | `planner/solver.py` (1,887L) | Eligibility (`eligibility.py`), conflicts (`conflicts.py`), constraints (`constraints.py`), OR-Tools solver (`solver.py`), rubric/scoring (`rubric.py`, `scoring.py`), cluster/variants/repair, ICS export (`calendar_ics.py`), upgrade radar. |
| L4 | `mybk/` | 15 | 14,157 | `mybk/scanner.py` (2,247L) | Read-only MyBK acquisition & security (`security.py`, `http_client.py`), scanning (`scanner.py`, `dkmh_scraper.py`), DKMH round selection (`dot_selection.py`), HTML/TKB parsing (`parsers.py`, `tkb_paste_parser.py`), enrichment, monitor/health, seat radar, Discord webhooks. |
| L5 | `app/` | 21 | 10,779 | `app/radar_manager.py` (1,743L) | HTTP server & dispatch (`server.py`, `http_dispatch.py`), public/workspace/planner/monitor/radar route modules (`routes_*.py`), session orchestration (`session_runner.py`, `queues.py`, `sse.py`), state/storage (`state.py`, `workspace_store.py`), campus news/scene adapters. |
| Entry | `cli.py`, `webapp.py`, `__init__.py` | 3 | 111 | `cli.py` (95L) | CLI/web launch wrappers only; do not import upward from layers. |
| Web (root) | `web/` | 4 | 8,666 | `web/index.html` (4,396L) | HTML shell, `changelog.json`, `docs.html`, `sfx.js`, plus generated bundles (`app.js`, `styles.css`, `bkplan-dkmh-highlighter.user.js` — exempt from line cap, never edit directly). |
| Web JS | `web/js/` | 19 | 30,353 | `web/js/06_gpa_studio.js` (3,525L) | Ordered zero-import browser modules (`00_schedule_primitives.js` through `17_help_updates_and_boot.js`), bundled by `scripts/build_web_bundle.py`. |
| Web CSS | `web/css/` | 16 | 25,680 | `web/css/03_planner_and_timetable.css` (4,161L) | Ordered CSS partials (`00_tokens.css` through `11_accessibility.css`); no `@import`. |
| Web TM | `web/tm/` | 7 | 5,711 | `web/tm/04_dom_scanners.js` (2,649L) | Read-only Tampermonkey userscript sources (`00_meta.js` through `05_hud_ui.js` + `styles.css`); keep strict 1 `.click(` guard and 3-way version sync. |

Test suite footprint: `79` `tests/test_*.py` files.

## 3. Top 20 Graphify God-Nodes

Run `uv run python scripts/refresh_graphify.py affected "<symbol>" --depth 2` and inspect direct callers in source **before** changing any symbol below:

| Rank | Symbol | Edges | Layer / Owner |
| ---: | --- | ---: | --- |
| 1 | `AppState` | 140 | `app/state.py` |
| 2 | `WorkspaceSection` | 94 | `domain/models.py` |
| 3 | `WorkspaceData` | 86 | `domain/models.py` |
| 4 | `InteractiveFilter` | 73 | `domain/models.py` |
| 5 | `fold_vi()` | 72 | `domain/text.py` |
| 6 | `escapeHtml()` | 72 | `web/js/` (bundled as `web/app.js`) |
| 7 | `_prepare_solve_context()` | 67 | `planner/eligibility.py` |
| 8 | `SolveContext` | 55 | `planner/context.py` |
| 9 | `MybkHealthMonitor` | 53 | `mybk/monitor.py` |
| 10 | `WorkspaceCourse` | 52 | `domain/models.py` |
| 11 | `showToast()` | 51 | `web/js/` (bundled as `web/app.js`) |
| 12 | `_scan_mybk_via_http()` | 49 | `mybk/scanner.py` |
| 13 | `make_handler()` | 47 | `app/server.py` |
| 14 | `WorkspaceStore` | 44 | `app/workspace_store.py` |
| 15 | `CourseConstraintSpec` | 43 | `planner/constraints.py` |
| 16 | `ServerContext` | 41 | `app/routes_context.py` |
| 17 | `SessionRadarManager` | 40 | `app/radar_manager.py` |
| 18 | `apiPost()` | 39 | `web/js/03_api_and_filters.js` (bundled as `web/app.js`) |
| 19 | `renderApp()` | 39 | `web/js/` (bundled as `web/app.js`) |
| 20 | `_quick_refresh_dkmh_via_http()` | 38 | `mybk/scanner.py` |

## 4. `MAX_SOURCE_LINES = 2000` Hotspot & God-Function Register

`scripts/check_harness.py` rejects net-positive edits to handwritten `.py`, `.js`, and `.css` files exceeding `2,000` lines. Extract a coherent responsibility beside the owner (never arbitrary line chunks) before adding code to any file in the first table.

### Files Currently Exceeding 2,000 Lines (7 hard blockers)

| Lines | Path | Note |
| ---: | --- | --- |
| 4,161 | `src/hcmut_planner/web/css/03_planner_and_timetable.css` | Split by feature section into manifest-ordered partial before growing. |
| 3,944 | `src/hcmut_planner/web/css/05_modals_and_drawers.css` | Split by modal/drawer group before growing. |
| 3,525 | `src/hcmut_planner/web/js/06_gpa_studio.js` | Split calculation vs rendering modules before growing. |
| 3,277 | `src/hcmut_planner/web/js/04_planner_grid.js` | Keep net lines <= 0 for TM version bump or small fixes until split. |
| 2,649 | `src/hcmut_planner/web/tm/04_dom_scanners.js` | Extract dot-code/DOM matching helpers before adding substantial logic. |
| 2,407 | `src/hcmut_planner/web/js/09_course_picker_and_scan.js` | Split picker filtering vs scan modal lifecycle before growing. |
| 2,247 | `src/hcmut_planner/mybk/scanner.py` | Extract HTTP fetch or quick-refresh stages (mirroring `dot_selection.py`). |

### Near-Ceiling Files (1,700–2,000 Lines — 15 files)

`web/css/02_landing_and_scan.css` (1,998L — **2 lines of headroom**), `web/css/10_responsive.css` (1,956L), `mybk/parsers.py` (1,956L — reduced from 2,232L in `5c9f17c`), `web/js/07_course_popover_and_flows.js` (1,919L), `mybk/http_client.py` (1,904L), `planner/solver.py` (1,887L), `mybk/seat_radar.py` (1,868L), `catalog/pdf_layout.py` (1,834L), `web/css/07_gpa_studio.css` (1,828L), `planner/eligibility.py` (1,781L), `web/js/01_theme_studio.js` (1,754L), `app/radar_manager.py` (1,743L), `web/js/08_events_and_program_explorer.js` (1,742L), `web/css/01_base_and_shell.css` (1,734L), `web/css/04_dkmh_steps_and_excluded.css` (1,732L).

Also notable outside `src/`: `scripts/build_web_bundle.py` (`1,601L`).

### Largest Python Functions (>= 350 Lines — 20 functions)

| Lines | Location | Function |
| ---: | --- | --- |
| 1,499 | `planner/eligibility.py:187` | `_prepare_solve_context()` |
| 959 | `planner/rubric.py:396` | `score_plan_rubric()` |
| 891 | `rules/quotas.py:62` | `compute_canonical_block_quotas()` |
| 683 | `rules/gpa.py:623` | `build_gpa_workspace_summary()` |
| 674 | `app/server.py:103` | `make_handler()` |
| 653 | `mybk/scanner.py:1379` | `_scan_mybk_via_http()` |
| 577 | `catalog/pdf_layout.py:859` | `parse_curriculum_pdf()` |
| 574 | `catalog/parser.py:306` | `build_catalog_bundle()` |
| 561 | `mybk/scanner.py:120` | `_fetch_ctdt_and_tkb_via_http()` |
| 524 | `planner/cluster.py:260` | `_build_cluster_from_assignment()` |
| 502 | `mybk/enrichment.py:243` | `_prepare_course_enrichment()` |
| 431 | `rules/registration_profile.py:150` | `infer_student_registration_profile()` |
| 407 | `planner/calendar_ics.py:533` | `build_calendar_export_bundle()` |
| 406 | `planner/solver.py:1421` | `assemble()` |
| 403 | `catalog/demo.py:48` | `build_demo_workspace_for_program()` |
| 367 | `mybk/scanner.py:1010` | `_quick_refresh_dkmh_via_http()` |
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
| MyBK acquisition / radar | `mybk/*.py` (excluding `parsers.py` / `scanner.py` collisions) | Partial | Pair `mybk/dot_selection.py` changes carefully with TM `web/tm/02_schedule_and_codes.js` and `04_dom_scanners.js`. |
| App routes & public HTTP | `app/routes_public.py`, `app/routes_monitor.py`, `app/routes_radar.py`, `app/routes_planner.py`, `app/routes_workspace.py` | Yes (per route file) | Serialize `app/server.py` and `app/state.py` (`AppState` has 140 edges). |
| Tampermonkey userscript | `web/tm/*.js`, `web/tm/styles.css` | **Serialize** | Touches `web/bkplan-dkmh-highlighter.user.js`, 3-way version sync (`04_planner_grid.js`), 7 test files, and `changelog.json --tm`. |
| Web UI feature JS/CSS | Isolated `web/js/<feature>.js`, `web/css/<feature>.css` | Partial | Rebuild **only** one bundle at a time (`lock/web-bundle` Substate key) because `web/app.js`, `web/styles.css`, `web/index.html`, and `web/changelog.json` are shared aggregations. |
| Full pytest & CI gate | `tests/` | **Queue (`limit 1`)** | Run `substate run --queue pytest --limit 1 -- uv run pytest -q ...` on `acer` to prevent CPU/Playwright contention. |

## 6. Known SSOT Duplication Register & Open Audit Backlog

### Duplicate Top-Level Python Symbols (non-route conventions)

| Symbol | Locations | Consolidation Seam |
| --- | --- | --- |
| `_now_vn_iso` | `app/radar_manager.py`, `mybk/seat_radar.py`, `planner/upgrade_radar.py` | Move single canonical helper to `domain/calendar_math.py` (L0). |
| `parse_vn_datetime` | `domain/calendar_math.py`, `mybk/health_prober.py` | Reuse `domain/calendar_math.py::parse_vn_datetime` in `mybk/health_prober.py`. |
| `slugify` | `catalog/course_categories.py`, `domain/text.py` | Reuse `domain/text.py::slugify` in `catalog/course_categories.py`. |
| `_CacheEntry` | `mybk/http_client.py`, `mybk/seat_radar.py` | Clarify distinct responsibilities or extract shared TTL cache entry only if semantics match. |

*(Route handlers `handle_peek_get`, `handle_post`, and `handle_pre_session_get` across `app/routes_*.py` are intentional interface conventions.)*

### Open P1/P2 Audit Backlog

See `BKPLAN_AUDIT_2026-12-23.md` at repository root for the active deferred bug list:
- **P1**: Tampermonkey `1.2.7 -> 1.2.8` (`Đ` Vietnamese diacritic, compound `_D2_BS` dot codes, `BS > HC` scoring parity, 3-way version sync + 7 tests + `--tm` changelog).
- **P2 Backend/Domain/Rules/Public**: `domain/text.py` (`is_summer_term`, `canonical_term`), `rules/registration_profile.py` (`_parse_term_pair`), `app/routes_public.py` (`Cache-Control: no-cache` on `/static/`), `catalog/demo.py` & `planner/eligibility.py` static `HK262`/`HK261` defaults (plus static defaults noted in `domain/models.py:310`, `mybk/scanner.py:1604`, `rules/registration_profile.py:57,164`).
- **P2 Frontend Monitor & Seat Radar**: `web/js/15_mybk_monitor.js` (fake `"09:00 08/12"` fallback & missing `finally` on `#btnMonitorCheckNow`), `web/js/16_seat_radar.js` (`workspaceEpoch` missing from `discoverSig` & `#btnRadarOpenLogin` bypassing modal reset).

# BK Plan UI/UX Consolidated Audit and Redesign Direction

**Date:** 2026-12-19  
**Status:** Audit complete; implementation complete; local verification complete
**Product:** Lịch Bách Khoa (BK Plan)  
**Primary evidence:** supplied production screenshot `[Image #1]`, existing live/local audit reports, `DESIGN.md`, and current frontend sources  
**Audited state:** planner workspace, desktop-sized viewport, dark campus scene, timetable-first flow

> This file consolidates the visual diagnosis, structural direction, implementation outcome, source ownership, and verification contract. Product source changes were applied in the owners listed below; generated bundles were rebuilt and checked.

---

## 1. Executive verdict

The product is functionally ambitious and already has a strong calendar-first information architecture. The supplied screen does not look weak because it lacks features. It looks “AI-made” because too many visual treatments have equal priority:

- full-screen campus artwork remains visible behind the working calendar;
- multiple translucent layers, blur, glow, borders, shadows, pills, and rounded cards stack at once;
- the timetable, left rail, top navigation, update strip, health state, score, and tools all compete for attention;
- dense schedule content is rendered on a visually unstable surface;
- the dark theme loses a clear material identity because the whole screen is washed into the same blue-grey atmosphere;
- compact labels and status treatments make the interface feel like a generated dashboard rather than a deliberate planning instrument.

### Decision

Keep the current stack and redesign the visual hierarchy around one product truth:

> **BK Plan is a campus timetable instrument. The timetable is the product; every other surface supports planning, verification, or export.**

Do not migrate to React, a UI library, a new bundler, a component framework, or a new animation dependency. The existing HTML/CSS/ordered vanilla JS seams are sufficient.

### Release interpretation

The previous functional audit artifacts report that the high-risk course-group preview/confirm flow, mobile Roadmap state, compact update feed, and docs-header collision were repaired and verified in local/production journeys. Those are preserved as safety contracts. This visual pass is locally implemented and browser-verified; production parity/deployment remains a separate release step.

### Implementation outcome

The visual pass is implemented in the existing vanilla CSS/JS seams:

- timetable and planner panels use stable theme surfaces; the rail no longer uses backdrop blur;
- campus artwork is subordinate in workspace mode while the transparency slider still controls the explicit campus-glass mode;
- semantic light roles use the cyan/teal palette in runtime derivation and PNG export;
- coarse-pointer timetable tiles expose at least 44px minimum dimensions;
- mobile agenda disclosure remains at 390px with no horizontal overflow.

---

## 2. Evidence and limits

### 2.1 Supplied screenshot observations

At the supplied desktop screenshot size:

- the campus artwork occupies the entire visible background, including behind the timetable;
- the timetable grid is the largest object but does not receive the strongest visual contrast;
- the grid, left rail, topbar, update strip, and stage chrome use similar translucent grey-blue materials;
- timetable cards are pale and low-chroma, while the backdrop is saturated and detailed;
- the left rail is visually quiet enough to look disabled, yet it occupies a large share of the screen;
- the topbar contains brand, workspace tabs, health/status controls, theme/settings controls, and MyBK actions in one horizontal band;
- the stage contains navigation, score/credit status, actions, tool disclosure, calendar, legend, and idle-period status;
- several controls are pill-shaped even when they are not filters or status indicators;
- the visual language has no single dominant material: OLED dark, frosted glass, campus pixel art, light timetable cards, neon statuses, and soft shadows all coexist;
- the result is memorable but not calm, deliberate, or easy to scan.

These are visual observations only. The screenshot does **not** prove WCAG contrast, hit-target size, keyboard behavior, reduced-motion behavior, or production/source parity. Those require browser measurements after implementation.

### 2.2 Repository evidence used

- `DESIGN.md`: calendar-first hierarchy, glass restrictions, semantic colors, typography floor, theme contracts, responsive requirements.
- `BKPLAN_UI_UX_LIVE_AUDIT_2026-12-18.md`: live hierarchy, mobile action density, direct-group mutation finding, docs length, and measured control sizes.
- `BKPLAN_UI_UX_POST_CHANGE_AUDIT_2026-12-18.md`: local repairs and remaining production-parity risks.
- `BKPLAN_UI_UX_FIX_FOLLOWUP_2026-12-19.md`: local mobile/header/update/navigation repairs.
- `BKPLAN_UI_UX_BLOCKERS_RESOLVED_2026-12-19.md`: focused regression evidence and release status.
- `BKPLAN_UI_UX_PRODUCTION_AUDIT_2026-12-19.md`: production health and read-only preview journey evidence.
- Current sources under `src/hcmut_planner/web/css/`, `src/hcmut_planner/web/js/`, and `index.html`.

### 2.3 Research preflight

The required 30-day research preflight was run for calendar-first planner UI hierarchy and theme readability. It returned limited public evidence: one accepted web result, two recent-feed/community results, skipped social browser routes, and no usable `last30days` engine (`MISSING_ENGINE`). External material is therefore treated as pattern guidance, not product-user evidence. No framework or dependency change is justified.

---

## 3. Findings by priority

| Priority | Finding | Evidence | User impact | Primary owner |
| --- | --- | --- | --- | --- |
| P1 | Timetable does not visually dominate | Campus art, glass, cards, stage chrome, and rail have similar visual weight in the screenshot | Students scan scenery and chrome before the schedule | `03_planner_and_timetable.css`, `01_campus_scene.css` |
| P1 | Dense schedule surface is too transparent/unstable | Artwork and cloud detail remain visible behind the calendar in the screenshot | Course names, rooms, weeks, and clash markers are harder to parse | `03_planner_and_timetable.css`, `00_tokens.css` |
| P1 | Visual hierarchy is flat | Topbar, update strip, rail, stage bar, grid, legend, and status pills all look like peers | The user cannot immediately tell what is actionable, selected, or merely contextual | `01_base_and_shell.css`, `03_planner_and_timetable.css` |
| P1 | Campus atmosphere overwhelms task content | Full-screen high-detail pixel art and blue tint surround the shell | The workspace feels like a themed mockup instead of a planning tool | `01_campus_scene.css`, `01b_campus_scene.js` |
| P1 | Theme identity is over-composed | Six presets combine color, mesh, translucent surfaces, blur, shadows, and semantic tints | Switching themes changes too many visual variables and can reduce focus | `00_tokens.css`, `01_theme_studio.js` |
| P1 | Default semantic palette contains a lavender slot color | `00_tokens.css` defines `--teal: #b497e8` for pure-black; the redesign contract rejects violet/lavender as a page vocabulary | Semantic course roles can look like decorative brand accents and clash with the intended neutral instrument | `00_tokens.css`, theme token tests |
| P1 | Workspace topbar carries too many equal-priority controls | Screenshot shows tabs, health, theme/settings, other utilities, and MyBK actions in one band | Navigation and utility actions compete with the current task | `index.html`, `01_base_and_shell.css` |
| P1 | Mobile action density remains a structural risk | Existing live audit measured six quick actions and 29/40 sampled controls below 44px before local repairs | Calendar is pushed down; coarse-pointer users miss or mis-hit controls | `index.html`, `10_responsive.css` |
| P0 contract | Course-group changes must never bypass preview/confirm | Earlier live audit found direct mutation; later reports document local/production preview-before-apply verification | A single click can alter a student plan unexpectedly | `07_course_popover_and_flows.js`, `04_planner_grid.js`, `02_state_and_recovery.js` |
| P2 | Status chrome is duplicated | Score, credit count, idle chip, legend, seat/status badges, and stage indicators repeat state | More labels do not produce more understanding | `03_planner_and_timetable.css`, relevant renderers |
| P2 | Rounded/pill vocabulary is too broad | Pills are used for navigation, status, filters, actions, and metadata | Shape no longer communicates role | `00_tokens.css`, shell/control partials |
| P2 | Landing proof and settings compete too early | Existing audit reports show timetable, theme gallery, capability cards, MyBK path, and update feed in the first journey | Students are asked to make visual/settings decisions before seeing the core value | `index.html`, `02_landing_and_scan.css`, `01_theme_studio.js` |
| P2 | DKMH, GPA, BKalendar, and docs expose implementation detail too early | Existing audit reports document tooling/configuration before the actionable result | Long flows feel like admin panels | feature-specific JS/CSS and `docs.html` |
| P2 | Reduced-motion and accessibility need a final regression pass | Existing plan identifies a scan ring that may remain infinite under reduced motion | Accessibility preference does not fully disable motion | `11_accessibility.css`, feature CSS |
| P2 | Production/source parity must be rechecked after visual work | Existing reports recorded previous live/local revision differences | A local visual fix can be falsely reported as shipped | build/deploy/browser verification |

### Root cause

The root cause is not “too much color” or “too many features” separately. It is **insufficient role separation**:

- atmosphere is allowed to behave like content;
- containers are allowed to behave like controls;
- status colors are allowed to behave like brand colors;
- every action is allowed to look like a primary action;
- dense reading surfaces are allowed to inherit the same glass treatment as floating controls.

Fix roles first. Do not simply remove all personality or shrink every component.

---

## 4. Target visual direction: Quiet Campus Instrument

### 4.1 Direction statement

A quiet, precise planning instrument with a restrained campus atmosphere:

- **Canvas:** dark neutral or warm light field;
- **Atmosphere:** campus identity only at the edges and behind the shell, never through dense reading surfaces;
- **Workspace:** stable opaque/lightly frosted panels;
- **Timetable:** the highest-contrast, most stable surface;
- **Accent:** one brand accent for selection and primary action;
- **Semantic colors:** reserved for Đ1, swap, new, retake, light load, warnings, and success;
- **Shape:** two radius levels, not every element as a pill;
- **Motion:** short press/selection feedback, no decorative movement competing with the schedule.

### 4.2 Visual role map

| Role | Treatment | Allowed content |
| --- | --- | --- |
| Canvas | Flat theme color; optional low-contrast campus scene | Atmosphere only |
| Recessed well | Subtle tint, thin border, no strong shadow | Filters, inactive regions, empty grid |
| Panel | Opaque or 92–98% surface color, one border, one shadow | Rail, stage, docs, checklists, tables |
| Raised float | Opaque/high-alpha surface, stronger elevation | Popovers, drawers, dialogs, floating dock |
| Accent | One hue, solid selected state, clear focus ring | Current tab, primary CTA, selected plan |
| Semantic | Emerald/amber/rose/teal roles with readable ink | Course roles, warnings, seats, status |

### 4.3 Surface rules

1. Frost navigation, landing panels, and floating controls only.
2. Do not use `backdrop-filter` on timetable cells, timetable cards, tables, DKMH checklist rows, or dense docs content.
3. Give the timetable a stable `--table-bg`/`--card-bg` surface with a clear border and readable ink.
4. Use one shadow per elevation level; remove stacked inset/glow/shadow combinations where they do not add separation.
5. Keep two practical shape families: `--radius-md` for panels/cards and `--radius-pill` only for filters/status/counts.
6. Do not add gradients, glow, mesh, grain, or extra decoration during this pass.
7. Keep pressed feedback visible without scaling the entire layout.

### 4.4 Campus atmosphere rules

- Keep CS1/CS2 artwork as a product signature, not a wallpaper layer behind text.
- Reduce scene opacity and contrast in workspace mode.
- Keep the scene strongest on landing and in explicit campus controls.
- Add a local scrim or opaque panel boundary before any dense schedule surface.
- The campus phase may tint the canvas, but must not recolor timetable ink or semantic course roles.
- `prefers-reduced-motion`, `prefers-reduced-transparency`, and forced colors must produce a stable readable fallback.
- If computed styles still expose artwork through the timetable after the CSS change, inspect canvas compositing and stacking rather than adding another overlay blindly.

### 4.5 Theme direction

Keep all six curated themes and custom light/dark themes. Do **not** add more themes until the common material contract is stable.

| Theme | Preserve | Change |
| --- | --- | --- |
| Pure black | OLED canvas and high ink contrast | Replace lavender semantic slot with a neutral/cyan role; remove workspace wash |
| Graphite amber | Warm dark surface and clear amber accent | Reduce mesh/ambient gradients in workspace; keep amber for selection only |
| Obsidian pine | Green-black identity and teal accent | Prevent green accent from blending with emerald course status |
| Noir burgundy | Espresso/burgundy identity | Keep orchid out of semantic status roles; reduce atmospheric tint |
| Warm paper | Editorial light surface | Use solid paper panels for timetable and docs; avoid translucent white-on-white glass |
| Swiss ash | Neutral light surface | Keep ink/selection separation strong; no grey-on-grey controls |
| Custom dark/light | AutoGuard, contrast metrics, share codes | Normalize material roles; atmosphere must not override readability |

Theme switching should change palette, not hierarchy. The timetable remains the timetable in every theme.

---

## 5. Target information architecture

### 5.1 Desktop workspace

```text
Topbar
  BK Plan / term / compact health state
  Primary destinations: Xếp lịch · ĐKMH · Lộ trình · Tính GPA · BKalendar
  Utilities: Khác · Cài đặt · MyBK

Workspace
  Left rail: plans, course filters, search, selection state
  Stage header: current plan, credits/score, one primary action (+ Thêm khối)
  Stage body: timetable as focal surface
  Stage tools: Radar, Chia sẻ, So sánh, Xuất, Bị loại under one disclosure
  Footer: legend and plan vitals only
```

The timetable must begin close to the stage header. The rail supports selection; it must not look like a second dashboard.

### 5.2 Mobile workspace

```text
Topbar: brand + current task + compact utility menu
Stage status: plan / credits / score
Primary action: + Thêm khối
Secondary disclosure: Công cụ
Calendar: day tabs + agenda/grid
Bottom dock: Lịch · Gợi ý · Chọn môn · ĐKMH · Thêm
Thêm sheet: Lộ trình · GPA · Môn bị loại · Radar · Chia sẻ · Xuất
```

Required state contract:

- `roadmap`, `gpa`, and `excluded` mark the parent `Thêm` destination active;
- URL/hash and `data-mobile-tab` stay synchronized;
- all coarse-pointer controls remain at least 44px hit-boxes;
- no horizontal overflow at 390px.

### 5.3 Landing

```text
Hero: one clear promise + Dùng lịch mẫu
Timetable proof: visible and accessible
Secondary route: Chọn ngành để thử
Collapsed MyBK path: below proof
Theme/settings: below intent or in Settings
Updates: one compact strip; full list on demand
```

The primary CTA label must match its behavior. If it opens a catalog, call it `Chọn ngành để thử`; if it starts immediately, call it `Dùng lịch mẫu`.

### 5.4 Feature surfaces

- **ĐKMH:** progress and actionable checklist first; Tampermonkey/tooling under secondary disclosure.
- **Lộ trình:** current milestone, next unlock, blockers, then details.
- **GPA:** summary first; target solver second; editor/retake/manual entry behind explicit actions.
- **BKalendar:** generated preview first; source/configuration second; publishing owned by BKalendar.
- **Radar:** separate `Theo dõi chỗ` and `Gợi ý cải thiện lịch` modes.
- **Share/export:** separate share/import/compare/PNG/export outcomes.
- **Docs:** quickstart and task routes first; reference detail below; editorial column instead of a dashboard card wall.

---

## 6. Structural implementation plan

### Phase 0 — Baseline and contract freeze

No visual edits yet. Capture for `390×844`, `768×1024`, `1024×768`, and `1366×768`:

- screenshots in pure-black, graphite-amber, warm-paper, and one custom dark/light theme;
- computed opacity/background/filter for shell, rail, stage, calendar, timetable cells, and campus canvas;
- console errors;
- horizontal overflow;
- keyboard focus order and Escape restoration;
- coarse-pointer hit boxes;
- reduced motion/transparency behavior;
- LCP/CLS and campus asset transfer size;
- hash state and active mobile destination.

Acceptance: baseline evidence exists before changing tokens.

### Phase 1 — Safety contract verification

The course-group repair flow is a release contract even though recent artifacts report it fixed.

1. Trace every course-group selection entry point.
2. Confirm every entry calls the same repair-comparison owner.
3. Confirm old timetable remains active before explicit confirmation.
4. Confirm comparison includes changed groups, weekdays, campus, idle periods, score, and affected blocks.
5. Confirm only the server-issued selection can replace the active snapshot.
6. Confirm CSV/ICS/calendar exports resolve the confirmed snapshot.

Owners:

- `src/hcmut_planner/web/js/07_course_popover_and_flows.js`
- `src/hcmut_planner/web/js/04_planner_grid.js`
- `src/hcmut_planner/web/js/02_state_and_recovery.js`

Do not mix a visual refactor into this safety change.

### Phase 2 — Material tokens and shell

Owners:

- `src/hcmut_planner/web/css/00_tokens.css`
- `src/hcmut_planner/web/css/01_base_and_shell.css`
- `src/hcmut_planner/web/css/01_campus_scene.css`
- `src/hcmut_planner/web/css/11_accessibility.css`

Changes:

- establish the four surface roles;
- lower ambient mesh/gradient defaults in workspace;
- make panel and float materials predictable;
- restrict blur to shell/floats;
- reduce radius/shadow variants;
- replace the pure-black lavender semantic slot with a non-violet role;
- make reduced-motion scan indicators static;
- preserve focus rings and forced-color fallbacks.

Acceptance: the workspace reads as one instrument before timetable-specific tuning.

### Phase 3 — Calendar and rail hierarchy

Owners:

- `src/hcmut_planner/web/css/03_planner_and_timetable.css`
- `src/hcmut_planner/web/index.html`
- `src/hcmut_planner/web/js/04_planner_grid.js`

Changes:

- use an opaque/lightly frosted calendar card;
- remove campus detail from behind schedule text;
- strengthen day/period headers and grid lines without making them heavy;
- reduce card shadows and pill count;
- keep semantic slot colors distinct from the brand accent;
- make the stage header show only plan navigation, score/credits, and `+ Thêm khối`;
- move Radar, share, compare, export, and excluded into the existing tools disclosure;
- retain required timetable essentials: campus, room, late start week, clash markers, and seat cues.

Acceptance: a first-time viewer can identify the current plan, the next action, and the weekly timetable in under a few seconds.

### Phase 4 — Campus scene and landing proof

Owners:

- `src/hcmut_planner/web/css/01_campus_scene.css`
- `src/hcmut_planner/web/js/01b_campus_scene.js`
- `src/hcmut_planner/web/css/02_landing_and_scan.css`
- `src/hcmut_planner/web/index.html`
- `src/hcmut_planner/web/js/01_theme_studio.js`

Changes:

- preserve campus identity but subordinate it in workspace mode;
- keep a clean, readable canvas behind panels;
- make timetable proof precede MyBK credentials and theme decisions;
- reduce first-fold capability-card noise;
- keep updates to one compact row by default;
- ensure the proof timetable has an accessible summary/live announcement;
- align CTA labels with actual behavior.

Acceptance: landing demonstrates the product before asking for settings or credentials.

### Phase 5 — Responsive hierarchy

Owners:

- `src/hcmut_planner/web/css/10_responsive.css`
- `src/hcmut_planner/web/css/05_modals_and_drawers.css`
- `src/hcmut_planner/web/index.html`
- `src/hcmut_planner/web/js/13_roadmap_and_diff.js`

Changes:

- keep only `+ Thêm khối` and `Công cụ` above the mobile calendar;
- route secondary actions to the existing sheet/disclosure;
- keep `Thêm` active for Roadmap/GPA/Excluded;
- enforce 44px coarse-pointer targets without shrinking labels below the typography contract;
- stack docs header controls without collision;
- preserve single-scroll behavior and no horizontal overflow.

Acceptance: mobile feels like the same product, not a squeezed desktop dashboard.

### Phase 6 — Feature task order

Implement one vertical slice at a time:

1. ĐKMH checklist-first layout;
2. Roadmap critical-path timeline;
3. GPA summary/solver/editor separation;
4. BKalendar preview-first flow;
5. Share/import/compare/export separation;
6. Radar mode separation;
7. Custom-block quick add;
8. MyBK health/settings separation;
9. docs editorial hierarchy;
10. error-page recovery specificity.

Feature owners:

- `05_dkmh_guide_and_excluded.js`
- `13_roadmap_and_diff.js`
- `06_gpa_studio.js`
- `10_bkalendar.js`
- `12_share_and_friend_match.js`
- `14_wallpaper_exporter.js`
- `16_seat_radar.js`
- `11_custom_slots.js`
- `15_mybk_monitor.js`
- `docs.html`
- `error.html`

Do not extract generic UI helpers or split coupled planner/GPA code merely to make files look smaller.

### Phase 7 — Performance and final browser regression

Measure before optimization:

- campus PNG format and transfer size;
- cache headers for versioned static assets;
- initial DOM and CSS size;
- pointer/scroll work;
- offscreen animation work;
- duplicate listeners/timers after repeated popover/drawer opens;
- boot timing and network waterfall.

Only adopt an asset conversion, cache-policy change, or animation reduction after visual comparison and a measured benefit.

---

## 7. File-level change map

| File | Responsibility in this redesign | Do not do |
| --- | --- | --- |
| `css/00_tokens.css` | Four material roles, radius/shadow policy, semantic palette cleanup | Do not remove contrast guards or theme support |
| `css/01_base_and_shell.css` | Topbar, shell, utility hierarchy, generic surfaces | Do not add another global glass layer |
| `css/01_campus_scene.css` | Canvas atmosphere, workspace scrim, reduced-motion fallback | Do not hide the campus scene entirely |
| `css/02_landing_and_scan.css` | Landing proof hierarchy and compact update treatment | Do not move operational copy into large prose blocks |
| `css/03_planner_and_timetable.css` | Calendar focal surface, stage/rail hierarchy, slot readability | Do not put policy/math logic in CSS |
| `css/05_modals_and_drawers.css` | Tools sheets, repair dialog, floating surfaces | Do not create parallel modal conventions |
| `css/10_responsive.css` | Mobile/tablet reflow, target sizes, active states | Do not solve collisions with smaller text |
| `css/11_accessibility.css` | Reduced motion/transparency, forced colors, focus | Do not override user accessibility preferences |
| `js/01_theme_studio.js` | Theme application, custom guard, explicit theme selection | Do not recolor semantic roles into brand decoration |
| `js/01b_campus_scene.js` | Campus phase and scene state | Do not let phase tint timetable semantics |
| `js/04_planner_grid.js` | Calendar rendering and mobile agenda state | Do not recalculate policy outside the owning seam |
| `js/07_course_popover_and_flows.js` | Group selection and repair comparison entry | Do not mutate active plans before confirmation |
| `js/13_roadmap_and_diff.js` | Roadmap/mobile parent active state | Do not duplicate navigation state in a second store |
| `index.html` | Existing DOM structure and progressive disclosure | Do not patch generated `app.js`/`styles.css` directly |
| `docs.html` | Editorial student documentation | Do not duplicate workspace tutorials in action chrome |
| `error.html` | Context-specific recovery surfaces | Do not leak internal errors |
| `scripts/build_web_bundle.py` | Ordered deterministic bundle manifest | Do not bypass the manifest |
| `tests/*` | Contract and journey proof | Do not weaken tests to fit the visual redesign |

Generated files (`app.js`, `styles.css`, bundled userscript) must be rebuilt, never hand-edited.

---

## 8. Acceptance criteria

### Visual hierarchy

- Timetable is the strongest focal surface in workspace mode.
- Campus art is subordinate and never reduces schedule readability.
- Dense surfaces are opaque or lightly frosted; no text relies on background blur for contrast.
- Topbar, rail, stage, calendar, and float have distinct material roles.
- One primary action is obvious per surface.
- Status colors remain semantic and do not become brand accents.
- Pills communicate filters/status/counts only.

### Themes

- All six curated themes preserve readable ink and focus visibility.
- Custom dark/light themes retain AutoGuard and live contrast metrics.
- Pure-black contains no lavender/violet semantic role.
- Theme switching changes palette, not information hierarchy.
- Reduced transparency and forced colors use stable solid fallbacks.

### Responsive behavior

- `390×844`, `768×1024`, `1024×768`, and `1366×768` have no horizontal overflow.
- Mobile keeps Calendar, Suggestions, Courses, and Registration within one tap.
- Roadmap/GPA/Excluded show active parent state under `Thêm`.
- Coarse-pointer hit boxes are at least 44×44px.
- Docs header controls do not intersect at 390px.
- Landing updates stay compact until explicitly expanded.

### Safety and state

- Every course-group change previews the impact and requires explicit confirmation.
- Existing timetable remains active until confirmation.
- Exports use the confirmed server-issued snapshot.
- Popovers/drawers close with Escape and restore focus.
- No mutation is triggered by a read-only preview.

### Motion and performance

- Reduced motion stops decorative/infinite animations, including scan indicators.
- No new boot-time network waterfall.
- No duplicate listeners/timers after repeated open/close journeys.
- Asset/cache changes are measured and visually checked.

---

## 9. Verification contract

### Structural checks after each source slice

```powershell
uv run python scripts/check_harness.py --base HEAD
uv run python scripts/build_web_bundle.py --check
uv run pytest -q tests/test_web_bundle_sync.py
```

### Focused checks by slice

```powershell
uv run pytest -q tests/test_wave4_frontend_ssot.py
uv run pytest -q tests/test_wave4_css_partials.py
uv run pytest -q tests/test_theme_ui_contract.py
uv run pytest -q tests/test_workspace_disclosure_browser.py
uv run pytest -q tests/test_rescue_journey.py
uv run pytest -q tests/test_campus_scene.py
uv run pytest -q tests/test_calendar_exports.py
uv run pytest -q tests/test_gpa_projection.py
uv run pytest -q tests/test_dkmh_refresh.py
```

Run only the tests owned by the changed slice while edits are in progress. Run the final full suite only after all slices are complete.

### Browser matrix

For every changed surface, exercise real browser state at:

```text
390×844
768×1024
1024×768
1366×768
```

Verify:

- no overflow;
- one primary action;
- keyboard focus and visible focus ring;
- Escape/focus restoration;
- no hover-only action;
- 44px coarse-pointer targets;
- reduced motion/transparency and forced colors;
- six curated themes plus custom dark/light;
- correct URL/hash state;
- no console errors;
- no duplicate listeners after repeated open/close;
- no new network waterfall.

### Final repository gate

```powershell
uv run python scripts/check_harness.py --base HEAD
uv run python scripts/build_web_bundle.py --check
uv run ruff format --check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/check_harness.py scripts/refresh_graphify.py
uv run ruff check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/check_harness.py scripts/refresh_graphify.py
uv run ty check src
node --check src/hcmut_planner/web/app.js
node --check src/hcmut_planner/web/sfx.js
node --check src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js
uv run pytest -q
```

### Production release gate

Do not call the visual redesign shipped from a successful local build alone:

1. deploy through the normal branch/CI path;
2. verify live asset/cache markers;
3. verify `/health` returns 200;
4. repeat the read-only group-repair journey;
5. repeat the desktop screenshot journey and 390px mobile journey;
6. compare live computed styles with local source intent;
7. report CI, Railway health, browser evidence, and remaining untested account flows separately.

---

## 10. Risks, non-goals, and decisions

### Risks

- Making the timetable opaque can remove too much campus identity; mitigate with a controlled canvas edge/landing treatment, not transparency behind text.
- Token cleanup can break custom themes; preserve the custom-theme schema and run theme contracts.
- Reducing chrome can hide important safety cues; keep registration countdowns, seat status, exact Đ1 transitions, and clash markers inline.
- Reordering feature surfaces can break deep links; preserve IDs, hashes, and existing routes.
- Production may still serve a different bundle; verify asset markers and browser state after deployment.

### Non-goals

- No framework migration.
- No new UI component library.
- No new CDN or runtime dependency.
- No backend policy/math rewrite as part of visual polish.
- No deletion of the campus identity.
- No removal of safety, accessibility, or semantic status cues.
- No direct edits to generated bundles.

### Decisions already made

- Keep the current stack.
- Keep all six curated themes and custom themes.
- Keep pure-black as the default until hierarchy/material cleanup is measured; do not change the default merely to hide the current visual issue.
- Use `Quiet Campus Instrument` as the visual direction.
- Make timetable surfaces stable and readable before tuning decorative atmosphere.
- Treat the existing repair-confirmation flow as a hard release contract.

---

## 11. Definition of done

The audit is converted into an implementation-ready redesign when:

- the screenshot problem is addressed by role separation, not random color changes;
- the timetable is clearly dominant on desktop and mobile;
- campus art remains identifiable but never competes with schedule text;
- themes feel like palette variants of one product, not six unrelated skins;
- mobile has one primary action and a coherent tools sheet;
- docs and feature surfaces lead with the user task rather than implementation detail;
- every group swap remains preview-before-apply;
- all targeted browser and structural checks are green;
- production evidence confirms the deployed bundle matches the local visual contract.

## 12. Reference material

- `DESIGN.md`
- `BKPLAN_UI_UX_REDESIGN_PLAN.md`
- `BKPLAN_UI_UX_LIVE_AUDIT_2026-12-18.md`
- `BKPLAN_UI_UX_POST_CHANGE_AUDIT_2026-12-18.md`
- `BKPLAN_UI_UX_FIX_FOLLOWUP_2026-12-19.md`
- `BKPLAN_UI_UX_BLOCKERS_RESOLVED_2026-12-19.md`
- `BKPLAN_UI_UX_PRODUCTION_AUDIT_2026-12-19.md`
- Nielsen Norman Group heuristics: <https://www.nngroup.com/articles/ten-usability-heuristics>
- Material Design 3 structure: <https://m3.material.io/foundations/designing/structure>
- Carbon accessibility guidance: <https://www.carbondesignsystem.com/building-blocks/foundations/accessibility/overview>
- WCAG 2.2 target size: <https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html>

# Repository Agent Instructions (`AGENTS.md`)

Operating rules and non-negotiable engineering contracts for AI agents contributing to **Lịch Bách Khoa (BK Plan)**. Read `DESIGN.md` alongside this file before changing any frontend, backend, userscript, or student-facing copy.

## Feature workflow for Codex, LGBT and OMP

Start in the BK Plan worktree that owns the task. This file is the shared entry point; a personal profile, an Antigravity transcript or a globally installed skill is not required.

1. **Define success.** State the student-visible result, one case that must work and one boundary that must not change. For a tooling change, name the contributor-visible result instead. Keep this in the task; do not create a plan file for a small change.
2. **Find the owner and consumers.** Use the map below. Follow actual callers before editing. Name the affected UI, export or HTTP response; do not mirror a Python rule in JavaScript just to fix one screen.
3. **Implement in the source.** Preserve the six-layer import rule and MyBK's read-only boundary. For frontend changes, edit `web/js/`, `web/css/` or `web/tm/` under `src/hcmut_planner/`, then rebuild with `uv run python scripts/build_web_bundle.py`.
4. **Prove the result.** Exercise the owning rule and an affected consumer. For UI, exercise the interaction in a browser against local demo or synthetic data. Name required automated browser journeys `test_playwright_*`; CI must not count a skipped journey as success. Never use a student account as a CI fixture.
5. **Hand off.** Record the case exercised, exact check and result. Separate local, CI and live evidence. Apply the changelog and student docs rules below only when their conditions hold. A feature branch is not a production release.

| If the feature changes… | Start here (relative to `src/hcmut_planner/`) | Example proof |
| --- | --- | --- |
| Week, group or campus overlap | `domain/schedule.py`; follow into `planner/` and affected displays or exports | Two labs at the same time on disjoint weeks fit; a shared week conflicts. Compare the displayed result with the solver. |
| Academic policy, quotas or program horizon | `rules/`; use `catalog/` for input parsing, `planner/` for plan selection | Exercise representative programs on both sides of the rule, including missing data. |
| Public HTTP routes or session allocation | `app/routes_public.py` for handlers; `app/server.py` for dispatch order | Request the public route without a cookie; check its response and that no session was created. |
| MyBK data or the registration helper | `mybk/` for acquisition; `web/tm/` for the browser helper | Use a synthetic response or local page. Assert the read result and that no registration mutation is sent. |

**Skills are scoped aids, not prerequisites.** The project ships `bkplan-engineering-harness` with its HCMUT generalization matrix. Select it by name in the active project's skill catalog for cross-layer or academic work. In OMP, audit the resolved name first; a reference-limited result permits guidance only, not executing unchecked scripts. If unavailable, use this workflow and the repository tests. Do not install a global copy, bypass a hold, or change another project's settings. When available, use `omp-repro-debugging` for an unexplained regression or `omp-browser-journey-qa` for a user interaction; do not load both for every feature.

---

## 1. Mandatory Deploy Changelog Rule (`src/hcmut_planner/web/changelog.json`)

Every user-facing feature, bug fix, or unique update prepared for deployment to `main` **MUST** add a concrete, student-facing entry to `src/hcmut_planner/web/changelog.json` using the repository CLI helper:

```bash
uv run python scripts/add_changelog.py \
  --title "Short Vietnamese release headline" \
  --bullet "Screen/Module: concrete change and direct student-facing impact." \
  --bullet "Screen/Module: second unique feature and direct student-facing impact." \
  [--tm]
```

### Specificity & Uniqueness Standard
- **Name the exact surface and impact**: Every bullet MUST name the specific screen or module (e.g., `Xếp lịch`, `Trợ lý ĐKMH`, `Môn bị loại`, `Lộ trình`, `Tính GPA`, `BKalendar`, `Custom Theme Studio`, `MyBK Monitor`, `Trợ lý Tampermonkey`, `/docs`), state exactly what changed, and describe the direct impact for HCMUT students.
- **No vague catch-alls or raw git commits**: Never write generic filler (e.g., `"Cập nhật giao diện"`, `"Sửa một số lỗi"`, `"Tối ưu hệ thống"`) and never copy raw commit messages or technical diff jargon (e.g., `"fix: css padding"`, `"refactor state hydration"`).
- **One bullet per unique feature**: When a deploy ships multiple distinct features or fixes, record **each unique feature as its own explicit bullet** (or create separate timestamped entries for separate deploys). Never collapse unrelated features into one generic sentence.
- **Write in natural Vietnamese**: `changelog.json` renders directly to HCMUT students inside Landing and Workspace 24-hour banners and `/docs#changelog`. Keep `--title` concise and free of raw semver noise (`v1.x.y`) so single-line banners stay scannable.
- **`--tm` flag discipline**: Pass `--tm` (`"updates_tm_script": true`) **if and only if** `src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js` changed in that deploy. Passing `--tm` activates the 1-click **`"Cập nhật trợ lý"`** button inside that update item.

#### Good vs. Bad Example (Vietnamese)
- **Bad**:
  - Title: `"Cập nhật giao diện và sửa lỗi"`
  - Bullets: `["Sửa một số lỗi nhỏ", "Tối ưu hệ thống", "fix: css padding & bkalendar"]`
- **Good**:
  - Title: `"Gọn Trợ lý ĐKMH, sửa đếm tuần nghỉ lễ BKalendar & thêm nút ? giải thích"`
  - Bullets:
    - `"Trợ lý ĐKMH: gộp danh sách môn Giữ nguyên Đ1 để tập trung vào các bước cần đổi/hủy/đăng ký mới và đồng bộ hướng dẫn theo chế độ sắp xếp."`
    - `"BKalendar: sửa lỗi đếm thiếu số tuần nghỉ lễ (EXDATE) ở chế độ danh sách và gập gọn chi tiết lỗi OAuth để dễ xử lý."`

### 24-Hour Auto-Expiry Lifecycle
1. Entries are stored newest-first in `src/hcmut_planner/web/changelog.json` with Asia/Ho_Chi_Minh (`+07:00`) ISO-8601 timestamps (`id`, `deployed_at`, `title`, `bullets`, `updates_tm_script`).
2. `GET /api/updates` (default `window_hours=24`, clamped `1..168`) partitions entries into `recent` (`<= 24h`, excluding future timestamps) and `all`:
   - **Landing (`#landingUpdatesBar`)**: Displays up to **2** undismissed `<= 24h` deploys as slim (`<= 36px`) rows plus an expandable `"+N lần cập nhật khác hôm nay ▾"` toggle when more than 2 exist (per-ID dismissal in `localStorage["bkplan_dismissed_updates_v1"]`). Never render inside `#loginModal`.
   - **Workspace (`#wsUpdatesBar` + `#btnUpdatesPopover` / `#updatesPopover`)**: Displays at most **1** compact dismissible strip while undismissed 24h deploys exist, paired with the topbar pill opening the full stacked 24h popover.
3. After 24 hours, entries leave `recent` automatically and remain permanently archived on **`/docs#changelog`**.

---

## 2. 3-Tier UI Copy, Typography & `/docs` Discipline

Follow `DESIGN.md` strictly so future changes never re-introduce small-text clutter or multi-sentence prose inside operational screens:

1. **Tier 1 — Workspace Action UI (`index.html`, `app.js`, `styles.css`)**:
   - Keep only scannable numbers, concise operational tags, and load-bearing safety cues (registration countdowns, seat hotness, exact Đ1 transitions, clash warnings, active override strips, single trust strip at `#loginModal` and `#tmHelperBar`).
   - **Zero prose paragraphs** and **zero raw semver strings (`v1.x.y`)** in workspace UI chrome.
   - **Typography floor**:
     - **Zero `.5px` subpixel font sizes** anywhere in `styles.css`, `docs.html`, `error.html`, or injected userscript CSS.
     - **Zero font sizes `< 11px`** anywhere.
     - Enforce a **`>= 12px` minimum floor** (`--fs-xs: 12px`, `--fs-sm: 13px`, `--fs-base: 14px`, `--fs-md: 15px`, `--fs-lg: 16px`), with crisp integer **`11px` (`--fs-grid-tag`) strictly reserved** for dense fixed-height timetable / BKalendar grid micro-tags so 2-period blocks do not clip on `1366×768` screens.
   - **Contrast & Vietnamese leading**: Maintain **WCAG AA `>= 4.5:1`** text contrast across all **6 curated themes** (`pure-black` default, `graphite-amber`, `obsidian-pine`, `noir-burgundy`, `warm-paper`, `swiss-ash`) and **Custom Dark/Light** themes (no legacy ocean-blue tokens; switching back to a preset must clear 100% of custom inline CSS variables). Enforce **`line-height >= 1.4`** on multi-line Vietnamese prose, descriptions, cards, and table cells (`1.65` in `/docs`).
2. **Tier 2 — Contextual `?` Micro-Help (`#inlineHelpPopover`)**:
   - Use reusable `?` triggers (`data-help-key` / `data-help-anchor` -> `#inlineHelpPopover`, max `320px`) holding **1–3 concise lines** of Vietnamese explanation and a deep-link (`Đọc chi tiết ↗`) to `/docs#<anchor>`.
   - Every `/docs#<anchor>` reference in `index.html` and `app.js` MUST match an existing `id="..."` in `docs.html`.
3. **Tier 3 — Standalone Student Docs (`src/hcmut_planner/web/docs.html`) & `DESIGN.md`**:
   - Whenever a unique feature adds or changes student-facing workflows, rules, rubric logic, or settings, update the matching section in `docs.html` across its 8 stable anchors: `#quickstart`, `#planner-modes`, `#rubric`, `#dkmh-steps`, `#excluded`, `#gpa`, `#bkalendar`, `#changelog`.
   - Keep `DESIGN.md` updated whenever layout architecture, navigation, theme contracts, or backend copy invariants change.

---

## 3. Non-Negotiable Repo Invariants & Verification Gate

### Core Codebase Invariants
- **Pre-session HTTP routes**: `src/hcmut_planner/app/routes_public.py` owns the handlers; `src/hcmut_planner/app/server.py` dispatches `GET /health`, `GET /docs`, `GET /docs/`, and `GET /api/updates` **before** `self._resolve_session()`. These responses must return `Cache-Control: no-cache`, emit no `Set-Cookie` header and create no cloud session. `webapp.py` is only the runnable entrypoint.
- **CSS hygiene (`src/hcmut_planner/web/styles.css`)**:
  - Zero `font-style: italic`.
  - Zero `transition: all` (always transition explicit properties).
  - Zero external URLs (`http://` or `https://`).
  - Zero `.5px` subpixel font sizes and zero `< 11px` font sizes.
  - Balanced braces (`{` count equals `}` count).
- **Tampermonkey Userscript (`src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js`)**:
  - **100% read-only**: the entire file must contain **exactly one `.click(` call**, located strictly inside `safeReadOnlyInteract()`, preserving all DOM and write-action guards (`dangky`, `huy`, `chon`, `hieuchinh`). Never auto-register, auto-drop, or trigger network mutations.
  - **Version & auto-update sync**: whenever the userscript changes, bump and keep identical `@version`, `SCRIPT_VERSION` (in the userscript), and `TM_EXPECTED_VERSION` (in `src/hcmut_planner/web/app.js`), preserve `@updateURL` and `@downloadURL`, keep `TM_MIN_COMPAT_VERSION` separate for breaking compatibility only, and pass `--tm` to `scripts/add_changelog.py`.
- **Static asset cache-busters (`src/hcmut_planner/web/index.html`)**: Keep the `?v=` query token **identical** across `/static/styles.css?v=...`, `/static/sfx.js?v=...`, and `/static/app.js?v=...` (and bump it on web asset changes).

### Mandatory Verification Gate (Run Before Every Commit / PR)
Run all checks cleanly and leave zero untracked temp artifacts (e.g., `.pytest_tmp`):

```bash
uv run python scripts/build_web_bundle.py --check
uv run ruff format --check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/refresh_graphify.py
uv run ruff check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/refresh_graphify.py
uv run ty check src
node --check src/hcmut_planner/web/app.js
node --check src/hcmut_planner/web/sfx.js
node --check src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js
uv run pytest -q
```

> **Localhost proxy note (Windows / PowerShell)**: Clear proxy env vars before running server-bound `pytest` suites if a system proxy is set:
> `$env:HTTP_PROXY=''; $env:HTTPS_PROXY=''; $env:ALL_PROXY=''; $env:NO_PROXY='127.0.0.1,localhost'; uv run pytest -q`

---

## 4. 6-Layer Strict DAG & Maintainable Design Contract

- **Strict Acyclic Backend DAG (`src/hcmut_planner/`)**:
  `domain (L0) → rules (L1) → catalog (L2) → planner (L3) → mybk (L4) → app (L5)` (enforced by `tests/test_web_bundle_sync.py::test_backend_six_layer_acyclic_dag`). Circular imports and upward layer dependencies are forbidden.
- **Modular Frontend Bundle (`src/hcmut_planner/web/js/*.js` → `web/app.js`)**:
  Always edit the 18 cohesive modules under `src/hcmut_planner/web/js/` (`00_schedule_primitives.js` .. `17_help_updates_and_boot.js`) and rebuild `src/hcmut_planner/web/app.js` deterministically with `uv run python scripts/build_web_bundle.py` (never edit `app.js` by hand). `--check` enforces byte-for-byte bundle sync, ascending manifest order, DOM ID integrity, and zero TDZ forward-references.
- **Single Source of Truth (No Band-Aid Patches)**:
  Place every invariant or math primitive in its single owning seam (e.g., week-aware slot math in `domain/schedule.py`, academic/track rules in `rules/`), never duplicate rules across layers, and never hardcode example course codes (e.g., `if code == "CO2039"`) to make a single test or user screenshot pass.

---

## 5. HCMUT School-Wide Generalization Rule (13 Faculties · 68 Majors · 8 Tracks)

Whenever a user reports a bug or requests a rule using one concrete example, **automatically generalize and verify the solution across all of HCMUT** (consult `.agents/skills/bkplan-engineering-harness/references/hcmut_generalization_matrix.md`):
- **All 13 Faculties / 68 Majors / 318 Programs (`K2020–K2027`)**: Never assume CSE/KHMT or 4-year `K2024` defaults.
- **All 8 Tracks & Class-Prefix Families**: `CQ (L)`, `CTTA (CC)`, `DHNB (A)`, `CNTN (TN+L)`, `CTTT (TT+CC)`, `CTQT (CN+DT+CC)`, `PFIEV (VP)`, `SN (L+K)` plus dynamic MyBK prefixes (`DTQ`, `CCQ`, `VL`, `TX`, ...) with exact prefix-boundary matching.
- **All Course Types & Constraints**: Mandatory blocks, TCCN/specialty tracks, TCTD (QĐ 2928 + HĐHV), all 9 zero-credit buckets (`PE`, `MI`, `SK`, `SP OISP`, `JP`, `SP1043`, `CNTN D.3`, `SHCD`, `LA0017/19`), all 4 rule kinds (`TQ`, `HT`, `SH`, `KN`), TCTL gates, and the **week dimension (`weeks` / `weeks_raw`)** for alternating-week Labs, half-term courses, and cross-campus travel.
- **Multi-Faculty Regression Coverage**: New tests MUST cover multiple representative faculties, tracks, and boundary/missing-data cases — not just the user's cited example.

---

## 6. `.graphify/` Offline Code Graph Discipline

- Before modifying shared core functions with cross-file callers (e.g., `slots_conflict`, `compute_canonical_block_quotas`, `detect_class_prefix_from_progress`), query the offline AST graph (0 LLM tokens) and confirm every hit in source:
  ```bash
  uv run python scripts/refresh_graphify.py extract
  uv run python scripts/refresh_graphify.py affected <symbol> --depth 2
  uv run python scripts/refresh_graphify.py check-fresh
  ```
- Keep `.graphify/` and `graphify-out/` strictly outside Git (enforced in `.gitignore`). Never run `graphify install`, upload code graphs, or invoke LLM backends.

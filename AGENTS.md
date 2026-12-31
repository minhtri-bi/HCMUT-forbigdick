# Repository Agent Instructions (`AGENTS.md`)

Operating rules and non-negotiable engineering contracts for AI agents contributing to **Lịch Bách Khoa (BK Plan)**. Read `DESIGN.md` alongside this file before changing any frontend, backend, userscript, or student-facing copy.

## Feature workflow for Codex, LGBT and OMP

Work in the task's BK Plan worktree. Use one vertical slice per behavior, **not** a new folder or a file per layer. The six Python layers stay in place.

1. **Locate the change.** In the task, name the student or contributor outcome, existing owner, affected consumer and one invariant to preserve. Follow real callers. No plan file, per-feature registry or new scaffold.
2. **Choose the smallest edit.** Extend the existing owner for the same decision. If the change has a separate reason to change, extract just that responsibility beside the owner. Name its input, result and first caller before creating a file. Move the callers and delete the old implementation in the same change. No generic helpers, numbered copies or pass-through wrappers.
3. **Keep effects at the edge.** Pass data into rules and planners. Keep network access, credentials and persistence in adapters. Routes validate and coordinate; UI renders the result. Don't recalculate policy in a route, template or export. Change only layers that have work to do.
4. **Prove the slice.** Run `uv run pytest -q tests/test_web_bundle_sync.py` and the owner and consumer tests. For UI, exercise a local demo or synthetic browser journey. Name required journeys `test_playwright_*`; CI rejects skips. Never use student accounts as fixtures.
5. **Hand off.** Report the owner, any new file's responsibility, the preserved boundary, commands and outcomes. Separate local, CI and live evidence. Apply the release rules below only when their conditions hold.

### Autonomous run mode

Run normal feature work end to end without mid-task prompts. The user reviews the final diff and evidence, not each edit.

1. Run the 30-day Agent Reach/`last30days` research preflight.
2. Infer owner, consumer, invariant and proof from the task and existing callers.
3. Run `uv run python scripts/check_harness.py --base "$BKPLAN_BASE"` before editing and after each structural change.
4. Edit only the inferred owner and its proof paths. Prefer the current stack and existing seams.
5. Repair deterministic failures automatically for at most two attempts. Do not retry an unknown failure blindly.
6. Stop and report only for missing base refs, credentials, external side effects, dependency installation, or unresolved test failures.
7. Finish with the gate report, targeted evidence, changed paths and remaining risks.

`scripts/check_harness.py` is the executable contract. It enforces source budgets, known owners, generic-file rejection, dependency review, zero-import frontend modules and an inferred feature contract. It never installs packages, calls the network or asks an interactive question.

| If the feature changes… | Start here (relative to `src/hcmut_planner/`) | Example proof |
| --- | --- | --- |
| Week, group or campus overlap | `domain/schedule.py`; follow into `planner/` and affected displays or exports | Two labs at the same time on disjoint weeks fit; a shared week conflicts. Compare the displayed result with the solver. |
| Academic policy, quotas or costs | `rules/quotas.py`, `rules/term_policy.py` or `rules/tuition.py`; `planner/` consumes decisions | A missing fee is not zero. Check `tests/test_hk3_tuition.py` and the ranking consumer in `tests/test_hk3_ranking.py`. |
| Public HTTP routes or session allocation | `app/routes_public.py` for handlers; `app/server.py` for dispatch order | Request the public route without a cookie; check its response and that no session was created. |
| MyBK data or the registration helper | `mybk/` for acquisition; `web/tm/` for the browser helper | Use a synthetic response or local page. Assert the read result and that no registration mutation is sent. |
| Workspace writes and isolation | `app/workspace_store.py` for mutations; `app/session_runner.py` for scan orchestration | A stale result cannot overwrite a newer workspace. Check `tests/test_workspace_concurrency.py` and `tests/test_account_isolation.py`. |
| Screen behavior or styling | The relevant `web/js/` and `web/css/` feature sources, not global boot or base styles | Follow the existing interaction through `apiGet` / `apiPost` where applicable. Check empty, success and failure states on desktop and mobile. |

**Skills are scoped aids, not prerequisites.** The project ships `bkplan-engineering-harness` with its HCMUT generalization matrix. Select it by name in the active project's skill catalog for cross-layer or academic work. In OMP, audit the resolved name first; a reference-limited result permits guidance only, not executing unchecked scripts. If unavailable, use this workflow and the repository tests. Do not install a global copy, bypass a hold, or change another project's settings. When available, use `omp-repro-debugging` for an unexplained regression or `omp-browser-journey-qa` for a user interaction; do not load both for every feature.

## 0.5 Research before new work

For every new feature or cross-layer behavior change, run the repository `research` collector before editing:

```powershell
research --topic "<feature, owner and technical constraints>" --profile developer --days 30
```

This invokes Agent Reach and the `last30days` collector. Search the existing project skill catalog first; use `npx skills find ...` only to discover candidates. Never install or update a skill, framework or dependency automatically.

Record in the task or hand-off:
- feature type, current owner, affected consumer and constraints;
- candidate skills/frameworks with source URL, publication date and project fit;
- selected candidate or explicit `keep current stack` decision;
- rejected alternatives and reason;
- implementation seam plus exact owner and consumer checks.

Treat snippets, rankings and thin/partial research as leads, not proof. If research warns or returns no dated evidence, keep the implementation local and mark external evidence thin. Choose a new framework only when the current stack cannot satisfy the boundary and verification contract, with explicit authorization for the dependency change.

---


## 0.6 Deploy latency and branch contract

Production deploys target `main`, not `master`. A push to `main` triggers `.github/workflows/ci.yml` on `windows-latest`.

The CI gate runs the full locked pytest suite after structural, format, lint, type, bundle, and Node checks. Observed baseline on 2026-12-17: `892 passed`; pytest took `256.08s`, and the complete CI run took about `4m44s`. Treat full pytest as the primary deploy latency source. Do not run the same full suite twice when a matching CI run is already green.

Railway deploys separately from GitHub Actions through `railway.json`: Docker build, app startup, then `/health` readiness. The configured health-check timeout is 60 seconds, with up to 10 restart attempts. Report deployment complete only after Railway reports a healthy deployment or the production health endpoint confirms it.

Docker cache caveat: `Dockerfile` copies `src` before `uv sync`, so source edits invalidate the dependency-install layer. Runtime dependencies also include Playwright although cloud mode does not launch a browser. Consider BuildKit cache mounts, dependency-layer reordering, or splitting optional dependencies only after measuring the benefit.

When deploying, check the target branch, reuse a green CI result, batch related commits, and distinguish CI wait time from Railway build and health-check time. Never call a deploy complete from a successful push alone.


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
The structural check in `tests/test_web_bundle_sync.py` runs inside pytest. By default it compares local edits, including untracked files, with `HEAD`. Set `BKPLAN_BASE=origin/main` in the environment for the complete branch. CI uses the PR base, feature branch point or pre-push main commit. A missing base is a setup error, not a pass.

Run all checks cleanly and leave zero untracked temp artifacts (e.g., `.pytest_tmp`):

```bash
uv run python scripts/check_harness.py --base "${BKPLAN_BASE:-HEAD}"
uv run python scripts/build_web_bundle.py --check
uv run ruff format --check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/check_harness.py scripts/refresh_graphify.py
uv run ruff check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/check_harness.py scripts/refresh_graphify.py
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
  `domain (L0)`, `rules (L1)`, `catalog (L2)`, `planner (L3)`, `mybk (L4)`, `app (L5)`. Import only the same layer or lower, never cyclically or via root entrypoints. No network clients in L0–L3 except `catalog/sync.py`. `tests/test_web_bundle_sync.py::test_backend_six_layer_acyclic_dag` checks the graph.
- **Frontend ownership**: Edit `web/js/`, `web/css/` or `web/tm/`. `scripts/build_web_bundle.py` is the sole ordered manifest. For a justified split, register the source there in filename order, with primitives, tokens and the userscript guard first in their respective lists and app boot last. Rebuild with `uv run python scripts/build_web_bundle.py`; never patch generated outputs. `--check` verifies byte sync, DOM IDs, declaration order and userscript safety.
- **Browser transport**: Use `apiGet` and `apiPost` for workspace requests. Direct `fetch` calls belong only in the named adapters in `FETCH_OWNERS`. Keep anonymous public polling separate from CSRF, session recovery and student credentials. Test cancellation and failure before adding another transport owner.
- **Growth limit**: Handwritten Python, JS and CSS in `src/` and `tests/` may not grow past 2,000 lines. Larger existing files can shrink or stay level. Extract a coherent responsibility, not arbitrary line ranges. Add cases to the closest focused test, not `test_app_and_hcmut.py`. The three generated bundles are exempt.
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
---

## 7. Parallel OMP Worktrees & Substate Coordination

When running multiple OMP sessions concurrently on BK Plan, isolate every task in its own linked worktree and coordinate live file/test overlaps through **Substate** (`~/.local/bin/substate`):

- **Non-interactive shell environment on `acer`**: Prepend `PATH="$HOME/.local/bin:$HOME/.local/share/mise/shims:$PATH"` before invoking `uv`, `graphify`, `substate`, or `node`.
- **Worktree isolation**: Always branch from fresh `origin/main` into `/home/minhtri/workspaces/worktrees/bkplan-<task>`:
  ```bash
  git fetch origin
  git worktree add /home/minhtri/workspaces/worktrees/bkplan-<task> -b <type>/<task> origin/main
  ```
  Never share a single checkout between concurrent OMP sessions.
- **Substate session lifecycle** (run inside the task worktree):
  1. Start (and update when changing steps): `substate start --doing "<short summary>"`
  2. Before editing a file: `substate comments <path>`
  3. Serialize shared/heavy test or bundle commands: `substate run --queue pytest --limit 1 -- uv run pytest -q <tests>`
  4. Coordinate shared keys or overlapping peers: `substate keys`, `substate set <key> <val>`, `substate tell <branch> "<one line>"`
  5. Pre-push check: `substate watch --now`
  6. Retire cleanly before dropping a branch or removing a worktree: `substate end`
- **Shared-bottleneck serialization**: Only **one** active OMP task at a time may modify shared aggregation files:
  - `src/hcmut_planner/web/app.js`, `src/hcmut_planner/web/styles.css`, `src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js`
  - `src/hcmut_planner/web/index.html`, `src/hcmut_planner/web/changelog.json`
  - `src/hcmut_planner/domain/models.py`, `src/hcmut_planner/app/state.py`
  Coordinate access with a Substate key (e.g., `lock/web-bundle`) or sequence merges through the coordinator.
- **Dual ledger**: Substate handles live cross-worktree overlap detection, comments, and queue turns. The canonical ledger `/home/minhtri/workspaces/HCMUT-forbigdick/.omp/STATUS.md` remains the durable record for workstream ownership, commit SHAs, push status, and verification evidence.

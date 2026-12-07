# Lịch Bách Khoa (BK Plan) — Low-Text Calendar-First Architecture (`DESIGN.md`)

## 1. Decluttered Student UX Principles
- **Calendar First, Minimal Words**: Cut tautological subtitles, repeated trust boilerplate, and inline tutorials so the Weekly Visual Timetable sits directly below a slim header and compact filter strip.
- **Keep Load-Bearing Safety Cues Inline**: Never bury time-critical or mistake-preventing cues in external docs. Always keep visible inline:
  - ĐKMH registration window countdowns & exact timestamps (`upcoming` reminder buttons only while upcoming).
  - Seat hotness / remaining slots (`🔥 Rất nóng`, `⚡ Chặt`, `1 nhóm mở`) and exact Đ1 transitions (`A01_A01 → A01_A02`, `Hủy Đ1`, concise operational dependency cues in `Trợ lý ĐKMH`).
  - Timetable cell essentials: Campus (`CS2`), Room, late start-week (`T3`), and clash markers (`⚠ Trùng Đ1`).
  - Active override mode strips (`Phương án B`, `Ghép lịch bạn bè`) and conditional mistake guards (e.g., BKNetID vs MSSV login hint, private-block share warnings).
  - One concise read-only trust strip at high-friction trust moments (`#loginModal` and `#tmHelperBar`), without echoing it 4+ times across the app.
- **Unified Solver & Transparent 3-Layer HCMUT Rubric Suite**:
  - Class group selection (`#selPrefix`) is constrained to official HCMUT prefixes (`L`, `CC`, `A`, `TN`, `VP`, `CN`, `DT`, `TT`, `P`, `K` + `Tất cả nhóm lớp`) populated dynamically from the scanned term's open sections, enforcing ĐHNB Japanese group rules (`KHMT: A01–A02`, other majors: `A03–A04`).
  - Generalized HCMUT controls live in the `Lọc thêm` slide-over drawer with a unified **2-tier priority model** (`Tầng 1 · Bắt buộc` above `Tầng 2 · Tự chọn mới & Học cải thiện`, 5 Tier-2 policies, retake grade threshold, and max retake cap).
  - **Layer 1 — 6-Criterion Course Workload Rubric** (`0–10đ` → `1/5` to `5/5`): credits/weekly density, course level & knowledge block, Lab/Workshop/Project/BTL intensity, prerequisite/foundation gaps (`TQ/HT/KN`), prerequisite depth/unlock factor, and retake familiarity (`-2đ` floor `1/5`). Itemized per course when clicking any timetable block.
  - **Layer 2 — 10-Criterion 100-Point Plan Ranking Rubric**: scored across 8 student goals (`balanced`, `on_track`, `max_credits`, `keep_d1`, `light_load`, `gpa_boost`, `free_days`, `exam_safe`). When `has_d1=False`, `d1_stability` becomes `0` and its weight redistributes proportionally across the remaining 9 criteria via largest-remainder rounding so the scale always totals exactly `100đ`.
  - **Layer 3 — Curriculum Health & TCTL Gates**: progress by official knowledge blocks, critical-path unlock bottlenecks, and TCTL gates (`SV_N2 ≥ 28`, `SV_N3 ≥ 55`, `SV_N4 ≥ 85`, plus internship/capstone thresholds `83/89/105 TC`) live in the dedicated `Lộ trình` (`#viewRoadmap`) surface rather than being duplicated inside `#rubricPopover`.
- **Scannable Left Rail (`310px`)**: Plan cards show rank, credits, edit/seat cues, and clean course names with semantic role dots. Course picker cards keep name, `code · TC · workload`, unlock badge (without duplicating text), and `★ Ghim` / `✕ Bỏ`.

## 2. Typography & Contrast Floor
- **Explicit Integer Scale Tokens (`:root` in `styles.css`)**:
  - `--fs-grid-tag: 11px` (timetable micro-tag exception only)
  - `--fs-xs: 12px` (badges, pills, labels, compact meta, table headers)
  - `--fs-sm: 13px` (secondary descriptions, table cells, popover prose)
  - `--fs-base: 14px` (primary UI body, form inputs, buttons)
  - `--fs-md: 15px` (section leads, editorial `/docs` body)
  - `--fs-lg: 16px` (panel & card headings)
- **Zero `.5px` Subpixel Sizes**: No fractional font sizes (`9.5px`, `10.5px`, `11.5px`, `12.5px`, etc.) in `styles.css`, `docs.html`, or injected userscript CSS so text stays crisp on 100% and 125% Windows displays.
- **Minimum Font-Size Floor**: `>= 12px` across all labels, pills, helper copy, table headers, and controls (`>= 13px` for secondary prose/tables, `>= 14px` for primary body/inputs).
  - *Timetable-Grid Micro-Tag Exception*: Crisp integer `11px` (`var(--fs-grid-tag)`) is permitted strictly inside fixed-height dense timetable / BKalendar grid cells (`.slot-top`, `.slot-room`, `.slot-sub`, `.slot-week`, `.seat-tag`, `.cs2-tag`, `.slot-friend-badge`, `.period-clock`, `.bkal-grid-meta`, `.mini-slot-meta`, `.gpa-axis-mark`, `.mob-badge`, `.mobile-nav-btn`) so 2-period blocks never clip on `1366×768` screens. **Zero font sizes `< 11px` anywhere.**
- **WCAG AA Contrast (`>= 4.5:1`)**:
  - Light Calm Glass: `--ink-muted` is darkened to pass `>= 4.5:1` WCAG AA contrast against `--canvas` (`#dce4f0`) and every translucent light glass surface (`--glass-recessed`, `--glass-pane`, `--glass-card`, `--glass-elevated`).
  - Soft Dark Liquid Glass: `--ink-muted` and secondary inks maintain `>= 5.0:1` contrast against dark glass layers.
- **Vietnamese Diacritic Leading**: Multi-line Vietnamese prose, descriptions, table cells, and cards enforce `line-height >= 1.4` (`1.65` in `/docs`); single-line pills/headings may use `1.2–1.3`.

## 3. 3-Tier Progressive Disclosure Architecture
1. **Tier 1 — Scannable Action UI**: Always-visible controls, numbers, short operational tags, and safety warnings — no multi-sentence tutorials, no raw semver badges (`v1.x.y`), and no Google Cloud Console admin copy exposed to students.
2. **Tier 2 — Contextual On-Demand Micro-Help**: Lightweight reusable `?` popovers (`#inlineHelpPopover`, max `320px`, `1–3` concise lines) on non-obvious toggles (`chkAssumePassed`, `chkStrictRules`), Rubric scores, GPA `TC GPA / TCTL / MyBK` rounding, step rationales (`note_detail`), excluded reasons, and BKalendar color scope — each ending with a deep-link (`Đọc chi tiết ↗`) to Tier 3.
3. **Tier 3 — Standalone Student Documentation (`GET /docs`)**: Self-contained `src/hcmut_planner/web/docs.html` served pre-session (zero cloud-session consumption, zero bloat in `app.js`), syncing Light/Dark mode via `localStorage["bkplan_theme"]` + `html[data-theme]`, comfortable `15px / 1.65` editorial typography, sticky TOC on desktop + collapsible TOC on mobile, and 8 stable `#anchors`:
   - `#quickstart`, `#planner-modes`, `#rubric`, `#dkmh-steps`, `#excluded`, `#gpa`, `#bkalendar`, `#changelog`.

## 4. 24h Deploy Update Banner & Tampermonkey Auto-Update Contract
- **Canonical Changelog Feed**: `src/hcmut_planner/web/changelog.json` (newest-first JSON array of `{id, deployed_at, title, bullets, updates_tm_script}`), managed via `scripts/add_changelog.py` and served pre-session by `GET /api/updates` (default `window_hours=24`, returning `{window_hours, server_time, recent, all}`).
- **Landing Surface (`#landingUpdatesBar`)**: Placed immediately above `.landing-grid` (outside its template areas), showing at most **2 most recent** `<= 24h` deploys as slim (`<= 36px`) dismissible rows (per-ID persistence in `localStorage["bkplan_dismissed_updates_v1"]`), with an expandable `"+N lần cập nhật khác hôm nay ▾"` toggle if `> 2` undismissed deploys occurred within 24h. Never placed inside `#loginModal`.
- **Workspace Surface (`#wsUpdatesBar` + `#btnUpdatesPopover`)**: Shows at most **1 single dismissible strip** when undismissed 24h deploys exist, alongside a topbar pill (`#btnUpdatesPopover`) opening a stacked 24h popover (`#updatesPopover`).
- **Auto-Expiry**: Entries leave `recent` automatically once older than 24 hours and remain permanently archived in `/docs#changelog`.
- **Tampermonkey Auto-Update**: `bkplan-dkmh-highlighter.user.js` declares `@updateURL` and `@downloadURL` pointing to `https://bk-app.up.railway.app/static/bkplan-dkmh-highlighter.user.js`. The UI separates `TM_MIN_COMPAT_VERSION` (inline update prompt only on breaking incompatibility, never raw semver strings) from `TM_EXPECTED_VERSION` (background auto-update or subtle option inside the `⋯` menu / deploy notice).

## 5. Backend Validation & Safety Guarantees
- **Strict Pydantic v2 Request DTOs** (`extra="forbid"`, `StrictBool`) for `/api/scan/start`, `/api/workspace/load`, `/api/export/plan.csv`, plus `min_credits <= max_credits` validation on `InteractiveFilter`.
- **Structured Backend Copy**: Solver and rules emit short UI tags alongside optional detail prose (`steps[].note` + `note_detail`, `excluded[].reason_tag` + `reason`, `smart_presets[].rationale_short` + `rationale`) so UI surfaces never jam 130-char sentences into tight cells or pills.
- **Solver & GPA Invariants**: `max_workload` is always enforced regardless of Tier-2 retake policy; retaken courses in `active` are never double-counted in `projected_tctl`; missing D1 courses/sections degrade safely without `KeyError`; frontend and `gpa_engine.py` share canonical HCMUT grade scales, representative scores, `< 2.0` standing label (`Yếu / Cảnh báo`), and `max(0, new - old)` retake delta semantics.
- **Read-Only & Privacy Boundaries**: Localhost (`127.0.0.1`) and isolated multi-user Cloud mode (`HttpOnly` cookie, 30-min idle RAM TTL, zero disk persistence, pre-session `/docs` & `/api/updates`), CSRF-protected POSTs, transient RAM-only credentials, exact 8-endpoint `/dkmh/` read-only allowlist, and strict single-gate read-only DOM interaction (`safeReadOnlyInteract`) inside the Tampermonkey userscript.

# HCMUT DKMH Planner — Design System & UI/UX Architecture (`DESIGN.md`)

> Crafted with **qiaomu-design** (Craft Loop: Reference DNA Injection + Craft Density + Two-Round Render/Critique/Refine + Carbon Workflow Patterns + Preflight) and **ui-ux-pro-max** (`Productivity Tool` / Flat Precision + Keyboard Shortcuts + WCAG 2.2 Focus Not Obscured + Offline-First Local App).

---

## 1. Design Reading & Aesthetic Direction

- **Product Reality**: A local-first (`127.0.0.1`), 100% read-only HCMUT course registration workbench where engineering students compare 20–60 CP-SAT schedule clusters, verify TCTL/TQ/KN academic regulations, inspect merged weekly timetables, execute safe step-by-step Đợt 2 swaps without losing Đợt 1 seats, and export UTF-8 BOM Excel CSVs.
- **Visual Direction — Warm Academic Paper & Cal.com Calendar Precision**:
  - Rejects generic cold blue-gray SaaS dashboard chrome (`#F4F6F9` + heavy navy bars + pill soup).
  - Combines **Claude's warm parchment paper surface** (low eye-strain during long registration sessions) with **Cal.com's monochromatic architectural restraint and multi-layer ring-shadow depth**, so **semantic color appears strictly where it encodes scheduling meaning** (focus track, Đ1 swap, grade-improvement retake, read-only safety, tight seats).
- **Memorable Signature (3-Second Hook)**:
  1. Warm parchment workbench (`#F5F4ED`) with crisp ivory elevated cards (`#FAF9F5`) held by Cal.com hairline shadow rings instead of heavy double borders.
  2. **Merged `rowspan` Weekly Timetable Blocks** with inline **5-day occupancy sparkbars** right inside every ranked cluster card — students read schedule density in 1 second before opening the full grid.
  3. **Keyboard-first productivity ergonomics** (`/`, `1/2/3`, `j/k`, `Enter`, `[/]`, `?`, `Esc`) + URL hash state + sticky CP-SAT action rail with 1-click HCMUT strategy presets.

### Three Design Dials (Ba thông số tinh chỉnh)
| Dial (VN) | Level | Concrete Mapping |
|---|---|---|
| **Độ táo bạo thị giác** *(Visual Variance)* | `6 / 10` | Warm editorial paper + asymmetric 2-pane workbench (340px control rail + fluid content canvas); serif display voice paired with disciplined tabular UI; zero gratuitous decoration. |
| **Mức độ chuyển động** *(Motion Intensity)* | `3 / 10` | Crisp 150–180ms `ease-out` micro-feedback on hover/press/modals only; zero animation on high-frequency tab/keyboard switching; full `prefers-reduced-motion` fallback. |
| **Mật độ thông tin** *(Information Density)* | `7 / 10` | Operational academic workbench: progressive disclosure hides 7 secondary regulation toggles behind a live counter so strategy presets, core inputs, and the sticky solve CTA stay above the fold. |

---

## 2. Functional Contract (Immutable Across All Aesthetics)

1. **Purpose**: Let an HCMUT student connect MyBK safely (100% read-only), scan CTĐT + TKB + DKMH automatically, explore optimal non-conflicting CP-SAT plans, verify academic rules, and follow safe Đợt 2 registration order.
2. **3-Second First-View Information**:
   - Current term, academic standing (`SV_N1–N4`), projected TCTL (`earned + active`), TCTL unlock gates (`3xxx` / `4xxx`), and read-only audit proof (`allowed / 0 blocked`).
   - Ranked optimal clusters with total credits, courses added, Đ1 edit count, and 5-day occupancy strip.
3. **Core Actions Always Reachable**:
   - Connect & auto-scan MyBK (credentials RAM-only or Edge interactive window).
   - Switch 1-click presets or edit constraints and re-solve CP-SAT without losing existing results while solving.
   - Inspect merged weekly timetable + safe step-by-step Đ2 checklist + export Excel CSV.
   - Pin / exclude candidate courses and inspect CP-SAT pairwise conflict proofs.
   - Recover cleanly from infeasible filter states with 1-click relaxation buttons.

---

## 3. Reference DNA Injection (Verbatim Stolen Values)

### Donor A — Claude (`references/design-systems/claude/DESIGN.md`)
1. **Warm Paper Surface Stack**:
   - Page Canvas (Parchment): `#F5F4ED`
   - Elevated Card (Ivory): `#FAF9F5` and Pure White `#FFFFFF` for interactive controls/timetable canvas
   - Recessed Surface (Warm Sand): `#E8E6DC`
   - Hairline Warm Borders: `#F0EEE6` (subtle) / `#E8E6DC` (structural) / `#D1CFC5` (interactive ring)
2. **Warm Olive-Neutral Ink Hierarchy** (zero `#000000` pure black):
   - Primary Ink (Near Black): `#141413`
   - Control Text (Charcoal Warm): `#4D4C48`
   - Secondary Body (Olive Gray): `#5E5D59`
   - Tertiary Metadata (Stone Gray): `#87867F`
3. **Signature Brand Accent (Single Chromatic CTA)**:
   - Terracotta Brand Primary: `#C96442` (hover deepened `#B55333`, soft tint `#FCEEE8`) — primary action buttons and active selection emphasis.
   - Error Crimson: `#B53333` (soft tint `#FBECEB`).
4. **Editorial Voice Pairing**:
   - Medium-weight Serif (`Georgia, Cambria, "Times New Roman", serif`, weight `500–600`, tight `1.18–1.25` line-height, **never italic**) for landing/brand display headlines; clean local sans (`"Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif`, `14px`, line-height `1.5`) for dense Vietnamese UI readability.

### Donor B — Cal.com (`references/design-systems/cal/DESIGN.md`)
1. **Multi-Layer Ring-Border Elevation Stack**:
   - Card workhorse shadow: `0 1px 5px -4px rgba(20, 20, 19, 0.42), 0 0 0 1px rgba(48, 48, 46, 0.08), 0 4px 10px -2px rgba(48, 48, 46, 0.05)` (tinted warm to match parchment canvas).
   - Elevated popover/modal shadow: `0 2px 6px -2px rgba(20, 20, 19, 0.25), 0 0 0 1px rgba(48, 48, 46, 0.10), 0 18px 36px -8px rgba(20, 20, 19, 0.16)`.
2. **Button Inset Top Bevel**:
   - Primary dark/terracotta CTA top highlight: `inset 0 1px 0 rgba(255, 255, 255, 0.18)`.
   - Pressed tactile feedback: `:active { transform: scale(0.985); }`.
3. **Monochrome Chrome, Semantic Content**:
   - Keep header, sidebar, tabs, and table headers warm-neutral so semantic colors live exclusively on **timetable blocks**, **role markers**, and **safety/warning badges**.
4. **Disciplined Radius Scale**:
   - `4px` micro tags / `kbd` hints, `6px` inputs & compact buttons, `8px` standard cards & timetable blocks, `12px` modals & large panels, `9999px` filter pills.

### Donor C — UI UX Pro Max (`Productivity Tool` + `ux-guidelines.csv`)
1. **Deep Teal Focus Semantic** (adapted from `#0D9488` for AA/AAA contrast on parchment): `#0F766E` (soft surface `#E6F4F1`, ink `#0B4F4A`) for **Trọng tâm Data/AI** and **100% Chỉ đọc** verification shield.
2. **Mandatory Productivity Constraint (`constraint:keyboard-shortcuts`)**:
   - Global shortcut layer (`/`, `1/2/3`, `j/k`, `Enter`, `[/]`, `?`, `Esc`) with discoverable `<kbd>` hints and dedicated `?` shortcut dialog.
3. **WCAG 2.2 Focus Not Obscured (`Minimum` + `Enhanced`)**:
   - `scroll-padding-top: 72px` on scrollable panes so keyboard focus is never clipped behind sticky headers or sticky sidebars.
   - Explicit visible brand focus ring (`outline: 2px solid var(--accent); outline-offset: 2px`) on every interactive element, plus modal Tab focus-trap and focus return.
4. **Offline-First Guarantee**:
   - Zero remote CDN stylesheets, webfonts, or icon scripts — 100% self-contained local static assets + crisp inline SVGs.

---

## 4. Carbon 7-Stage Workflow Coverage

| Stage | Implementation |
|---|---|
| **1. Entry** | Integrated topbar CTA (`Quét MyBK`) + focused editorial Landing view with 1-click Local Cache resume and Offline Demo fallback. |
| **2. Setup** | Compact Academic Passport (`SV_N3`, TCTL, GPA, `3xxx/4xxx` gates) + 3 one-click HCMUT strategy presets (`Data + Cải thiện`, `Không GT2`, `Giữ nguyên Đ1`) + collapsible `Quy chế nâng cao` disclosure keeping CTA visible above fold. |
| **3. Act** | Sticky `"Giải CP-SAT"` CTA with dirty-state indicator; instant client-side credit chips, search, keyboard cluster browsing (`j/k` + `Enter`), and `[`/`]` timetable stepping. |
| **4. Progress** | Non-destructive inline solving state (existing list dims slightly + inline status pill, never wipes view); live read-only scan progress bar with allowed/blocked request counter. |
| **5. Result** | Ranked editorial cluster cards with 5-day mini occupancy sparkbars; true `rowspan` merged weekly timetable blocks with lunch divider; interactive safe D2 registration checklist; UTF-8 BOM Excel CSV downloads with auto-dismiss toast confirmation. |
| **6. Exception** | Distinct states for First Use, Scan Error (persistent banner), Pin Conflict, No Search Matches (`Xóa bộ lọc`), and Infeasible CP-SAT (**1-click recovery buttons**: nới độ nặng, tăng đổi Đ1, tắt cổng TCTL, khôi phục mặc định). |
| **7. Recovery / Exit** | URL hash persistence (`#tab=&rank=&tc=&q=`), modal focus-trap + `Esc` + focus return, instant Undo/Unpin chips, and local D2 step checklist persistence. |

---

## 5. Craft Density Inventory (Target ≥ 5; Planned 8)

1. **Atmosphere Layer (`body::before`)**: Ultra-subtle `< 2.5%` warm paper dot-grain / drafting rule grid on parchment canvas.
2. **Custom `::selection`**: Warm terracotta wash (`rgba(201, 100, 66, 0.22)`) with `#141413` ink.
3. **Brand Focus Ring (`:focus-visible`)**: Terracotta `2px solid #C96442` with `2px` offset + `scroll-padding-top: 72px`.
4. **Multi-Layer Tinted Ring Shadows**: Cal.com 3-layer warm ring shadows (`0 0 0 1px` + sharp contact + soft ambient) + CTA inset top bevel.
5. **Signature Micro-Interaction (1 Focused Delight)**: Inline **5-day occupancy sparkbars** inside every cluster card + tactile `:active` scale press (`0.985`) on buttons.
6. **Editorial Typographic Details**: Serif brand/landing display titles paired with tabular monospace numbers (`font-variant-numeric: tabular-nums`), hairline warm dividers, and crisp `<kbd>` keycaps.
7. **Custom Scrollbars**: Thin warm-stone scrollbar thumbs matching parchment chrome (`#CFCBC0` / `#AEAAA0`).
8. **Custom Geometric SVG Iconography**: Hand-crafted crisp 1.8px stroke icons (calendar check mark, read-only shield, keyboard keycap, download tray, alert triangle) — zero emoji chrome.

---

## 6. Hard Guardrails (Preflight Non-Negotiables)

- **Zero `font-style: italic`** anywhere (Vietnamese/CJK synthetic italic forbidden).
- **Zero `border-left` vertical accent stripes** on cards or selected rows (selection uses full warm ring shadow + subtle ivory/terracotta tint).
- **Zero `#000000` pure black**, zero purple-blue gradients, zero `transition: all`, zero animations on tab switching.
- **Full-height dual-pane scroll isolation** (`100dvh`, `min-height: 0`, `overscroll-behavior: contain`) collapsing cleanly to single natural scroll at `≤ 980px` with **`0px` horizontal overflow** (`scrollWidth - clientWidth === 0` without `overflow-x: clip` masking).
- **All backend API contracts & 100% read-only MyBK protections preserved untouched.**

# Lịch Bách Khoa — Low-Text Calendar-First Architecture (`DESIGN.md`)

## 1. Decluttered Student UX Principles
- **Calendar First, Minimal Words**: Cut redundant summaries, banners, and raw program IDs so the Weekly Visual Timetable sits directly below a slim 4-item header and a single 5-control filter strip.
- **On-Demand Details Only**:
  - Class group selection (`#selPrefix`) is strictly constrained to official HCMUT prefixes (`L`, `CC`, `A`, `TN`, `VP`, `CN`, `DT`, `TT`, `P`, `K` + `Tất cả nhóm lớp`) populated dynamically from the scanned term's real section counts.
  - Academic standing (`Hồ sơ học vụ`) lives inside a compact header pill (`Năm 3 · 57 TC ▾`) opening a popover.
  - Lunch / prerequisite notices collapse into a single compact `⚠ Liền trưa` pill inside the stage bar opening a small popover on click.
  - Generalized HCMUT controls live cleanly in the `Lọc thêm` slide-over drawer without per-student hardcoded course shortcuts, featuring a unified **2-tier priority model** (`Tầng 1 · Bắt buộc` above shared `Tầng 2 · Tự chọn mới & Học cải thiện`) with flexible Tier-2 policy (`Cân bằng`, `Ưu tiên môn mới`, `Ưu tiên cải thiện`, `Chỉ môn mới`, `Chỉ cải thiện`), retake grade threshold (`≤ C+/C/D+/D`), and max retake cap.
  - A transparent **5-criterion Workload Rubric** (`0–10đ` → `1/5` to `5/5`) is accessible via the compact `?` button next to the workload selector and itemized per course when clicking any class block on the timetable.
  - Clicking any class block directly on the weekly grid reveals full room/time details, tier badge, itemized workload rubric breakdown, and 1-click `★ Ghim` / `✕ Bỏ` buttons.
- **Scannable Left Rail (`310px`)**: Plan cards show rank, credits, 1 edit tag, and clean course names with semantic role dots (no redundant code soup). Course picker cards keep only name, `code · TC · workload`, and `★ Ghim` / `✕ Bỏ`.

## 2. Backend Validation & Safety Guarantees
- Strict Pydantic v2 Request DTOs (`extra="forbid"`, `StrictBool`) for `/api/scan/start`, `/api/workspace/load`, `/api/export/plan.csv`, plus `min_credits <= max_credits` validation on `InteractiveFilter`.
- `max_workload` is always enforced regardless of `prefer_retake_over_hard_specialty`; retaken courses in `active` are never double-counted in `projected_tctl`; missing D1 courses/sections degrade safely without `KeyError`.
- 100% localhost (`127.0.0.1`), CSRF-protected POSTs, RAM-only credentials, and exact 8-endpoint read-only `/dkmh/` allowlist.

## 3. Custom Error Pages & Client Recovery Architecture
- **Self-Contained Server Error Catalog (`error.html` + `ERROR_CATALOG`)**:
  - Covers all 10 HTTP error statuses (`400`, `403`, `404`, `405`, `413`, `429`, `500`, `502`, `503`, `504`) with calm Vietnamese recovery guidance (what failed, why when known, concrete next action).
  - 100% self-contained (inline CSS + inline anti-FOUC script before `<style>`, zero external URLs/assets) with full parity across all 6 curated themes (`pure-black` default) and `bkplan_custom_theme_v1`, plus `@media (prefers-reduced-motion)`, `@media (prefers-reduced-transparency)`, `@media (forced-colors: active)`, and `<= 768px` responsive rules.
  - Hardened reflection and headers: `Server: BKPlan` hides runtime banners, HTML error pages add `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`, reflected paths on `404`/`405` strip query strings, reject traversal segments, and apply `html.escape`, and `500` catch-all + `send_error()` overrides log full tracebacks server-side only without leaking internal exceptions.
- **Content Negotiation & Protocol Hardening**:
  - `_wants_html(path)` strictly returns JSON (`False`) for `/health`, `/api`, and `/api/*` regardless of `Accept`, returning HTML only for browser document requests (`text/html` / `application/xhtml+xml` with quality `>= application/json`).
  - Implements real `do_HEAD` (matching headers, empty body, immediate exit for SSE endpoints), `405 Method Not Allowed` with `Allow: GET, HEAD, POST`, pre-read 2 MB `PayloadTooLargeError` (`413`), and `Retry-After` headers with live `#errCountdown` UI on `429` and `503`.
- **Maintenance Mode (`/health` Exemption)**:
  - Enabled via `HCMUT_MAINTENANCE_MODE=1` (with `HCMUT_MAINTENANCE_RETRY_AFTER` clamped to `5..3600`, default `60`), returning `503` + `Retry-After` (`code: "MAINTENANCE"`) across document and API routes.
  - `GET /health` and `HEAD /health` strictly bypass maintenance mode and continue returning `200 OK` JSON with `"status": "ok"` and additive `"maintenance": bool` so Railway/Docker health checks and local server probes remain reliable.
- **Layered Client-Side Recovery (`index.html`, `styles.css`, `app.js`)**:
  - **No-JS & Broken-Asset Guard**: `<noscript id="noscriptFallback">` hides `.app-shell` and shows a pure-black OLED reload card when JavaScript is disabled; `#assetFallbackGuard` checks `window.__BKPLAN_APP_READY__` and `#appStylesheet.sheet` on load, falling back to `#appErrorOverlay` with inline minimal styling if critical CSS/JS fails.
  - **Non-Blocking `#connectionStatusBar` vs Blocking `#appErrorOverlay`**: Transient network drops (`offline`, `disconnected` with localhost vs cloud guidance, `reconnecting`), `maintenance`, stale CSRF (`session_stale` with 1-click reload preserving local blocks/prefs), and corrupt storage notices surface in a persistent top bar paired with a centralized pre-mounted `#appLiveRegion` announcer, while fatal boot failures and uncaught `error`/`unhandledrejection` crashes open `#appErrorOverlay` (guarded by `appErrorOverlayDepth`/`appErrorOverlayOpen`, `inert` background isolation, and keyboard focus management).
  - **Honest Reconnect & Non-Destructive Data Hygiene**: `/health` polling backs off `2s → 4s → 8s → 15s` (paused on `document.hidden`, triggered immediately on `online` or manual retry with in-flight debounce, and auto-re-running `refreshState()` when recovering from boot failure). Corrupt `#share=`/`?share=` codes keep input intact and expose `#btnClearCorruptShare`; `inspectCorruptStorageKeys()` audits JSON keys read-only at boot and requires explicit opt-in confirmation naming the exact scope before deleting only corrupt keys (or `bkplan_*` on crash recovery).

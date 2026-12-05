# Lịch Bách Khoa — Low-Text Calendar-First Architecture (`DESIGN.md`)

## 1. Decluttered Student UX Principles
- **Calendar First, Minimal Words**: Cut redundant summaries, banners, and raw program IDs so the Weekly Visual Timetable sits directly below a slim 4-item header and a single 5-control filter strip.
- **On-Demand Details Only**:
  - Class group selection (`#selPrefix`) is strictly constrained to official HCMUT prefixes (`L`, `CC`, `A`, `TN`, `VP`, `CN`, `DT`, `TT`, `P`, `K` + `Tất cả nhóm lớp`) populated dynamically from the scanned term's real section counts.
  - Academic standing (`Hồ sơ học vụ`) lives inside a compact header pill (`Năm 3 · 57 TC ▾`) opening a popover.
  - Lunch / prerequisite notices collapse into a single compact `⚠ Liền trưa` pill inside the stage bar opening a small popover on click.
  - Generalized HCMUT controls (retake toggle, hide projects, keep Đ1, no same-day CS1↔CS2 switch, hide full sections, assume current term passed, strict academic rules) live cleanly in the `Lọc thêm` slide-over drawer without per-student hardcoded course shortcuts.
  - Clicking any class block directly on the weekly grid reveals full room/time details and 1-click `★ Ghim` / `✕ Bỏ` buttons.
- **Scannable Left Rail (`310px`)**: Plan cards show rank, credits, 1 edit tag, and clean course names with semantic role dots (no redundant code soup). Course picker cards keep only name, `code · TC · workload`, and `★ Ghim` / `✕ Bỏ`.

## 2. Backend Validation & Safety Guarantees
- Strict Pydantic v2 Request DTOs (`extra="forbid"`, `StrictBool`) for `/api/scan/start`, `/api/workspace/load`, `/api/export/plan.csv`, plus `min_credits <= max_credits` validation on `InteractiveFilter`.
- `max_workload` is always enforced regardless of `prefer_retake_over_hard_specialty`; retaken courses in `active` are never double-counted in `projected_tctl`; missing D1 courses/sections degrade safely without `KeyError`.
- 100% localhost (`127.0.0.1`), CSRF-protected POSTs, RAM-only credentials, and exact 8-endpoint read-only `/dkmh/` allowlist.

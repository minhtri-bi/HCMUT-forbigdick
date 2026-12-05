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

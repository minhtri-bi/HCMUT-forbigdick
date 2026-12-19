# SDD ledger — plan: BKPLAN_UI_UX_AUDIT_2026-12-19.md

## Preflight task/file scan

| Task | Files | Conflict | Ruling |
| --- | --- | --- | --- |
| Visual material pass | `css/00_tokens.css`, `css/01_campus_scene.css`, `css/03_planner_and_timetable.css`, `css/10_responsive.css` | No shared implementation files with other planned slices | Keep changes CSS-only; preserve IDs and semantic tokens |
| Browser review | Existing sources and generated bundle | Consumes visual pass output | Review only; repair through same owner files |
| Final gate | Generated bundle and focused tests | Depends on all source edits | Run only after last edit |

BASE=$(git rev-parse HEAD)

Task 1: complete — visual material and timetable hierarchy pass.

## Implementation evidence

- Runtime semantic slot roles now use cyan/teal hues; curated wallpaper light roles match the token ladder.
- Planner rail is opaque, timetable surfaces remain theme-stable, and coarse-pointer timetable tiles expose 44px minimum targets.
- Campus transparency remains wired through `--campus-clear` → `--campus-glass`; desktop and mobile browser evidence captured locally.

## Verification

- `uv run python scripts/check_harness.py --base HEAD` — pass.
- `uv run python scripts/build_web_bundle.py --check` — pass.
- `uv run pytest -q tests/test_web_bundle_sync.py tests/test_wave4_css_partials.py tests/test_theme_ui_contract.py tests/test_rescue_journey.py tests/test_wave4_frontend_ssot.py` — 40 passed.
- `uv run ruff format --check ...` — pass.
- `uv run ruff check ...` — pass.
- `uv run ty check src` — pass.
- `node --check` for app.js, sfx.js, and userscript — pass.
- Browser QA at 1366×768, 1024×768 coarse, and 390×844 — pass; no horizontal overflow.

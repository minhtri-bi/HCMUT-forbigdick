---
name: bkplan-engineering-harness
description: >-
  Use when designing, refactoring, or fixing logic in BK Plan (HCMUT-forbigdick):
  enforces the 6-layer strict backend DAG, 18-module web bundle sync, school-wide
  generalization across all 13 HCMUT faculties / 68 majors / 8 tracks, and offline
  .graphify AST impact tracing before editing shared core symbols.
---

# BK Plan Engineering Harness

Structured engineering playbook for **Lịch Bách Khoa (BK Plan)**. Pair this skill with the repository root `AGENTS.md` and `DESIGN.md` whenever changing Python backend layers, frontend `web/js/` modules, curriculum rules, or solver constraints.

## 1. Own the Right Architectural Layer (6-Layer Strict DAG)

Every rule or primitive must live in **one** owning layer — never duplicate logic across layers and never violate upward imports (`tests/test_web_bundle_sync.py::test_backend_six_layer_acyclic_dag` enforces this automatically):

| Layer | Package | Owning Responsibility | Forbidden |
|---|---|---|---|
| **L0** | `domain/` | Canonical Pydantic models (`models.py`), pure schedule/week/campus/grade math (`schedule.py`), text/term normalization (`text.py`) | Importing `rules`, `catalog`, `planner`, `mybk`, `app`, or I/O |
| **L1** | `rules/` | Academic/TCTL/block quotas (`academic.py`), PE/JP/SK/aux config & seed (`config.py`), track & prefix detection (`tracks.py`), 0-TC rules (`zero_credit.py`), QĐ 2928 TCTD (`tctd.py`), GPA (`gpa.py`) | Importing `catalog`, `planner`, `mybk`, `app` |
| **L2** | `catalog/` | PDF parser (`parser.py`), tiered JSON+gzip store (`store.py`), fuzzy program & TCTD/aux matcher (`matcher.py`), demo builder (`demo.py`), allowlisted sync (`sync.py`) | Importing `planner`, `mybk`, `app` |
| **L3** | `planner/` | Eligibility/prefix/coreq/TCTL filtering (`eligibility.py`), rubric & cluster scoring (`scoring.py`), variant enumeration (`variants.py`), CP-SAT optimizer (`solver.py`), export (`export.py`) | Duplicating L0 schedule math or L1 academic rules; importing `mybk`/`app` |
| **L4** | `mybk/` | Read-only URL/cookie gates (`security.py`), zero-I/O HTML/JSON parsers (`parsers.py`), pure-HTTP CAS/DKMH client (`http_client.py`), CTĐT enrichment (`enrichment.py`), scanner/monitor | Triggering write actions (`dangky`, `huy`, `chon`, `hieuchinh`); importing `app` |
| **L5** | `app/` | Error catalog & `/api/updates` (`errors.py`), Pydantic DTOs (`schemas.py`), FIFO queues (`queues.py`), RAM state (`state.py`), HTTP server (`server.py`) | Bypassing pre-session routes (`/health`, `/docs`, `/api/updates`) |

**Frontend source-of-truth**:
- Edit modular files under `src/hcmut_planner/web/js/00_*.js .. 17_*.js` — **never** hand-edit `src/hcmut_planner/web/app.js` directly.
- Rebuild deterministically via `uv run python scripts/build_web_bundle.py` and verify via `--check`.
- Keep `?v=` identical across `styles.css`, `sfx.js`, and `app.js` in `index.html`.

## 2. Design-First & Generalize Across All of HCMUT

Before implementing a fix triggered by a user's example (e.g., `CO2039` + `CO2017`, one KHMT cohort, or one prefix):
1. **Find the root seam**: Ask *why* the defect exists structurally. Put the canonical helper in the lowest owning layer (e.g., `domain/schedule.py` for week-aware slot overlap) and route every caller through it.
2. **Ban example-specific hardcodes**: Never patch with `if code == "CO2039"` or CSE-only assumptions unless implementing an explicit official HCMUT regulation (such as ĐHNB KHMT `A01–A02` vs non-KHMT `A03–A04` Japanese groups).
3. **Consult the School-Wide Matrix**: Read `references/hcmut_generalization_matrix.md` and check impact across:
   - All **13 faculties / 68 majors / 318 programs (`K2020–K2027`)**;
   - All **8 tracks & class-prefix families** (`CQ/L`, `CTTA/CC`, `DHNB/A`, `CNTN/TN+L`, `CTTT/TT+CC`, `CTQT/CN+DT+CC`, `PFIEV/VP`, `SN/L+K`) + dynamic MyBK prefixes (`DTQ`, `CCQ`, `VL`, `TX`...);
   - All **course classes** (mandatory, TCCN, TCTD, 9 zero-credit buckets, `TQ/HT/SH/KN`, and the **week dimension** `weeks` / `weeks_raw`).
4. **Write generalized regression tests**: Always include multi-faculty / multi-track / edge-case scenarios (missing fields, boundary values, conservative fallbacks) in `tests/`.

## 3. Offline `.graphify/` Impact Workflow (0 LLM Tokens)

Use the project helper `scripts/refresh_graphify.py` backed by the local `graphify 0.9.53` binary and gitignored `.graphify/graphify-out/graph.json`:

```powershell
# 1. Build or refresh the offline AST graph after structural changes
uv run python scripts/refresh_graphify.py extract

# 2. Trace all callers before editing a shared function (e.g. slots_conflict)
uv run python scripts/refresh_graphify.py affected "slots_conflict" --depth 2

# 3. Inspect call paths or architectural hubs
uv run python scripts/refresh_graphify.py path "solve_interactive" "slots_conflict"
uv run python scripts/refresh_graphify.py god-nodes --top 15

# 4. Verify index freshness before handoff
uv run python scripts/refresh_graphify.py check-fresh
```

Rules:
- Always confirm Graphify findings against direct source reads (AST edges can miss dynamic dispatch or dict-driven callbacks).
- Keep `.graphify/` and `graphify-out/` strictly gitignored; never run `graphify install` or start background MCP/watcher processes.

## 4. Mandatory Verification Gate

Run all checks in the active worktree before committing (clear proxy env vars on Windows before server-bound tests):

```powershell
uv run python scripts/build_web_bundle.py --check
uv run ruff format --check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/refresh_graphify.py
uv run ruff check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/refresh_graphify.py
uv run ty check src
node --check src/hcmut_planner/web/app.js
node --check src/hcmut_planner/web/sfx.js
node --check src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js
$env:HTTP_PROXY=''; $env:HTTPS_PROXY=''; $env:ALL_PROXY=''; $env:NO_PROXY='127.0.0.1,localhost'; uv run pytest -q
```

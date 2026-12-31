---
name: bkplan-engineering-harness
description: >-
  Use when adding a BK Plan feature, splitting an oversized module, changing a
  cross-layer workflow, or fixing HCMUT schedule, curriculum or tuition rules.
---

# BK Plan Engineering Harness

Use the repository's [feature workflow](../../../AGENTS.md#feature-workflow-for-codex-lgbt-and-omp) for file placement, source limits and required checks. Read `DESIGN.md` for product contracts. This reference maps behavior to existing code; it is not a scaffold.

## 1. Trace one decision through its consumers

| Change | Owner inside `src/hcmut_planner/` | Check under `tests/` |
| --- | --- | --- |
| Week or campus collision | `domain/schedule.py`; `planner/conflicts.py` indexes the result | `test_week_aware_scheduling.py` |
| Prerequisite, quota or eligibility | `rules/academic.py`, `rules/quotas.py`; `planner/eligibility.py` filters candidates | `test_academic_contracts.py`, `test_wave4_planner_l3.py` |
| Catalog input | `catalog/parser.py` for parsing, `catalog/store.py` for packaged data | `test_catalog.py`, `test_catalog_safety.py` |
| Calendar | `domain/calendar_math.py` for dates, `planner/calendar_ics.py` for export, `web/js/10_bkalendar.js` for display | `test_wave4_l1_l2_and_legacy_retirement.py` |
| Read-only scan | `mybk/security.py` gates requests, `mybk/http_client.py` reads, `mybk/parsers.py` parses | `test_workflow.py`, `test_scan_error_recovery.py` |

**Example: a summer fee is missing.** Inspect `section_fee` and `quote_tuition` in `rules/tuition.py`. Fix the decision there. Follow the result into ranking and the affected screen. If those callers already handle an unknown fee, leave them alone. Check that a missing amount stays unknown and a known fee still contributes to the subtotal. Run `uv run pytest -q tests/test_hk3_tuition.py tests/test_hk3_ranking.py`.

**When splitting:** give the extracted behavior one domain name and an actual caller. Keep transformation separate from HTTP, browser and storage access. Prefer the existing API over a new abstraction. For a web split, register the source in the bundler and rebuild. For an unchanged behavior, preserve the existing consumer tests.

## 1.1 Research before new work

Before editing a new feature or cross-layer behavior:

1. Run `research --topic "<feature, owner and constraints>" --profile developer --days 30`.
2. Use Agent Reach and `last30days` results to find candidate skills and frameworks.
3. Check the existing project skill catalog first. Never auto-install or auto-update skills or dependencies.
4. Record selected candidate, source URL/date, project fit, rejected alternatives and local owner/consumer checks.
5. Treat thin, snippet-only or undated results as leads. Default to the current stack unless a new framework clearly improves boundaries and can be verified.

## 1.2 Autonomous execution contract

Run this workflow without asking for normal edit-by-edit approval:

1. Research, infer the owner/consumer/invariant/proof contract and run `uv run python scripts/check_harness.py --base "$BKPLAN_BASE"`.
2. Edit only owner and proof paths. Keep the current stack unless the scorecard proves a framework boundary gain.
3. Re-run the gate after structural edits. Repair deterministic failures at most twice; stop on unknown failures.
4. Finish with the JSON gate report, targeted checks, changed paths and risks for user review.

The gate never installs packages, calls the network or prompts interactively. Missing bases, credentials, dependency installation or unresolved failures are reportable stops, not reasons to improvise.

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

Consult [references/architecture_graph_map.md](references/architecture_graph_map.md) for the current 6-layer file structure, Graphify God-Nodes, `MAX_SOURCE_LINES = 2000` hotspots, and parallel OMP safe-slicing matrix.

## 3.1 Parallel OMP & Substate Workflow

When multiple OMP agents run in parallel on BK Plan (see `AGENTS.md` §7):
1. **Isolate worktrees**: Create `/home/minhtri/workspaces/worktrees/bkplan-<task>` from `origin/main`; never edit a shared checkout concurrently.
2. **Coordinate with Substate**: Inside the worktree, run `substate start --doing "<short task>"`, inspect `substate comments <path>` before edits, serialize heavy runs with `substate run --queue pytest --limit 1 -- ...`, run `substate watch --now` before pushing, and always run `substate end` before removing the worktree.
3. **Avoid shared bottlenecks**: Sequence edits to `web/app.js`, `web/styles.css`, `web/bkplan-dkmh-highlighter.user.js`, `web/index.html`, `web/changelog.json`, `domain/models.py`, and `app/state.py` via Substate keys (e.g., `lock/web-bundle`) or coordinator merge order.

## 4. Verification


Run `uv run python scripts/check_harness.py --base "$BKPLAN_BASE"` before editing and after structural edits. Its JSON report is the review artifact; no interactive approval is needed for normal edits.
Run `uv run pytest -q tests/test_web_bundle_sync.py` for structural feedback. A passing graph or bundle is not behavioral proof. Exercise the owner and consumer above, then follow the [repository verification gate](../../../AGENTS.md#mandatory-verification-gate-run-before-every-commit--pr). Keep CI, local browser and live results separate.

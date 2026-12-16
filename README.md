# HCMUT course planner

An offline schedule recommender, not a registration client. A plan is conditional on its input term, effective grades, offered sections and last-known seat counts. It does not reserve a seat.

## Start (1-command quickstart)

### Option 1 — Install once, run `lemmecum` from anywhere (recommended, no `git clone` needed)

Install `uv` once if you do not have it yet (`irm https://astral.sh/uv/install.ps1 | iex` on Windows PowerShell, or `curl -LsSf https://astral.sh/uv/install.sh | sh` on macOS/Linux), then install the CLI tool globally:

```powershell
uv tool install git+https://github.com/minhtri-bi/HCMUT-forbigdick
uv tool update-shell
```

Open a new terminal (or in the current Windows PowerShell run `$env:PATH = "$env:USERPROFILE\.local\bin;$env:PATH"`) and launch from **any directory** with a single word:

```powershell
lemmecum
```

Update to the latest version anytime with:

```powershell
uv tool upgrade hcmut-dkmh-planner
```

### Option 2 — Clone from GitHub & launch locally

```bash
git clone https://github.com/minhtri-bi/HCMUT-forbigdick.git
cd HCMUT-forbigdick
```

- **Windows (CMD)**: `lemmecum` *(PowerShell: `.\lemmecum`, or double-click `lemmecum.cmd` / `Chay-Lich-Bach-Khoa.bat`)*
- **macOS / Linux / Git Bash**: `./lemmecum`
- **Run once without cloning or installing**: `uvx --from git+https://github.com/minhtri-bi/HCMUT-forbigdick lemmecum`

The launcher checks for `uv` (offering the official installer if missing), syncs the locked Python 3.12 environment automatically, and opens the 100% read-only local planner on `http://127.0.0.1:8765`.

Other CLI commands:

```powershell
uv sync --locked
uv run --locked hcmut-plan web
uv run --locked python -m hcmut_planner.webapp
uv run --locked hcmut-plan --help
```

### Interactive Local & Mobile-Ready Web App (`hcmut-plan web`)

Launch the localhost-only (`127.0.0.1`) interactive planner UI with `uv run --locked hcmut-plan web` (or double-click `Chay-Lich-Bach-Khoa.bat` on Windows):

- **Responsive Desktop & Native-Style Mobile Phone UX**: Desktop renders a calm Calendar-First split workbench; phones (`<= 768px`) automatically switch to a thumb-friendly 4-tab bottom navigation bar (`Lịch` / `Gợi ý` / `Chọn môn` / `Đợt 2`), native Day-Tab Agenda cards with start-week pills, collapsible filter strip, bottom sheets, and stacked registration checklists.
- **Built-in Read-Only MyBK Auto-Scan**: Sign in directly on the local tool (credentials stay transiently in RAM only during CAS login, cleared immediately, never written to disk/logs) **or** sign in manually inside an isolated Edge window. Automatically detects the latest `<semester>_<round>` DKMH round across semesters. All DKMH traffic is restricted to an exact positive allowlist of 8 verified read-only `.action` endpoints; every mutation or unlisted endpoint is aborted at the Playwright route layer.
- **Unified 2-Tier CP-SAT Solver & Workload Rubric**: Prioritizes Tier-1 mandatory & unpassed 0-credit courses above flexible Tier-2 electives/GPA retakes, enforces PE part completion (`J.1`/`J.2`), excludes 0-credit passed courses from grade-improvement retakes, displays an itemized 6-criterion Workload Rubric (`1/5`–`5/5`), shows start-week pills (`Tuần X`) on every class block, and exports UTF-8 BOM Excel CSVs.
- **Production CI, Releases & Multi-User Cloud Mode**: Includes `.github/workflows/ci.yml` + `release.yml`, `/health` probe, slim zero-Playwright multi-stage `Dockerfile` (`python:3.12-slim`, `PORT=7860`, non-root `USER appuser`, pure-HTTP read-only MyBK scanner), and `railway.json` for Railway Docker deployment (configurable via Railway Variables such as `HCMUT_CLOUD_MODE`, `HCMUT_MAX_CONCURRENT_SCANS`, `HCMUT_MAX_SCAN_QUEUE`, `HCMUT_MAX_CONCURRENT_SOLVES`, `HCMUT_DKMH_HTTP_WORKERS`, `HCMUT_DKMH_CACHE_TTL_SECONDS`, and `HCMUT_MAX_SESSIONS`). In `--cloud` / `HCMUT_CLOUD_MODE=1` mode, every browser gets an isolated `HttpOnly` RAM-only session (30-min idle TTL, zero disk persistence, concurrency-limited pure-HTTP read-only scan, plus an explicit clear-session button). Setting `HCMUT_PUBLIC_DEMO=1` / `--public-demo` disables MyBK scanning (`403`) and serves Demo + local JSON import only.

The built-in Demo workspace uses **synthetic** courses, grades, and sections (`src/hcmut_planner/demo.json`), and you can also preview any of the 318 packaged HCMUT curricula (`K2020–K2027`) directly inside the Web UI or import a previously exported `WorkspaceData` JSON file. Exported CSVs use UTF-8 BOM encoding and neutralize leading spreadsheet formula tokens (`=`, `+`, `-`, `@`).

If Excel opens the Text Import Wizard, select **Delimited**, **65001: Unicode (UTF-8)** and **Comma**. CSV cannot store column widths; enable Wrap Text or widen the day columns for long meeting labels.

## Architecture & Audit Invariants

- **Strict 6-Layer Acyclic Backend (`src/hcmut_planner/`)**: `domain (L0)` → `rules (L1)` → `catalog (L2)` → `planner (L3)` → `mybk (L4)` → `app (L5)`, with root package entrypoints limited to `cli.py` (`hcmut-plan web` / `lemmecum`) and thin `webapp.py` (`python -m hcmut_planner.webapp`).
- **Academic & Scheduling Rules**: `KN` is advisory; `TQ` (prerequisite) and `HT` (prior study) are distinct; `SH` (co-requisite) is enforced as a selection implication and may be reciprocal. Week-aware overlap and cross-campus (`CS1` ↔ `CS2`) travel gap rules govern alternating-week Labs and half-term courses, with missing week masks conservatively spanning all weeks.
- **Read-Only Security Boundaries**: All MyBK HTTP traffic is gated by positive allowlists (8 read-only `/dkmh/` endpoints for scans, 3 non-PII `/dkmh/` endpoints for the seat observer, strict HTTPS `*.hcmut.edu.vn` host validation on CAS `service=` redirects, and single-gate read-only DOM interaction in the Tampermonkey helper). Private student data stays transiently in RAM and never belongs in Git.

## Developing a feature with Codex, LGBT or OMP

Open the task's BK Plan worktree, not its parent directory. Start `lgbt` or `omp` there, or open the same folder in Codex. Follow the [feature workflow and ownership map](AGENTS.md#feature-workflow-for-codex-lgbt-and-omp). The project skill is already versioned with the code; do not copy it into a user profile.

Start with the existing owner, not a new feature skeleton. Run `uv run pytest -q tests/test_web_bundle_sync.py` for the architecture check, then exercise the changed behavior. To include committed branch changes, set `BKPLAN_BASE` to the target ref (PowerShell: `$env:BKPLAN_BASE = 'origin/main'`). Without it, the growth check compares working changes to `HEAD`. See the [source boundaries](AGENTS.md#4-6-layer-strict-dag--maintainable-design-contract) before splitting a large module.
Before starting new work, run `research --topic "<feature, owner and constraints>" --profile developer --days 30`; this invokes Agent Reach and `last30days`. Treat results as dated leads, not proof, and keep the current stack unless a framework clearly improves boundaries and receives explicit dependency authorization.
Agent runs are autonomous by default: it researches, infers the owner/consumer contract, applies only bounded edits, repairs deterministic failures twice, and returns the final diff plus evidence. It does not ask for edit-by-edit approval.

Run the executable preflight before a feature:

```powershell
uv run python scripts/check_harness.py --base "$env:BKPLAN_BASE"
```

## Verification

```powershell
uv run python scripts/check_harness.py --base "$env:BKPLAN_BASE"
uv run python scripts/build_web_bundle.py --check
uv run ruff format --check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/check_harness.py scripts/refresh_graphify.py
uv run ruff check src tests scripts/add_changelog.py scripts/build_web_bundle.py scripts/check_harness.py scripts/refresh_graphify.py
uv run ty check src
node --check src/hcmut_planner/web/app.js
node --check src/hcmut_planner/web/sfx.js
node --check src/hcmut_planner/web/bkplan-dkmh-highlighter.user.js
uv run pytest -q
```

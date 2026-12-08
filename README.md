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
uv run --locked hcmut-plan demo --out outputs/demo
uv run --locked hcmut-plan --help
```

### Interactive Local & Mobile-Ready Web App (`hcmut-plan web`)

Launch the localhost-only (`127.0.0.1`) interactive planner UI with `uv run --locked hcmut-plan web` (or double-click `Chay-Lich-Bach-Khoa.bat` on Windows):

- **Responsive Desktop & Native-Style Mobile Phone UX**: Desktop renders a calm Calendar-First split workbench; phones (`<= 768px`) automatically switch to a thumb-friendly 4-tab bottom navigation bar (`Lịch` / `Gợi ý` / `Chọn môn` / `Đợt 2`), native Day-Tab Agenda cards with start-week pills, collapsible filter strip, bottom sheets, and stacked registration checklists.
- **Built-in Read-Only MyBK Auto-Scan**: Sign in directly on the local tool (credentials stay transiently in RAM only during CAS login, cleared immediately, never written to disk/logs) **or** sign in manually inside an isolated Edge window. Automatically detects the latest `<semester>_<round>` DKMH round across semesters. All DKMH traffic is restricted to an exact positive allowlist of 8 verified read-only `.action` endpoints; every mutation or unlisted endpoint is aborted at the Playwright route layer.
- **Unified 2-Tier CP-SAT Solver & Workload Rubric**: Prioritizes Tier-1 mandatory & unpassed 0-credit courses above flexible Tier-2 electives/GPA retakes, enforces PE part completion (`J.1`/`J.2`), excludes 0-credit passed courses from grade-improvement retakes, displays an itemized 6-criterion Workload Rubric (`1/5`–`5/5`), shows start-week pills (`Tuần X`) on every class block, and exports UTF-8 BOM Excel CSVs.
- **Production CI, Releases & Multi-User Cloud Mode**: Includes `.github/workflows/ci.yml` + `release.yml`, `/health` probe, slim zero-Playwright multi-stage `Dockerfile` (`python:3.12-slim`, `PORT=7860`, non-root `USER appuser`, pure-HTTP read-only MyBK scanner), and `railway.json` for Railway Docker deployment (configurable via Railway Variables such as `HCMUT_CLOUD_MODE`, `HCMUT_MAX_CONCURRENT_SCANS`, `HCMUT_MAX_SCAN_QUEUE`, `HCMUT_MAX_CONCURRENT_SOLVES`, `HCMUT_DKMH_HTTP_WORKERS`, `HCMUT_DKMH_CACHE_TTL_SECONDS`, and `HCMUT_MAX_SESSIONS`). In `--cloud` / `HCMUT_CLOUD_MODE=1` mode, every browser gets an isolated `HttpOnly` RAM-only session (30-min idle TTL, zero disk persistence, concurrency-limited pure-HTTP read-only scan, plus an explicit clear-session button). Setting `HCMUT_PUBLIC_DEMO=1` / `--public-demo` disables MyBK scanning (`403`) and serves Demo + local JSON import only.

The demo uses **synthetic** courses, grades and sections. Each successful run writes two Excel-compatible UTF-8 BOM CSVs per schedule. Choose a **new** output directory each time; an earlier result is never replaced. The grid preserves overlapping cells from different weeks as separate lines. Display hours follow the example timetable convention, not a verified university bell schedule; period numbers and source week labels govern the plan.

If Excel opens the Text Import Wizard, select **Delimited**, **65001: Unicode (UTF-8)** and **Comma**. CSV cannot store column widths; enable Wrap Text or widen the day columns for long meeting labels.

## Make a real snapshot

For the current task, use `config/user_profile.hk262.example.yaml`. `HK262` is the offering term; `target_semester: 6` is the curriculum semester. The planner canonicalizes `262`, `HK-262`, and `HK262` to one term, but it never treats an offering term as a curriculum semester.

1. Download the public [2024 CS catalog](https://drive.google.com/file/d/1H5xt_kvNvykE2kRbvEzP9zqsi0Qq8Pyu/view) and [semester roadmap](https://drive.google.com/file/d/1aY6sPCFx1p7DK9IcSSZRQmmrobUI_4Oq/view). They describe the curriculum, **not** live offerings or a student's results.
2. Extract both in the project root:

   ```powershell
   uv run hcmut-plan catalog data/inputs/2024_MT_KHMT.pdf
   uv run hcmut-plan roadmap data/inputs/2024_MT_KHMT_roadmap.pdf
   ```

   Review `issues`, groups and page references before assembly. Select the student's actual specialty (`F.1`–`F.5`), not the union of all specialties. Physical education alternatives are opt-in (`--pe CODE`). Unlisted free electives and courses found only in DKMH (including Japanese) require a reviewed `--extra-courses` JSON array of `Course` objects: exact code, name, credits, applicable block and academic rules. Do not infer an equivalency or invent a course code. A manually mapped roadmap CSV/XLSX requires exactly `code,mandatory_term`.
3. Obtain the **effective transcript**, **current** active codes and **target** offerings. `capture` accepts reviewed JSON arrays, UTF-8 CSVs, and identifiable HTML tables. Use only personally authorized records. Never supply cookies, passwords, hidden form fields or a HAR file.

   ```powershell
   uv run hcmut-plan capture grades data/cache/grades.json --local data/inputs/grades.csv
   uv run hcmut-plan capture active data/cache/active.json --local data/inputs/current.csv
   uv run hcmut-plan capture sections data/cache/sections.json --local data/inputs/target.csv
   ```

   Headers (case/accent insensitive) include `code,letter,score,attempted`; `code`; and `code,group,subgroup,day,start,end,room,campus,weeks,registered,capacity`. An export can use recognized Vietnamese headers. Unknown schemas fail rather than yielding an empty snapshot. Repeat each atomic group/subgroup for every linked meeting. Explicitly expand common lectures into each valid subgroup. Do not combine alternative groups as meetings. If only part of a paged table was captured, complete and review it before use. Missing week numbers conservatively cover all weeks. Missing room/campus is not proof of a safe commute.

   Without `--local`, `capture` opens a **new temporary Edge context** and requests one source. The user completes SSO directly. The collector never clicks a registration control, never saves authentication state, and stores only typed data after confirmation. Unknown app requests (including unknown GET actions), websocket connections, and unreviewed search endpoints are denied. Redirects are not followed at transport level: allowed main-document hops re-enter the guard. Angular API data or server-side DKMH searches with unverified contracts can therefore be unavailable. Use a reviewed local export instead of relaxing the allowlist. The browser does not auto-scroll, collect unvisited pages or claim the visible table is complete. Files under `data/`, `outputs/` and `config/user_profile.yaml` are ignored by Git; gitignore is **not** encryption or a retention guarantee.

   A blocked top-level redirect stops capture immediately with a redacted reason. In particular, never follow an HTTPS-to-HTTP downgrade to continue SSO. An SSO form alone is not evidence of access to a student record.
4. After checking source coverage and term IDs, combine inputs. Replace `TARGET_TERM` and `F.3` with verified values:

   ```powershell
   uv run hcmut-plan assemble data/cache/catalog.review.json data/cache/roadmap.review.json data/cache/grades.json data/cache/active.json data/cache/sections.json TARGET_TERM --track F.3 --reviewed
   Copy-Item config/user_profile.example.yaml config/user_profile.yaml
   ```

   Set `offering_term` to the same term; replace/remove the demo pin. Set `target_semester` separately (curriculum semester, not offering term). Unknown offerings, ambiguous effective grades and unresolved hard rules must be reviewed. Search can only find courses represented in the assembled snapshot.

   ```powershell
   uv run hcmut-plan search data/cache/snapshot.json "tieng nhat"
   uv run hcmut-plan plan data/cache/snapshot.json config/user_profile.yaml --interactive --out outputs/target
   ```

## Audit decisions

- `KN` is advisory. Strict prerequisites and prior study are distinct. Co-requisites are selection implications and may be reciprocal. The catalog uses an undocumented `SHT` for CO4029 where the roadmap says `SH`: keep the dependency unresolved, never infer eligibility.
- Passed below B means `C+, C, D+, D`; numeric fallback means `4 <= score < 7`, not `<= 6.99`. Active studies never become new suggestions. A projected pass is flagged, not recorded as earned. An improvement consumes term credits but does not add elective credits a second time.
- Count **empty periods** between inclusive endpoints. Week-aware mode applies to travel as well as overlap. Two noncoincident weeks need not conflict. Mixed-campus day counts are weekdays, not rides. Unknown campuses are explicitly unverified.
- A weighted sum like `1000/300/80` does not guarantee priority. Optimize tier counts lexicographically, then preferences. A no-good cut excludes an exact option assignment, not all its supersets. Only proven ranks are labelled optimal. Fewer than K schedules is a valid result.
- HTTP method alone does not establish read-only semantics. Discovery never means guessing or replaying an unknown API. Course catalog, transcript and section cache are separate inputs; private student data never belongs in Git.

## Verification

```powershell
uv run ruff check .
uv run ruff format --check .
uv run ty check src/
uv run pytest -v --cov=hcmut_planner --cov-report=term-missing
```

PDF acceptance tests use the two exact public documents under `data/inputs/`; without them these tests skip. The browser guard test uses installed Microsoft Edge and a loopback sink, not a student account.

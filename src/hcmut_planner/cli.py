"""Plan from local inputs. Live access is a distinct, attended command."""

import json
import os
from contextlib import contextmanager
from enum import Enum
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml
from rich.console import Console
from rich.table import Table

from .assemble import build_snapshot
from .browser import capture as live_capture
from .catalog import read_catalog, read_roadmap
from .engine import audit
from .engine import search as find_courses
from .exporter import export_all
from .models import Pin, Profile, Snapshot
from .solver import solve
from .tables import Source, load_records
from .webapp import run_web_server

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)
console = Console(markup=False, highlight=False)


@contextmanager
def _errors():
    try:
        yield
    except (ValueError, OSError, yaml.YAMLError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None


def _save(out: Path, obj: Any) -> None:
    payload = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8") as f:
        f.write(payload)
    typer.echo(str(out))


def _run(snapshot: Snapshot, profile: Profile, out: Path) -> None:
    audited = audit(snapshot, profile)
    result = solve(snapshot, profile, audited)
    console.print(
        f"{result.status} | offering {snapshot.term} | curriculum semester "
        f"{profile.target_semester} | {len(result.plans)} plan(s)"
    )
    for code, reason in sorted((audited.excluded | result.excluded).items()):
        console.print(f"Excluded {code}: {reason}")
    if not result.plans:
        raise typer.Exit(1)
    export_all(result, audited, out)
    for i, plan in enumerate(result.plans, 1):
        console.print(
            f"{i}. {plan.credits} credits; {plan.switches} campus-switch day(s); "
            f"{'proven rank' if plan.optimal else 'feasible only'}"
        )
    top = result.plans[0]
    by_code = {cand.course.code: cand for cand in audited.candidates}
    table = Table("Course", "Tier", "Group", "Meeting (day:periods)", "Notes")
    for section in top.sections:
        cand = by_code[section.code]
        table.add_row(
            f"{section.code} {cand.course.name}",
            str(cand.tier),
            "/".join(filter(None, (section.group, section.subgroup))),
            ", ".join(f"{s.day}:{s.start}-{s.end} {s.campus}" for s in section.slots),
            "; ".join(cand.warnings),
        )
    console.print(table)
    for warning in top.warnings:
        console.print(f"Warning: {warning}")
    console.print(str(out))


@app.command()
def demo(out: Path = Path("outputs/demo")):
    """Run synthetic data only, without SSO or network access."""
    with _errors():
        snap = Snapshot.model_validate_json(
            files("hcmut_planner").joinpath("demo.json").read_bytes()
        )
        profile = Profile(
            offering_term=snap.term,
            custom_mandatory_courses=(Pin(query="JP102", prefix_override=("CC",)),),
        )
        _run(snap, profile, out)


@app.command()
def plan(
    snapshot: Path, profile: Path, out: Path = Path("outputs/plans"), interactive: bool = False
):
    """Rank schedules from a normalized snapshot and YAML user profile."""
    with _errors():
        snap = Snapshot.model_validate_json(snapshot.read_bytes())
        cfg = Profile.model_validate(yaml.safe_load(profile.read_text(encoding="utf-8-sig")))
        if interactive:
            data = cfg.model_dump()
            data["allowed_prefixes"] = [
                p.strip()
                for p in typer.prompt(
                    "Allowed group prefixes", default=",".join(cfg.allowed_prefixes)
                ).split(",")
                if p.strip()
            ]
            data["credits"] = {
                "min": typer.prompt("Minimum credits", default=cfg.credits.min),
                "max": typer.prompt("Maximum credits", default=cfg.credits.max),
            }
            data["forbid_same_day_switch"] = typer.confirm(
                "Forbid campus switches on the same day?", default=cfg.forbid_same_day_switch
            )
            query = typer.prompt(
                "Additional course code or keyword (blank to skip)", default="", show_default=False
            )
            pins = list(data["custom_mandatory_courses"])
            if query:
                pins.append({"query": query})
            for p in pins:
                matches = find_courses(snap, p["query"])
                if len(matches) > 1:
                    for match in matches:
                        console.print(f"{match.code}: {match.name}")
                    chosen = typer.prompt("Choose exact course code").strip().upper()
                    if chosen not in {m.code for m in matches}:
                        raise ValueError("selected course is outside the matches")
                    p["query"] = chosen
            data["custom_mandatory_courses"] = pins
            cfg = Profile.model_validate(data)
        _run(snap, cfg, out)


@app.command()
def search(snapshot: Path, query: str):
    """Find a course by code or accent-insensitive name."""
    with _errors():
        snap = Snapshot.model_validate_json(snapshot.read_bytes())
        for c in find_courses(snap, query):
            console.print(f"{c.code}\t{c.name}")


@app.command()
def catalog(path: Path, out: Path = Path("data/cache/catalog.review.json")):
    """Extract the public catalog for review; no specialty is assumed."""
    with _errors():
        _save(out, read_catalog(path))


@app.command()
def roadmap(path: Path, out: Path = Path("data/cache/roadmap.review.json")):
    """Extract semester assignments without treating every elective as mandatory."""
    with _errors():
        _save(out, read_roadmap(path))


class Kind(str, Enum):
    grades = "grades"
    active = "active"
    sections = "sections"


@app.command()
def capture(
    kind: Kind,
    out: Path,
    local: Path | None = None,
    timeout: int = typer.Option(150, min=5, max=600),
):
    """Extract one reviewed export, or open a private, read-only Edge session."""
    source: Source = kind.value
    with _errors():
        if out.exists():
            raise FileExistsError(out)
        if local:
            records = load_records(local, source)
        else:
            typer.confirm(
                f"Open isolated Edge and read {source} from MyBK? Save only reviewed fields to {out}?",
                abort=True,
            )
            typer.echo(
                "Sign in yourself in Edge. Never share credentials here. Unknown requests are blocked."
            )
            records = live_capture(source, timeout)
            typer.confirm(
                f"Captured {len(records)} records. Save this visible table only? Check term and completeness.",
                abort=True,
            )
        _save(out, records)


@app.command()
def assemble(
    catalog: Path,
    roadmap: Path,
    grades: Path,
    active: Path,
    sections: Path,
    term: str,
    out: Path = Path("data/cache/snapshot.json"),
    reviewed: bool = False,
    track: str | None = None,
    extra_courses: Path | None = None,
    pe: list[str] | None = None,
):
    """Combine reviewed catalog/roadmap JSON and explicit effective grades, active and target tables."""
    with _errors():
        if not reviewed:
            raise ValueError(
                "review scope, specialty/elective blocks, source discrepancies, effective grades, terms and section linkage first; then pass --reviewed"
            )
        cat = json.loads(catalog.read_text(encoding="utf-8-sig"))
        road = json.loads(roadmap.read_text(encoding="utf-8-sig"))
        extras = json.loads(extra_courses.read_text(encoding="utf-8-sig")) if extra_courses else []
        snap = build_snapshot(
            cat,
            road,
            load_records(grades, "grades"),
            load_records(active, "active"),
            load_records(sections, "sections"),
            term,
            track,
            extras,
            pe or [],
        )
        _save(out, snap.model_dump(mode="json"))


def _default_local_root(cwd: Path | None = None) -> Path:
    base = (cwd or Path.cwd()).resolve()
    if (base / "pyproject.toml").exists() or (
        base / "data" / "cache" / "latest_workspace.json"
    ).exists():
        return base
    return Path.home() / ".hcmut_planner"


@app.command()
def web(
    host: Annotated[
        str,
        typer.Option(
            "--host", help="Bind host (127.0.0.1 locally; 0.0.0.0 with --cloud or --public-demo)"
        ),
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=0, max=65535, help="Port number")] = 8765,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Do not auto-open browser")
    ] = False,
    cloud: Annotated[
        bool,
        typer.Option(
            "--cloud",
            help="Multi-user cloud mode: isolated HttpOnly RAM sessions + headless Chromium MyBK scan",
        ),
    ] = False,
    public_demo: Annotated[
        bool,
        typer.Option(
            "--public-demo",
            help="Cloud demo mode: disables MyBK login/scan and serves Demo + local JSON import only",
        ),
    ] = False,
    workspace: Annotated[
        Path | None,
        typer.Option("--workspace", help="Optional cached WorkspaceData JSON to preload"),
    ] = None,
):
    """Launch the interactive Web UI (localhost, multi-user --cloud, or --public-demo)."""
    with _errors():
        env_demo = public_demo or os.environ.get("HCMUT_PUBLIC_DEMO") == "1"
        env_cloud = (not env_demo) and (cloud or os.environ.get("HCMUT_CLOUD_MODE") == "1")
        is_hosted = env_demo or env_cloud
        eff_port = int(os.environ.get("PORT", str(port))) if is_hosted else port
        eff_host = "0.0.0.0" if (is_hosted and host == "127.0.0.1") else host
        run_web_server(
            host=eff_host,
            port=eff_port,
            open_browser=(not no_browser and not is_hosted),
            root_dir=_default_local_root(),
            preload_workspace=workspace,
            public_demo=env_demo,
            cloud_mode=env_cloud,
        )


def quick_web() -> None:
    """One-command shortcut (`lemmecum`) that launches the local web UI directly."""
    typer.run(web)


if __name__ == "__main__":
    app()

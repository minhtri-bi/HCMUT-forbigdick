"""CLI entrypoints for launching the Lịch Bách Khoa (BK Plan) interactive Web UI."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from .app.server import run_web_server

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)


@app.callback()
def _cli_root() -> None:
    """Lịch Bách Khoa (BK Plan) — read-only HCMUT course registration planner."""


@contextmanager
def _errors():
    try:
        yield
    except (ValueError, OSError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None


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
